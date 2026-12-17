"""Exception handlers: domain errors to HTTP, 403 to login, rate limits."""

import math
import time
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from website import errors
from website.web.api.middleware import CREDENTIALS_PATH
from website.web.api.problems import is_api_path, problem
from website.web.identity import get_current_user
from website.web.rendering import Renderer

HTTP_STATUS_FOR: dict[type[errors.DomainError], int] = {
    errors.InvalidRequestError: 400,
    errors.ForbiddenError: 403,
    errors.NotFoundError: 404,
    errors.ConflictError: 409,
    errors.PayloadTooLargeError: 413,
    errors.ValidationError: 422,
    errors.OperationFailedError: 500,
    errors.UpstreamError: 502,
    errors.ServiceUnavailableError: 503,
}
_FORBIDDEN = 403
_SERVER_ERROR = 500


def status_for(exc: errors.DomainError) -> int:
    """Return the HTTP status code for a domain error."""
    for error_type, status in HTTP_STATUS_FOR.items():
        if isinstance(exc, error_type):
            return status
    return 500


async def _http_exception_handler(request: Request, exc: Exception) -> Response:
    """Redirect unauthenticated 403s to login; fall back to default handling."""
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101  # nosec B101
    if is_api_path(request.url.path):
        detail = (
            exc.detail
            if isinstance(exc.detail, str) and exc.status_code < _SERVER_ERROR
            else None
        )
        return problem(exc.status_code, detail, exc.headers)
    if exc.status_code == _FORBIDDEN and not get_current_user(request):
        next_path = request.url.path
        if request.url.query:
            next_path = f"{next_path}?{request.url.query}"
        return RedirectResponse(
            url=f"/login?next={quote(next_path, safe='/')}", status_code=302
        )
    return await http_exception_handler(request, exc)


async def _validation_error_handler(request: Request, exc: Exception) -> Response:
    """Keep submitted API data and token passwords out of validation errors."""
    assert isinstance(exc, RequestValidationError)  # noqa: S101  # nosec B101
    if (
        is_api_path(request.url.path)
        or request.url.path.rstrip("/") == CREDENTIALS_PATH
    ):
        return problem(422, "One or more request fields are invalid")
    return await request_validation_exception_handler(request, exc)


async def _domain_error_handler(request: Request, exc: Exception) -> Response:
    """Answer a domain error exactly as the equivalent HTTPException would."""
    assert isinstance(exc, errors.DomainError)  # noqa: S101  # nosec B101
    http_exc = HTTPException(status_code=status_for(exc), detail=exc.message or None)
    return await _http_exception_handler(request, http_exc)


async def _rate_limit_exceeded_handler(request: Request, exc: Exception) -> Response:
    """Return a login or API response with the time before retrying."""
    assert isinstance(exc, RateLimitExceeded)  # noqa: S101  # nosec B101
    current_limit = getattr(request.state, "view_rate_limit", None)
    retry_after = 60
    if current_limit is not None:
        limit, keys = current_limit
        reset, _remaining = request.app.state.limiter.limiter.get_window_stats(
            limit, *keys
        )
        retry_after = max(1, math.ceil(reset - time.time()))
    headers = {"Retry-After": str(retry_after), "Cache-Control": "no-store"}
    if request.url.path != "/login":
        return JSONResponse(
            {"detail": "Too many requests. Please try again later."},
            status_code=429,
            headers=headers,
        )
    renderer: Renderer = request.app.state.renderer
    response = renderer.page(
        request,
        "login.html",
        "login",
        status_code=429,
        error="Too many login attempts. Please wait 15 minutes before trying again.",
    )
    response.headers.update(headers)
    return response


def register_exception_handlers(app: FastAPI) -> None:
    """Install the website's exception handlers on *app*."""
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(errors.DomainError, _domain_error_handler)
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
