"""PR 8: #/pulse defaults to the commander timeline and stays usable with zero decks."""
import re

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.pulse.store import PulseStore
from cedh_brain.pulse.watchlist import Watchlist, save_watchlist, watchlist_path
from tests.workspace_support import KINNAN, KINNAN_TEXT

ROGSI = "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept"
UNIX_TS = re.compile(r"\b\d{10}\b")


def _rogsi_deck() -> Deck:
    commanders = (
        CardEntry("Rograkh, Son of Rohgahh", 1, "commander"),
        CardEntry("Silas Renn, Seeker Adept", 1, "commander"),
    )
    cards = (CardEntry("Sol Ring", 1, "main"), CardEntry("Island", 97, "main"))
    return Deck(commanders, cards)


def test_pulse_defaults_to_the_commander_timeline_with_zero_decks(page):
    page.goto(f"{page.base}/#/pulse")
    page.wait_for_selector("#pulse-screen")
    page.wait_for_selector("#pulse-timeline")
    text = page.inner_text("#app")
    assert "Pulse" in text
    assert "Chat off" in text or "Chat off." in text or "Chat off" in page.inner_text("#pulse-status")
    assert page.locator("#pulse-report").count() == 0
    assert page.errors == []


def test_pulse_query_matches_the_api_for_each_route(page, api):
    page.goto(f"{page.base}/#/pulse")
    page.wait_for_selector("#pulse-query")
    status, timeline = api.get("/api/pulse")
    assert status == 200
    samples = [
        ("How often did Kinnan run Basalt Monolith last month?", "sql"),
        ("Where did people test cutting Dynamo?", "text"),
        ("Compare Kinnan with the field", "compare"),
        ("Which variants lose a line if Basalt Monolith is cut, and why?", "multihop"),
    ]
    for question, route in samples:
        page.fill("#pulse-question", question)
        page.select_option("#pulse-mode", route)
        page.click("#pulse-ask")
        page.wait_for_selector("#pulse-answer-text")
        ui_answer = page.inner_text("#pulse-answer-text")
        ui_route = page.inner_text("#pulse-route")
        status, payload = api.post(
            "/api/pulse/query",
            {"question": question, "watch": page.input_value("#pulse-commander"), "mode": route, "as_of": timeline["as_of"]},
        )
        assert status == 200
        assert payload["route"] == route
        assert route in ui_route
        assert payload["answer"] == ui_answer
    assert page.errors == []


def test_optional_saved_deck_report_and_pause_leaves_deck_tools(page, api):
    status, created = api.post("/api/decks", {"source": KINNAN_TEXT, "name": "Pulse list"})
    assert status == 201
    deck_id = created["deck_id"]
    page.goto(f"{page.base}/#/pulse?deck={deck_id}")
    page.wait_for_selector("#pulse-screen")
    page.select_option("#pulse-deck", deck_id)
    page.wait_for_selector("#pulse-report")
    report = page.inner_text("#pulse-report")
    assert "Standard inclusions missing" in report
    assert "Unusual slots" in report
    assert "Package fit" in report
    assert "New threats" in report
    assert "Lines gained" in report
    assert "Reversible tests" in report
    page.click("#pulse-pause")
    page.wait_for_selector("#pulse-paused")
    page.goto(f"{page.base}/#/")
    page.wait_for_selector("#load-form")
    page.fill("#source", KINNAN_TEXT)
    page.click("text=Show statistics")
    page.wait_for_selector("#save-form")
    assert page.errors == []


def test_open_pulse_view_refreshes_when_the_local_revision_changes(page, running):
    page.goto(f"{page.base}/#/pulse")
    page.wait_for_selector("#pulse-status")
    before = page.locator("#pulse-status").get_attribute("data-revision")
    store = PulseStore(running.data_dir)
    store.set_current_revision("rev-pulse-ui")
    store.close()
    page.wait_for_function(
        "() => document.querySelector('#pulse-status') && (document.querySelector('#pulse-status').dataset.revision || '').includes('rev-pulse-ui')"
    )
    after = page.locator("#pulse-status").get_attribute("data-revision")
    status = page.inner_text("#pulse-status")
    assert after != before
    assert "rev-pulse-ui" in (after or "")
    assert "Revision" not in status
    assert "rev-pulse-ui" not in status
    assert UNIX_TS.search(status) is None
    assert page.errors == []


def test_pulse_status_and_query_answers_use_readable_dates(page, api):
    page.goto(f"{page.base}/#/pulse")
    page.wait_for_selector("#pulse-status")
    status = page.inner_text("#pulse-status")
    assert UNIX_TS.search(status) is None
    assert "Revision" not in status
    assert re.search(r"As of \d{4}-\d{2}-\d{2}", status)
    page.fill("#pulse-question", "How often did Kinnan run Basalt Monolith last month?")
    page.click("#pulse-ask")
    page.wait_for_selector("#pulse-answer-text")
    answer = page.inner_text("#pulse-answer-text")
    assert UNIX_TS.search(answer) is None
    assert re.search(r"\d{4}-\d{2}-\d{2}", answer)
    assert page.errors == []


def test_saved_deck_switches_commander_and_labels_the_report(page, running):
    watches = Watchlist()
    watches.add(KINNAN)
    watches.add(ROGSI)
    save_watchlist(watches, watchlist_path(running.data_dir))
    first = running.workspace.decks.create(ROGSI, _rogsi_deck())
    second = running.workspace.decks.create(ROGSI, _rogsi_deck())
    page.goto(f"{page.base}/#/pulse?commander={KINNAN}")
    page.wait_for_selector("#pulse-deck")
    options = page.locator("#pulse-deck option").all_inner_texts()
    twins = [text for text in options if ROGSI in text]
    assert len(twins) == 2
    assert twins[0] != twins[1]
    assert all(text.count(ROGSI) == 1 for text in twins)
    assert all("v1" in text or first.deck_id in text or second.deck_id in text for text in twins)
    page.select_option("#pulse-deck", first.deck_id)
    page.wait_for_selector("#pulse-report")
    assert page.input_value("#pulse-commander") == ROGSI
    report = page.inner_text("#pulse-report")
    assert ROGSI in report
    assert first.deck_id in page.locator("#pulse-deck").input_value() or ROGSI in report
    assert "Saved-deck report" in report
    assert "v1" in report
    fit = page.inner_text("#pulse-package-fit")
    assert fit == "n/a" or fit.endswith("%")
    assert "0." not in fit
    page.fill("#pulse-question", "Compare my deck with the field")
    page.click("#pulse-ask")
    page.wait_for_selector("#pulse-answer-text")
    answer = page.inner_text("#pulse-answer-text")
    assert ROGSI in answer
    assert "Kinnan, Bonder Prodigy" not in answer
    assert "core card(s)" not in answer
    assert page.errors == []


def test_desktop_nav_keeps_pulse_on_the_same_row(page):
    for width in (1280, 1920):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"{page.base}/#/pulse")
        page.wait_for_selector("#nav a")
        boxes = [page.locator("#nav a").nth(index).bounding_box() for index in range(8)]
        assert all(box is not None for box in boxes)
        tops = [box["y"] for box in boxes]
        assert max(tops) - min(tops) <= 2, f"nav wrapped at {width}px: {tops}"
        labels = page.locator("#nav a").all_inner_texts()
        assert labels == ["Decks", "Meta", "Package", "Threats", "Compare", "Draft", "Replay", "Pulse"]
    assert page.errors == []
