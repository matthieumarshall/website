"""Early API admission checks before FastAPI reads request bodies."""

import logging
import math
import time

import duckdb
from fastapi import HTTPException, Request
from limits import parse
from limits.limits import RateLimitItem
from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from website.config import Settings
from website.models.users import STAFF_ROLES
from website.services.api_tokens import ApiIdentity, authenticate_token
from website.services.uploads import MAX_DOCUMENT_BYTES
from website.web.api.problems import is_api_path, problem

STAFF_API = "/api/v1/staff/"
CREDENTIALS_PATH = "/api/tokens"
STAFF_REFERENCE = "/api/staff-reference"
_MUTATIONS = {"POST", "PATCH", "PUT", "DELETE"}
_FORM_LIMIT = 16 * 1024
_JSON_LIMIT = 256 * 1024
_PUBLIC_IP = parse("120/minute")
_PUBLIC_GLOBAL = parse("1200/minute")
_STAFF_IP = parse("60/minute")
_STAFF_ACCOUNT = parse("30/minute")
_STAFF_GLOBAL = parse("300/minute")
_UPLOAD_ACCOUNT = parse("5/minute")
_TOKEN_PASSWORD = parse("5/15minutes")
_logger = logging.getLogger(__name__)


class ApiMiddleware:
    """Gate features, verify bearer tokens, and protect database and upload work."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.engine = Limiter(key_func=get_remote_address).limiter

    def _identity(self, request: Request) -> ApiIdentity | None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if (
            scheme.lower() != "bearer"
            or not token
            or not hasattr(request.app.state, "db")
        ):
            return None
        with request.app.state.db.cursor() as cursor:
            return authenticate_token(cursor, token)

    def _check(self, *checks: tuple[RateLimitItem, str, str]) -> Response | None:
        for limit, bucket, key in checks:
            if not self.engine.hit(limit, bucket, key):
                reset, _ = self.engine.get_window_stats(limit, bucket, key)
                return problem(
                    429,
                    headers={
                        "Retry-After": str(max(1, math.ceil(reset - time.time())))
                    },
                )
        return None

    def _browser_limit(self, request: Request, ip: str) -> Response | None:
        user_id = request.session.get("user_id")
        if user_id and (
            limited := self._check((_STAFF_ACCOUNT, "staff-session", str(user_id)))
        ):
            return limited
        if request.method != "POST" or request.url.path.rstrip("/") != CREDENTIALS_PATH:
            return None
        limited = self._check((_TOKEN_PASSWORD, "token-password-ip", ip))
        if limited or not user_id:
            return limited
        return self._check((_TOKEN_PASSWORD, "token-password-account", str(user_id)))

    async def _bearer_limit(self, request: Request) -> Response | None:
        try:
            identity = await run_in_threadpool(self._identity, request)
        except duckdb.Error as exc:
            _logger.error("api_authentication_failed error=%s", type(exc).__name__)
            return problem(503)
        if identity is None:
            return problem(401, headers={"WWW-Authenticate": "Bearer"})
        if limited := self._check(
            (_STAFF_ACCOUNT, "staff-account", str(identity.user.id))
        ):
            return limited
        if identity.user.role not in STAFF_ROLES:
            return problem(403)
        request.state.api_identity = identity
        return None

    async def _admit(
        self, request: Request, staff: bool, browser: bool
    ) -> Response | None:
        enabled = (
            self.settings.staff_api_enabled
            if staff
            else self.settings.public_api_enabled
        )
        if not enabled:
            return problem(404)
        if self.settings.is_production and request.url.scheme != "https":
            return problem(400, "HTTPS is required")
        ip = get_remote_address(request)
        if not staff:
            return self._check(
                (_PUBLIC_IP, "public-ip", ip), (_PUBLIC_GLOBAL, "public", "all")
            )
        if limited := self._check(
            (_STAFF_IP, "staff-ip", ip), (_STAFF_GLOBAL, "staff", "all")
        ):
            return limited
        return (
            self._browser_limit(request, ip)
            if browser
            else await self._bearer_limit(request)
        )

    def _body_limit(
        self, request: Request, browser: bool
    ) -> tuple[int, Response | None]:
        cap = _FORM_LIMIT if browser else _JSON_LIMIT
        if request.method not in _MUTATIONS:
            return cap, None
        path = request.url.path
        media_type = (
            request.headers.get("content-type", "").partition(";")[0].strip().lower()
        )
        if (
            path.startswith(STAFF_API + "administration/")
            and "/documents" in path
            and media_type == "multipart/form-data"
        ):
            identity = request.state.api_identity
            if "documents" not in identity.scopes:
                return cap, problem(403)
            if limited := self._check(
                (_UPLOAD_ACCOUNT, "staff-upload", str(identity.user.id))
            ):
                return cap, limited
            cap += MAX_DOCUMENT_BYTES
        length = request.headers.get("content-length")
        if length is not None and (
            not length.isascii()
            or not length.isdecimal()
            or len(length) > len(str(cap))
            or int(length) > cap
        ):
            return cap, problem(413)
        return cap, None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply admission controls only to the new API and documentation paths."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        path = request.url.path.rstrip("/")
        browser = (
            path == CREDENTIALS_PATH
            or path.startswith(CREDENTIALS_PATH + "/")
            or path in {STAFF_REFERENCE, STAFF_REFERENCE + "/openapi.json"}
        )
        if not browser and not is_api_path(path):
            await self.app(scope, receive, send)
            return
        staff = browser or path.startswith(STAFF_API) or path == STAFF_API.rstrip("/")
        rejection = await self._admit(request, staff, browser)
        if rejection is not None:
            await rejection(scope, receive, send)
            return
        cap, rejection = self._body_limit(request, browser)
        if rejection is not None:
            await rejection(scope, receive, send)
            return
        await self._forward(request, receive, send, staff, cap)

    async def _forward(
        self,
        request: Request,
        receive: Receive,
        send: Send,
        staff: bool,
        cap: int,
    ) -> None:
        scope = request.scope
        size = 0
        started = False

        async def capped_receive() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > cap:
                raise HTTPException(413)
            return message

        async def protected_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                if staff:
                    MutableHeaders(scope=message)["Cache-Control"] = "no-store"
                    identity = getattr(request.state, "api_identity", None)
                    if identity is not None and request.method in _MUTATIONS:
                        route = getattr(request.scope.get("route"), "path", "unknown")
                        ids = {
                            key: value
                            for key, value in request.path_params.items()
                            if key.endswith("_id") and str(value).isdecimal()
                        }
                        _logger.info(
                            "api_write account_id=%s record_id=%s method=%s "
                            "route=%s ids=%s status=%s",
                            identity.user.id,
                            identity.token_id,
                            request.method,
                            route,
                            ids,
                            message["status"],
                        )
            await send(message)

        try:
            await self.app(scope, capped_receive, protected_send)
        except Exception as exc:
            if started:
                raise
            _logger.error(
                "api_request_failed method=%s error=%s",
                request.method,
                type(exc).__name__,
            )
            await problem(500)(scope, receive, protected_send)
