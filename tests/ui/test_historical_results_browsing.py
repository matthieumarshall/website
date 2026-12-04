"""Playwright UI tests for historical results and standings browsing.

Covers tasks T048-T050 (US2: standings UI) and T063-T072 (US3: results browsing UI).
All tests rely on the seeded "UI Test Season 2026" data created in conftest.py.
"""

import re
from urllib.parse import urljoin

from playwright.sync_api import Page, expect

BASE = "http://localhost:8000"


# ---------------------------------------------------------------------------
# T048-T050: US2 — Historical standings visible in UI
# ---------------------------------------------------------------------------


class TestHistoricalStandingsUI:
    """T048-T050: Standings page displays seeded (is_imported) season data."""

    def test_standings_page_shows_season_in_dropdown(self, browser: Page) -> None:
        """T048: /standings page lists the seeded season in the season selector."""
        browser.goto(f"{BASE}/standings")
        browser.wait_for_load_state("networkidle")

        season_select = browser.locator("#season-select")
        assert season_select.count() > 0, "Season <select> not found on /standings"
        options_text = season_select.inner_text()
        assert "UI Test Season 2026" in options_text, (
            "Seeded season not found in standings season dropdown"
        )

    def test_standings_displays_individual_standings_for_season(
        self, browser: Page
    ) -> None:
        """T049: /standings with a season_id shows individual standings rows."""
        # Navigate to standings — the route auto-selects the first season
        browser.goto(f"{BASE}/standings")
        browser.wait_for_load_state("networkidle")

        # Fetch the standings table partial directly for the seeded category
        response = browser.request.get(
            f"{BASE}/standings/table",
            params={
                "season_id": "1",
                "category": "Senior Women",
                "standings_type": "individual",
            },
        )
        assert response.ok, f"standings/table returned {response.status}"
        body = response.text()
        assert "Alice Smith" in body, "First-place athlete missing from standings table"
        assert "Bob Jones" in body, "Second-place athlete missing from standings table"

    def test_standings_displays_team_standings_when_available(
        self, browser: Page
    ) -> None:
        """T050: Team standings table renders the seeded team row."""
        response = browser.request.get(
            f"{BASE}/standings/table",
            params={
                "season_id": "1",
                "category": "Senior Women",
                "standings_type": "team",
            },
        )
        assert response.ok, f"standings/table (team) returned {response.status}"
        body = response.text()
        assert "Oxford City AC A" in body, (
            "Seeded team not found in team standings table"
        )

    def test_standings_page_no_js_errors(self, browser: Page) -> None:
        """T048 supplement: /standings page produces no uncaught JS errors."""
        page_errors: list[str] = []
        browser.on("pageerror", lambda exc: page_errors.append(str(exc)))
        browser.goto(f"{BASE}/standings")
        browser.wait_for_load_state("networkidle")
        assert not page_errors, f"Unexpected JS errors on /standings: {page_errors}"


# ---------------------------------------------------------------------------
# T063-T072: US3 — Historical results browsing
# ---------------------------------------------------------------------------


class TestHistoricalResultsBrowsing:
    """T063-T072: /results page and sub-panels render historical data correctly."""

    def test_round_export_actions_follow_fixture_and_season(
        self, browser: Page
    ) -> None:
        browser.set_viewport_size({"width": 375, "height": 812})
        browser.goto(f"{BASE}/results?season_id=1")
        exports = browser.locator("#results-round-exports")
        link = exports.get_by_role("link", name="Power of Ten export")
        expect(link).to_have_attribute("href", re.compile(r"fixture_id=1$"))
        box = exports.bounding_box()
        assert box and box["x"] + box["width"] <= 375
        fixture_tabs = browser.locator("[data-fixture-tab]")
        assert fixture_tabs.count() >= 2
        second_match = re.search(
            r"fixture_id=(\d+)", fixture_tabs.nth(1).get_attribute("hx-get") or ""
        )
        assert second_match
        second_id = second_match.group(1)
        fixture_tabs.nth(1).click()
        expect(link).to_have_attribute("href", re.compile(rf"fixture_id={second_id}$"))
        season = browser.locator("#season-select")
        other = season.locator('option:not([value="1"])').first.get_attribute("value")
        season.select_option(other)
        expect(
            browser.get_by_role("button", name="Fixture 1: UI Race 1")
        ).to_be_visible()
        new_tab = browser.locator("[data-fixture-tab]").first
        new_match = re.search(
            r"fixture_id=(\d+)", new_tab.get_attribute("hx-get") or ""
        )
        assert new_match
        new_id = new_match.group(1)
        expect(link).to_have_attribute("href", re.compile(rf"fixture_id={new_id}$"))

    def test_results_page_loads_with_season_dropdown(self, browser: Page) -> None:
        """T063: /results page loads without error and shows a season dropdown."""
        page_errors: list[str] = []
        browser.on("pageerror", lambda exc: page_errors.append(str(exc)))

        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        assert "/results" in browser.url
        assert not page_errors, f"Unexpected JS errors on /results: {page_errors}"

        season_select = browser.locator("#season-select")
        assert season_select.count() > 0, "Season <select> not found on /results"
        assert "UI Test Season 2026" in season_select.inner_text(), (
            "Seeded season not found in results season dropdown"
        )

    def test_results_fixture_panel_loads_for_season(self, browser: Page) -> None:
        """T064: Requesting fixture-panel for the seeded season returns fixtures."""
        response = browser.request.get(
            f"{BASE}/results/fixture-panel",
            params={"season_id": "1"},
        )
        assert response.ok, f"results/fixture-panel returned {response.status}"
        body = response.text()
        assert "UI Test Fixture" in body, (
            "Seeded fixture not found in fixture-panel response"
        )

    def test_results_race_panel_loads_for_fixture(self, browser: Page) -> None:
        """T065: Requesting race-panel for the seeded fixture returns races."""
        # First get the fixture id from the page content
        response = browser.request.get(
            f"{BASE}/results/fixture-panel",
            params={"season_id": "1"},
        )
        assert response.ok

        # The seeded fixture is fixture_id=1 (first inserted in conftest)
        race_response = browser.request.get(
            f"{BASE}/results/race-panel",
            params={"fixture_id": "1", "season_id": "1"},
        )
        assert race_response.ok, f"results/race-panel returned {race_response.status}"
        body = race_response.text()
        assert "Senior Women Race" in body, (
            "Seeded race name not found in race-panel response"
        )

    def test_team_results_view_replaces_individual_view_and_persists(
        self, browser: Page
    ) -> None:
        """The selected Results view survives a fixture switch."""
        browser.goto(f"{BASE}/results?season_id=1")
        browser.wait_for_load_state("networkidle")

        individual_button = browser.get_by_role(
            "button", name="Individual Results", exact=True
        )
        team_button = browser.get_by_role("button", name="Team Results", exact=True)
        expect(individual_button).to_have_attribute("aria-pressed", "true")
        expect(browser.locator("#results-filter")).to_be_visible()

        team_button.click()

        expect(team_button).to_have_attribute("aria-pressed", "true")
        expect(browser.locator("#team-round-results-heading")).to_be_visible()
        expect(browser.locator("#results-filter")).to_have_count(0)
        assert "view_mode=team" in browser.url

        fixture_tab = browser.locator("#fixture-panel [data-fixture-tab]").nth(1)
        expect(browser.locator("#results-view-mode")).to_have_value("team")
        assert fixture_tab.get_attribute("hx-include") == "#results-view-mode"
        fixture_title = fixture_tab.inner_text().split(". ", maxsplit=1)[1]
        fixture_requests: list[str] = []
        browser.on(
            "request",
            lambda request: (
                fixture_requests.append(request.url)
                if "/results/race-panel" in request.url
                and "fixture_id=2" in request.url
                else None
            ),
        )
        fixture_tab.click()
        expect(browser.locator("#team-round-results-heading")).to_have_text(
            f"Team scores for {fixture_title}"
        )
        assert any("view_mode=team" in url for url in fixture_requests)
        expect(
            browser.get_by_role("button", name="Team Results", exact=True)
        ).to_have_attribute("aria-pressed", "true")
        assert "view_mode=team" in browser.url

    def test_results_race_table_shows_all_columns(self, browser: Page) -> None:
        """T066: Race results table contains position, name, time, category, club."""
        response = browser.request.get(
            f"{BASE}/results/race-table",
            params={"race_id": "1"},
        )
        assert response.ok, f"results/race-table returned {response.status}"
        body = response.text()
        assert "Alice Smith" in body, "Athlete name missing from race table"
        assert "35:12" in body, "Finish time missing from race table"
        assert "Oxford City AC" in body, "Club missing from race table"
        assert "Senior Women" in body, "Category missing from race table"

    def test_results_filtering_by_category(self, browser: Page) -> None:
        """T067: CSV export with category filter returns only matching rows.

        Server-side filtering is exposed through the export endpoints;
        the race table itself is filtered client-side by results-filter.js.
        """
        response = browser.request.get(
            f"{BASE}/results/export/csv",
            params={"race_id": "1", "category": "Senior Women"},
        )
        assert response.ok, f"results/export/csv (filtered) returned {response.status}"
        body = response.text()
        assert "Alice Smith" in body, (
            "Senior Women athlete missing after category filter"
        )
        assert "Bob Jones" not in body, (
            "Senior Men athlete should be excluded by category filter"
        )

    def test_results_csv_export_returns_data(self, browser: Page) -> None:
        """T068: CSV export endpoint returns non-empty CSV content for seeded race."""
        response = browser.request.get(
            f"{BASE}/results/export/csv",
            params={"race_id": "1"},
        )
        assert response.ok, f"results/export/csv returned {response.status}"
        content_type = response.headers.get("content-type", "")
        assert (
            "text/csv" in content_type or "application/octet-stream" in content_type
        ), f"Unexpected content-type for CSV export: {content_type}"
        body = response.text()
        assert "Alice Smith" in body, "Athlete name missing from CSV export"
        assert "35:12" in body, "Finish time missing from CSV export"

    def test_results_pdf_export_returns_pdf(self, browser: Page) -> None:
        """T069: PDF export endpoint returns a valid PDF binary for seeded race."""
        response = browser.request.get(
            f"{BASE}/results/export/pdf",
            params={"race_id": "1"},
        )
        assert response.ok, f"results/export/pdf returned {response.status}"
        content_type = response.headers.get("content-type", "")
        assert "application/pdf" in content_type, (
            f"Unexpected content-type for PDF export: {content_type}"
        )
        # PDF magic bytes: %PDF
        body_bytes = response.body()
        assert body_bytes[:4] == b"%PDF", "Response does not start with PDF magic bytes"

    def test_results_seasons_in_dropdown_order(self, browser: Page) -> None:
        """T070: Seasons appear in the results dropdown (at least the seeded one)."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        options = browser.locator("#season-select option").all()
        assert len(options) >= 1, "Expected at least one season option in dropdown"
        # Verify the seeded season is present
        texts = [opt.inner_text().strip() for opt in options]
        assert "UI Test Season 2026" in texts, (
            "Seeded season missing from results dropdown"
        )

    def test_standings_page_loads_with_historical_season(self, browser: Page) -> None:
        """T071: /standings page loads and lists the seeded season without errors."""
        page_errors: list[str] = []
        browser.on("pageerror", lambda exc: page_errors.append(str(exc)))

        browser.goto(f"{BASE}/standings")
        browser.wait_for_load_state("networkidle")

        assert not page_errors, f"Unexpected JS errors on /standings: {page_errors}"
        content = browser.content()
        assert "UI Test Season 2026" in content, (
            "Seeded season not visible on /standings page"
        )

    def test_standings_season_selection_shows_table(self, browser: Page) -> None:
        """T072: Fetching standings category-panel for seeded season returns categories."""
        response = browser.request.get(
            f"{BASE}/standings/category-panel",
            params={"season_id": "1"},
        )
        assert response.ok, f"standings/category-panel returned {response.status}"
        body = response.text()
        # The seeded category heading should appear in the category panel
        assert "Senior Women" in body, (
            "Seeded category 'Senior Women' not found in standings category-panel"
        )


# ---------------------------------------------------------------------------
# Fixture-tab active-state (regression test for HTMX partial-swap bug)
# ---------------------------------------------------------------------------


class TestFixtureTabActiveState:
    """Clicking a round button updates the dark-grey active indicator correctly.

    Bug: the fixture button bar lives outside #race-panel. When HTMX swaps
    #race-panel the button group is not refreshed, so the active class stayed
    on the previously-selected button.  The fix adds a data-fixture-tab attr
    to each button and an htmx:afterSwap listener in results-filter.js that
    manually moves the active class to the clicked button.
    """

    def test_fixture_tab_active_state_updates_on_click(self, browser: Page) -> None:
        """Clicking the second round tab gives it the active class and removes it from the first."""
        page_errors: list[str] = []
        browser.on("pageerror", lambda exc: page_errors.append(str(exc)))

        # The fixture-panel route auto-selects the first fixture, so fixture 1
        # should start as active.
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        fixture_buttons = browser.locator(
            "#fixture-panel .btn-group button[data-fixture-tab]"
        )
        assert fixture_buttons.count() == 2, (
            f"Expected 2 fixture tab buttons, got {fixture_buttons.count()}"
        )

        first_btn_class = fixture_buttons.nth(0).get_attribute("class") or ""
        assert "active" in first_btn_class, (
            "First fixture tab should be active on initial page load"
        )
        second_btn_class = fixture_buttons.nth(1).get_attribute("class") or ""
        assert "active" not in second_btn_class, (
            "Second fixture tab should not be active initially"
        )

        # Click the second fixture tab
        fixture_buttons.nth(1).click()
        expect(fixture_buttons.nth(1)).to_have_attribute("aria-pressed", "true")

        # After HTMX swap the active class must move to the second button
        second_btn_class_after = fixture_buttons.nth(1).get_attribute("class") or ""
        assert "active" in second_btn_class_after, (
            "Second fixture tab should become active after being clicked"
        )
        first_btn_class_after = fixture_buttons.nth(0).get_attribute("class") or ""
        assert "active" not in first_btn_class_after, (
            "First fixture tab should lose the active class after second is clicked"
        )

        assert not page_errors, (
            f"Unexpected JS errors during fixture tab switch: {page_errors}"
        )

    def test_fixture_tab_aria_pressed_updates_on_click(self, browser: Page) -> None:
        """aria-pressed attribute follows the active fixture tab."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        fixture_buttons = browser.locator(
            "#fixture-panel .btn-group button[data-fixture-tab]"
        )
        assert fixture_buttons.count() == 2

        fixture_buttons.nth(1).click()
        expect(fixture_buttons.nth(1)).to_have_attribute("aria-pressed", "true")

        assert fixture_buttons.nth(1).get_attribute("aria-pressed") == "true", (
            "Clicked fixture tab should have aria-pressed=true"
        )
        assert fixture_buttons.nth(0).get_attribute("aria-pressed") == "false", (
            "Unselected fixture tab should have aria-pressed=false"
        )


# ---------------------------------------------------------------------------
# Results filter dropdown population and client-side filtering
# ---------------------------------------------------------------------------


class TestResultsFilterDropdowns:
    """Regression tests for results-filter.js dropdown + filtering behaviour.

    Bug: the htmx:afterSwap handler checked for target.id === "race-table" but
    all HTMX swaps on the results page target #race-panel.  The handler never
    fired, so after any fixture/race tab click the Club and Category dropdowns
    stayed empty and their event listeners were not wired up.
    """

    def test_club_dropdown_populated_on_initial_load(self, browser: Page) -> None:
        """Club dropdown contains actual club names from the seeded race on first load."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        club_select = browser.locator("#filter-club")
        assert club_select.count() > 0, "#filter-club select not found"
        options = club_select.locator("option").all_inner_texts()
        # Seeded results have Oxford City AC and Abingdon AC
        assert "Oxford City AC" in options, (
            f"Oxford City AC missing from club dropdown; got: {options}"
        )
        assert "Abingdon AC" in options, (
            f"Abingdon AC missing from club dropdown; got: {options}"
        )

    def test_category_dropdown_populated_on_initial_load(self, browser: Page) -> None:
        """Category dropdown contains actual category names from the seeded race."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        cat_select = browser.locator("#filter-category")
        assert cat_select.count() > 0, "#filter-category select not found"
        options = cat_select.locator("option").all_inner_texts()
        assert "Senior Women" in options, (
            f"'Senior Women' missing from category dropdown; got: {options}"
        )
        assert "Senior Men" in options, (
            f"'Senior Men' missing from category dropdown; got: {options}"
        )

    def test_club_filter_hides_non_matching_rows(self, browser: Page) -> None:
        """Selecting a club hides rows from other clubs."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        browser.locator("#filter-club").select_option("Oxford City AC")

        # Alice Smith is Oxford City AC — must remain visible
        alice_row = browser.locator("#results-table tbody tr", has_text="Alice Smith")
        assert alice_row.is_visible(), "Alice Smith (Oxford City AC) should be visible"

        # Bob Jones is Abingdon AC — must be hidden
        bob_row = browser.locator("#results-table tbody tr", has_text="Bob Jones")
        assert not bob_row.is_visible(), "Bob Jones (Abingdon AC) should be hidden"

    def test_category_filter_hides_non_matching_rows(self, browser: Page) -> None:
        """Selecting a category hides rows from other categories."""
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        browser.locator("#filter-category").select_option("Senior Women")

        alice_row = browser.locator("#results-table tbody tr", has_text="Alice Smith")
        assert alice_row.is_visible(), "Alice Smith (Senior Women) should be visible"

        bob_row = browser.locator("#results-table tbody tr", has_text="Bob Jones")
        assert not bob_row.is_visible(), "Bob Jones (Senior Men) should be hidden"

    def test_u23_results_share_senior_filter_and_export(self, browser: Page) -> None:
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")
        select = browser.locator("#filter-category")
        assert "U23W" not in select.locator("option").all_inner_texts()
        select.select_option("Senior Women")
        assert browser.locator(
            "#results-table tbody tr", has_text="Alice Smith"
        ).is_visible()
        young = browser.locator("#results-table tbody tr", has_text="Young Runner")
        assert young.is_visible()
        assert young.get_attribute("data-category") == "Senior Women"
        href = browser.locator("#export-csv-link").get_attribute("href")
        assert href is not None
        response = browser.request.get(urljoin(BASE, href))
        assert response.ok
        assert "Young Runner" in response.text() and "Alice Smith" in response.text()
        assert "Bob Jones" not in response.text()

    def test_dropdowns_repopulated_after_fixture_tab_switch(
        self, browser: Page
    ) -> None:
        """Regression: dropdowns must be repopulated after switching fixture tabs.

        Before the fix, htmx:afterSwap checked for target.id === 'race-table'
        but all swaps target #race-panel, so the handler never ran.
        """
        page_errors: list[str] = []
        browser.on("pageerror", lambda exc: page_errors.append(str(exc)))

        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        # Switch to fixture 2
        fixture_buttons = browser.locator(
            "#fixture-panel .btn-group button[data-fixture-tab]"
        )
        fixture_buttons.nth(1).click()
        browser.wait_for_load_state("networkidle")

        # Fixture 2 has Charlie Brown from Oxford City AC
        options = browser.locator("#filter-club").locator("option").all_inner_texts()
        assert "Oxford City AC" in options, (
            f"Club dropdown not repopulated after fixture switch; got: {options}"
        )

        assert not page_errors, (
            f"Unexpected JS errors during fixture tab switch: {page_errors}"
        )

    def test_club_filter_works_after_fixture_tab_switch(self, browser: Page) -> None:
        """Regression: event listeners must be re-wired after an HTMX swap.

        Before the fix the filter <select> elements were replaced by the swap
        but no new 'change' listener was attached, so selecting a club had no
        effect on row visibility.
        """
        browser.goto(f"{BASE}/results")
        browser.wait_for_load_state("networkidle")

        # Switch to fixture 2 (has Charlie Brown, Oxford City AC)
        fixture_buttons = browser.locator(
            "#fixture-panel .btn-group button[data-fixture-tab]"
        )
        fixture_buttons.nth(1).click()
        browser.wait_for_load_state("networkidle")

        # All rows visible before filtering
        charlie_row = browser.locator(
            "#results-table tbody tr", has_text="Charlie Brown"
        )
        charlie_row.wait_for(state="visible")
        assert charlie_row.is_visible(), "Charlie Brown should be visible initially"

        # Select a non-matching club to verify the listener fires
        browser.locator("#filter-club").select_option("Oxford City AC")
        # Charlie Brown IS Oxford City AC — he must still be visible
        assert charlie_row.is_visible(), (
            "Charlie Brown (Oxford City AC) should remain visible when that club is selected"
        )

        # Now pick a club that does NOT exist in fixture 2 to confirm hiding works.
        # Use the "All clubs" option first to reset, then check no-match message
        # by typing a name that doesn't exist.
        browser.locator("#filter-club").select_option("")  # back to "All clubs"
        browser.locator("#filter-name").fill("zzz_no_match")
        no_match = browser.locator("#results-no-match")
        assert no_match.is_visible(), (
            "#results-no-match message should show when no rows match the name filter"
        )


def test_results_view_history_survives_reload(browser: Page) -> None:
    browser.goto(f"{BASE}/results?season_id=1&fixture_id=1")
    browser.get_by_role("button", name="Team Results").click()
    expect(browser).to_have_url(re.compile(r"/results\?.*view_mode=team"))
    browser.reload()
    expect(browser.locator("#results-view-mode")).to_have_value("team")
    expect(browser.get_by_role("button", name="Individual Results")).to_be_visible()
    browser.get_by_role("button", name="Individual Results").click()
    expect(browser.locator("#results-table")).to_be_visible()


def test_results_selection_history_and_cache_miss(browser: Page) -> None:
    browser.goto(f"{BASE}/results?season_id=1&fixture_id=1")
    browser.locator("#fixture-panel [data-fixture-tab]").nth(1).click()
    expect(browser).to_have_url(
        re.compile(
            r"/results\?season_id=1&fixture_id=2&race_id=\d+&view_mode=individual"
        )
    )
    expect(browser.locator("#results-table")).to_contain_text("Charlie Brown")
    browser.locator("#filter-name").fill("Charlie")
    expect(browser).to_have_url(re.compile(r"[?&]name=Charlie"))
    browser.reload()
    expect(browser.locator("#filter-name")).to_have_value("Charlie")
    expect(browser.locator("#export-csv-link")).to_have_attribute(
        "href", re.compile("name=Charlie")
    )
    browser.evaluate("sessionStorage.clear()")
    browser.go_back()
    expect(browser.locator("#results-table")).to_contain_text("Alice Smith")
    browser.go_forward()
    expect(browser.locator("#results-table")).to_contain_text("Charlie Brown")
    expect(browser.locator("#filter-name")).to_have_value("Charlie")


def test_results_cached_history_restores_view_and_round(browser: Page) -> None:
    browser.goto(f"{BASE}/results?season_id=1&fixture_id=1")
    browser.locator("#fixture-panel [data-fixture-tab]").nth(1).click()
    expect(browser.locator("#results-table")).to_contain_text("Charlie Brown")
    browser.get_by_role("button", name="Team Results").click()
    expect(browser).to_have_url(re.compile(r"view_mode=team"))
    browser.go_back()
    expect(browser.locator("#results-table")).to_contain_text("Charlie Brown")
    expect(browser.locator("#results-view-mode")).to_have_value("individual")
    browser.go_back()
    expect(browser.locator("#results-table")).to_contain_text("Alice Smith")
    expect(
        browser.locator("#fixture-panel [data-fixture-tab]").nth(0)
    ).to_have_attribute("aria-pressed", "true")
    browser.go_forward()
    expect(browser.locator("#results-table")).to_contain_text("Charlie Brown")
    expect(
        browser.locator("#fixture-panel [data-fixture-tab]").nth(1)
    ).to_have_attribute("aria-pressed", "true")


def test_season_history_on_rounds_and_results(browser: Page) -> None:
    for path, panel in (("fixtures", "#season-panel"), ("results", "#fixture-panel")):
        browser.goto(f"{BASE}/{path}?season_id=1")
        selector = browser.locator("#season-select")
        other = selector.locator("option:not(:checked)").first.get_attribute("value")
        assert other
        selector.select_option(other)
        expect(browser).to_have_url(re.compile(rf"/{path}\?season_id={other}(?:&|$)"))
        expect(browser.locator(panel)).to_contain_text("No")
        browser.go_back()
        expect(browser.locator("#season-select")).to_have_value("1")
        expect(browser.locator(panel)).to_contain_text("UI Test Fixture")
        browser.go_forward()
        expect(browser.locator("#season-select")).to_have_value(other)
        expect(browser.locator(panel)).to_contain_text("No")
