"""PR 8: loopback Pulse API, same-origin settings, MCP off by default, query parity."""
from tests.test_api_safety import post, raw
from tests.workspace_support import KINNAN_TEXT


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
