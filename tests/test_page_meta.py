"""The Meta screen browses commanders, cards and lists without importing a deck."""
from tests.workspace_support import KINNAN


def test_meta_browse_reaches_a_commander_card_and_list_without_import(page):
    page.goto(f"{page.base}/#/meta")
    page.wait_for_selector("#meta-form")
    page.wait_for_selector("#app table")
    assert KINNAN in page.inner_text("#app")
    page.click(f"a:has-text('{KINNAN}')")
    page.wait_for_selector("#meta-cards")
    text = page.inner_text("#app")
    assert "Cut lift" in text
    assert "P(card | cut)" in text
    assert "Reference lists" in text
    page.fill("#meta-card-q", "Sol Ring")
    assert "Sol Ring" in page.inner_text("#meta-cards")
    page.click("text=Latest list per pilot")
    page.wait_for_selector("#meta-cards")
    assert "Latest list per pilot" in page.inner_text("#app")
    assert page.errors == []
