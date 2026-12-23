"""Standings persistence (both calculated and imported rows)."""

import json

from website.db import Connection
from website.models import (
    CalculatedIndividualStanding,
    CalculatedTeamRoundResult,
    CalculatedTeamStanding,
    IndividualStanding,
    StandingCategory,
    TeamRoundResult,
    TeamStanding,
)
from website.repository._rows import fetch_all, fetch_count
from website.repository.seasons import season_is_archived

_INDIVIDUAL_SELECT = (
    "SELECT id, season_id, category, position, athlete_name, club,"
    " total_score, rounds_competed, fixture_scores, is_imported, updated_at"
    " FROM individual_standings"
)
_TEAM_SELECT = (
    "SELECT id, season_id, category, position, team_name, club, team_label,"
    " total_score, rounds_competed, fixture_scores, is_imported, updated_at"
    " FROM team_standings"
)
_TEAM_ROUND_RESULT_SELECT = (
    "SELECT tr.id, tr.fixture_id, tr.category, tr.position, tr.team_name,"
    " tr.club, tr.team_label, tr.score, tr.scoring_members"
)


def load_individual_standings(
    db: Connection, season_id: int, category: str | None = None
) -> list[IndividualStanding]:
    """Return a season's individual standings, optionally for one category."""
    published = " AND is_imported" if season_is_archived(db, season_id) else ""
    if category is not None:
        return fetch_all(
            db,
            IndividualStanding,
            f"{_INDIVIDUAL_SELECT} WHERE season_id = ? AND category = ?{published}"
            " ORDER BY position ASC",
            [season_id, category],
        )
    return fetch_all(
        db,
        IndividualStanding,
        f"{_INDIVIDUAL_SELECT} WHERE season_id = ?{published}"
        " ORDER BY category ASC, position ASC",
        [season_id],
    )


def load_team_standings(
    db: Connection, season_id: int, category: str | None = None
) -> list[TeamStanding]:
    """Return a season's team standings, optionally for one category."""
    published = " AND is_imported" if season_is_archived(db, season_id) else ""
    if category is not None:
        return fetch_all(
            db,
            TeamStanding,
            f"{_TEAM_SELECT} WHERE season_id = ? AND category = ?{published}"
            " ORDER BY position ASC",
            [season_id, category],
        )
    return fetch_all(
        db,
        TeamStanding,
        f"{_TEAM_SELECT} WHERE season_id = ?{published}"
        " ORDER BY category ASC, position ASC",
        [season_id],
    )


def list_team_round_results_for_fixture(
    db: Connection, fixture_id: int, category: str | None = None
) -> list[TeamRoundResult]:
    """Return one fixture's team results, optionally limited to a category."""
    published = (
        " AND (tr.is_imported OR NOT EXISTS (SELECT 1 FROM fixtures f"
        " JOIN seasons s ON s.id = f.season_id"
        " WHERE f.id = tr.fixture_id AND s.is_archived))"
    )
    if category is not None:
        return fetch_all(
            db,
            TeamRoundResult,
            f"{_TEAM_ROUND_RESULT_SELECT} FROM team_round_results tr"
            f" WHERE tr.fixture_id = ? AND tr.category = ?{published}"
            " ORDER BY position ASC",
            [fixture_id, category],
        )
    return fetch_all(
        db,
        TeamRoundResult,
        f"{_TEAM_ROUND_RESULT_SELECT} FROM team_round_results tr"
        f" WHERE tr.fixture_id = ?{published}"
        " ORDER BY category ASC, position ASC",
        [fixture_id],
    )


def list_team_round_results_for_season(
    db: Connection, season_id: int, category: str
) -> list[TeamRoundResult]:
    """Return a season's calculated team results for one category."""
    return fetch_all(
        db,
        TeamRoundResult,
        f"{_TEAM_ROUND_RESULT_SELECT} FROM team_round_results tr"
        " JOIN fixtures f ON f.id = tr.fixture_id"
        " JOIN seasons s ON s.id = f.season_id"
        " WHERE f.season_id = ? AND tr.category = ?"
        " AND (tr.is_imported OR NOT s.is_archived)"
        " ORDER BY f.date ASC, tr.position ASC",
        [season_id, category],
    )


def list_standing_categories(db: Connection, season_id: int) -> list[StandingCategory]:
    """Return the categories that have standings for a season."""
    archived = season_is_archived(db, season_id)
    return fetch_all(
        db,
        StandingCategory,
        "SELECT category, 'individual' AS type, COUNT(*) AS count"
        " FROM individual_standings WHERE season_id = ? AND (NOT ? OR is_imported)"
        " GROUP BY category"
        " UNION ALL"
        " SELECT category, 'team' AS type, COUNT(*) AS count"
        " FROM team_standings WHERE season_id = ? AND (NOT ? OR is_imported)"
        " GROUP BY category"
        " ORDER BY type ASC, category ASC",
        [season_id, archived, season_id, archived],
    )


def season_has_standings(db: Connection, season_id: int) -> bool:
    """Return True if any standings rows (calculated or imported) exist."""
    for table in ("individual_standings", "team_standings"):
        count = fetch_count(
            db,
            f"SELECT COUNT(*) FROM {table} WHERE season_id = ?",  # nosec B608 — table name from a constant tuple
            [season_id],
        )
        if count > 0:
            return True
    return False


def replace_calculated_individual_standings(
    db: Connection, season_id: int, rows: list[CalculatedIndividualStanding]
) -> None:
    """Replace a season's calculated individual rows, keeping imported rows."""
    db.execute(
        "DELETE FROM individual_standings WHERE season_id = ? AND is_imported = false",
        [season_id],
    )
    if not rows:
        return
    db.executemany(
        "INSERT INTO individual_standings"
        " (season_id, category, position, athlete_name, club,"
        "  total_score, rounds_competed, fixture_scores, is_imported)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, false)",
        [
            [
                season_id,
                row.category,
                row.position,
                row.athlete_name,
                row.club,
                row.total_score,
                row.rounds_competed,
                json.dumps(row.fixture_scores),
            ]
            for row in rows
        ],
    )


def replace_calculated_team_standings(
    db: Connection, season_id: int, rows: list[CalculatedTeamStanding]
) -> None:
    """Replace a season's calculated team rows, keeping imported rows."""
    db.execute(
        "DELETE FROM team_standings WHERE season_id = ? AND is_imported = false",
        [season_id],
    )
    if not rows:
        return
    db.executemany(
        "INSERT INTO team_standings"
        " (season_id, category, position, team_name, club, team_label,"
        "  total_score, rounds_competed, fixture_scores, is_imported)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, false)",
        [
            [
                season_id,
                row.category,
                row.position,
                row.team_name,
                row.club,
                row.team_label,
                row.total_score,
                row.rounds_competed,
                json.dumps(row.fixture_scores),
            ]
            for row in rows
        ],
    )


def replace_calculated_team_round_results(
    db: Connection, season_id: int, rows: list[CalculatedTeamRoundResult]
) -> None:
    """Replace a season's calculated per-fixture team results."""
    db.execute(
        "DELETE FROM team_round_results"
        " WHERE NOT is_imported AND fixture_id IN"
        " (SELECT id FROM fixtures WHERE season_id = ?)",
        [season_id],
    )
    if not rows:
        return
    db.executemany(
        "INSERT INTO team_round_results"
        " (fixture_id, category, position, team_name, club, team_label, score,"
        "  scoring_members)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            [
                row.fixture_id,
                row.category,
                row.position,
                row.team_name,
                row.club,
                row.team_label,
                row.score,
                json.dumps(row.scoring_members),
            ]
            for row in rows
        ],
    )
