"""Shared Pulse test helpers. Nothing here contacts a network."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider, default_fake_responder
from cedh_brain.pulse.feeds.base import HttpResponse
from cedh_brain.pulse.retrieval import FixtureEncoder, SearchScope, fixture_encoder_from_payload, index_embeddings
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from cedh_brain.tournaments.edh_api import DECK_QUERY, STANDINGS_QUERY

KINNAN = ("Kinnan, Bonder Prodigy",)
ROGSI = ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept")
BLUE_FARM = ("Kraum, Ludevic's Opus", "Tymna the Weaver")

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "typed-messages.json"
AS_OF = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)


def standing(player, commanders, cards, *, wins=2, draws=0, losses=1, player_id=None):
    packed = tuple((name, None, count) for name, count in cards)
    return Standing(player, player_id or player, wins, draws, losses, tuple(commanders), packed, 1)


def complete_cards(*names):
    """A 99-card main deck for a one-commander list: named cards once, Forests fill the rest."""
    cards = [(name, 1) for name in names]
    need = 99 - sum(count for _, count in cards)
    return tuple(cards + [("Forest", max(need, 0))])


def tournament(tid, started_at, standings, *, name=None, size=None):
    rows = tuple(standings)
    if size is not None and len(rows) < size:
        filler = [
            standing(f"fill-{tid}-{i}", ("Filler Commander",), complete_cards("Sol Ring"), player_id=f"fill-{tid}-{i}")
            for i in range(size - len(rows))
        ]
        rows = rows + tuple(filler)
    return Tournament(tid, name or tid, started_at, 0, rows, frozenset(), True)


def snapshot_of(path: Path, tournaments) -> Snapshot:
    return Snapshot(path, tournaments)


def kinnan_deck(name_cards=None) -> Deck:
    cards = name_cards or ("Sol Ring", "Mana Vault", "Basalt Monolith")
    entries = [CardEntry(card, 1, "main") for card in cards]
    remaining = 99 - len(entries)
    entries.append(CardEntry("Forest", remaining, "main"))
    return Deck((CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),), tuple(entries))


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def open_corpus(tmp_path: Path) -> Corpus:
    return Corpus(tmp_path / "pulse.duckdb")


def primed_corpus(tmp_path: Path) -> tuple[Corpus, dict, FixtureEncoder]:
    payload = load_fixture()
    corpus = open_corpus(tmp_path)
    corpus.import_fixture(payload)
    corpus.rebuild_fts()
    encoder = fixture_encoder_from_payload(payload)
    index_embeddings(corpus, encoder)
    return corpus, payload, encoder


def owner_scope(**overrides) -> SearchScope:
    values = {"audience": "owner", "as_of": AS_OF}
    values.update(overrides)
    return SearchScope(**values)


class CountingEncoder:
    def __init__(self, inner: FixtureEncoder):
        self.inner = inner
        self.fingerprint = inner.fingerprint
        self.encoded_texts = 0
        self.calls = 0

    def wordpieces(self, text: str) -> list[str]:
        return self.inner.wordpieces(text)

    def encode(self, texts):
        self.calls += 1
        self.encoded_texts += len(texts)
        return self.inner.encode(texts)


def fake_extractor(corpus: Corpus, responder=default_fake_responder) -> tuple[Extractor, FakeGrokProvider]:
    provider = FakeGrokProvider(responder)
    return Extractor(corpus, provider), provider


def topdeck_standing(entry_id, *, wins=1, draws=0, losses=0, cards=None, commander="Kinnan, Bonder Prodigy", name="Hidden"):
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
            topdeck_standing("e1", cards=[("Sol Ring", 1), ("Forest", 99)]),
            topdeck_standing("e2", cards=[("Sol Ring", 1), ("Island", 99)], commander="Thrasios, Triton Hero"),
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
    event = {
        "name": name or f"{tid} cEDH",
        "startDate": start,
        "entries": rows,
        "TID": topdeck_tid or tid,
        "topdeckTid": topdeck_tid or tid,
    }
    return {"data": {"tournament": event}}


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
