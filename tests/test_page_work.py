"""The page, second half, in a real browser: edit, versions, unsaved changes, suggestions, package, threat, compare."""
import json
import re

from tests.workspace_support import KINNAN, KINNAN_TEXT, KINNAN_TEXT_2, PAIR_LABEL


def save_deck(page, text=KINNAN_TEXT, name="My Kinnan"):
    page.fill("#source", text)
    page.click("text=Show statistics")
    page.wait_for_selector("#save-form")
    page.fill("#save-name", name)
    page.click("text=Save as my deck")
    page.wait_for_selector("#edit-link")
    return page.url.rsplit("/", 1)[-1]


def open_edit(page, deck_id):
    page.goto(f"{page.base}/#/edit/{deck_id}")
    page.wait_for_selector("#working-deck")


def add_card(page, query, name):
    page.fill("#search", query)
    page.locator("#hits .add-hit", has_text=name).first.click()
    page.wait_for_selector(f"#working-deck >> text={name}")


def test_a_preview_is_saved_as_the_owners_deck_with_its_edit_controls(page):
    deck_id = save_deck(page)
    assert deck_id == "my-kinnan-1"
    assert "Saved as my-kinnan-1, version 1." in page.inner_text("#app")
    assert "version 1" in page.inner_text("h1")
    assert "My Kinnan version 1" in page.inner_text("#bar-deck") or page.wait_for_function(
        "document.querySelector('#bar-deck') && document.querySelector('#bar-deck').innerText.includes('My Kinnan version 1')"
    )
    page.click("#edit-link")
    page.wait_for_selector("#working-deck")


def test_adding_and_removing_a_card_shows_the_warning_and_saves_new_versions(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    add_card(page, "counter", "Counterspell")
    assert page.locator("#unsaved-mark").is_visible()
    assert "7 cards; a Commander deck has 100." in page.inner_text("#edit-warnings")
    page.fill("#search", "Swords to Plowshares")
    page.click("#add-typed")
    page.wait_for_selector("#working-deck >> text=Swords to Plowshares")
    warnings = page.inner_text("#edit-warnings")
    assert "Swords to Plowshares" in warnings and "8 cards; a Commander deck has 100." in warnings, "off-colour and total, live"
    page.locator("#working-deck tr", has_text="Swords to Plowshares").locator("button.remove").click()
    page.wait_for_selector("#working-deck tr:has-text('Swords to Plowshares')", state="detached")
    page.fill("#note", "more blue")
    page.click("#save-version")
    page.wait_for_selector("#unsaved-mark", state="detached")
    page.wait_for_selector("text=Saved version 2")
    assert "Counterspell" in page.inner_text("#sec-cards")
    open_edit(page, deck_id)
    page.locator("#working-deck tr", has_text="Mana Vault").locator("button.remove").click()
    page.wait_for_selector("#working-deck tr:has-text('Mana Vault')", state="detached")
    page.fill("#note", "cut the vault")
    page.click("#save-version")
    page.wait_for_selector("text=Saved version 3")
    open_edit(page, deck_id)
    versions = page.inner_text("#versions")
    assert "Version 3" in versions and "cut the vault" in versions and "− Mana Vault" in versions
    assert "+ Counterspell" in versions and "more blue" in versions


def test_swap_and_quantity_edit(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    page.locator("#working-deck tr", has_text="Mana Vault").get_by_role("button", name="Swap Mana Vault for another card").click()
    page.fill("#search", "sol")
    page.wait_for_selector("#hits .add-hit")
    page.fill("#search", "brain")
    page.click("#add-typed")
    page.wait_for_selector("#working-deck tr:has-text('brain')")
    assert page.locator("#working-deck tr:has-text('Mana Vault')").count() == 0
    qty = page.locator("#working-deck tr", has_text="Forest").locator("input.qty")
    qty.fill("3")
    qty.press("Tab")
    page.wait_for_function("[...document.querySelectorAll('#working-deck tr')].some(r => r.innerText.includes('Forest') && r.querySelector('input.qty').value === '3')")


def test_search_shows_the_field_play_rate_and_prefix_matches_first(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    # Card images may still be loading from the deck screen; let the request stream go quiet so the
    # assertion below sees exactly what the search itself asks for.
    quiet, previous = 0, len(page.requests)
    for _ in range(20):
        page.wait_for_timeout(500)
        if len(page.requests) == previous:
            quiet += 1
            if quiet >= 2:
                break
        else:
            quiet, previous = 0, len(page.requests)
    before = len(page.requests)  # the search itself must ask no card site
    page.fill("#search", "sol")
    page.wait_for_selector("#hits li")
    first = page.locator("#hits li").first.inner_text()
    assert first.startswith("Add Sol Ring")
    assert re.search(r"\d+\.\d% of this commander's decks \(counted\)", first)
    late = [url for method, url in page.requests[before:]
            if "scryfall" in url and not url.rsplit("?", 1)[0].endswith((".jpg", ".png", ".webp"))]
    assert not late, f"the search contacted a card site: {late[:2]}"


def test_revert_to_an_earlier_version_is_a_new_version(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    page.locator("#working-deck tr", has_text="Mana Vault").locator("button.remove").click()
    page.wait_for_selector("#working-deck tr:has-text('Mana Vault')", state="detached")
    page.fill("#note", "cut the vault")
    page.click("#save-version")
    page.wait_for_selector("text=Saved version 2")
    open_edit(page, deck_id)
    page.locator("#versions tr", has_text="Version 1").locator("button.revert").click()
    page.wait_for_selector("text=Returned to version 1 as new version 3.")
    versions = page.inner_text("#versions")
    assert "Version 3" in versions and "returns to version 1" in versions
    assert page.locator("#working-deck tr", has_text="Mana Vault").count() == 1


def test_an_old_version_opens_read_only_without_edit_controls(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    page.locator("#working-deck tr", has_text="Sol Ring").locator("button.remove").click()
    page.wait_for_selector("#working-deck tr:has-text('Sol Ring')", state="detached")
    page.fill("#note", "no ring")
    page.click("#save-version")
    page.wait_for_selector("text=Saved version 2")
    page.goto(f"{page.base}/#/deck/{deck_id}?version=1")
    page.wait_for_selector("#readonly-mark")
    assert "read-only: version 1 of 2" in page.inner_text("#readonly-mark")
    assert page.locator("#edit-link").count() == 0 and page.locator("#rename").count() == 0
    assert "Sol Ring" in page.inner_text("#sec-cards")


def test_unsaved_changes_survive_a_reload_until_saved_or_discarded(page):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    add_card(page, "counter", "Counterspell")
    page.reload()
    page.wait_for_selector("#working-deck")
    assert page.locator("#unsaved-mark").is_visible()
    assert page.locator("#working-deck tr", has_text="Counterspell").count() == 1
    page.goto(f"{page.base}/#/deck/{deck_id}")
    page.wait_for_selector("#unsaved-mark")
    assert "You have unsaved edits" in page.inner_text("#app")
    open_edit(page, deck_id)
    assert page.locator("#versions button.revert").count() == 0 or page.locator("#versions button.revert:not([disabled])").count() == 0
    page.click("#discard")
    page.wait_for_selector("#working-deck")
    assert page.locator("#unsaved-mark").count() == 0
    assert page.locator("#working-deck tr", has_text="Counterspell").count() == 0
    page.reload()
    page.wait_for_selector("#working-deck")
    assert page.locator("#unsaved-mark").count() == 0


def test_saving_on_a_stale_base_version_is_refused_with_the_reason(page, running):
    deck_id = save_deck(page)
    open_edit(page, deck_id)
    add_card(page, "counter", "Counterspell")
    running.workspace.edit(deck_id, {"kind": "remove", "name": "Sol Ring"}, base_version=1)
    page.fill("#note", "late")
    page.click("#save-version")
    page.wait_for_selector("#edit-message .error")
    assert "has changed since version 1" in page.inner_text("#edit-message")
    assert page.locator("#unsaved-mark").is_visible(), "the draft is kept"


def test_one_suggestion_is_applied_and_another_dismissed(page, running):
    deck_id = save_deck(page)
    store = running.workspace.suggestions
    store.create(deck_id, 1, "Mana Vault", "Counterspell", reason="blue is better", author="builder")
    store.create(deck_id, 1, "Sol Ring", "Brainstorm", reason="draw more", author="judge")
    page.goto(f"{page.base}/#/suggestions/{deck_id}")
    page.wait_for_selector("#suggestion-s0001")
    first = page.inner_text("#suggestion-s0001")
    assert "Mana Vault → Counterspell" in first and "blue is better" in first and "builder" in first
    assert "made against version 1" in first
    page.locator("#suggestion-s0002 input").fill("keep the ring")
    page.locator("#suggestion-s0002 button.dismiss").click()
    page.wait_for_selector("#suggestion-s0002 >> text=Dismissed: keep the ring")
    page.locator("#suggestion-s0001 button.apply").click()
    page.wait_for_selector("text=Applied s0001 as version 2.")
    assert "Counterspell" in page.inner_text("#sec-cards") and "version 2" in page.inner_text("h1")
    open_edit(page, deck_id)
    versions = page.inner_text("#versions")
    assert "applies suggestion s0001" in versions and "Version 3" not in versions
    page.goto(f"{page.base}/#/suggestions/{deck_id}")
    page.wait_for_selector("#suggestion-s0001")
    assert "Applied as version 2" in page.inner_text("#suggestion-s0001")
    assert page.locator("#suggestion-s0001 button.apply").count() == 0


def test_a_stale_suggestion_shows_its_reason(page, running):
    deck_id = save_deck(page)
    running.workspace.suggestions.create(deck_id, 1, "Mana Vault", "Counterspell", reason="blue", author="builder")
    running.workspace.edit(deck_id, {"kind": "remove", "name": "Mana Vault"}, base_version=1)
    page.goto(f"{page.base}/#/suggestions/{deck_id}")
    page.wait_for_selector("#suggestion-s0001")
    page.locator("#suggestion-s0001 button.apply").click()
    page.wait_for_selector("#app .error")
    page.wait_for_selector("#suggestion-s0001 >> text=No longer applies")
    assert "Mana Vault" in page.inner_text("#suggestion-s0001")


def test_the_package_screen_matches_the_report_script_for_the_same_filter(page, running, capsys):
    from scripts import package_analysis

    page.goto(f"{page.base}/#/package")
    page.wait_for_selector("#package-form")
    page.fill("#p-commander", KINNAN)
    page.fill("#p-include", "Sol Ring")
    page.click("text=Analyse the package")
    page.wait_for_selector("#package-result table")
    assert package_analysis.main(["--commander", KINNAN, "--include", "Sol Ring", "--json", "--data", str(running.data_dir)]) == 0
    report = json.loads(capsys.readouterr().out)
    pack = report["package"]
    text = page.inner_text("#package-result")
    assert f"{pack['matching_decks']} of {pack['field_decks']}" in text
    assert f"{pack['share']['value'] * 100:.1f}%" in text
    win = report["matching_versus_rest"]["win_rate"]
    assert f"{win['matching']['value'] * 100:.1f}%" in text
    assert f"{win['field_average']['value'] * 100:.1f}%" in text
    assert "Includes: Sol Ring" in page.inner_text("#package-filter")
    assert page.locator("#package-result svg").count() == 1, "the trend chart"
    assert "The same numbers as a table" in text


def test_the_package_of_a_saved_deck_defaults_to_its_non_basic_cards(page):
    deck_id = save_deck(page)
    page.goto(f"{page.base}/#/package?deck={deck_id}")
    page.wait_for_selector("#package-result table")
    assert "Includes: Mana Vault, Sol Ring" in page.inner_text("#package-filter")
    assert "the deck's non-basic cards" in page.inner_text("#package-filter")


def test_a_package_that_cannot_be_analysed_says_why(page):
    page.goto(f"{page.base}/#/package?commander={KINNAN}")
    page.wait_for_selector("#package-result .error")
    assert "name at least one include or exclude card" in page.inner_text("#package-result")


def test_the_threat_screen_reads_a_pod_in_tabs(page):
    page.goto(f"{page.base}/#/threat")
    page.wait_for_selector("#threat-form")
    page.fill("#t-c1", KINNAN)
    page.fill("#t-c2", PAIR_LABEL)
    page.click("text=Analyse the pod")
    page.wait_for_selector("#tabpanel-0 table")
    tabs = page.locator("[role=tab]")
    assert [t.inner_text() for t in tabs.all()] == [KINNAN, PAIR_LABEL, "Shared combos"]
    panel = page.inner_text("#tabpanel-0")
    assert "Meta share" in panel and "This commander's complete lists" in panel and "Complete lists in the window" in panel
    assert "Share of complete lists" not in panel
    assert page.locator("#tabpanel-1").is_hidden()
    page.locator("#tab-0").focus()
    page.keyboard.press("ArrowRight")
    assert page.locator("#tabpanel-1").is_visible() and page.locator("#tabpanel-0").is_hidden()
    assert PAIR_LABEL in page.inner_text("#tabpanel-1")
    assert re.search(r"\d+ decks \(counted\)|\d+\s+counted", page.inner_text("#bar") + page.inner_text("#tabpanel-1"))


def test_a_pod_of_five_is_refused_on_the_page(page):
    page.goto(f"{page.base}/#/threat?c=A&c=B&c=C&c=D&c=E")
    page.wait_for_selector("#threat-result .error")
    assert "at most 4" in page.inner_text("#threat-result")


def test_two_decks_are_compared_and_the_second_becomes_an_editable_copy(page):
    deck_id = save_deck(page)
    page.goto(f"{page.base}/#/compare")
    page.wait_for_selector("#compare-form")
    page.select_option("#c-first", deck_id)
    page.fill("#c-second-text", KINNAN_TEXT_2)
    page.get_by_role("button", name="Compare").click()
    page.wait_for_selector("#compare-result .copy-form")
    text = page.inner_text("#compare-result")
    assert "Only in the first deck (1)" in text and "Mana Vault" in text and "Counterspell" in text
    assert "Comparison view: nothing here can be edited." in text
    assert page.locator("#compare-result button.remove, #compare-result input.qty, #compare-result #edit-link").count() == 0
    page.locator(".copy-form").nth(1).locator("input").fill("Second copy")
    page.locator(".copy-form").nth(1).get_by_role("button", name="Make an editable copy").click()
    page.wait_for_selector("#edit-link")
    assert "Saved an editable copy as second-copy-2, version 1." in page.inner_text("#app")
    page.click("#edit-link")
    page.wait_for_selector("#working-deck")
    assert page.locator("#working-deck tr", has_text="Counterspell").count() == 1


def test_comparing_needs_two_decks(page):
    page.goto(f"{page.base}/#/compare")
    page.wait_for_selector("#compare-form")
    page.get_by_role("button", name="Compare").click()
    assert "Choose two decks" in page.inner_text("#app")


def test_a_deck_can_be_renamed_and_deleted_only_after_typing_its_id(page):
    deck_id = save_deck(page)
    page.locator("summary", has_text="Rename or delete").click()
    page.fill("#rename", "Kinnan brew")
    page.get_by_role("button", name="Rename").click()
    page.wait_for_selector("h1:has-text('Kinnan brew')")
    page.locator("summary", has_text="Rename or delete").click()
    page.fill("#confirm-delete", "wrong-id")
    page.click("text=Delete this deck and its history")
    page.wait_for_selector("details .error")
    assert "type its id again" in page.inner_text("details .error")
    page.fill("#confirm-delete", deck_id)
    page.click("text=Delete this deck and its history")
    page.wait_for_selector(f"text=Deleted {deck_id}.")
    assert "No saved decks yet" in page.inner_text("#saved")
