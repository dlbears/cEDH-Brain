"""PR 8: #/pulse defaults to the commander timeline and stays usable with zero decks."""
from cedh_brain.pulse.store import PulseStore
from tests.workspace_support import KINNAN_TEXT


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
    before = page.inner_text("#pulse-status")
    store = PulseStore(running.data_dir)
    store.set_current_revision("rev-pulse-ui")
    store.close()
    page.wait_for_function("() => document.querySelector('#pulse-status') && document.querySelector('#pulse-status').innerText.includes('rev-pulse-ui')")
    after = page.inner_text("#pulse-status")
    assert after != before
    assert "rev-pulse-ui" in after
    assert page.errors == []
