"""Threat lines open as packages without dropping filters or the other pod tabs."""
from tests.workspace_support import KINNAN, PAIR_LABEL


def test_a_combo_opens_as_a_package_and_keeps_the_window(page):
    page.goto(f"{page.base}/#/threat?c={KINNAN}&c={PAIR_LABEL}&since_days=180")
    page.wait_for_selector("#tabpanel-0 .combo-detail")
    first = page.locator("#tabpanel-0 .combo-detail").first
    first.locator("summary").click()
    text = first.inner_text()
    assert "Steps:" in text and "Prerequisites:" in text
    assert "Analyze as package" in text
    first.get_by_role("link", name="Analyze as package").click()
    page.wait_for_selector("#package-result table")
    assert "since_days=180" in page.url or "180" in page.inner_text("#bar")
    package = page.inner_text("#package-result")
    assert "matching vs rest" in package
    assert "Matching decks" in package
    page.go_back()
    page.wait_for_selector("#tabpanel-0")
    assert page.locator("[role=tab]").count() == 3


def test_one_missing_commander_does_not_blank_the_other_tabs(page):
    page.goto(f"{page.base}/#/threat?c={KINNAN}&c=Nobody%20At%20All")
    page.wait_for_selector("#tabpanel-0 table")
    assert "Kinnan" in page.inner_text("#tabpanel-0")
    page.locator("#tab-1").click()
    assert page.locator("#tabpanel-1").is_visible()
    assert page.locator("#tabpanel-0").is_hidden()
