"""Source documents and corrections for the historical competition archive."""

from dataclasses import dataclass

from website.db import Connection
from website.errors import NotFoundError


@dataclass(frozen=True)
class ArchiveDocument:
    """An original PDF with an approved archive association."""

    id: int
    title: str
    filename: str


def list_documents(
    db: Connection, season_id: int, *, staff: bool, fixture_id: int | None = None
) -> list[ArchiveDocument]:
    """List sources for a season or round, respecting staff-only access."""
    return [
        ArchiveDocument(*row)
        for row in db.execute(
            "SELECT id, title, filename FROM legacy_archive_documents"
            " WHERE season_id = ? AND fixture_id IS NOT DISTINCT FROM ?"
            " AND (? OR NOT staff_only) ORDER BY title, id",
            [season_id, fixture_id, staff],
        ).fetchall()
    ]


def get_document(db: Connection, document_id: int, *, staff: bool) -> ArchiveDocument:
    """Resolve the download through the same visibility filter as the listing."""
    row = db.execute(
        "SELECT id, title, filename FROM legacy_archive_documents"
        " WHERE id = ? AND (? OR NOT staff_only)",
        [document_id, staff],
    ).fetchone()
    if row is None:
        raise NotFoundError("Archive source not found")
    return ArchiveDocument(*row)
