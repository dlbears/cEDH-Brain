"""The Draft screen starts from a commander and shows a 100 or an abstention."""
from tests.workspace_support import KINNAN


def test_draft_screen_builds_a_kinnan_100(page):
    page.goto(f"{page.base}/#/draft")
    page.wait_for_selector("#draft-form")
    page.fill("#draft-commander", KINNAN)
    page.click("text=Generate draft")
    page.wait_for_selector("#draft-result, #draft-abstain")
    text = page.inner_text("#app")
    assert "100 cards" in text or "n/a" in text
    if "100 cards" in text:
        assert "Held-out package coverage" in text
        assert "popularity baseline" in text
        assert KINNAN in text
    assert page.errors == []
    page.set_viewport_size({"width": 360, "height": 800})
    overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    assert not overflow
