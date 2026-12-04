"""Exercise the rich-text round editor in a browser."""

from playwright.sync_api import Page, expect


def test_round_details_editor_saves_and_clears(admin_browser: Page) -> None:
    admin_browser.goto("http://localhost:8000/fixtures")
    admin_browser.get_by_role("link", name="Edit round").click()
    editor = admin_browser.locator("#editor .ql-editor")
    expect(editor).to_be_visible()
    editor.fill("Details for runners")
    admin_browser.get_by_role("button", name="Save Changes").click()
    expect(admin_browser.locator(".fixture-details")).to_contain_text(
        "Details for runners"
    )
    admin_browser.get_by_role("link", name="Edit round").click()
    admin_browser.locator("#editor .ql-editor").fill("")
    admin_browser.get_by_role("button", name="Save Changes").click()
    expect(admin_browser.locator(".fixture-details")).to_have_count(0)
