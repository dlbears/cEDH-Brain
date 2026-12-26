"""Synthetic TopDeck and EDHTop16 fixtures for Pulse refresh tests. No network."""

from __future__ import annotations

import json
from pathlib import Path

from cedh_brain.pulse.feeds.base import HttpResponse
from cedh_brain.tournaments.edh_api import DECK_QUERY, STANDINGS_QUERY

FIXTURES = Path(__file__).parent / "fixtures" / "pulse"


def standing(entry_id, *, wins=1, draws=0, losses=0, cards=None, commander="Kinnan, Bonder Prodigy", name="Hidden"):
    row = {
        "name": name,
        "id": entry_id,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "email": "hidden@example.test",
        "discordId": "discord-secret",
    }
    if cards is not None:
        row["deckObj"] = {
            "Commanders": {commander: {"id": "cmd", "count": 1}},
            "Mainboard": {card: {"id": card, "count": count} for card, count in cards},
        }
        row["decklist"] = "1 Sol Ring"
        row["leader"] = commander
    return row


def topdeck_event(
    tid,
    *,
    start,
    name=None,
    standings=None,
    top_cut=0,
    rounds=None,
    league=False,
    team=False,
    fmt="EDH",
):
    payload = {
        "TID": tid,
        "tournamentName": name or f"{tid} cEDH",
        "startDate": start,
        "format": fmt,
        "game": "Magic: The Gathering",
        "topCut": top_cut,
        "standings": standings
        or [
            standing("e1", cards=[("Sol Ring", 1), ("Forest", 99)]),
            standing("e2", cards=[("Sol Ring", 1), ("Island", 99)], commander="Thrasios, Triton Hero"),
        ],
        "eventData": {"city": "Testville", "address": "1 Main"},
    }
    if league:
        payload["isLeague"] = True
    if team:
        payload["isTeamEvent"] = True
    if rounds is not None:
        payload["rounds"] = rounds
    return payload


def edh_payload(tid, *, start, entries=None, topdeck_tid=None, name=None):
    rows = entries or [
        {
            "id": "e1",
            "standing": 1,
            "wins": 1,
            "draws": 0,
            "losses": 0,
            "player": {"id": "e1", "name": "Hidden"},
            "commander": {"name": "Kinnan, Bonder Prodigy"},
            "decklistItems": [{"count": 1, "card": {"name": "Sol Ring"}}, {"count": 99, "card": {"name": "Forest"}}],
        },
        {
            "id": "e2",
            "standing": 2,
            "wins": 0,
            "draws": 0,
            "losses": 1,
            "player": {"id": "e2", "name": "Hidden"},
            "commander": {"name": "Thrasios, Triton Hero"},
            "decklistItems": [{"count": 1, "card": {"name": "Sol Ring"}}, {"count": 99, "card": {"name": "Island"}}],
        },
    ]
    tournament = {
        "name": name or f"{tid} cEDH",
        "startDate": start,
        "entries": rows,
        "TID": topdeck_tid or tid,
        "topdeckTid": topdeck_tid or tid,
    }
    return {"data": {"tournament": tournament}}


class FakeTopDeck:
    def __init__(self, events=None, *, status=200, retry_after=None, deny=False):
        self.events = {event["TID"]: event for event in (events or [])}
        self.status = status
        self.retry_after = retry_after
        self.deny = deny
        self.calls = []

    def add(self, event):
        self.events[event["TID"]] = event

    def __call__(self, url, headers, body=None):
        payload = json.loads(body or b"{}")
        self.calls.append(payload)
        if self.deny:
            return HttpResponse(403, b"denied", {})
        if self.status == 429:
            headers_out = {}
            if self.retry_after is not None:
                headers_out["Retry-After"] = str(self.retry_after)
            return HttpResponse(429, b"slow down", headers_out)
        if "TID" in payload:
            wanted = payload["TID"] if isinstance(payload["TID"], list) else [payload["TID"]]
            rows = [self.events[tid] for tid in wanted if tid in self.events]
            return HttpResponse(200, json.dumps(rows).encode(), {})
        start = payload.get("start", 0)
        end = payload.get("end", 2**31)
        rows = []
        for event in self.events.values():
            started = event.get("startDate") or 0
            if start <= started <= end:
                discovery = dict(event)
                discovery["standings"] = [
                    {key: row[key] for key in ("name", "id", "wins", "draws", "losses") if key in row}
                    for row in event.get("standings") or []
                ]
                rows.append(discovery)
        return HttpResponse(200, json.dumps(rows).encode(), {})


class FakeEdhTop16:
    def __init__(self, events=None, *, invalid_query=False, deny=False, status=200, retry_after=None):
        self.events = events or {}
        self.invalid_query = invalid_query
        self.deny = deny
        self.status = status
        self.retry_after = retry_after
        self.calls = []

    def __call__(self, url, headers, body=None):
        payload = json.loads(body or b"{}")
        self.calls.append(payload)
        if self.deny:
            return HttpResponse(403, b"Attention Required", {})
        if self.status == 429:
            headers_out = {"Retry-After": str(self.retry_after)} if self.retry_after is not None else {}
            return HttpResponse(429, b"slow", headers_out)
        if self.invalid_query:
            return HttpResponse(
                200,
                json.dumps({"errors": [{"message": "PersistedQueryNotFound"}]}).encode(),
                {},
            )
        query_id = (payload.get("extensions") or {}).get("pastoria-id")
        tid = (payload.get("variables") or {}).get("tid")
        if query_id == STANDINGS_QUERY:
            event = self.events.get(tid)
            if event is None:
                return HttpResponse(200, json.dumps({"data": {"tournament": None}}).encode(), {})
            return HttpResponse(200, json.dumps(event).encode(), {})
        if query_id == DECK_QUERY:
            return HttpResponse(200, json.dumps({"data": {"tournamentEntry": {"decklistItems": []}}}).encode(), {})
        return HttpResponse(200, json.dumps({"errors": [{"message": "unknown query"}]}).encode(), {})
