"""Regression coverage for archive records through the normal website entry points."""

import re
from datetime import date
from pathlib import Path

import pytest

from website import repository
from website.models import PublicWinner
from website.services.standings_calculator import recalculate_standings


@pytest.mark.parametrize(
    ("standings", "prize", "label"),
    [
        ("V1 (40-49) Men", "MV40", "Men 40-49"),
        ("V1 (35-44) Women", "V1 (V35-44) Women", "Women 35-44"),
        ("V2 (45-54) Women", "V2 (V45-54) Women", "Women 45-54"),
        ("V3 (55-64) Women", "V3 (V55-64) Women", "Women 55-64"),
    ],
)
def test_past_winners_merge_prize_labels_with_their_standings(
    test_db, admin_client, standings, prize, label
):
    season = repository.create_season(test_db, "2019-2020")
    test_db.execute("UPDATE seasons SET is_archived = true WHERE id = ?", [season.id])
    test_db.executemany(
        "INSERT INTO individual_standings"
        " (season_id, category, position, athlete_name, club, total_score, is_imported)"
        " VALUES (?, ?, 1, ?, 'Wit', 4, true)",
        [
            (season.id, standings, "Archive Runner"),
            (season.id, standings, "Joint Winner"),
            (season.id, "Overall Men", "Archive Runner"),
        ],
    )
    supplement = repository.create_winner_override(
        test_db,
        season_id=season.id,
        winner_type="individual",
        category=prize,
        winner_name="Archive Runner",
        club="Witney Roadrunners",
        total_score=4,
        note=None,
        mode="supplement",
        updated_by_id=None,
    )
    winners = repository.list_public_winners(test_db)
    assert len(winners) == 3
    assert {w.winner_name for w in winners if w.display_category == label} == {
        "Archive Runner",
        "Joint Winner",
    }
    assert all(not w.is_override for w in winners)
    page = admin_client.get("/winners").text
    assert page.count(f"<td>{label}</td>") == 2
    assert page.count("<td>Witney Roadrunners</td>") == 1
    assert "Admin record" not in page
    assert repository.get_winner_override(test_db, supplement.id) == supplement

    repository.create_winner_override(
        test_db,
        season_id=season.id,
        winner_type="individual",
        category=prize,
        winner_name="Corrected Winner",
        club=None,
        total_score=3,
        note=None,
        mode="replace",
        updated_by_id=None,
    )
    corrected = repository.list_public_winners(test_db)
    assert {w.winner_name for w in corrected if w.display_category == label} == {
        "Archive Runner",
        "Corrected Winner",
    }


@pytest.mark.parametrize(
    ("season", "kind", "category", "label"),
    [
        ("2003-2004", "individual", "MV60", "MV60"),
        ("2023-2024", "individual", "V65W", "Women 65+"),
        ("2025-2026", "individual", "MV60", "Men 60-69"),
        ("2026-2027", "individual", "WV40", "Women 40-49"),
        ("2019-2020", "team", "MV40", "MV40"),
        ("2019-2020", "individual", "U17 Boys", "U17M"),
        ("2019-2020", "individual", "U17 Girls", "U17W"),
        ("2019-2020", "individual", "U17W", "U17W"),
        ("2019-2020", "individual", "Junior Men", "Junior Men"),
        ("2019-2020", "team", "U15 & U17 Boys", "U15B/U17M"),
        ("2019-2020", "team", "U15/U17 Girls", "U15G/U17W"),
        ("2019-2020", "team", "U13 Boys", "U13B"),
        ("2025-2026", "individual", "SM", "Senior Men"),
        ("2025-2026", "individual", "SW", "Senior Women"),
        ("2025-2026", "team", "SM Division 2", "Senior Men Division 2"),
        ("2025-2026", "team", "SW Division 3", "Senior Women Division 3"),
        ("2025-2026", "individual", "WomensOverall", "Women's Overall"),
    ],
)
def test_past_winner_labels_preserve_source_categories(season, kind, category, label):
    winner = PublicWinner(
        season_id=1,
        season_name=season,
        winner_type=kind,
        category=category,
        winner_name="Winner",
        club=None,
        total_score=None,
    )
    assert winner.display_category == label
    assert winner.category == category


@pytest.mark.parametrize("archive_score", [3, 4])
def test_archive_reconciles_only_matching_round_scores(
    test_db, admin_client, tmp_path, monkeypatch, archive_score
):
    import importlib

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    archive = importlib.import_module("import_legacy_archive")
    season = repository.create_season(test_db, "2025-2026")
    test_db.execute("UPDATE seasons SET is_archived = true WHERE id = ?", [season.id])
    fixture = repository.create_fixture(
        test_db,
        season.id,
        "Round 3",
        date(2026, 1, 4),
        "Oxford",
        "",
        [],
        "",
        round_number=3,
    )
    row = importlib.import_module("_legacy_archive_models").Standing(
        source="final.pdf",
        kind="individual",
        category="Women's Overall",
        name="Victoria Bödeker",
        club="Hook Norton Harriers",
        position=1,
        score=7,
        rounds_competed=1,
        fixture_scores={3: archive_score},
    )
    key = archive.record_key(season.name, row.kind, row.category, row.name, row.club)
    for name, scores in (
        ("Victoria Bodeker", f'{{"{fixture.id}":3}}'),
        ("Joint Winner", f'{{"{fixture.id}":3}}'),
        (row.name, f'{{"r3":{archive_score}}}'),
    ):
        row_id = test_db.execute(
            "INSERT INTO individual_standings (season_id, category, athlete_name, club,"
            " position, total_score, rounds_competed, fixture_scores, is_imported)"
            " VALUES (?, ?, ?, ?, 1, 7, 1, ?, true) RETURNING id",
            [season.id, row.category, name, row.club, scores],
        ).fetchone()[0]
        if name == row.name:
            archive.remember(test_db, key, row_id)

    migration = Path("migrations/0040_reconcile_archive_standings.sql").read_text(
        encoding="utf-8"
    )
    for _ in range(2):
        test_db.execute(migration)
    if archive_score != 3:
        assert len(repository.list_public_winners(test_db)) == 3
        return
    importer = archive.Import(test_db, tmp_path, tmp_path, tmp_path, [])
    importer.standing(season, season.id, {}, row)
    winners = admin_client.get("/winners").text
    assert len(re.findall(r">\s*Victoria Bodeker\s*<", winners)) == 1
    assert "Victoria Bödeker" not in winners
    assert "Joint Winner" in winners
    original = next(
        r
        for r in repository.load_individual_standings(test_db, season.id)
        if r.athlete_name == "Victoria Bodeker"
    )
    assert archive.remembered(test_db, key) == original.id

    # A fresh import into another season also stores the canonical spelling.
    other = repository.create_season(test_db, "2024-2025")
    importer.standing(other, other.id, {}, row)
    importer.standing(other, other.id, {}, row)
    assert [
        r.athlete_name for r in repository.load_individual_standings(test_db, other.id)
    ] == ["Victoria Bodeker"]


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


def test_staff_can_add_and_edit_historical_team_standings(test_db, admin_client):
    season = repository.create_season(test_db, "2001-2002")
    url = f"/standings/historical/edit?season_id={season.id}&standings_type=team"
    assert admin_client.get(url).status_code == 404
    test_db.execute("UPDATE seasons SET is_archived = true WHERE id = ?", [season.id])
    assert admin_client.get(url + "&row_id=999").status_code == 404
    form = admin_client.get(url)
    assert form.status_code == 200
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', form.text)
    assert match is not None
    data = {
        "csrf_token": match.group(1),
        "season_id": season.id,
        "standings_type": "team",
        "original_category": "Men",
        "category": "Men",
        "name": "Oxford A",
        "club": "Oxford",
        "team_label": "A",
        "position": 1,
        "total_score": 23,
        "rounds_competed": 1,
        "fixture_scores": '{"r3":23}',
    }
    for invalid in (
        {"name": " "},
        {"fixture_scores": "invalid JSON"},
        {"fixture_scores": '{"round":"invalid"}'},
    ):
        response = admin_client.post("/standings/historical/edit", data=data | invalid)
        assert response.status_code == 422
    response = admin_client.post(
        "/standings/historical/edit", data=data, follow_redirects=False
    )
    assert response.status_code == 303
    row = repository.load_team_standings(test_db, season.id)[0]
    assert row.team_label == "A" and row.total_score == 23
    response = admin_client.post(
        "/standings/historical/edit",
        data=data | {"row_id": row.id, "total_score": 21},
        follow_redirects=False,
    )
    assert response.status_code == 303
    overview = admin_client.get(f"/standings?season_id={season.id}&standings_type=team")
    assert overview.status_code == 200 and ">Men<" in overview.text
    rows = repository.load_team_standings(test_db, season.id)
    assert len(rows) == 1 and rows[0].id == row.id and rows[0].total_score == 21


def test_archive_pdf_can_be_downloaded_from_the_configured_root(
    test_db, test_client, monkeypatch, tmp_path
):
    from website.main import app

    season = repository.create_season(test_db, "2001-2002")
    monkeypatch.setattr(
        app.state,
        "settings",
        app.state.settings.model_copy(update={"results_pdf_root": tmp_path}),
    )
    content = b"%PDF-1.6\n"
    (tmp_path / "round.pdf").write_bytes(content)
    ids = test_db.execute(
        "INSERT INTO legacy_archive_documents (season_id, title, filename, staff_only)"
        " VALUES (?, 'Round 1', 'round.pdf', false),"
        " (?, 'Invalid path', '../outside.pdf', false) RETURNING id",
        [season.id, season.id],
    ).fetchall()
    response = test_client.get(f"/standings/source/{ids[0][0]}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == content
    assert test_client.get(f"/standings/source/{ids[1][0]}").status_code == 404


def test_staff_can_rename_a_season_from_the_rounds_page(test_db, admin_client):
    first = repository.create_season(test_db, "2001-2002")
    second = repository.create_season(test_db, "2002-2003")
    reply = admin_client.get(f"/fixtures?season_id={first.id}")
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', reply.text)
    assert match is not None
    url = f"/fixtures/seasons/{first.id}/rename"
    data = {"csrf_token": match.group(1)}
    assert admin_client.post(url, data=data | {"name": " "}).status_code == 422
    assert admin_client.post(url, data=data | {"name": second.name}).status_code == 409
    response = admin_client.post(
        url, data=data | {"name": "2001-02 league"}, follow_redirects=False
    )
    assert response.status_code == 302
    rename = repository.get_season_by_id(test_db, first.id)
    assert rename is not None and rename.name == "2001-02 league"
    assert (
        admin_client.post(
            "/fixtures/seasons", data=data | {"name": rename.name}
        ).status_code
        == 409
    )
