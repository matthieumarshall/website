"""Tests for the Alchester RC alias migration."""

from pathlib import Path

import pytest

from website import repository
from website.migrations import m0036
from website.services.club_identity import ClubRegistry
from website.services.result_identity import ResultIdentity

_MIGRATION_SQL = Path("migrations/0036_alchester_rc_alias.sql").read_text(
    encoding="utf-8"
)


def test_migration_skips_when_club_has_not_been_seeded(test_db):
    m0036.apply(test_db, _MIGRATION_SQL)

    assert test_db.execute("SELECT count(*) FROM club_aliases").fetchone() == (0,)


def test_migration_adds_alias_and_normalizes_existing_results(test_db):
    club = repository.create_club(test_db, "Alchester Running Club", "ALC")
    season = repository.create_season(test_db, "2026-2027")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2026-11-01", "Park", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Men")
    result = repository.create_result(
        test_db, race.id, 1, "Runner One", "10:00", "SM", "M", club="Alchester RC"
    )

    m0036.apply(test_db, _MIGRATION_SQL)

    assert test_db.execute(
        "SELECT club FROM results WHERE id = ?", [result.id]
    ).fetchone() == (club.name,)
    registry = ClubRegistry.load(test_db)
    resolved = registry.resolve("Alchester RC")
    assert resolved is not None and resolved.id == club.id
    assert ResultIdentity.load(test_db).normalise("Runner Two", "Alchester RC") == (
        "Runner Two",
        club.name,
    )


def test_migration_keeps_an_existing_case_variant_alias(test_db):
    club = repository.create_club(test_db, "Alchester Running Club", "ALC")
    test_db.execute(
        "INSERT INTO club_aliases (club_id, name) VALUES (?, 'ALCHESTER rc')",
        [club.id],
    )

    m0036.apply(test_db, _MIGRATION_SQL)

    assert test_db.execute(
        "SELECT count(*) FROM club_aliases WHERE club_id = ?", [club.id]
    ).fetchone() == (1,)


def test_migration_rejects_alias_owned_by_another_club(test_db):
    repository.create_club(test_db, "Alchester Running Club", "ALC")
    repository.create_club(test_db, "Other Club", "OTH", opentrack_code="Alchester RC")

    with pytest.raises(ValueError, match="already assigned to another club"):
        m0036.apply(test_db, _MIGRATION_SQL)


def test_migration_rejects_duplicate_canonical_clubs(test_db):
    repository.create_club(test_db, "Alchester Running Club", "ALC")
    repository.create_club(test_db, "Alchester Running Club", "ALC2")

    with pytest.raises(ValueError, match="found 2"):
        m0036.apply(test_db, _MIGRATION_SQL)
