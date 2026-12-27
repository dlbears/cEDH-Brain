"""PR 8: loopback Pulse API, same-origin settings, MCP off by default, query parity."""
import json
import re
import time

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.pulse.watchlist import Watchlist, save_watchlist, watchlist_path
from tests.test_api_safety import post, raw
from tests.workspace_support import KINNAN, KINNAN_TEXT

ROGSI = "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept"
UNIX_TS = re.compile(r"\b\d{10}\b")
BULKY_PROFILE = ("variants", "bands", "packages", "signatures", "representative", "citations")


def _rogsi_deck() -> Deck:
    commanders = (
        CardEntry("Rograkh, Son of Rohgahh", 1, "commander"),
        CardEntry("Silas Renn, Seeker Adept", 1, "commander"),
    )
    cards = (CardEntry("Sol Ring", 1, "main"), CardEntry("Island", 97, "main"))
    return Deck(commanders, cards)


def _seed_watches(running, *keys: str) -> None:
    watches = Watchlist()
    for key in keys:
        watches.add(key)
    save_watchlist(watches, watchlist_path(running.data_dir))


def test_pulse_timeline_health_and_query_work_with_zero_decks(api):
    status, timeline = api.get("/api/pulse")
    assert status == 200
    assert timeline["chat"] == "off"
    assert timeline["decks"] == []
    assert timeline["timelines"]
    assert timeline["timelines"][0]["profile"]["commander_key"]
    status, health = api.get("/api/pulse/health")
    assert status == 200
    assert health["mcp_enabled"] is False
    assert "revision" in health
    status, answer = api.post("/api/pulse/query", {"question": "How often did Kinnan run Basalt Monolith last month?", "watch": "Kinnan, Bonder Prodigy"})
    assert status == 200
    assert answer["route"] == "sql"
    assert answer["citations"]
    for question, route in (
        ("Where did people test cutting Dynamo?", "text"),
        ("Compare Kinnan with the field", "compare"),
        ("Which variants lose a line if Basalt Monolith is cut, and why?", "multihop"),
    ):
        status, payload = api.post("/api/pulse/query", {"question": question, "watch": "Kinnan, Bonder Prodigy"})
        assert status == 200
        assert payload["route"] == route
        assert "answer" in payload and "facts" in payload and "citations" in payload


def test_pulse_settings_are_same_origin_and_pause_leaves_decks_usable(api, running):
    status, _, body = post(running, "/api/pulse/settings", b'{"paused": true, "enabled": true}', origin="http://evil.example")
    assert (status, body["error"]) == (403, "forbidden")
    status, payload = api.post("/api/pulse/settings", {"enabled": True, "paused": True})
    assert status == 200
    assert payload["settings"]["paused"] is True
    status, decks = api.get("/api/decks")
    assert status == 200
    status, created = api.post("/api/decks", {"source": KINNAN_TEXT, "name": "Paused Pulse"})
    assert status == 201
    assert created["deck_id"]
    status, listing = api.get("/api/decks")
    assert listing["decks"]


def test_mcp_is_off_by_default_and_cannot_escalate_scope(api):
    status, body = api.post("/api/pulse/mcp", {"tool": "search_evidence", "arguments": {"question": "Basalt"}})
    assert status == 403
    status, enabled = api.post("/api/pulse/settings", {"mcp_enabled": True})
    assert status == 200 and enabled["settings"]["mcp_enabled"] is True
    status, denied = api.post(
        "/api/pulse/mcp",
        {"tool": "search_evidence", "arguments": {"question": "Basalt", "scope_ids": ["s3-expired"]}},
    )
    assert status == 403
    status, files = api.post("/api/pulse/mcp", {"tool": "search_evidence", "arguments": {"path": "/etc/passwd"}})
    assert status == 403
    status, ok = api.post("/api/pulse/mcp", {"tool": "commander_profile", "arguments": {"watch": "Kinnan, Bonder Prodigy"}})
    assert status == 200
    assert ok["result"]["route"] == "compare"


def test_query_rejects_raw_sql_and_caller_scope_escalation(api):
    status, body = api.post("/api/pulse/query", {"question": "SELECT * FROM message"})
    assert status == 400
    status, body = api.post("/api/pulse/query", {"question": "How often did Kinnan run Basalt last month?", "sql": "SELECT 1"})
    assert status == 400
    status, payload = api.post(
        "/api/pulse/query",
        {"question": "Where did people test cutting Dynamo?", "scope_ids": ["s3-expired"], "audience": "admin"},
    )
    assert status == 200
    assert all(item.get("scope_id") != "s3-expired" for item in payload["citations"])


def test_health_and_timeline_are_get_only(running):
    assert raw(running, "POST", "/api/pulse", headers={"Origin": running.base, "Content-Type": "application/json"}, body=b"{}")[0] == 405
    assert raw(running, "GET", "/api/pulse/settings")[0] == 405


def test_warm_pulse_timeline_is_cached_and_compact(api, running, monkeypatch):
    builds = {"n": 0}
    real = __import__("cedh_brain.pulse.service", fromlist=["build_profile"]).build_profile

    def counted(*args, **kwargs):
        builds["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr("cedh_brain.pulse.service.build_profile", counted)
    status, cold = api.get("/api/pulse")
    assert status == 200
    first_builds = builds["n"]
    assert first_builds >= 1
    started = time.perf_counter()
    status, headers, warm = raw(running, "GET", "/api/pulse")
    elapsed = time.perf_counter() - started
    assert status == 200
    assert builds["n"] == first_builds
    assert elapsed < 1
    size = int(headers.get("Content-Length") or headers.get("content-length") or len(json.dumps(warm)))
    assert size < 256_000
    for timeline in warm["timelines"]:
        for key in BULKY_PROFILE:
            assert key not in timeline["profile"]
        for report in timeline["reports"]:
            assert "neighbours" not in report
            for neighbour in report.get("neighbours") or ():
                assert "cards" not in neighbour
    created = api.post("/api/decks", {"source": KINNAN_TEXT, "name": "Cache deck"})
    assert created[0] == 201
    deck_id = created[1]["deck_id"]
    started = time.perf_counter()
    status, switched = api.get(f"/api/pulse?deck={deck_id}")
    assert status == 200
    assert time.perf_counter() - started < 1
    assert builds["n"] == first_builds
    matching = [item for item in switched["timelines"] if item["watch"]["commander_key"] == KINNAN]
    assert matching and matching[0]["reports"]
    for item in switched["timelines"]:
        if item["watch"]["commander_key"] != KINNAN:
            assert item["reports"] == []


def test_saved_deck_report_attaches_only_to_the_matching_commander(api, running):
    _seed_watches(running, KINNAN, ROGSI)
    first = running.workspace.decks.create(ROGSI, _rogsi_deck())
    second = running.workspace.decks.create(ROGSI, _rogsi_deck())
    status, payload = api.get(f"/api/pulse?deck={first.deck_id}")
    assert status == 200
    by_commander = {item["watch"]["commander_key"]: item for item in payload["timelines"]}
    assert ROGSI in by_commander and KINNAN in by_commander
    assert by_commander[ROGSI]["reports"]
    assert by_commander[ROGSI]["reports"][0]["deck_id"] == first.deck_id
    assert by_commander[ROGSI]["reports"][0]["commander_key"] == ROGSI
    assert by_commander[KINNAN]["reports"] == []
    labels = [f"{item['name']}|{item['latest_version']}|{item['id']}" for item in payload["decks"]]
    assert first.deck_id != second.deck_id
    assert len(set(labels)) == len(labels)

    status, omitted = api.post(
        "/api/pulse/query",
        {"question": "Compare my deck with the field", "deck": first.deck_id},
    )
    assert status == 200
    assert omitted["route"] == "compare"
    assert omitted["facts"][0]["commander_key"] == ROGSI
    assert omitted["report"]["commander_key"] == ROGSI
    assert ROGSI in omitted["answer"]
    assert "Kinnan, Bonder Prodigy" not in omitted["answer"]
    assert "core card(s)" not in omitted["answer"]

    status, mismatched = api.post(
        "/api/pulse/query",
        {"question": "Compare my deck with the field", "deck": first.deck_id, "watch": KINNAN},
    )
    assert status == 200
    assert mismatched["facts"][0]["commander_key"] == ROGSI
    assert mismatched["report"]["commander_key"] == ROGSI
    assert "Kinnan, Bonder Prodigy" not in mismatched["answer"]


def test_pulse_query_answers_use_calendar_days_not_unix_timestamps(api):
    status, payload = api.post(
        "/api/pulse/query",
        {"question": "How often did Kinnan run Basalt Monolith last month?", "watch": KINNAN},
    )
    assert status == 200
    assert UNIX_TS.search(payload["answer"]) is None
    assert re.search(r"\d{4}-\d{2}-\d{2}", payload["answer"])
    assert "window ending" in payload["answer"]
