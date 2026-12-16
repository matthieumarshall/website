"""Shared write authorization, audit and create retry handling."""

import hashlib
import json
from collections.abc import Callable
from threading import RLock
from typing import Annotated, TypeVar, cast

from fastapi import Depends, Header, HTTPException, Request, Response, Security
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from website.db import Connection, transaction
from website.repository import api
from website.services.api_tokens import ApiIdentity, ScopeName
from website.web.deps import DbDep

T = TypeVar("T", bound=BaseModel)
write_lock = RLock()
_bearer = HTTPBearer(scheme_name="StaffToken", auto_error=False)


def require_scope(scope: ScopeName) -> Callable[..., ApiIdentity]:
    """Authorize the live bearer identity attached by admission middleware."""

    def require(
        request: Request, _: Annotated[object, Security(_bearer)]
    ) -> ApiIdentity:
        identity = cast(ApiIdentity, request.state.api_identity)
        if scope not in identity.scopes:
            raise HTTPException(403, "Token lacks the required permission")
        return identity

    return require


Competition = Annotated[ApiIdentity, Depends(require_scope("competition"))]
Content = Annotated[ApiIdentity, Depends(require_scope("content"))]
Documents = Annotated[ApiIdentity, Depends(require_scope("documents"))]


class CreateRequest:
    """Replay a creation or save its response in the resource's transaction."""

    def __init__(
        self,
        request: Request,
        db: DbDep,
        key: Annotated[
            str,
            Header(
                alias="Idempotency-Key",
                min_length=1,
                max_length=128,
                pattern=r"^[A-Za-z0-9_.:-]+$",
            ),
        ],
    ) -> None:
        identity = cast(ApiIdentity, request.state.api_identity)
        self.db: Connection = db
        self.key = api.CreateKey(identity.user.id, request.url.path, key)

    def _run(
        self,
        payload: object,
        location: Callable[[T], str],
        action: Callable[[Callable[[T], None]], T],
        response: Response,
        prepare: Callable[[], None] | None = None,
    ) -> T | JSONResponse:
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

        def replay() -> JSONResponse | None:
            existing = api.get_create(self.db, self.key)
            if existing is None:
                return None
            if existing.fingerprint != fingerprint:
                raise HTTPException(
                    409, "This idempotency key was used with a different request"
                )
            return JSONResponse(
                json.loads(existing.response),
                status_code=201,
                headers={"Location": existing.location},
            )

        def remember(result: T) -> None:
            resource_path = location(result)
            response.headers["Location"] = resource_path
            api.save_create(
                self.db,
                self.key,
                api.CreateRecord(fingerprint, resource_path, result.model_dump_json()),
            )

        if prepare is not None:
            if saved := replay():
                return saved
            prepare()
        with write_lock:
            if saved := replay():
                return saved
            return action(remember)

    def create(
        self,
        payload: object,
        location: Callable[[T], str],
        action: Callable[[], T],
        response: Response,
    ) -> T | JSONResponse:
        """Wrap an operation that delegates transaction management."""

        def apply(remember: Callable[[T], None]) -> T:
            with transaction(self.db):
                result = action()
                remember(result)
            return result

        return self._run(payload, location, apply, response)

    def with_commit_hook(
        self,
        payload: object,
        location: Callable[[T], str],
        action: Callable[[Callable[[T], None]], T],
        response: Response,
        *,
        prepare: Callable[[], None] | None = None,
    ) -> T | JSONResponse:
        """Run an operation that already owns its transaction."""
        return self._run(payload, location, action, response, prepare)


Create = Annotated[CreateRequest, Depends()]
