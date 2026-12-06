"""Regression coverage for canonical club and athlete names."""

import json

import pytest

from website import repository
from website.services.club_identity import ClubRegistry, canonical_team_name
from website.services.name_normalisation import clean_athlete_name
from website.services.results_import import ResultsImportService, parse_csv_results
from website.services.standardise_migration import (
    _CLUBS,
    upgrade_clubs,
    upgrade_results,
)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Jane Doe (2C)", "Jane Doe"),
        ("Jane Doe ( 2 c )", "Jane Doe"),
        ("Jane Doe (Second Claim)", "Jane Doe"),
        ("Jane Doe (2nd claim)", "Jane Doe"),
        ("Jane Doe (Guest)", "Jane Doe (Guest)"),
        ("Jane (2C) Doe", "Jane (2C) Doe"),
    ],
)
def test_claim_marker_only(value, expected):
    assert clean_athlete_name(value) == expected


def test_split_and_full_names_are_cleaned():
    assert (
        parse_csv_results("Pos,First Name,Last Name\n1,Jane,Doe (2C)")[0].athlete_name
        == "Jane Doe"
    )
    assert parse_csv_results("Pos,Name\n1,Jane Doe (2C)")[0].athlete_name == "Jane Doe"


def test_all_manual_codes_and_names_resolve(test_db):
    for i, (name, code, track, _) in enumerate(_CLUBS, 1):
        test_db.execute(
            "INSERT INTO clubs (id, name, oxl_code, opentrack_code, is_oxfordshire_member) VALUES (?, ?, ?, ?, true)",
            [i, name, code, track],
        )
    registry = ClubRegistry.load(test_db)
    for i, (name, code, track, _) in enumerate(_CLUBS, 1):
        for value in (name, code, track):
            resolved = registry.resolve(value)
            assert resolved is not None and resolved.id == i


def test_populated_upgrade_preserves_imported_scores_and_keys(test_db):
    test_db.execute(
        "INSERT INTO clubs (id, name, oxl_code, is_oxfordshire_member) VALUES (991, 'Headington Road Runners', 'HRR', true)"
    )
    season = repository.create_season(test_db, "2025-2026")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2025-11-01", "Park", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Men")
    result = repository.create_result(
        test_db, race.id, 1, "Jane Doe (2C)", "30:00", "SM", "M", club="Headington RR"
    )
    test_db.execute(
        "UPDATE results SET is_locked = true, external_key = ? WHERE id = ?",
        ["name:jane doe (2c)|headington rr", result.id],
    )
    test_db.execute(
        "INSERT INTO individual_standings (season_id, category, position, athlete_name, club, total_score, rounds_competed, fixture_scores, is_imported) VALUES (?, 'SM', 4, 'Jane Doe (2C)', 'HRR', 17, 3, '{}', true)",
        [season.id],
    )
    test_db.execute(
        "INSERT INTO team_standings (season_id, category, position, team_name, club, team_label, total_score, rounds_competed, fixture_scores, is_imported) VALUES (?, 'Men', 3, 'Headington RR A', 'Headington RR', 'A', 42, 2, '{}', true)",
        [season.id],
    )
    test_db.execute(
        "INSERT INTO team_round_results (fixture_id, category, position, team_name, club, team_label, score, scoring_members) VALUES (?, 'Men', 1, 'Headington RR A', 'Headington RR', 'A', 7, ?)",
        [fixture.id, json.dumps(["Jane Doe (2C) (7)"])],
    )
    upgrade_clubs(test_db)
    upgrade_results(test_db)
    assert test_db.execute(
        "SELECT name, oxl_code, opentrack_code FROM clubs WHERE id = 991"
    ).fetchone() == ("Headington RoadRunners", "Hea", "HEAD")
    old_code = ClubRegistry.load(test_db).resolve("HRR")
    assert old_code is not None and old_code.id == 991
    assert test_db.execute(
        "SELECT athlete_name, club, external_key FROM results WHERE id = ?", [result.id]
    ).fetchone() == (
        "Jane Doe",
        "Headington RoadRunners",
        "name:jane doe (2c)|headington rr",
    )
    assert test_db.execute(
        "SELECT athlete_name, club, position, total_score FROM individual_standings WHERE is_imported"
    ).fetchone() == ("Jane Doe", "Headington RoadRunners", 4, 17)
    assert test_db.execute(
        "SELECT team_name, position, total_score FROM team_standings WHERE is_imported"
    ).fetchone() == ("Headington RoadRunners A", 3, 42)
    assert json.loads(
        test_db.execute("SELECT scoring_members FROM team_round_results").fetchone()[0]
    ) == ["Jane Doe (7)"]
    ResultsImportService(test_db).ingest_csv(
        fixture.id,
        race.id,
        "Pos,Name,Time,Category,Gender,Club\n1,Jane Doe (2C),30:00,SM,M,Headington RR\n",
    )
    assert [r.id for r in repository.list_results_for_race(test_db, race.id)] == [
        result.id
    ]


def test_ambiguous_club_stays_unresolved(test_db):
    repository.create_club(test_db, name="Alpha", oxl_code="A")
    repository.create_club(test_db, name="Beta", oxl_code="B")
    test_db.execute(
        "INSERT INTO club_aliases (club_id, name) SELECT id, 'Shared' FROM clubs"
    )
    registry = ClubRegistry.load(test_db)
    assert registry.resolve("shared") is None
    assert registry.canonical_name("shared") == "shared"


def test_migration_preserves_foreign_keys_and_is_idempotent(tmp_path):
    from pathlib import Path

    import duckdb

    from website.db import run_migrations

    directory = tmp_path / "migrations"
    directory.mkdir()
    for source in Path("migrations").glob("*.sql"):
        if source.name < "0035":
            (directory / source.name).write_text(
                source.read_text(encoding="utf-8"), encoding="utf-8"
            )
    db = duckdb.connect(":memory:")
    run_migrations(db, directory)
    db.execute(
        "INSERT INTO clubs (id, name, oxl_code, is_oxfordshire_member) VALUES (991, 'Headington Road Runners', 'HRR', true)"
    )
    season = repository.create_season(db, "2025-2026")
    db.execute(
        "INSERT INTO division_assignments (season_id, club_id, gender, division) VALUES (?, 991, 'men', 1)",
        [season.id],
    )
    source = Path("migrations/0035_standardise_result_names.sql")
    (directory / source.name).write_text(
        source.read_text(encoding="utf-8"), encoding="utf-8"
    )
    run_migrations(db, directory)
    run_migrations(db, directory)
    assert db.execute("SELECT name, oxl_code FROM clubs WHERE id=991").fetchone() == (
        "Headington RoadRunners",
        "Hea",
    )
    assert db.execute(
        "SELECT club_id, division FROM division_assignments"
    ).fetchone() == (991, 1)
    count = db.execute(
        "SELECT count(*) FROM _migrations WHERE filename = ?", [source.name]
    ).fetchone()
    assert count is not None and count[0] == 1


def test_colliding_team_labels_preserve_rows_and_clean_members(test_db, caplog):
    test_db.execute(
        "INSERT INTO clubs (id, name, oxl_code, is_oxfordshire_member) VALUES (991, 'Headington Road Runners', 'HRR', true)"
    )
    test_db.execute(
        "INSERT INTO club_aliases (club_id, name) VALUES (991, 'Headington RR')"
    )
    season = repository.create_season(test_db, "2025-2026")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2025-11-01", "Park", "", [], ""
    )
    for name in ("Headington RR", "Headington Road Runners"):
        test_db.execute(
            "INSERT INTO team_round_results (fixture_id, category, position, team_name, club, team_label, score, scoring_members) VALUES (?, 'Men', 1, ?, ?, 'A', 7, ?)",
            [fixture.id, name + " A", name, json.dumps(["Jane Doe (2C) (7)"])],
        )
    upgrade_clubs(test_db)
    upgrade_results(test_db)
    rows = test_db.execute(
        "SELECT team_name, scoring_members FROM team_round_results ORDER BY team_name"
    ).fetchall()
    assert len(rows) == 2
    assert all(json.loads(row[1]) == ["Jane Doe (7)"] for row in rows)
    assert "Team name collision" in caplog.text


def test_all_manual_clubs_upgrade_existing_ids_and_old_names(test_db):
    for i, (name, _, _, aliases) in enumerate(_CLUBS, 1):
        old_name = aliases[0] if aliases else name
        test_db.execute(
            "INSERT INTO clubs (id, name, oxl_code, is_oxfordshire_member) VALUES (?, ?, ?, true)",
            [i, old_name, f"old{i}"],
        )
    upgrade_clubs(test_db)
    registry = ClubRegistry.load(test_db)
    for i, (name, code, track, aliases) in enumerate(_CLUBS, 1):
        old_name = aliases[0] if aliases else name
        for value in (name, code, track, old_name, f"old{i}"):
            resolved = registry.resolve(value)
            assert resolved is not None and resolved.id == i
        assert (
            registry.clubs[i].name,
            registry.clubs[i].oxl_code,
            registry.clubs[i].opentrack_code,
        ) == (name, code, track)


def test_team_label_inferred_without_club_field(test_db):
    repository.create_club(test_db, name="Headington RoadRunners", oxl_code="Hea")
    registry = ClubRegistry.load(test_db)
    assert canonical_team_name(registry, "Hea B", None, None) == (
        "Headington RoadRunners B",
        "Headington RoadRunners",
        "B",
    )
    assert canonical_team_name(registry, "Unknown B", None, None) == (
        "Unknown B",
        None,
        None,
    )


def test_upgrade_refreshes_calculated_standings(test_db):
    from website.services.standings import StandingsService

    test_db.execute(
        "INSERT INTO clubs (id, name, oxl_code, is_oxfordshire_member) VALUES (991, 'Headington Road Runners', 'HRR', true)"
    )
    season = repository.create_season(test_db, "2025-2026")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2025-11-01", "Park", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Men")
    repository.create_result(
        test_db, race.id, 1, "Jane Doe (2C)", "30:00", "SM", "Male", club="HRR"
    )
    StandingsService(test_db).recalculate(season.id)
    upgrade_clubs(test_db)
    test_db.execute("BEGIN")
    try:
        upgrade_results(test_db)
        test_db.execute("COMMIT")
    except Exception:
        test_db.execute("ROLLBACK")
        raise
    rows = repository.load_individual_standings(test_db, season.id, "SM")
    assert [(row.athlete_name, row.club) for row in rows] == [
        ("Jane Doe", "Headington RoadRunners")
    ]
    assert not StandingsService(test_db).overview(season.id).stale


def test_result_identity_normalises_names_clubs_and_legacy_keys(test_db):
    from website.services.result_identity import ResultIdentity

    club = repository.create_club(test_db, name="Example Runners", oxl_code="EX")
    test_db.execute(
        "INSERT INTO club_aliases (club_id, name) VALUES (?, ?)",
        [club.id, "Example RC"],
    )
    identity = ResultIdentity.load(test_db)
    assert identity.normalise(" Jane Doe (2C) ", " Example RC ") == (
        "Jane Doe",
        "Example Runners",
    )
    assert identity.key(None, "Jane Doe (2C)", "EX") == identity.key(
        None, "Jane Doe", "Example RC"
    )
    assert identity.normalise_external_key("name:jane doe (2c)|example rc") == (
        identity.key(None, "Jane Doe", "EX")
    )
    assert identity.key(42, "Jane Doe", "EX") == "number:42"
    assert identity.normalise_external_key("number:42") == "number:42"
    assert identity.normalise("Jane Doe", " Unknown ") == ("Jane Doe", "Unknown")
