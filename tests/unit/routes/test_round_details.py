"""Round details persist, render safely, and follow staff copy permissions."""

import re
from unittest.mock import Mock

import duckdb
import pytest
from fastapi.testclient import TestClient

from website import repository
from website.services.fixtures import FixtureService


def _form(csrf: str, details: str) -> dict[str, str]:
    return {
        "title": "Round 1",
        "date": "2035-01-01",
        "location_name": "Venue",
        "address": "Address",
        "latitude": "51",
        "longitude": "-1",
        "timetable_json": "[]",
        "details": details,
        "csrf_token": csrf,
    }


def _csrf(client: TestClient, url: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', client.get(url).text)
    assert match
    return match.group(1)


@pytest.mark.parametrize("client_name", ["admin_client", "content_creator_client"])
def test_details_create_edit_clear_and_render(
    client_name: str, request: pytest.FixtureRequest, test_db: duckdb.DuckDBPyConnection
) -> None:
    client: TestClient = request.getfixturevalue(client_name)
    season = repository.create_season(test_db, "2035-2036")
    create_url = f"/fixtures/seasons/{season.id}/fixtures"
    csrf = _csrf(client, f"{create_url}/new")
    html = '<p><strong>Bring spikes</strong> <a href="https://example.com">Info</a></p><script>alert(1)</script>'
    assert (
        client.post(
            create_url, data=_form(csrf, html), follow_redirects=False
        ).status_code
        == 302
    )
    fixture = repository.list_fixtures_for_season(test_db, season.id)[0]
    assert "<strong>Bring spikes</strong>" in fixture.details
    assert 'href="https://example.com"' in fixture.details
    assert "script" not in fixture.details and "alert(1)" not in fixture.details

    page = client.get(f"/fixtures?season_id={season.id}").text
    fragment = client.get(
        f"/fixtures/fixture-detail?fixture_id={fixture.id}",
        headers={"HX-Request": "true"},
    ).text
    for rendered in (page, fragment):
        assert rendered.index('class="fixture-details"') < rendered.index(
            'class="fixture-map"'
        )
        assert "<strong>Bring spikes</strong>" in rendered
    edit_url = f"{create_url}/{fixture.id}/edit"
    assert "Bring spikes" in client.get(edit_url).text
    assert (
        client.post(
            edit_url, data=_form(csrf, "<p>Updated</p>"), follow_redirects=False
        ).status_code
        == 302
    )
    updated = repository.get_fixture_by_id(test_db, fixture.id)
    assert updated is not None and updated.details == "<p>Updated</p>"
    assert (
        client.post(edit_url, data=_form(csrf, ""), follow_redirects=False).status_code
        == 302
    )
    assert (
        'class="fixture-details"'
        not in client.get(f"/fixtures/fixture-detail?fixture_id={fixture.id}").text
    )


def test_details_without_map_and_copy_selection(
    test_db: duckdb.DuckDBPyConnection, test_client: TestClient
) -> None:
    season = repository.create_season(test_db, "2036-2037")
    source = repository.create_fixture(
        test_db,
        season.id,
        "Source",
        "2036-01-01",
        "Venue",
        "Address",
        [],
        "",
        details="<p>Source details</p>",
    )
    target = repository.create_fixture(
        test_db,
        season.id,
        "Target",
        "2036-02-01",
        "Venue",
        "Address",
        [],
        "",
        details="<p>Target details</p>",
    )
    service = FixtureService(test_db, Mock(), Mock())
    assert service.prefill_from(source.id).details == source.details
    assert service.prefill_from(source.id, ["location"]).details == ""
    assert (
        service.copy_parts_into(target.id, source.id, ["details"]).details
        == source.details
    )
    assert (
        service.copy_parts_into(target.id, source.id, ["location"]).details
        == target.details
    )
    html = test_client.get(f"/fixtures/fixture-detail?fixture_id={source.id}").text
    assert "Source details" in html and 'class="fixture-map"' not in html


def test_details_edit_rejects_non_staff_and_missing_csrf(
    test_db: duckdb.DuckDBPyConnection,
    club_manager_client: TestClient,
    admin_client: TestClient,
) -> None:
    season = repository.create_season(test_db, "2037-2038")
    fixture = repository.create_fixture(
        test_db,
        season.id,
        "Round",
        "2037-01-01",
        "Venue",
        "Address",
        [],
        "",
        details="<p>Original</p>",
    )
    url = f"/fixtures/seasons/{season.id}/fixtures/{fixture.id}/edit"
    csrf = _csrf(club_manager_client, "/account")
    assert club_manager_client.post(
        url, data=_form(csrf, "<p>Changed</p>"), follow_redirects=False
    ).status_code in (302, 403)
    assert (
        admin_client.post(
            url, data=_form("invalid", "<p>Changed</p>"), follow_redirects=False
        ).status_code
        == 403
    )
    unchanged = repository.get_fixture_by_id(test_db, fixture.id)
    assert unchanged is not None and unchanged.details == "<p>Original</p>"
