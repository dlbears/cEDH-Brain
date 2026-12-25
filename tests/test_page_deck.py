"""The page, first half, in a real browser: load a deck, read its statistics, open a card, change the filters."""
import re

import pytest

from tests.workspace_support import KINNAN, KINNAN_TEXT, PAIR_LABEL, PAIR_TEXT

SECTIONS = ["cards", "legality", "ratings", "insights", "combos", "composition", "mana", "associations"]


def show(page, text=KINNAN_TEXT):
    page.fill("#source", text)
    page.click("text=Show statistics")
    page.wait_for_selector("#sec-ratings > table")
    page.wait_for_selector("#sec-mana table")


def field_decks(page):
    return int(re.search(r"The field: (\d+) deck", page.inner_text("#sec-ratings")).group(1))


def test_the_page_is_served_with_its_files_and_asks_nothing_of_the_internet(page):
    show(page)
    assert page.title() == "cEDH brain"
    # Card images come straight from the card data's image host (the owner's decision); nothing else may.
    assert set(page.remote_kinds) <= {"image"}, f"only card images may come from another host: {page.remote_kinds}"
    assert page.errors == []
    assert {url.rsplit("/", 1)[-1] for _, url in page.requests if "/static/" in url} >= {"app.css", "ui.js", "deck.js"}


def test_a_pasted_list_shows_the_bar_and_every_section(page):
    show(page)
    bar = page.inner_text("#bar")
    assert KINNAN in page.inner_text("#bar-commander")
    assert "unsaved preview (read-only)" in page.inner_text("#bar-deck")
    assert re.search(r"Data provided by TopDeck.gg · 290 tournaments, last event 2026-12-09, import time n/a \(import time unknown\)", bar)
    assert re.search(r"2026-\d\d-\d\d to 2026-12-09, \d+ tournaments \(last 180 days\)", page.inner_text("#bar-window"))
    assert "289 decks (counted)" in bar
    for key in SECTIONS:
        assert page.locator(f"#sec-{key}").is_visible()
    assert page.locator("#readonly-mark").inner_text() == "read-only preview"
    assert page.locator("#edit-link").count() == 0, "an unsaved preview offers no editing"
    assert page.locator("text=Save as my deck").is_visible()


def test_cards_are_grouped_and_each_row_carries_its_labels(page):
    show(page)
    cards = page.inner_text("#sec-cards")
    assert "Commander (1)" in cards and "Artifact (2)" in cards and "Land (3)" in cards
    sol = page.locator("#sec-cards tr", has_text="Sol Ring")
    text = sol.inner_text()
    assert re.search(r"\d+\.\d%\s*counted", text, re.I) and "estimate" in text.lower()
    assert re.search(r"of 289 decks", text)
    basics = page.locator("#sec-cards tr", has_text="Forest").inner_text()
    assert "n/a (not rated" in basics
    page.click("#group-board")
    assert "Main deck (5)" in page.inner_text("#sec-cards")


def test_unknown_numbers_read_n_a_with_a_reason_never_zero(page):
    show(page)
    composition = page.inner_text("#sec-composition")
    assert "n/a (no deck of the 289 in the field could be compared" in composition
    assert page.locator("#sec-ratings .na, #sec-insights .na").count() > 0
    assert "NaN" not in page.inner_text("body") and "undefined" not in page.inner_text("body")


def test_legality_warnings_are_shown_not_blocking(page):
    show(page)
    assert "1 legality warning" in page.inner_text("#legal-state")
    assert "6 cards; a Commander deck has 100." in page.inner_text("#warnings")


def test_clicking_a_card_opens_its_panel_with_oracle_text_and_samples(page):
    show(page)
    page.locator("#sec-cards button", has_text="Sol Ring").first.click()
    panel = page.locator("#panel")
    panel.locator("#card-usage").wait_for()
    text = panel.inner_text()
    assert "{T}: Add {C}{C}." in text
    assert re.search(r"Play rate: \d+\.\d%\s*counted\s*\d+ of 289 decks", text, re.I)
    assert "Win rate with the card: n/a (fewer than 30 decks without the card)" in text
    assert page.evaluate("document.activeElement.tagName") == "H2", "focus moves into the panel"
    page.keyboard.press("Escape")
    assert page.locator("#panel").is_hidden()
    assert page.evaluate("document.activeElement.textContent") == "Sol Ring", "and returns to the card"


def test_the_window_filter_changes_the_bar_and_the_numbers_together(page):
    show(page)
    wide = field_decks(page)
    page.select_option("#f-window", "30")
    page.wait_for_function("document.querySelector('#bar-window')?.innerText.includes('last 30 days')")
    page.wait_for_selector("#sec-ratings > table")
    narrow = field_decks(page)
    assert narrow < wide
    assert f"{narrow} decks (counted)" in page.inner_text("#bar")
    page.select_option("#f-window", "null")
    page.wait_for_function("document.querySelector('#bar-window')?.innerText.includes('all time')")
    page.wait_for_selector("#sec-ratings > table")
    assert field_decks(page) >= wide
    page.select_option("#f-size", "50")
    page.wait_for_function("document.querySelector('#bar-window')?.innerText.includes('50+ players')")


def test_the_chosen_filters_survive_a_reload(page):
    page.select_option("#f-window", "90")
    page.reload()
    page.wait_for_selector("#load-form")
    assert page.input_value("#f-window") == "90"


def test_a_small_field_is_called_a_small_sample_in_the_bar(page):
    show(page, PAIR_TEXT)
    assert PAIR_LABEL in page.inner_text("#bar-commander")
    assert "Small sample" in page.inner_text("#bar-small")
    assert "field under 30 decks" in page.inner_text("#sec-composition")


@pytest.mark.parametrize(
    "text, shown",
    [
        ("https://example.com/decks/1", "unsupported link"),
        ("", "source is required"),
        ("// Main\n", "no cards could be read"),
    ],
)
def test_a_deck_that_cannot_be_read_says_why_and_what_to_try(page, text, shown):
    page.fill("#source", text)
    page.click("text=Show statistics")
    page.wait_for_selector("#load-message .error")
    assert shown in page.inner_text("#load-message")
    assert "What to try" in page.inner_text("#load-message") or text == ""
    assert "#/preview" not in page.url


def test_a_deck_without_a_commander_gets_a_clear_message_in_place_of_a_report(page):
    page.fill("#source", "1 Sol Ring\n1 Forest\n")
    page.click("text=Show statistics")
    page.wait_for_selector("#sec-ratings .error")
    assert "names no commander" in page.inner_text("#sec-ratings")
    assert page.locator("#sec-cards").is_visible(), "the rest of the screen still works"


def test_a_reload_of_a_preview_keeps_the_deck_and_a_vanished_one_says_so(page):
    show(page)
    page.reload()
    page.wait_for_selector("#sec-ratings > table")
    page.evaluate("sessionStorage.clear()")
    page.reload()
    page.wait_for_selector("#app .error")
    assert "no longer here" in page.inner_text("#app")


def test_every_control_has_a_label_and_focus_is_visible(page):
    show(page)
    page.goto(page.base + "/#/")
    page.wait_for_selector("#load-form")
    unlabelled = page.evaluate(
        """[...document.querySelectorAll('input, select, textarea')].filter(e => !(e.labels && e.labels.length)
            && !e.getAttribute('aria-label')).map(e => e.id || e.name)"""
    )
    assert unlabelled == []
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    focused = page.evaluate("(() => { const s = getComputedStyle(document.activeElement); return [s.outlineStyle, s.outlineWidth]; })()")
    assert focused[0] != "none" and focused[1] != "0px"


def test_a_card_with_enough_decks_on_both_sides_shows_its_win_rates_and_difference_with_samples(page):
    show(page)
    page.locator("#sec-cards button", has_text="Mana Vault").first.click()
    page.locator("#card-usage").wait_for()
    text = page.locator("#panel").inner_text()
    assert re.search(r"Win rate with the card: \d+\.\d%\s*estimate\s*\d+ games", text, re.I)
    assert re.search(r"Win rate without: \d+\.\d%\s*estimate\s*\d+ games", text, re.I)
    assert re.search(r"Win difference: [+−]\d+\.\d points\s*estimate\s*\d+ with, \d+ without", text, re.I)
    assert page.locator("#card-usage .figure").first.get_attribute("title")
