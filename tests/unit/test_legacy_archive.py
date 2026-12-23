"""Regression coverage for archive records through the normal website entry points."""

import re
from datetime import date

import pytest

from website import repository
from website.services.standings_calculator import recalculate_standings


def test_archived_standings_keep_published_ranks_and_exclude_calculated_rows(
    test_db, admin_client
):
    season = repository.create_season(test_db, "2001-2002")
    test_db.execute("UPDATE seasons SET is_archived = true WHERE id = ?", [season.id])
    round_ = repository.create_fixture(
        test_db,
        season.id,
        "Round 3",
        date(2002, 1, 6),
        "Oxford",
        "",
        [],
        "",
        round_number=3,
    )
    for rank, name, imported in (
        (1, "First Winner", True),
        (1, "Joint Winner", True),
        (1, "Calculated Row", False),
    ):
        test_db.execute(
            "INSERT INTO individual_standings"
            " (season_id, category, position, athlete_name, total_score, fixture_scores, is_imported)"
            " VALUES (?, 'Senior Men', ?, ?, 8, '{\"r3\":8}', ?)",
            [season.id, rank, name, imported],
        )
    query = f"season_id={season.id}&category=Senior+Men&standings_type=individual"
    response = admin_client.get(f"/standings/table?{query}")
    assert response.status_code == 200
    assert "First Winner" in response.text and "Joint Winner" in response.text
    assert "Calculated Row" not in response.text
    assert ">R3<" in response.text
    winners = repository.list_public_winners(test_db)
    assert {winner.winner_name for winner in winners} == {
        "First Winner",
        "Joint Winner",
    }
    recalculate_standings(test_db, season.id)
    stored = repository.get_fixture_by_id(test_db, round_.id)
    assert stored is not None and stored.round_number == 3
    assert [
        row.position for row in repository.load_individual_standings(test_db, season.id)
    ] == [1, 1]

    row = repository.load_individual_standings(test_db, season.id)[0]
    form = admin_client.get(f"/standings/historical/edit?{query}&row_id={row.id}")
    assert form.status_code == 200 and 'name="fixture_scores"' in form.text
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', form.text)
    assert match is not None
    csrf = match.group(1)
    response = admin_client.post(
        "/standings/historical/edit",
        data={
            "csrf_token": csrf,
            "season_id": season.id,
            "standings_type": "individual",
            "row_id": row.id,
            "original_category": "Senior Men",
            "category": "Senior Men",
            "name": "Corrected Winner",
            "position": 1,
            "total_score": 8,
            "rounds_competed": 1,
            "fixture_scores": '{"r3":8,"r4":4}',
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "Corrected Winner" in admin_client.get("/winners").text


def test_can_rename_a_season_and_renumber_a_round_with_a_race(test_db):
    from website.repository.seasons import rename_season

    season = repository.create_season(test_db, "2001-2002")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", date(2002, 1, 6), "Oxford", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    rename_season(test_db, season.id, "2001-2002 league")
    updated = repository.update_fixture(
        test_db,
        fixture.id,
        "Round 3",
        fixture.date,
        "Oxford",
        "",
        [],
        "",
        round_number=3,
    )
    renamed = repository.get_season_by_id(test_db, season.id)
    assert renamed is not None and renamed.name == "2001-2002 league"
    assert updated is not None and updated.round_number == 3
    stored_race = repository.get_race_by_id(test_db, race.id)
    assert stored_race is not None and stored_race.fixture_id == fixture.id


def test_archive_pdf_respects_staff_visibility(test_db, test_client):
    season = repository.create_season(test_db, "2001-2002")
    document_id = test_db.execute(
        "INSERT INTO legacy_archive_documents (season_id, title, filename, staff_only)"
        " VALUES (?, 'Internal archive source', 'test.pdf', true) RETURNING id",
        [season.id],
    ).fetchone()[0]
    assert test_client.get(f"/standings/source/{document_id}").status_code == 404
    assert (
        "Internal archive source"
        not in test_client.get(f"/standings?season_id={season.id}").text
    )


def test_archive_reuses_an_existing_losslessly_rewritten_pdf(
    test_db, tmp_path, monkeypatch
):
    import gzip
    import importlib
    from io import BytesIO
    from pathlib import Path

    import pikepdf

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    archive = importlib.import_module("import_legacy_archive")

    season = repository.create_season(test_db, "2001-2002")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", date(2001, 11, 4), "Oxford", "", [], ""
    )
    source_root = tmp_path / "source"
    source_root.mkdir()
    filename = "20011104-Rnd1-Oxford-min.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(source_root / filename)
        rewritten = BytesIO()
        pdf.save(rewritten, object_stream_mode=pikepdf.ObjectStreamMode.generate)

    uploads = (tmp_path / "uploads").resolve()
    logical = f"results/{fixture.id}/{filename}"
    existing = uploads / f"{logical}.gz"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(gzip.compress(rewritten.getvalue()))
    repository.set_fixture_source_pdf(test_db, fixture.id, logical)
    importer = archive.Import(
        test_db, source_root.resolve(), uploads, tmp_path / "staging", []
    )
    importer.document(
        archive.Season(name=season.name),
        season.id,
        fixture.id,
        archive.Document(source=filename, title="Published round results", round=1),
    )

    assert importer.pending == {}
    assert test_db.execute(
        "SELECT filename FROM legacy_archive_documents"
    ).fetchone() == (logical,)


@pytest.mark.parametrize(
    ("date_before", "venue_before", "date_after", "venue_after"),
    [
        ("2023-10-15", "Imported venue", "2023-11-05", "Cornbury Park"),
        ("2023-11-05", "Imported venue", "2023-11-05", "Cornbury Park"),
        ("2023-10-15", "Staff venue", "2023-10-15", "Staff venue"),
        ("2023-10-22", "Imported venue", "2023-10-22", "Imported venue"),
    ],
)
def test_reviewed_round_date_replaces_only_the_expected_placeholder(
    test_db, tmp_path, monkeypatch, date_before, venue_before, date_after, venue_after
):
    import importlib
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    archive = importlib.import_module("import_legacy_archive")

    season = repository.create_season(test_db, "2023-2024")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", date_before, venue_before, "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    importer = archive.Import(test_db, tmp_path, tmp_path, tmp_path, [])
    official = archive.Round(
        source="course.pdf",
        page=1,
        number=1,
        date="2023-11-05",
        venue="Cornbury Park",
        expected_placeholder_date="2023-10-15",
    )
    for _ in range(2):
        importer.round(season.id, season.name, official)

    stored = repository.get_fixture_by_id(test_db, fixture.id)
    assert stored is not None
    assert (stored.date.isoformat(), stored.location_name) == (date_after, venue_after)
    assert repository.get_race_by_id(test_db, race.id) == race
    assert importer.counts["fixture_dates_corrected"] == int(date_before != date_after)
