"""Browser checks for the QA pass: nav, shortcuts, threats alias, provenance, timestamps, mobile nav."""
import re

from tests.workspace_support import KINNAN, KINNAN_TEXT


def current_nav(page):
    return page.locator("#nav a[aria-current=page]").all_inner_texts()


def test_provenance_bar_does_not_repeat_the_data_label(page):
    page.fill("#source", KINNAN_TEXT)
    page.click("text=Show statistics")
    page.wait_for_selector("#bar-data")
    bar = page.inner_text("#bar-data")
    assert "Data Data provided" not in bar
    assert "Data provided by" in bar


def test_draft_and_replay_highlight_only_their_own_nav_item(page):
    page.goto(f"{page.base}/#/draft")
    page.wait_for_selector("#draft-form")
    assert current_nav(page) == ["Draft"]
    page.goto(f"{page.base}/#/replay")
    page.wait_for_selector("#replay-form")
    assert current_nav(page) == ["Replay"]


def test_threats_alias_opens_the_threats_screen(page):
    page.goto(f"{page.base}/#/threats")
    page.wait_for_selector("#threat-form")
    assert "Nothing here" not in page.inner_text("#app")
    assert current_nav(page) == ["Threats"]


def test_shortcut_dialog_matches_the_nav_and_number_keys(page):
    page.keyboard.press("?")
    page.wait_for_selector("#shortcuts")
    text = page.inner_text("#shortcuts")
    for label in ("1 Decks", "2 Meta", "3 Package", "4 Threats", "5 Compare", "6 Draft", "7 Replay", "8 Pulse"):
        assert label in text.replace("\n", " ")
    page.keyboard.press("Escape")
    page.keyboard.press("6")
    page.wait_for_selector("#draft-form")
    page.keyboard.press("7")
    page.wait_for_selector("#replay-form")


def test_replay_cutoff_is_a_calendar_day(page):
    page.goto(f"{page.base}/#/replay?commander={KINNAN}&all_time=1")
    page.wait_for_selector("#replay-result table")
    cutoff = page.locator("#replay-result table tbody tr td").first.inner_text().strip()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", cutoff)


def test_saved_deck_times_use_the_browser_local_clock(page):
    page.fill("#source", KINNAN_TEXT)
    page.click("text=Show statistics")
    page.wait_for_selector("#save-form")
    page.fill("#save-name", "Clock Deck")
    page.click("text=Save as my deck")
    page.wait_for_selector("#edit-link")
    page.goto(f"{page.base}/#/")
    page.wait_for_selector("#saved table")
    shown = page.locator("#saved table tbody tr td").nth(3).inner_text().strip()
    local = page.evaluate(
        """() => {
          const iso = document.querySelector('#saved table tbody tr td:nth-child(4)').innerText;
          return iso;
        }"""
    )
    stamp = page.evaluate(
        """async () => {
          const listing = await (await fetch('/api/decks')).json();
          const iso = listing.decks[0].updated_at;
          const date = new Date(iso);
          const pad = n => String(n).padStart(2, '0');
          return `${date.getFullYear()}-${pad(date.getMonth()+1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
        }"""
    )
    assert shown == stamp
    assert local == stamp


def test_narrow_nav_keeps_every_screen_reachable(page):
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto(f"{page.base}/#/")
    page.wait_for_selector("#nav")
    labels = page.locator("#nav a").all_inner_texts()
    assert labels == ["Decks", "Meta", "Package", "Threats", "Compare", "Draft", "Replay", "Pulse"]
    for label in labels:
        box = page.locator("#nav a", has_text=label).bounding_box()
        assert box is not None and box["width"] > 0 and box["height"] > 0
        assert box["x"] + box["width"] <= 391


def test_compare_and_package_dropdowns_disambiguate_duplicate_names(page):
    for _ in range(2):
        page.goto(f"{page.base}/#/")
        page.wait_for_selector("#source")
        page.fill("#source", KINNAN_TEXT)
        page.click("text=Show statistics")
        page.wait_for_selector("#save-form")
        page.fill("#save-name", "Twin Deck")
        page.click("text=Save as my deck")
        page.wait_for_selector("#edit-link")
    page.goto(f"{page.base}/#/package")
    page.wait_for_selector("#p-deck")
    options = page.locator("#p-deck option").all_inner_texts()
    twins = [text for text in options if text.startswith("Twin Deck")]
    assert len(twins) == 2 and twins[0] != twins[1]
