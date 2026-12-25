"""Replay screen scores later events and keeps pod overlay separate."""
from tests.workspace_support import KINNAN


def test_replay_screen_shows_baselines_and_no_matchup_odds(page):
    page.goto(f"{page.base}/#/replay")
    page.wait_for_selector("#replay-form")
    page.fill("#replay-commander", KINNAN)
    page.fill("#replay-pod", KINNAN)
    page.click("text=Replay field")
    page.wait_for_selector("#replay-result")
    text = page.inner_text("#app")
    folded = text.casefold()
    assert "last list" in folded or "last-list" in folded
    assert "popularity" in folded
    assert "matchup" in folded
    assert "pod overlay" in folded
    assert "observed entries" in folded
    page.click("#replay-save")
    page.wait_for_selector("#replay-saved >> text=Saved")
    assert page.errors == []
    page.set_viewport_size({"width": 360, "height": 800})
    overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    assert not overflow
