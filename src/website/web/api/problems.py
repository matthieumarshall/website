"""Problem Details responses used by the versioned API."""

from collections.abc import Mapping
from http import HTTPStatus

from fastapi.responses import JSONResponse


def problem(
    status: int, detail: str | None = None, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """Return a machine-readable error without echoing submitted input."""
    title = HTTPStatus(status).phrase
    return JSONResponse(
        {
            "type": "about:blank",
            "title": title,
            "status": status,
            "detail": detail or title,
        },
        status_code=status,
        media_type="application/problem+json",
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


def is_api_path(path: str) -> bool:
    """Identify the API namespace without touching existing editor uploads."""
    return path == "/api/docs" or path.startswith(("/api/v1/", "/api/docs/"))
