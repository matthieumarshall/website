"""Exercise Leaflet location maps across HTMX round swaps."""

import re

from playwright.sync_api import Page, expect


def test_map_remains_contained_after_repeated_round_clicks(admin_browser: Page) -> None:
    admin_browser.route(
        "https://tile.openstreetmap.org/**", lambda route: route.abort()
    )
    errors: list[str] = []
    admin_browser.on("pageerror", lambda error: errors.append(str(error)))
    admin_browser.goto("http://localhost:8000/fixtures?season_id=1")
    admin_browser.evaluate("""() => {
        window.fixtureSettles = 0;
        document.body.addEventListener('htmx:afterSettle', event => {
            if (event.detail.target.id === 'fixture-detail') window.fixtureSettles++;
        });
    }""")
    tabs = admin_browser.locator("#season-panel [data-fixture-tab]")

    def assert_map() -> None:
        map_element = admin_browser.locator(".fixture-map")
        expect(map_element).to_have_class(re.compile(r"\bleaflet-container\b"))
        expect(map_element.locator(".leaflet-control-zoom")).to_have_count(1)
        expect(map_element.locator(".leaflet-map-pane")).to_have_count(1)
        assert map_element.evaluate("el => getComputedStyle(el).overflow") == "hidden"
        bounds = map_element.bounding_box()
        assert bounds is not None and bounds["height"] == 300

    assert_map()
    for count, index in enumerate((0, 0, 1, 1, 0), start=1):
        tabs.nth(index).click()
        admin_browser.wait_for_function(
            "count => window.fixtureSettles >= count", arg=count
        )
        assert_map()
    admin_browser.go_back()
    expect(tabs.nth(1)).to_have_attribute("aria-pressed", "true")
    assert_map()
    admin_browser.go_forward()
    expect(tabs.nth(0)).to_have_attribute("aria-pressed", "true")
    assert_map()
    assert not errors
