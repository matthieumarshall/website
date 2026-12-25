"""Season persistence."""

from website.db import Connection
from website.models import Season
from website.repository._rows import fetch_all, fetch_count, fetch_one, require

_SEASON_SELECT = (
    "SELECT id, COALESCE(display_name, name) AS name, created_at,"
    " is_archived, winners_published FROM seasons"
)


def season_is_archived(db: Connection, season_id: int) -> bool:
    """Return whether a season uses published archive standings."""
    row = db.execute(
        "SELECT is_archived FROM seasons WHERE id = ?", [season_id]
    ).fetchone()
    return bool(row and row[0])


def rename_season(db: Connection, season_id: int, name: str) -> None:
    """Rename a season without changing competition record IDs."""
    if db.execute(
        "SELECT 1 FROM seasons WHERE id <> ? AND (name = ? OR display_name = ?)",
        [season_id, name, name],
    ).fetchone():
        raise ValueError("A season with that name already exists")
    db.execute("UPDATE seasons SET display_name = ? WHERE id = ?", [name, season_id])


def list_seasons(db: Connection) -> list[Season]:
    """Return all seasons, most recent name first."""
    return fetch_all(db, Season, f"{_SEASON_SELECT} ORDER BY seasons.name DESC")


def get_season_by_id(db: Connection, season_id: int) -> Season | None:
    """Return the season with *season_id*, or None."""
    return fetch_one(db, Season, f"{_SEASON_SELECT} WHERE id = ?", [season_id])


def create_season(db: Connection, name: str) -> Season:
    """Insert a season and return it."""
    if db.execute("SELECT 1 FROM seasons WHERE display_name = ?", [name]).fetchone():
        raise ValueError("A season with that name already exists")
    db.execute("INSERT INTO seasons (name) VALUES (?)", [name])
    season = fetch_one(db, Season, f"{_SEASON_SELECT} WHERE seasons.name = ?", [name])
    return require(season, "season")


def delete_season(db: Connection, season_id: int) -> bool:
    """Delete an empty season.

    Raises:
        ValueError: If the season still has fixtures.
    """
    count = fetch_count(
        db, "SELECT COUNT(*) FROM fixtures WHERE season_id = ?", [season_id]
    )
    if count > 0:
        raise ValueError(
            f"Cannot delete season {season_id}: it still has {count} fixture(s). "
            "Delete all fixtures first."
        )
    db.execute(
        "DELETE FROM standings_calculation_state WHERE season_id = ?", [season_id]
    )
    db.execute("DELETE FROM seasons WHERE id = ?", [season_id])
    return True
