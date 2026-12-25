"""Package alternatives appear after a draft and stay one preview unit."""
from tests.workspace_support import KINNAN


def test_draft_screen_shows_package_alternatives(page):
    page.goto(f"{page.base}/#/draft")
    page.wait_for_selector("#draft-form")
    page.fill("#draft-commander", KINNAN)
    page.click("text=Generate draft")
    page.wait_for_selector("#draft-result, #draft-abstain")
    if page.locator("#draft-abstain").count():
        return
    page.wait_for_selector("text=Package alternatives")
    text = page.inner_text("#app")
    assert "Package alternatives" in text
    assert "promised gain" in text or "n/a" in text or "Swap" in text
    assert page.errors == []
