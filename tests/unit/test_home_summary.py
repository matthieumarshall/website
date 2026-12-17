from datetime import date

from website import repository
from website.main import app
from website.services.content import HomeSummaryService
from website.web.deps import get_home_summary_service


def fixture(db, season, title, day):
    return repository.create_fixture(
        db,
        season_id=season.id,
        title=title,
        date=day,
        location_name="Test venue",
        address="",
        timetable=[],
        travel_instructions="",
    )


def add_result(db, event):
    race = repository.create_race(db, fixture_id=event.id, name="Race")
    repository.create_result(
        db,
        race_id=race.id,
        position=1,
        athlete_name="Runner",
        time="00:20:00",
        category="Senior",
        gender="Female",
    )


def test_summary_selects_across_seasons_and_includes_today(test_db):
    older = repository.create_season(test_db, "2024")
    newer = repository.create_season(test_db, "2025")
    past = fixture(test_db, older, "Past with results", "2025-01-01")
    fixture(test_db, newer, "Past without results", "2025-02-01")
    today_event = fixture(test_db, older, "Today", "2025-03-01")
    fixture(test_db, newer, "Future", "2025-04-01")
    add_result(test_db, past)
    add_result(test_db, today_event)

    summary = HomeSummaryService(test_db).summary(date(2025, 3, 1))
    assert summary.latest_results is not None and summary.next_fixture is not None
    assert summary.latest_results.id == today_event.id
    assert summary.next_fixture.id == today_event.id

    summary = HomeSummaryService(test_db).summary(date(2025, 2, 15))
    assert summary.latest_results is not None and summary.next_fixture is not None
    assert summary.latest_results.id == past.id
    assert summary.next_fixture.id == today_event.id


def test_summary_empty_and_same_date_tiebreak(test_db):
    service = HomeSummaryService(test_db)
    assert service.summary(date(2025, 1, 1)).latest_results is None
    assert service.summary(date(2025, 1, 1)).next_fixture is None
    season = repository.create_season(test_db, "2025")
    first = fixture(test_db, season, "First", "2025-01-01")
    second = fixture(test_db, season, "Second", "2025-01-01")
    add_result(test_db, first)
    add_result(test_db, second)
    summary = service.summary(date(2025, 1, 1))
    assert summary.latest_results is not None and summary.next_fixture is not None
    assert summary.latest_results.id == second.id
    assert summary.next_fixture.id == first.id


def test_home_cards_link_to_selected_events(test_db, test_client):
    season = repository.create_season(test_db, "2025")
    past = fixture(test_db, season, "Recent round", "2025-01-01")
    upcoming = fixture(test_db, season, "Upcoming round", "2025-03-01")
    add_result(test_db, past)
    service = HomeSummaryService(test_db)

    class FixedSummary:
        def summary(self):
            return service.summary(date(2025, 2, 1))

    app.dependency_overrides[get_home_summary_service] = lambda: FixedSummary()
    response = test_client.get("/news")
    assert response.status_code == 200
    assert "Recent round" in response.text and "Upcoming round" in response.text
    assert f"/results?season_id={season.id}&amp;fixture_id={past.id}" in response.text
    assert (
        f"/fixtures?season_id={season.id}&amp;fixture_id={upcoming.id}" in response.text
    )
    assert (
        test_client.get(
            f"/results?season_id={season.id}&fixture_id={past.id}"
        ).status_code
        == 200
    )
    assert (
        test_client.get(
            f"/fixtures?season_id={season.id}&fixture_id={upcoming.id}"
        ).status_code
        == 200
    )
    assert "League highlights" not in test_client.get("/news?page=2").text


def test_home_cards_show_empty_states(test_client):
    response = test_client.get("/news")
    assert "No results available yet." in response.text
    assert "No upcoming fixture scheduled." in response.text
