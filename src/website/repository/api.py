"""Persistent staff API credentials and create replay records."""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from website.db import Connection


class TokenRecord(NamedTuple):
    """Token metadata available to the account owner."""

    id: int
    user_id: int
    label: str
    scopes: list[str]
    expires_at: datetime


def list_tokens(db: Connection, user_id: int | None) -> list[TokenRecord]:
    """List the account's active credentials."""
    return [
        TokenRecord(
            token_id, owner, label, scopes, datetime.fromtimestamp(expires, UTC)
        )
        for token_id, owner, label, scopes, expires in db.execute(
            "SELECT id, user_id, label, scopes, epoch(expires_at) FROM api_tokens "
            "WHERE (? IS NULL OR user_id = ?) AND revoked_at IS NULL "
            "AND expires_at > current_timestamp "
            "ORDER BY id DESC",
            [user_id, user_id],
        ).fetchall()
    ]


def store_token(
    db: Connection, user_id: int, digest: str, label: str, scopes: list[str], days: int
) -> int:
    """Record a token digest and return its audit identifier."""
    row = db.execute(
        "INSERT INTO api_tokens (user_id, digest, label, scopes, expires_at) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        [user_id, digest, label, scopes, datetime.now(UTC) + timedelta(days=days)],
    ).fetchone()
    assert row is not None  # noqa: S101
    return int(row[0])


def find_token(db: Connection, digest: str) -> tuple[int, int, list[str]] | None:
    """Return the identity and scopes of a currently valid credential."""
    row = db.execute(
        "SELECT id, user_id, scopes FROM api_tokens "
        "WHERE digest = ? AND revoked_at IS NULL AND expires_at > current_timestamp",
        [digest],
    ).fetchone()
    return (row[0], row[1], row[2]) if row else None


def revoke_token(db: Connection, token_id: int, owner_id: int | None) -> bool:
    """Revoke a token if it belongs to the specified owner, or any owner for admins."""
    return (
        db.execute(
            "UPDATE api_tokens SET revoked_at = current_timestamp "
            "WHERE id = ? AND (? IS NULL OR user_id = ?) "
            "AND revoked_at IS NULL RETURNING id",
            [token_id, owner_id, owner_id],
        ).fetchone()
        is not None
    )


class CreateRecord(NamedTuple):
    """Stored fingerprint and original HTTP response."""

    fingerprint: str
    location: str
    response: str


class CreateKey(NamedTuple):
    """An idempotency key scoped to a caller and endpoint."""

    user_id: int
    path: str
    key: str


def get_create(db: Connection, key: CreateKey) -> CreateRecord | None:
    """Look up an unexpired create replay."""
    row = db.execute(
        "SELECT fingerprint, location, response FROM api_create_requests "
        "WHERE user_id = ? AND path = ? AND request_key = ? "
        "AND expires_at > current_timestamp",
        list(key),
    ).fetchone()
    return CreateRecord(*row) if row else None


def save_create(db: Connection, key: CreateKey, record: CreateRecord) -> None:
    """Record a create replay within the transaction that made the resource."""
    db.execute("DELETE FROM api_create_requests WHERE expires_at <= current_timestamp")
    db.execute(
        "INSERT INTO api_create_requests "
        "(user_id, path, request_key, fingerprint, location, response) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [*key, *record],
    )
