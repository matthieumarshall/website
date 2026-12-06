"""Complete reviewed migration 0035 merges using the current scoring service."""

import json

from website.db import Connection
from website.services.standings_calculator import (
    calculate_team_standings,
    recalculate_standings,
)


def _reorder_imported(db: Connection, season_id: int, category: str) -> None:
    rows = db.execute(
        "SELECT id FROM team_standings WHERE season_id = ? AND category = ? "
        "AND is_imported ORDER BY CASE WHEN total_score > 0 THEN 0 ELSE 1 END, "
        "CASE WHEN total_score > 0 THEN total_score ELSE NULL END, position, id",
        [season_id, category],
    ).fetchall()
    db.executemany(
        "UPDATE team_standings SET position = ? WHERE id = ?",
        [(position, row[0]) for position, row in enumerate(rows, 1)],
    )


def complete_standardisation(db: Connection) -> None:
    """Apply queued, reviewed merges atomically; retry after any failure."""
    exists = db.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_name = 'standardise_0035_pending'"
    ).fetchone()
    if not exists or not exists[0]:
        return
    pending = db.execute(
        "SELECT season_id, category, team_name, is_imported, source_table, source_id "
        "FROM standardise_0035_pending ORDER BY season_id, category, team_name"
    ).fetchall()
    if not pending:
        return
    historical = {(r[0], r[1], r[2]) for r in pending if r[3]}
    calculated = {r[0] for r in pending if not r[3]}
    db.execute("BEGIN")
    try:
        for season_id in sorted(calculated):
            recalculate_standings(db, season_id, in_transaction=True)
        for season_id in sorted({r[0] for r in historical}):
            results = {
                (row.category, row.team_name): row
                for row in calculate_team_standings(db, season_id)
            }
            for _, category, team_name in sorted(
                r for r in historical if r[0] == season_id
            ):
                result = results.get((category, team_name))
                if result is None:
                    raise ValueError(
                        f"Cannot calculate historical team {season_id} "
                        f"{category} {team_name}"
                    )
                ids = [
                    r[5]
                    for r in pending
                    if r[0] == season_id
                    and r[1] == category
                    and r[2] == team_name
                    and r[3]
                ]
                if len(ids) < 2:  # noqa: PLR2004
                    raise ValueError(
                        f"Missing duplicate source rows for {season_id} "
                        f"{category} {team_name}"
                    )
                db.execute(
                    "UPDATE team_standings SET team_name = ?, club = ?, "
                    "team_label = ?, total_score = ?, rounds_competed = ?, "
                    "fixture_scores = ? WHERE id = ?",
                    [
                        result.team_name,
                        result.club,
                        result.team_label,
                        result.total_score,
                        result.rounds_competed,
                        json.dumps(result.fixture_scores),
                        ids[0],
                    ],
                )
                db.executemany(
                    "DELETE FROM team_standings WHERE id = ?",
                    [(row_id,) for row_id in ids[1:]],
                )
            for category in sorted({r[1] for r in historical if r[0] == season_id}):
                _reorder_imported(db, season_id, category)
        db.execute("DELETE FROM standardise_0035_pending")
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
