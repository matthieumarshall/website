"""Add the Alchester short name and standardise saved results."""

from duckdb import DuckDBPyConnection as Connection

from website.migrations import m0035


def apply(db: Connection, sql: str) -> None:
    """Register Alchester RC and standardise its stored result names."""
    club_ids = db.execute(
        "SELECT id FROM clubs WHERE lower(trim(name)) = lower(?)",
        ["Alchester Running Club"],
    ).fetchall()
    if not club_ids:
        return
    if len(club_ids) != 1:
        raise ValueError(
            f"Expected exactly one Alchester Running Club; found {len(club_ids)}"
        )
    club_id = club_ids[0][0]
    registry = m0035.ClubRegistry.load(db)
    owners = registry.owners("Alchester RC")
    if owners and owners != {club_id}:
        raise ValueError("Alchester RC is already assigned to another club")
    alias_exists = any(
        alias_club_id == club_id
        and m0035.normalise_name(alias) == m0035.normalise_name("Alchester RC")
        for alias_club_id, alias in db.execute(
            "SELECT club_id, name FROM club_aliases"
        ).fetchall()
    )
    if not alias_exists:
        db.execute(sql, [club_id])

    m0035.upgrade_results(db)
