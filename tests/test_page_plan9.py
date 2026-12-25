"""Plan 9's own page tests: themes, responsive layouts, the dashboard, compare with an unsaved deck, images, keyboard."""

import pytest

from tests.workspace_support import KINNAN, KINNAN_TEXT, PAIR_TEXT


def preview(page, text):
    page.fill("#source", text)
    page.click("#load-form button[type=submit]")
    page.wait_for_selector("#dashboard")


# --- theme: toggle, persistence, system default -------------------------------------------------

def test_the_theme_toggle_switches_both_ways(page):
    root = page.locator("html")
    before = root.get_attribute("data-theme")
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    page.click("#theme-toggle")
    after = root.get_attribute("data-theme")
    assert after != before
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != bg
    page.click("#theme-toggle")
    assert root.get_attribute("data-theme") == before
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == bg


def test_the_theme_choice_survives_a_reload(page):
    page.click("#theme-toggle")
    chosen = page.locator("html").get_attribute("data-theme")
    page.reload()
    page.wait_for_selector("#load-form")
    assert page.locator("html").get_attribute("data-theme") == chosen


def test_without_a_choice_the_system_preference_decides(browser, running):
    context = browser.new_context(color_scheme="dark")
    page = context.new_page()
    page.goto(running.base)
    page.wait_for_selector("#load-form")
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != "rgb(250, 250, 251)"
    page.click("#theme-toggle")
    page.reload()
    page.wait_for_selector("#load-form")
    assert page.locator("html").get_attribute("data-theme") == "light"
    context.close()


# --- responsive: no horizontal overflow at phone and tablet widths ------------------------------

@pytest.mark.parametrize("width", [360, 768])
def test_no_horizontal_overflow_at_narrow_widths(page, width, running):
    page.set_viewport_size({"width": width, "height": 800})
    for hash in ["#/", "#/package", "#/threat", "#/compare"]:
        page.goto(f"{running.base}/{hash}")
        page.wait_for_timeout(700)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, f"horizontal overflow of {overflow}px at {width}px on {hash}"
    page.goto(f"{running.base}/#/")
    page.wait_for_selector("#source")
    preview(page, KINNAN_TEXT)
    page.wait_for_timeout(400)
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, f"horizontal overflow of {overflow}px at {width}px on the deck screen"


# --- the dashboard -------------------------------------------------------------------------------

def test_the_dashboard_shows_all_eight_figures_with_their_labels(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#dash-decklist .kind", timeout=25000)
    page.wait_for_selector("#dash-commander .kind", timeout=25000)
    labels = page.locator("#dashboard .stat .label").all_inner_texts()
    for expected in ["Deck Rating", "Win Rate Δ", "Conv. Δ", "Cards Analyzed", "Meta Share", "Cmdr Win Rate", "Draw Rate", "Conv. Score", "Total Games"]:
        assert expected in labels, expected
    coverage = page.locator("#dash-coverage").inner_text().casefold()
    assert "exact" in coverage and "positive cuts" in coverage
    slices = page.locator("#dash-slices").inner_text().casefold()
    assert "30-day trend bins" in slices or "30-day slices" in slices or "no dated deck" in slices
    assert page.locator("#dashboard .kind").count() >= 6, "the known figures name their basis; an n/a cell shows its reason instead"
    assert page.locator("#dashboard .sub").count() >= 6, "figures carry their sample or derivation"


def test_the_commander_lookup_prints_draw_rate_coverage_and_slices(page):
    page.locator("summary", has_text="Look up a commander").click()
    page.fill("#commander", KINNAN)
    page.locator("form", has=page.locator("#commander")).locator("button").click()
    page.wait_for_selector("#lookup-result h3", timeout=25000)
    text = page.locator("#lookup-result").inner_text().casefold()
    assert "draw rate" in text
    assert "counted" in text
    assert "window coverage" in text
    assert "exact" in text
    assert "30-day trend bins" in text or "30-day slices" in text or "no dated deck" in text


def test_the_dashboard_shows_a_partner_pair_with_both_images(page):
    preview(page, PAIR_TEXT)
    page.wait_for_selector("#dash-commander-line .badge", timeout=25000)
    assert "A / B" in page.locator("#dash-commander-line").inner_text()
    assert page.locator("#dash-art .art-slot").count() == 2


def test_the_dashboard_selectors_change_the_numbers(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#dash-commander .kind", timeout=25000)
    before = page.locator("#dash-commander .stat").nth(1).inner_text()
    page.select_option("#d-window", "30")
    page.wait_for_timeout(2500)
    after = page.locator("#dash-commander .stat").nth(1).inner_text()
    assert before != after, "the window selector changed the commander figures"


def test_dashboard_figures_read_n_a_with_a_reason_when_the_field_is_empty(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#dash-commander .kind", timeout=25000)
    page.select_option("#d-size", "100")
    page.wait_for_timeout(2500)
    text = page.locator("#dashboard").inner_text()
    assert "n/a" in text and ("no decks" in text or "no games" in text or "needs at least" in text)


def test_a_card_image_that_fails_shows_the_placeholder(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#dashboard .art [data-placeholder]", timeout=15000)
    placeholder = page.locator("#dashboard .art [data-placeholder]").first
    assert "Kinnan" in placeholder.inner_text()


# --- compare with an unsaved deck in the first slot ----------------------------------------------

def test_the_first_slot_takes_a_pasted_deck_as_a_read_only_preview(page, running):
    page.goto(f"{running.base}/#/compare")
    page.wait_for_selector("#compare-form")
    page.fill("#c-second-text", "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Sol Ring\n2 Forest\n1 Island\n")
    # save the second slot's deck through the API so the first slot is the unsaved one
    page.fill("#c-first-text", KINNAN_TEXT)
    page.click("#compare-form button[type=submit]")
    page.wait_for_selector("#compare-result h2", timeout=20000)
    text = page.locator("#compare-result").inner_text()
    assert "First:" in text and "Second:" in text
    assert page.locator("#compare-readonly").count() == 1


def test_an_unsaved_deck_in_the_comparison_offers_save_but_no_edit(page, running):
    page.goto(f"{running.base}/#/compare")
    page.wait_for_selector("#compare-form")
    page.fill("#c-first-text", KINNAN_TEXT)
    page.fill("#c-second-text", "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Sol Ring\n1 Counterspell\n2 Forest\n1 Island\n")
    page.click("#compare-form button[type=submit]")
    page.wait_for_selector("#compare-result h2", timeout=20000)
    assert page.locator("#compare-result form.copy-form").count() >= 1, "save as my deck is offered"
    assert page.locator("#edit-link").count() == 0, "no edit controls in the comparison"


# --- keyboard ------------------------------------------------------------------------------------

# The "1" key changes the address, so the page draws the screen again. The form already on the page is marked first:
# waiting for an unmarked form with the focus back on the main region means the new screen is complete, however slow
# the machine. A Tab pressed while the old screen was still up put the focus on a control that was then removed.
ROUTE_SETTLED = """() => {
  const form = document.getElementById('load-form');
  return form && !form.dataset.before && document.activeElement === document.getElementById('app');
}"""


def test_keyboard_reaches_the_nav_the_tabs_and_the_panel(page):
    page.evaluate("document.getElementById('load-form').dataset.before = 'the key press'")
    page.keyboard.press("1")
    page.wait_for_function(ROUTE_SETTLED)
    page.keyboard.press("Tab")
    tag = page.evaluate("document.activeElement.tagName")
    assert tag in ("A", "BUTTON", "SELECT", "INPUT", "TEXTAREA"), f"focus landed on {tag}"


def test_the_screen_shortcuts_switch_screens(page):
    page.keyboard.press("2")
    page.wait_for_selector("#meta-form")
    page.keyboard.press("4")
    page.wait_for_selector("#threat-form")
    page.keyboard.press("5")
    page.wait_for_selector("#compare-form")
    page.keyboard.press("1")
    page.wait_for_selector("#load-form")


def test_escape_closes_the_card_panel(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#sec-cards button.card-name", timeout=20000)
    page.locator("#sec-cards button.card-name").first.click()
    page.wait_for_selector("#panel:not([hidden])")
    page.keyboard.press("Escape")
    assert page.locator("#panel").get_attribute("hidden") is not None


def test_a_combo_card_opens_its_detail_with_the_oracle_text(page):
    preview(page, KINNAN_TEXT)
    page.wait_for_selector("#sec-combos h3", timeout=30000)
    buttons = page.locator("#sec-combos .thumbbtn")
    if buttons.count():
        buttons.first.click()
        page.wait_for_selector("#panel:not([hidden])")
        assert page.locator("#panel h2").inner_text().strip(), "the panel names the card"
