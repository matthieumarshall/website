"""Public documentation and session-based staff token management."""

from functools import lru_cache
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from website.errors import ForbiddenError, InvalidRequestError
from website.models import User
from website.repository import api
from website.services.api_tokens import SCOPES, issue_token, live_staff, revoke_token
from website.web.api import competition, content, documents, public
from website.web.csrf import CsrfProtected
from website.web.deps import CurrentUserDep, DbDep, RendererDep
from website.web.handlers import status_for
from website.web.stored_files import stored_file_response

router = APIRouter(include_in_schema=False)
_ASSETS = Path(__file__).resolve().parents[4] / "assets" / "swagger-ui"
_ASSET_TYPES = {
    "swagger-ui-bundle.js": "application/javascript",
    "swagger-ui.css": "text/css",
    "init.js": "application/javascript",
}


def _document_errors(schema: dict[str, Any], *, staff: bool) -> dict[str, Any]:
    """Describe the problem format and response headers that the API actually uses."""
    statuses: tuple[int, ...] = (400, 404, 422, 429, 500)
    if staff:
        statuses += (401, 403, 409, 413, 503)
    fields = {name: {"type": "string"} for name in ("type", "title", "detail")}
    fields["status"] = {"type": "integer"}
    schema.setdefault("components", {}).setdefault("schemas", {})["ApiProblem"] = {
        "type": "object",
        "properties": fields,
        "required": list(fields),
    }
    for operations in schema["paths"].values():
        for method, operation in operations.items():
            responses = operation["responses"]
            for status in statuses:
                responses[str(status)] = {
                    "description": HTTPStatus(status).phrase,
                    "content": {
                        "application/problem+json": {
                            "schema": {"$ref": "#/components/schemas/ApiProblem"},
                        }
                    },
                }
            responses["429"]["headers"] = {
                "Retry-After": {
                    "description": "Seconds before retrying",
                    "schema": {"type": "integer"},
                }
            }
            if method == "post":
                responses["201"]["headers"] = {
                    "Location": {
                        "description": "Path to the created resource",
                        "schema": {"type": "string"},
                    }
                }
    return schema


@lru_cache(maxsize=1)
def public_schema() -> dict[str, Any]:
    """Generate the public schema solely from public API route declarations."""
    return _document_errors(
        get_openapi(
            title="Oxfordshire Cross Country League API",
            version="1.0.0",
            routes=public.router.routes,
        ),
        staff=False,
    )


@lru_cache(maxsize=1)
def staff_schema() -> dict[str, Any]:
    """Generate a separate contract containing only integration routes."""
    return _document_errors(
        get_openapi(
            title="OXL staff API",
            version="1.0.0",
            routes=[
                *competition.router.routes,
                *content.router.routes,
                *documents.router.routes,
            ],
        ),
        staff=True,
    )


@router.get("/api/v1/openapi.json")
def openapi() -> dict[str, Any]:
    """Deliver the anonymous API contract."""
    return public_schema()


@router.get("/api/docs", response_class=HTMLResponse)
def docs() -> str:
    """Render Swagger UI with scripts served under the documentation rate limit."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OXL API documentation</title>
<link rel="stylesheet" href="/api/docs/swagger-ui.css">
<script src="/api/docs/swagger-ui-bundle.js" defer></script>
<script src="/api/docs/init.js" defer></script>
</head>
<body><main id="swagger-ui"></main></body>
</html>"""


@router.get("/api/docs/{asset}", response_class=FileResponse)
def docs_asset(asset: str, request: Request) -> Response:
    """Serve only the documentation assets that the page needs."""
    media_type = _ASSET_TYPES.get(asset)
    if media_type is None:
        raise HTTPException(404)
    response = stored_file_response(_ASSETS / asset, request.scope, media_type)
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


def _staff(db: DbDep, current: CurrentUserDep) -> User:
    if current and (staff := live_staff(db, current.id)):
        return staff
    raise HTTPException(403)


Staff = Annotated[User, Depends(_staff)]


def _token_page(
    request: Request,
    user: User,
    db: DbDep,
    renderer: RendererDep,
    *,
    issued: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    return renderer.page(
        request,
        "api_tokens.html",
        "api_tokens",
        tokens=api.list_tokens(db, None if user.role == "admin" else user.id),
        scopes=SCOPES,
        issued=issued,
        error=error,
        status_code=status_code,
    )


@router.get("/api/tokens", response_class=HTMLResponse)
def token_page(
    request: Request, user: Staff, db: DbDep, renderer: RendererDep
) -> HTMLResponse:
    """Manage tokens using the current website sign-in."""
    return _token_page(request, user, db, renderer)


@router.post("/api/tokens", response_class=HTMLResponse)
def token_create(
    request: Request,
    user: Staff,
    _: CsrfProtected,
    db: DbDep,
    renderer: RendererDep,
    label: Annotated[str, Form(min_length=1, max_length=80)],
    password: Annotated[str, Form(min_length=1, max_length=1024)],
    scopes: Annotated[list[str], Form()],
    days: Annotated[int, Form(ge=1, le=90)] = 30,
) -> HTMLResponse:
    """Create an integration token after verifying the existing password."""
    try:
        token = issue_token(db, user, password, label, scopes, days)
    except (ForbiddenError, InvalidRequestError) as exc:
        return _token_page(
            request, user, db, renderer, error=exc.message, status_code=status_for(exc)
        )
    return _token_page(request, user, db, renderer, issued=token, status_code=201)


@router.post("/api/tokens/{token_id}/revoke")
def token_revoke(token_id: int, user: Staff, _: CsrfProtected, db: DbDep) -> Response:
    """Revoke an owned token, or any token for a website administrator."""
    if not revoke_token(db, user, token_id):
        raise HTTPException(404)
    return RedirectResponse("/api/tokens", status_code=303)


@router.get("/api/staff-reference", response_class=HTMLResponse)
def staff_reference(request: Request, _: Staff, renderer: RendererDep) -> HTMLResponse:
    """Show integration examples without interactive write requests."""
    return renderer.page(request, "api_staff_reference.html", "api_tokens")


@router.get("/api/staff-reference/openapi.json")
def staff_openapi(_: Staff) -> dict[str, Any]:
    """Download the staff contract after website sign-in."""
    return staff_schema()
