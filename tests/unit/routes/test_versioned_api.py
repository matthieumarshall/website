"""HTTP coverage for the public API and scoped staff integrations."""

import re
import subprocess
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import duckdb
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from website import repository
from website.config import Settings
from website.errors import InvalidRequestError, ServiceUnavailableError
from website.main import create_app
from website.models import UserRole
from website.models.fixtures import TimetableEntry
from website.services.api_tokens import issue_token
from website.services.api_uploads import scan_upload
from website.services.uploads import DOCUMENT_POLICY, FileStore, UploadedFile

STAFF = "/api/v1/staff"


def test_about_links_to_public_api_with_saved_page_content(api_client, test_db):
    repository.upsert_static_page(test_db, "about", "<p>Custom about text</p>", None)
    response = api_client.get("/about")
    assert response.status_code == 200
    assert "Custom about text" in response.text
    assert 'href="/api/docs"' in response.text
    assert api_client.get("/api/docs").status_code == 200


@pytest.fixture
def api_client(
    test_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> Iterator[TestClient]:
    """Enable both surfaces on an isolated database while keeping limits active."""
    app = create_app(
        Settings(
            is_testing=True,
            public_api_enabled=True,
            staff_api_enabled=True,
            uploads_dir=tmp_path / "uploads",
            admin_docs_dir=tmp_path / "uploads" / "administration",
            fixture_maps_dir=tmp_path / "maps",
            fixture_docs_dir=tmp_path / "fixture-docs",
        )
    )

    @asynccontextmanager
    async def test_lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = test_db
        yield

    app.router.lifespan_context = test_lifespan
    # Concurrent requests must use the same event loop, as in the deployed worker.
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def staff_headers(
    test_db: duckdb.DuckDBPyConnection, fixture_password: tuple[str, str]
) -> dict[str, str]:
    password, hashed = fixture_password
    user = repository.create_user(
        test_db, "api-test-staff", hashed, UserRole.content_creator
    )
    token = issue_token(
        test_db,
        user,
        password,
        "fixture integration",
        ["competition", "content", "documents"],
        30,
    )
    return {"Authorization": f"Bearer {token}"}


def _csrf(client: TestClient, path: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', client.get(path).text)
    assert match is not None
    return match[1]


def _create_fixture(
    client: TestClient, season_id: int, headers: dict[str, str]
) -> Response:
    return client.post(
        f"{STAFF}/seasons/{season_id}/fixtures",
        json={
            "title": "Round API",
            "date": "2026-12-20",
            "location_name": "Park",
            "address": "",
            "latitude": 51.5,
            "longitude": -1.2,
            "timetable": [{"time": "10:00", "event": "Warmup"}],
        },
        headers={**headers, "Idempotency-Key": "round-1"},
    )


def test_public_schema_contains_only_read_contract(api_client: TestClient) -> None:
    schema = api_client.get("/api/v1/openapi.json").json()
    assert schema["openapi"].startswith("3.1")
    request_errors = schema["paths"]["/api/v1/seasons"]["get"]["responses"]
    assert "application/problem+json" in request_errors["422"]["content"]
    assert "Retry-After" in request_errors["429"]["headers"]
    assert set(schema["paths"]) == {
        "/api/v1/seasons",
        "/api/v1/seasons/{season_id}/fixtures",
        "/api/v1/fixtures/{fixture_id}",
        "/api/v1/fixtures/{fixture_id}/races",
        "/api/v1/fixtures/{fixture_id}/team-results",
        "/api/v1/races/{race_id}",
        "/api/v1/races/{race_id}/results",
        "/api/v1/seasons/{season_id}/standings",
        "/api/v1/seasons/{season_id}/standings/{kind}/{category}",
    }
    assert all(set(methods) == {"get"} for methods in schema["paths"].values())
    assert api_client.get("/openapi.json").status_code == 404
    assert api_client.get("/api/docs").status_code == 200
    assert api_client.get("/api/docs/init.js").status_code == 200
    assert api_client.get("/api/docs/swagger-ui-bundle.js").status_code == 200
    invalid = api_client.get("/api/v1/seasons?limit=101")
    assert invalid.status_code == 422
    assert invalid.headers["content-type"] == "application/problem+json"
    assert api_client.get("/api/staff-reference/openapi.json").status_code == 302


def test_staff_token_issuance_scope_revocation_and_live_roles(
    api_client: TestClient,
    test_db: duckdb.DuckDBPyConnection,
    fixture_password: tuple[str, str],
) -> None:
    password, hashed = fixture_password
    user = repository.create_user(test_db, "test-issuer", hashed, UserRole.admin)
    login = api_client.post(
        "/login",
        data={
            "username": user.username,
            "password": password,
            "csrf_token": _csrf(api_client, "/login"),
        },
    )
    assert login.status_code == 302
    schema = api_client.get("/api/staff-reference/openapi.json").json()
    assert "StaffToken" in schema["components"]["securitySchemes"]
    assert f"{STAFF}/links" in schema["paths"]
    form = {"label": "links", "password": password, "scopes": "content"}
    assert api_client.post("/api/tokens", data=form).status_code == 403
    form["csrf_token"] = _csrf(api_client, "/api/tokens")
    assert (
        api_client.post("/api/tokens", data={**form, "password": "wrong"}).status_code
        == 403
    )
    issued = api_client.post("/api/tokens", data=form)
    assert issued.status_code == 201, issued.text
    match = re.search(r"oxl_[A-Za-z0-9_-]{43}", issued.text)
    assert match
    token = match[0]
    assert token not in api_client.get("/api/tokens").text
    assert issued.headers["cache-control"] == "no-store"
    assert api_client.get(f"{STAFF}/links").status_code == 401
    headers = {"Authorization": f"Bearer {token}"}
    assert api_client.get(f"{STAFF}/links", headers=headers).status_code == 200
    assert api_client.get(f"{STAFF}/fixtures/1", headers=headers).status_code == 403
    test_db.execute("UPDATE users SET role = 'club_manager' WHERE id = ?", [user.id])
    assert api_client.get(f"{STAFF}/links", headers=headers).status_code == 403
    test_db.execute("UPDATE users SET role = 'admin' WHERE id = ?", [user.id])
    result = api_client.post(
        "/api/tokens/1/revoke", data={"csrf_token": form["csrf_token"]}
    )
    assert result.status_code == 303
    assert api_client.get(f"{STAFF}/links", headers=headers).status_code == 401


def test_expired_tokens_and_oversized_bodies(
    api_client: TestClient,
    test_db: duckdb.DuckDBPyConnection,
    staff_headers: dict[str, str],
) -> None:
    too_large = api_client.post(
        f"{STAFF}/links",
        headers={**staff_headers, "Content-Type": "application/json"},
        content=(b" " * (128 * 1024) for _ in range(3)),
    )
    assert too_large.status_code == 413
    assert too_large.headers["content-type"] == "application/problem+json"
    test_db.execute(
        "UPDATE api_tokens SET expires_at = TIMESTAMPTZ '2000-01-01 00:00:00+00'"
    )
    assert api_client.get(f"{STAFF}/links", headers=staff_headers).status_code == 401


def test_retry_fixture_and_race_writes(
    api_client: TestClient,
    sample_season: int,
    staff_headers: dict[str, str],
) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(_create_fixture, api_client, sample_season, staff_headers)
            for _ in range(2)
        ]
        first, second = (call.result() for call in calls)
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    assert first.json() == second.json()
    fixture_id = first.json()["id"]
    changed = api_client.patch(
        first.headers["location"], json={"title": "Edited round"}, headers=staff_headers
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["timetable"] == first.json()["timetable"]
    public = "/api/v1"
    assert api_client.get(f"{public}/fixtures/{fixture_id}").json() == changed.json()
    assert api_client.get(f"{public}/seasons/{sample_season}/fixtures").json()[
        "items"
    ] == [changed.json()]
    assert (
        api_client.get(f"{public}/fixtures/{fixture_id}/team-results").json()["items"]
        == []
    )
    assert api_client.get(f"{public}/seasons/{sample_season}/standings").json()["items"]
    url = f"{STAFF}/fixtures/{fixture_id}/races"
    headers = {**staff_headers, "Idempotency-Key": "race-1"}
    race = api_client.post(url, json={"name": "U14 Boys"}, headers=headers)
    assert race.status_code == 201, race.text
    assert (
        api_client.post(url, json={"name": "U14 Girls"}, headers=headers).status_code
        == 409
    )
    updated = api_client.patch(
        race.headers["location"], json={"display_order": 2}, headers=staff_headers
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] == race.json()["id"]
    assert updated.json()["display_order"] == 2
    assert (
        api_client.get(f"{public}/races/{race.json()['id']}").json() == updated.json()
    )
    assert api_client.get(f"{public}/fixtures/{fixture_id}/races").json()["items"] == [
        updated.json()
    ]


def test_staff_fixture_creation_leaves_unsupplied_coordinates_blank(
    api_client: TestClient,
    sample_season: int,
    staff_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_geocoding(*_args: object) -> None:
        pytest.fail("Fixture API must not geocode the address")

    monkeypatch.setattr(
        "website.web.deps.NominatimGeocoder.geocode", unexpected_geocoding
    )
    created = api_client.post(
        f"{STAFF}/seasons/{sample_season}/fixtures",
        json={
            "title": "Round without coordinates",
            "date": "2026-12-20",
            "location_name": "Park",
            "address": "Example Street, Oxford",
        },
        headers={**staff_headers, "Idempotency-Key": "round-without-coordinates"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["latitude"] is None
    assert created.json()["longitude"] is None


@pytest.mark.parametrize("reference", ["result", "timetable"])
def test_staff_race_update_preserves_references(
    api_client: TestClient,
    sample_season: int,
    staff_headers: dict[str, str],
    test_db: duckdb.DuckDBPyConnection,
    reference: str,
) -> None:
    fixture = _create_fixture(api_client, sample_season, staff_headers).json()
    race = repository.create_race(test_db, fixture["id"], "U14 Boys")
    if reference == "result":
        test_db.execute(
            "INSERT INTO results (race_id, position, athlete_name, time, category, gender) "
            "VALUES (?, 1, 'Sample Athlete', '12:00', 'U14B', 'male')",
            [race.id],
        )
    else:
        repository.replace_timetable_items(
            test_db,
            fixture["id"],
            [TimetableEntry(race_id=race.id, time="10:00", event="U14 Boys")],
        )

    updated = api_client.patch(
        f"{STAFF}/races/{race.id}", json={"display_order": 2}, headers=staff_headers
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] == race.id
    assert updated.json()["display_order"] == 2
    if reference == "result":
        assert repository.list_results_for_race(test_db, race.id)[0].position == 1
    else:
        refreshed = repository.get_fixture_by_id(test_db, fixture["id"])
        assert refreshed is not None and refreshed.timetable[0].race_id == race.id


def test_document_scanner_handles_clean_and_rejected_archives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FileStore(tmp_path / "public", DOCUMENT_POLICY)
    scanner = tmp_path / "scanner"
    archive_data = BytesIO()
    with ZipFile(archive_data, "w") as archive:
        archive.writestr("rules.txt", "Race rules")
    upload = UploadedFile(
        filename="rules.zip",
        content_type="application/zip",
        data=archive_data.getvalue(),
    )

    def clean(args: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        assert Path(args[1]).read_bytes() == upload.data
        assert not Path(args[1]).is_relative_to(store.directory)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr("website.services.api_uploads.subprocess.run", clean)
    scan_upload(upload, store, scanner)
    with pytest.raises(InvalidRequestError, match="Invalid archive"):
        scan_upload(upload.model_copy(update={"data": b"Not a ZIP"}), store, scanner)

    def returns(status: int) -> None:
        monkeypatch.setattr(
            "website.services.api_uploads.subprocess.run",
            lambda args, **_kwargs: subprocess.CompletedProcess(args, status),
        )

    returns(1)
    with pytest.raises(InvalidRequestError, match="failed the security scan"):
        scan_upload(upload, store, scanner)
    returns(2)
    with pytest.raises(ServiceUnavailableError, match="scanning is unavailable"):
        scan_upload(upload, store, scanner)


def test_reads_project_adult_and_redact_junior_and_unknown_results(
    api_client: TestClient,
    test_db: duckdb.DuckDBPyConnection,
    sample_season: int,
    staff_headers: dict[str, str],
) -> None:
    fixture = _create_fixture(api_client, sample_season, staff_headers).json()
    race = repository.create_race(test_db, fixture["id"], "Men")
    for place, name, category in [
        (1, "Junior Name", "U20M"),
        (2, "Adult Name", "SM"),
        (3, "Unknown Name", "Mixed"),
    ]:
        test_db.execute(
            "INSERT INTO results (race_id, position, race_number, athlete_name, time, category, gender, club) "
            "VALUES (?, ?, ?, ?, '12:00', ?, 'male', 'League AC')",
            [race.id, place, 123, name, category],
        )
    response = api_client.get(f"/api/v1/races/{race.id}/results")
    assert response.status_code == 200, response.text
    rows = response.json()["items"]
    assert [row["athlete_name"] for row in rows] == [None, "Adult Name", None]
    assert [row["club"] for row in rows] == [None, "League AC", None]
    assert all("race_number" not in row and "external_key" not in row for row in rows)
    for category, name in [("U20M", "Junior Name"), ("SM", "Adult Name")]:
        test_db.execute(
            "INSERT INTO individual_standings (season_id, category, position, athlete_name, club, total_score, rounds_competed) "
            "VALUES (?, ?, 1, ?, 'League AC', 1, 1)",
            [sample_season, category, name],
        )
        standing = api_client.get(
            f"/api/v1/seasons/{sample_season}/standings/individual/{category}"
        )
        assert standing.status_code == 200, standing.text
        assert standing.json()["items"][0]["athlete_name"] == (
            name if category == "SM" else None
        )


def test_staff_content_and_documents(
    api_client: TestClient,
    staff_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link_url = f"{STAFF}/links"
    link = api_client.post(
        link_url,
        json={"title": "Race club", "url": "https://example.org", "category": "clubs"},
        headers={**staff_headers, "Idempotency-Key": "link-1"},
    )
    assert link.status_code == 201, link.text
    assert api_client.patch(
        link.headers["location"], json={"is_active": True}, headers=staff_headers
    ).json()["is_active"]
    rules = api_client.patch(
        f"{STAFF}/rules-and-constitution",
        json={"content": "<p>Rules</p><script>alert(1)</script>"},
        headers=staff_headers,
    )
    assert rules.status_code == 200, rules.text
    assert "<script>" not in rules.json()["content"]
    guide = f"{STAFF}/administration/guides/team-managers-guide"
    assert (
        api_client.patch(
            guide, json={"content": "<p>Updated guide</p>"}, headers=staff_headers
        ).status_code
        == 200
    )
    assert (
        api_client.get(guide, headers=staff_headers).json()["content"]
        == "<p>Updated guide</p>"
    )

    prefix = f"{STAFF}/administration"
    section = api_client.post(
        f"{prefix}/sections",
        json={"slug": "resources", "title": "Resources"},
        headers={**staff_headers, "Idempotency-Key": "section-1"},
    )
    assert section.status_code == 201, section.text
    assert (
        api_client.patch(
            section.headers["location"],
            json={"title": "Race resources"},
            headers=staff_headers,
        ).status_code
        == 200
    )
    headers = {**staff_headers, "Idempotency-Key": "file-1"}
    path = section.headers["location"] + "/documents"
    payload = {"file": ("rules.txt", b"Old file", "text/plain")}
    assert (
        api_client.post(
            path, data={"display_name": "Rules"}, files=payload, headers=headers
        ).status_code
        == 503
    )
    monkeypatch.setattr("website.web.api.documents.scan_upload", lambda *_: None)
    upload = api_client.post(
        path, data={"display_name": "Rules"}, files=payload, headers=headers
    )
    assert upload.status_code == 201, upload.text
    assert (
        api_client.post(
            path, data={"display_name": "Rules"}, files=payload, headers=headers
        ).json()
        == upload.json()
    )
    href = upload.json()["href"]
    assert api_client.get(href).content == b"Old file"
    doc = upload.headers["location"]
    assert (
        api_client.patch(
            doc, json={"display_name": "New label"}, headers=staff_headers
        ).status_code
        == 200
    )
    replaced = api_client.patch(
        f"{doc}/file",
        files={"file": ("updated.txt", b"New file", "text/plain")},
        headers=staff_headers,
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["id"] == upload.json()["id"]
    assert api_client.get(replaced.json()["href"]).content == b"New file"

    def fail_write(*_args: object) -> None:
        raise InvalidRequestError("Database rejected the replacement")

    monkeypatch.setattr(
        "website.repository.administration.update_administration_document", fail_write
    )
    rejected = api_client.patch(
        f"{doc}/file",
        files={"file": ("failed.txt", b"Failed file", "text/plain")},
        headers=staff_headers,
    )
    assert rejected.status_code == 400, rejected.text
    assert (
        api_client.get(doc, headers=staff_headers).json()["href"]
        == replaced.json()["href"]
    )
    assert api_client.get(replaced.json()["href"]).content == b"New file"


def test_limits_cover_invalid_authentication_and_spoofed_headers(
    api_client: TestClient,
) -> None:
    for index in range(60):
        response = api_client.get(
            f"{STAFF}/links", headers={"X-Forwarded-For": f"192.0.2.{index}"}
        )
        assert response.status_code == 401
    limited = api_client.get(f"{STAFF}/links")
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert api_client.get("/api/v1/seasons").status_code == 200


def test_api_surfaces_are_disabled_by_default(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            is_testing=True,
            uploads_dir=tmp_path / "uploads",
            admin_docs_dir=tmp_path / "admin",
            fixture_maps_dir=tmp_path / "maps",
            fixture_docs_dir=tmp_path / "fixture-docs",
        )
    )
    client = TestClient(app, follow_redirects=False)
    for path in (
        "/api/docs",
        "/api/v1/seasons",
        f"{STAFF}/links",
        "/api/tokens",
        "/api/staff-reference",
    ):
        assert client.get(path).status_code == 404
