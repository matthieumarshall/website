"""Authentication shared by API requests and staff token management."""

import hashlib
import logging
import secrets
from dataclasses import dataclass
from typing import Literal

from website.db import Connection
from website.errors import ForbiddenError, InvalidRequestError
from website.models.users import STAFF_ROLES, User
from website.passwords import verify_password
from website.repository import api, get_user_by_id

ScopeName = Literal["competition", "content", "documents"]
SCOPES: tuple[ScopeName, ...] = ("competition", "content", "documents")
_logger = logging.getLogger(__name__)
_TOKEN_LENGTH = 47


@dataclass(frozen=True)
class ApiIdentity:
    """The live account and token grants for an authenticated request."""

    token_id: int
    user: User
    scopes: frozenset[str]


def live_staff(db: Connection, user_id: int) -> User | None:
    """Check the current account record rather than the role in a browser cookie."""
    user = get_user_by_id(db, user_id)
    return user if user and user.role in STAFF_ROLES else None


def authenticate_token(db: Connection, token: str) -> ApiIdentity | None:
    """Look up the digest of a well-formed opaque API token."""
    if (
        len(token) != _TOKEN_LENGTH
        or not token.startswith("oxl_")
        or not token.isascii()
    ):
        return None
    record = api.find_token(db, hashlib.sha256(token.encode()).hexdigest())
    if record is None:
        return None
    token_id, user_id, scopes = record
    user = get_user_by_id(db, user_id)
    return ApiIdentity(token_id, user, frozenset(scopes)) if user else None


def issue_token(
    db: Connection, user: User, password: str, label: str, scopes: list[str], days: int
) -> str:
    """Verify the current password and issue a scoped credential."""
    if not verify_password(password, user.hashed_password):
        _logger.warning(
            "integration_access_issued account_id=%s outcome=denied", user.id
        )
        raise ForbiddenError("Incorrect password")
    if not label.strip() or not scopes or not set(scopes).issubset(SCOPES):
        raise InvalidRequestError(
            "Enter a label and choose at least one valid permission"
        )
    secret = "oxl_" + secrets.token_urlsafe(32)
    token_id = api.store_token(
        db,
        user.id,
        hashlib.sha256(secret.encode()).hexdigest(),
        label.strip(),
        sorted(set(scopes)),
        days,
    )
    _logger.info(
        "integration_access_issued account_id=%s record_id=%s outcome=success",
        user.id,
        token_id,
    )
    return secret


def revoke_token(db: Connection, user: User, token_id: int) -> bool:
    """Revoke a token and record the attempt."""
    owner_id = None if user.role == "admin" else user.id
    revoked = api.revoke_token(db, token_id, owner_id)
    _logger.info(
        "integration_access_revoked account_id=%s record_id=%s outcome=%s",
        user.id,
        token_id,
        revoked,
    )
    return revoked
