"""Reference lists: open and compare a real tournament list without writing a saved copy."""
import json
import re

from tests.workspace_support import KINNAN, KINNAN_TEXT


def show(page, text=KINNAN_TEXT):
    page.fill("#source", text)
    page.click("text=Show statistics")
    page.wait_for_selector("#sec-ratings > table")
    page.wait_for_selector("#sec-bestlists")
    page.wait_for_function(
        "document.querySelector('#sec-bestlists table') || document.querySelector('#sec-bestlists .empty')"
    )


def save_deck(page, text=KINNAN_TEXT, name="My Kinnan"):
    page.fill("#source", text)
    page.click("text=Show statistics")
    page.wait_for_selector("#save-form")
    page.fill("#save-name", name)
    page.click("text=Save as my deck")
    page.wait_for_selector("#edit-link")
    return page.url.rsplit("/", 1)[-1]


def writes(page):
    return [url for method, url in page.requests if method == "POST" and "/api/decks" in url and "/preview" not in url]


def test_nonempty_reference_lists_render_with_the_actual_sort_and_separate_cut_badges(page):
    show(page)
    section = page.inner_text("#sec-bestlists")
    assert "Reference lists" in section
    assert "ordered by tournament size, then wins" in section
    assert "not a ranking of verified cut finishes" in section
    assert page.locator("#sec-bestlists table tbody tr").count() >= 1
    assert page.locator("#sec-bestlists .open-list").count() >= 1
    assert page.locator("#sec-bestlists .compare-list").count() >= 1
    cut_cells = page.locator("#sec-bestlists table tbody tr td:nth-child(6)").all_inner_texts()
    assert cut_cells and all(text in {"verified cut", "missed cut", "cut unknown"} for text in cut_cells)
    assert page.errors == []


def test_empty_reference_lists_say_why(page):
    page.evaluate("localStorage.setItem('cedh.filters', JSON.stringify({since_days: 180, min_players: 16}))")
    page.reload()
    page.wait_for_selector("#load-form")
    page.fill("#source", KINNAN_TEXT)
    page.click("text=Show statistics")
    page.wait_for_selector("#sec-bestlists .empty")
    text = page.inner_text("#sec-bestlists")
    assert "n/a (no complete deck lists of this commander in the window)" in text
    assert page.locator("#sec-bestlists table").count() == 0


def test_open_shows_a_read_only_100_and_does_not_save(page, running):
    show(page)
    before = list((running.data_dir / "decks").glob("*")) if (running.data_dir / "decks").exists() else []
    before_url = page.url
    page.locator("#sec-bestlists .open-list").first.click()
    page.wait_for_function("url => location.href !== url", arg=before_url)
    page.wait_for_selector("#readonly-mark")
    page.wait_for_selector("#sec-cards")
    page.wait_for_function("document.querySelector('#sec-cards') && document.querySelector('#sec-cards').innerText.includes('100 cards')")
    assert page.locator("#readonly-mark").inner_text() == "read-only preview"
    assert "100 cards in the commander and main boards (exact)" in page.inner_text("#sec-cards")
    assert page.locator("#edit-link").count() == 0
    assert writes(page) == []
    after = list((running.data_dir / "decks").glob("*")) if (running.data_dir / "decks").exists() else []
    assert after == before


def test_an_expired_preview_asks_to_load_the_deck_again(page):
    show(page)
    before_url = page.url
    page.locator("#sec-bestlists .open-list").first.click()
    page.wait_for_function("url => location.href !== url", arg=before_url)
    page.wait_for_selector("#readonly-mark")
    token = page.url.rsplit("/", 1)[-1]
    page.evaluate("sessionStorage.clear()")
    page.goto(f"{page.base}/#/")
    page.wait_for_selector("#load-form")
    page.goto(f"{page.base}/#/preview/{token}")
    page.wait_for_selector("#app .error")
    assert "This preview is no longer here" in page.inner_text("#app")
    assert "Load the deck again" in page.inner_text("#app")


def test_compare_from_an_unsaved_deck_shows_both_lists_at_once(page):
    show(page)
    page.locator("#sec-bestlists .compare-list").first.click()
    page.wait_for_selector("#compare-result h2")
    text = page.inner_text("#compare-result")
    assert "Comparison view: nothing here can be edited." in text
    assert "First:" in text and "Second:" in text
    assert "6 cards" in text and "100 cards" in text
    assert "Only in the second deck" in text
    assert page.locator("#c-first-preview").inner_text() == "Using an unsaved preview."
    assert page.locator("#c-second-preview").inner_text() == "Using an unsaved preview."
    assert writes(page) == []
    assert "first_version" not in page.url


def test_compare_from_a_saved_historical_version_keeps_that_version(page):
    deck_id = save_deck(page)
    page.goto(f"{page.base}/#/edit/{deck_id}")
    page.wait_for_selector("#working-deck")
    page.fill("#search", "counter")
    page.locator("#hits .add-hit", has_text="Counterspell").first.click()
    page.wait_for_selector("#working-deck >> text=Counterspell")
    page.fill("#note", "add a counterspell")
    page.click("#save-version")
    page.wait_for_selector("text=Saved version 2")
    page.goto(f"{page.base}/#/deck/{deck_id}?version=1")
    page.wait_for_selector("#sec-bestlists .compare-list")
    before_writes = writes(page)
    page.locator("#sec-bestlists .compare-list").first.click()
    page.wait_for_selector("#compare-result h2")
    assert "first_version=1" in page.url
    assert page.locator("#c-first-version").inner_text() == "Using saved version 1."
    text = page.inner_text("#compare-result")
    assert "6 cards" in text and "100 cards" in text
    assert "7 cards" not in text
    assert writes(page) == before_writes


def test_back_from_compare_preserves_filters(page):
    page.evaluate("localStorage.setItem('cedh.filters', JSON.stringify({since_days: 90, min_players: null}))")
    page.reload()
    page.wait_for_selector("#load-form")
    show(page)
    page.wait_for_selector("#bar-window")
    assert "last 90 days" in page.inner_text("#bar-window")
    page.locator("#sec-bestlists .compare-list").first.click()
    page.wait_for_selector("#compare-result h2")
    page.go_back()
    page.wait_for_selector("#sec-bestlists")
    stored = json.loads(page.evaluate("localStorage.getItem('cedh.filters')"))
    assert stored["since_days"] == 90
    page.wait_for_selector("#bar-window")
    assert "last 90 days" in page.inner_text("#bar-window")


def test_the_package_hero_compares_matching_decks_with_the_rest(page):
    page.goto(
        f"{page.base}/#/package?commander={KINNAN}&include=Devoted%20Druid&include=Machine%20God%27s%20Effigy"
    )
    page.wait_for_selector("#package-result table")
    text = page.inner_text("#package-result")
    assert "39 of 289 matching decks" in text
    assert "matching vs rest" in text
    assert "vs avg" not in text
    assert "field average" in text.casefold()
    report = page.evaluate(
        """async () => {
          const q = new URLSearchParams({commander: 'Kinnan, Bonder Prodigy', since_days: '180'});
          q.append('include', 'Devoted Druid');
          q.append('include', "Machine God's Effigy");
          const response = await fetch('/api/analysis/package?' + q);
          return response.json();
        }"""
    )
    win = report["matching_versus_rest"]["win_rate"]
    assert win["matching"]["numerator"] == 39 and win["matching"]["denominator"] == 185
    assert win["rest"]["numerator"] == 262 and win["rest"]["denominator"] == 1114
    assert abs(win["difference"]["value"] + 0.02438) < 5e-5
    hero = page.locator(".package-hero").inner_text()
    assert re.search(r"−2\.4 percentage points matching vs rest", hero)


def test_a_zero_match_package_offers_a_smaller_package(page):
    page.goto(f"{page.base}/#/package?commander={KINNAN}&include=Thassa%27s%20Oracle&include=Black%20Lotus")
    page.wait_for_selector("#zero-match")
    text = page.inner_text("#zero-match")
    assert "match count, not a performance of zero" in text
    assert "Analyse a smaller package" in text
    before = page.url
    page.click("#zero-match a")
    page.wait_for_function("url => location.href !== url", arg=before)
    page.wait_for_function("document.querySelector('#package-filter') && !document.querySelector('#package-filter').innerText.includes(',')")
    filt = page.inner_text("#package-filter")
    included = filt.split(";")[0]
    assert included.count(",") == 0
    assert "Black Lotus" in included or "Thassa's Oracle" in included


def test_the_dashboard_labels_the_win_difference_as_matching_versus_rest(page):
    show(page)
    page.wait_for_selector("#dash-decklist .kind")
    dash = page.inner_text("#dash-decklist")
    assert "matching vs rest" in dash
    assert "vs commander average" not in dash
    assert "points" in dash
    assert "A match means a field deck holds every tracked nonbasic main-deck name" in page.inner_text("#dash-match")
