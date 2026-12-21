"""Tests for manual CSV parsing and race-result replacement."""

import duckdb
import pytest

from website import repository
from website.errors import ConflictError, NotFoundError, ValidationError
from website.services.results_import import (
    ResultsImportService,
    normalise_category,
    parse_csv_results,
)

_CSV_HEADER = "Pos,Race No,Name,Time,Category,Cat Pos,Gender,Gen Pos,Club\n"


def test_incomplete_split_name_uses_full_name() -> None:
    rows = parse_csv_results("Pos,Name,First Name,Last Name\n1,Jane Smith,Jane,\n")
    assert rows[0].athlete_name == "Jane Smith"


def _create_fixture(db: duckdb.DuckDBPyConnection, season_name: str = "2025-2026"):
    season = repository.create_season(db, season_name)
    fixture = repository.create_fixture(
        db,
        season_id=season.id,
        title="Round 5",
        date="2026-03-01",
        location_name="Henley Showground",
        address="Henley",
        timetable=[],
        travel_instructions="",
    )
    return season, fixture


def test_normalise_category() -> None:
    assert normalise_category("Senior Men", "Male") == "SM"
    assert normalise_category("U9 Girls", "Female") == "U9G"
    assert normalise_category("V40", "Male") == "MV40"
    assert normalise_category("SuperVeteran", "Male") == "SuperVeteran"


def test_corrects_known_name_transcription_on_import() -> None:
    rows = parse_csv_results(
        "Pos,Name\n1,Victoria B÷deker\n2,Victoria Bödeker\n3,Another B÷deker\n"
    )
    assert [row.athlete_name for row in rows] == [
        "Victoria Bodeker",
        "Victoria Bodeker",
        "Another B÷deker",
    ]


def test_known_name_variants_are_normalised_in_shared_identity(test_db) -> None:
    from website.services.result_identity import ResultIdentity

    identity = ResultIdentity.load(test_db)
    for name in (
        "Victoria B�deker",
        "victoria b÷deker",
        "VICTORIA BÖDEKER",
        "Victoria Bo\u0308deker",
        "Victoria Bodeker",
    ):
        assert identity.normalise(name, "AC")[0] == "Victoria Bodeker"
        assert (
            parse_csv_results(f"Pos,Name\n1,{name}")[0].athlete_name
            == "Victoria Bodeker"
        )
    assert identity.normalise("Another B�deker", "AC")[0] == "Another B�deker"


def test_parse_existing_csv_format_sorts_finishers() -> None:
    csv_text = (
        _CSV_HEADER
        + "2,102,Runner Two,00:31:00,Senior Men,2,Male,2,Oxford City AC\n"
        + "1,101,Runner One,00:30:00,Senior Men,1,Male,1,Oxford City AC\n"
    )

    parsed = parse_csv_results(csv_text)

    assert [result.position for result in parsed] == [1, 2]
    assert parsed[0].race_number == 101
    assert parsed[0].athlete_name == "Runner One"


@pytest.mark.parametrize(
    "csv_text",
    ["", "Name,Time\nRunner,00:30:00\n", _CSV_HEADER],
)
def test_parse_rejects_csv_without_valid_results(csv_text: str) -> None:
    with pytest.raises(ValidationError):
        parse_csv_results(csv_text)


def test_create_race_validates_fixture_name_and_duplicates(
    test_db: duckdb.DuckDBPyConnection,
) -> None:
    _, fixture = _create_fixture(test_db)
    service = ResultsImportService(test_db)

    with pytest.raises(NotFoundError):
        service.create_race(9999, "Race")
    with pytest.raises(ValidationError):
        service.create_race(fixture.id, " ")

    race = service.create_race(fixture.id, "Under 11 Girls")
    assert race.name == "Under 11 Girls"
    with pytest.raises(ConflictError):
        service.create_race(fixture.id, " UNDER 11 GIRLS ")


def test_latest_valid_csv_replaces_only_that_race(
    test_db: duckdb.DuckDBPyConnection,
) -> None:
    _, fixture = _create_fixture(test_db)
    target = repository.create_race(test_db, fixture.id, "Senior Men")
    other = repository.create_race(test_db, fixture.id, "Senior Women")
    repository.create_result(
        test_db, target.id, 1, "Previous Runner", "00:30:00", "SM", "Male"
    )
    repository.create_result(
        test_db, other.id, 1, "Unaffected Runner", "00:31:00", "SW", "Female"
    )
    service = ResultsImportService(test_db)

    first_upload = (
        _CSV_HEADER + "1,101,First Upload,00:29:00,Senior Men,1,Male,1,Oxford AC\n"
    )
    latest_upload = (
        _CSV_HEADER + "1,102,Latest Upload,00:28:00,Senior Men,1,Male,1,Oxford AC\n"
    )
    service.ingest_csv(fixture.id, target.id, first_upload)
    summary = service.ingest_csv(fixture.id, target.id, latest_upload)

    assert summary.finishers_imported == 1
    assert [
        result.athlete_name
        for result in repository.list_results_for_race(test_db, target.id)
    ] == ["Latest Upload"]
    assert [
        result.athlete_name
        for result in repository.list_results_for_race(test_db, other.id)
    ] == ["Unaffected Runner"]


def test_invalid_csv_preserves_existing_results(
    test_db: duckdb.DuckDBPyConnection,
) -> None:
    _, fixture = _create_fixture(test_db)
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    repository.create_result(
        test_db, race.id, 1, "Existing Runner", "00:30:00", "SM", "Male"
    )

    with pytest.raises(ValidationError):
        ResultsImportService(test_db).ingest_csv(
            fixture.id, race.id, "Name,Time\nNew Runner,00:29:00\n"
        )

    assert [
        result.athlete_name
        for result in repository.list_results_for_race(test_db, race.id)
    ] == ["Existing Runner"]


def test_failed_database_replacement_rolls_back_old_results(
    test_db: duckdb.DuckDBPyConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, fixture = _create_fixture(test_db)
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    repository.create_result(
        test_db, race.id, 1, "Existing Runner", "00:31:00", "SM", "Male"
    )

    def fail_insert(*_args, **_kwargs):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(repository, "create_imported_results_batch", fail_insert)
    with pytest.raises(RuntimeError, match="insert failed"):
        ResultsImportService(test_db).ingest_csv(
            fixture.id,
            race.id,
            _CSV_HEADER + "1,102,New Runner,00:29:00,Senior Men,1,Male,1,Oxford AC\n",
        )

    assert [
        result.athlete_name
        for result in repository.list_results_for_race(test_db, race.id)
    ] == ["Existing Runner"]


def test_import_rejects_race_from_another_fixture(
    test_db: duckdb.DuckDBPyConnection,
) -> None:
    _, fixture = _create_fixture(test_db)
    _, other_fixture = _create_fixture(test_db, "2024-2025")
    race = repository.create_race(test_db, other_fixture.id, "Senior Men")

    with pytest.raises(NotFoundError):
        ResultsImportService(test_db).ingest_csv(
            fixture.id, race.id, _CSV_HEADER + "1,1,Runner,00:30:00,SM,1,Male,1,AC\n"
        )


def test_parse_separate_name_columns_and_combined_names():
    from website.services.results_import import parse_csv_results

    rows = parse_csv_results("Pos,First Name,Last Name\n1,Ada,Lovelace\n2,Grace,Hopper")
    assert [row.athlete_name for row in rows] == ["Ada Lovelace", "Grace Hopper"]
    assert (
        parse_csv_results("Pos,Name\n1,Ada Lovelace")[0].athlete_name == "Ada Lovelace"
    )


def test_parse_firstname_and_surname_headers():
    from website.services.results_import import parse_csv_results

    rows = parse_csv_results("Pos,Firstname,Surname\n1,Ada,Lovelace")
    assert rows[0].athlete_name == "Ada Lovelace"


def test_repeated_full_name_warning_does_not_change_name(test_db):
    from website import repository
    from website.services.results_import import ResultsImportService

    season = repository.create_season(test_db, "2026-2027")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2026-11-01", "Park", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "Women")
    summary = ResultsImportService(test_db).ingest_csv(
        fixture.id,
        race.id,
        "Pos,Name,Time,Category,Gender,Club\n1,Nicola Dawson Nicola Dawson,30:00,SW,Female,AC\n",
    )
    assert summary.repeated_names == ["Nicola Dawson Nicola Dawson"]
    assert (
        repository.list_results_for_race(test_db, race.id)[0].athlete_name
        == summary.repeated_names[0]
    )


def test_import_warns_about_unknown_and_incompatible_categories(test_db):
    from website import repository
    from website.services.results_import import ResultsImportService

    season = repository.create_season(test_db, "2026-2027")
    fixture = repository.create_fixture(
        test_db, season.id, "Round 1", "2026-11-01", "Park", "", [], ""
    )
    race = repository.create_race(test_db, fixture.id, "U12 Boys & Girls")
    summary = ResultsImportService(test_db).ingest_csv(
        fixture.id,
        race.id,
        "Pos,Name,Time,Category,Gender,Club\n1,Unknown Runner,6:00,Unknown,Male,AC\n2,Wrong Runner,6:10,U12B,Female,AC\n3,Wrong Race,6:20,U14B,Male,AC\n",
    )
    assert len(summary.category_warnings) == 3
    assert len(repository.list_results_for_race(test_db, race.id)) == 3


def test_reimport_preserves_staff_correction_and_rejects_duplicate_identities(test_db):
    from website.services.results import ResultsService

    _, fixture = _create_fixture(test_db)
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    importer = ResultsImportService(test_db)
    csv_text = (
        _CSV_HEADER + "1,101,First Runner,00:29:00,Senior Men,1,Male,1,Oxford AC\n"
    )
    importer.ingest_csv(fixture.id, race.id, csv_text)
    result = repository.list_results_for_race(test_db, race.id)[0]
    ResultsService(test_db).update_manual_result(
        race.id,
        result.id,
        1,
        "Corrected Runner",
        "00:29:00",
        "SM",
        "Male",
        race_number=101,
        club="Oxford AC",
    )
    importer.ingest_csv(fixture.id, race.id, csv_text)
    assert [
        r.athlete_name for r in repository.list_results_for_race(test_db, race.id)
    ] == ["Corrected Runner"]
    with pytest.raises(ValidationError, match="duplicate"):
        importer.ingest_csv(
            fixture.id,
            race.id,
            csv_text + "2,101,Other Runner,00:30:00,SM,2,Male,2,Oxford AC\n",
        )
    assert (
        repository.list_results_for_race(test_db, race.id)[0].athlete_name
        == "Corrected Runner"
    )


@pytest.mark.parametrize(
    ("old_number", "new_number", "old_name", "new_name", "old_club", "new_club"),
    [
        ("101", "321", "Runner", "Runner", "Oxford AC", "Oxford AC"),
        ("", "", "Old Name", "New Name", "Oxford AC", "Oxford AC"),
        ("", "", "Runner", "Runner", "Old Club", "New Club"),
    ],
)
def test_reimport_matches_original_and_corrected_identity(
    test_db, old_number, new_number, old_name, new_name, old_club, new_club
):
    from website.services.results import ResultsService

    _, fixture = _create_fixture(test_db)
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    importer = ResultsImportService(test_db)
    original = (
        _CSV_HEADER + f"1,{old_number},{old_name},00:29:00,SM,1,Male,1,{old_club}\n"
    )
    corrected = (
        _CSV_HEADER + f"1,{new_number},{new_name},00:30:00,SM,1,Male,1,{new_club}\n"
    )
    importer.ingest_csv(fixture.id, race.id, original)
    result = repository.list_results_for_race(test_db, race.id)[0]
    ResultsService(test_db).update_manual_result(
        race.id,
        result.id,
        1,
        new_name,
        "00:28:00",
        "SM",
        "Male",
        race_number=int(new_number) if new_number else None,
        club=new_club,
    )

    for csv_text in (corrected, original):
        importer.ingest_csv(fixture.id, race.id, csv_text)
        rows = repository.list_results_for_race(test_db, race.id)
        assert len(rows) == 1
        assert (rows[0].id, rows[0].athlete_name, rows[0].time) == (
            result.id,
            new_name,
            "00:28:00",
        )

    with pytest.raises(ValidationError, match="more than once"):
        importer.ingest_csv(fixture.id, race.id, original + corrected.split("\n", 1)[1])


def test_reimport_rejects_overlapping_protected_identities(test_db):
    from website.services.results import ResultsService

    _, fixture = _create_fixture(test_db)
    race = repository.create_race(test_db, fixture.id, "Senior Men")
    importer = ResultsImportService(test_db)
    csv_text = _CSV_HEADER + (
        "1,101,First Runner,00:29:00,SM,1,Male,1,Oxford AC\n"
        "2,202,Second Runner,00:30:00,SM,2,Male,2,Oxford AC\n"
    )
    importer.ingest_csv(fixture.id, race.id, csv_text)
    first, second = repository.list_results_for_race(test_db, race.id)
    service = ResultsService(test_db)
    service.update_manual_result(
        race.id,
        first.id,
        1,
        first.athlete_name,
        first.time,
        "SM",
        "Male",
        race_number=202,
        club="Oxford AC",
    )
    service.update_manual_result(
        race.id,
        second.id,
        2,
        second.athlete_name,
        second.time,
        "SM",
        "Male",
        race_number=303,
        club="Oxford AC",
    )
    with pytest.raises(ValidationError, match="ambiguous"):
        importer.ingest_csv(fixture.id, race.id, csv_text)
    assert len(repository.list_results_for_race(test_db, race.id)) == 2
