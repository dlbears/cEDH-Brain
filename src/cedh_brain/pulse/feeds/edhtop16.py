"""Reconcile authorized EDHTop16 records for known tournament IDs.

Discovery stays off unless a catalog read has already succeeded. The adapter
does not extract tokens, hunt query IDs, crawl HTML or bypass challenges.
"""

from __future__ import annotations

import json
from typing import Callable, Iterable

from cedh_brain.fetch import USER_AGENT
from cedh_brain.pulse.feeds.base import AccessDenied, AdapterInactive, HttpResponse, RateLimited, Transport
from cedh_brain.pulse.models import PulseEvent
from cedh_brain.pulse.normalize import from_edhtop16
from cedh_brain.pulse.retry import retry_after_seconds
from cedh_brain.pulse.schedule import MIN_PARTICIPANTS
from cedh_brain.tournaments.edh_api import DECK_QUERY, GRAPHQL, STANDINGS_QUERY
from cedh_brain.tournaments.parse import ORIGIN

INVALID_QUERY_MARKERS = (
    "persistedquerynotfound",
    "persisted query not found",
    "unknown persisted",
    "invalid persisted",
    "query not found",
)

CatalogPage = Callable[[str | None], dict]


class EdhTop16Adapter:
    key = "edhtop16"

    def __init__(
        self,
        token: str | None,
        transport: Transport,
        *,
        min_players: int = MIN_PARTICIPANTS,
        catalog: CatalogPage | None = None,
        allow_anonymous: bool = False,
    ) -> None:
        self.token = (token or "").strip() or None
        self.transport = transport
        self.min_players = min_players
        self.catalog = catalog
        self.allow_anonymous = allow_anonymous
        self.denied = False
        self.invalid_query = False
        self.validated = False
        self.discovery_supported = False
        self.requests = 0

    def active(self) -> bool:
        if self.denied or self.invalid_query:
            return False
        return bool(self.token) or self.allow_anonymous

    def validate(self, known_tid: str) -> PulseEvent | None:
        event = self.standings(known_tid)
        self.validated = True
        if self.catalog is not None:
            page = self.catalog(None)
            if isinstance(page, dict) and page.get("ok"):
                self.discovery_supported = True
        return event

    def discover(self) -> list[str]:
        if not self.discovery_supported or self.catalog is None:
            return []
        found: list[str] = []
        cursor = None
        while True:
            page = self.catalog(cursor)
            if not isinstance(page, dict) or not page.get("ok"):
                self.discovery_supported = False
                break
            for tid in page.get("tids") or []:
                if tid:
                    found.append(str(tid))
            if not page.get("has_next"):
                break
            cursor = page.get("cursor")
            if not cursor:
                break
        return found

    def reconcile(self, tids: Iterable[str]) -> list[PulseEvent]:
        events = []
        for tid in dict.fromkeys(tids):
            event = self.standings(tid)
            if event is not None:
                events.append(event)
        return events

    def standings(self, tid: str) -> PulseEvent | None:
        payload = self._query(STANDINGS_QUERY, {"tid": tid}, f"{ORIGIN}/tournament/{tid}")
        return from_edhtop16(payload, tid=tid, min_players=self.min_players)

    def deck_cards(self, tid: str, profile: str) -> list[tuple[str, int]]:
        payload = self._query(
            DECK_QUERY,
            {"tid": tid, "profile": profile},
            f"{ORIGIN}/tournament/{tid}/decklist/{profile}",
        )
        entry = (payload.get("data") or {}).get("tournamentEntry") if isinstance(payload, dict) else None
        items = entry.get("decklistItems") if isinstance(entry, dict) else None
        cards = []
        if not isinstance(items, list):
            return cards
        for item in items:
            if not isinstance(item, dict):
                continue
            card = item.get("card") if isinstance(item.get("card"), dict) else {}
            name = card.get("name")
            count = item.get("count")
            if isinstance(name, str) and name:
                cards.append((name, int(count) if isinstance(count, int) and count > 0 else 1))
        return cards

    def _query(self, query_id: str, variables: dict, referer: str) -> dict:
        if not self.active():
            raise AdapterInactive("EDHTop16 adapter is inactive")
        payload = json.dumps({"query": None, "variables": variables, "extensions": {"pastoria-id": query_id}}).encode()
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": USER_AGENT,
            "origin": ORIGIN,
            "referer": referer,
        }
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        self.requests += 1
        response = self.transport(GRAPHQL, headers, payload)
        if not isinstance(response, HttpResponse):
            raise AdapterInactive("EDHTop16 transport returned an unexpected response")
        if _challenge(response):
            self.denied = True
            raise AccessDenied("EDHTop16 returned a challenge or denial")
        if response.status in {401, 403}:
            self.denied = True
            raise AccessDenied(f"EDHTop16 denied the request (HTTP {response.status})")
        if response.status == 429:
            delay = retry_after_seconds(response.headers, 0, 60.0)
            raise RateLimited(delay, "EDHTop16 returned HTTP 429")
        if response.status != 200:
            raise AdapterInactive(f"EDHTop16 returned HTTP {response.status}")
        try:
            parsed = json.loads(response.body)
        except json.JSONDecodeError as error:
            raise AdapterInactive("EDHTop16 returned invalid JSON") from error
        if not isinstance(parsed, dict):
            raise AdapterInactive("EDHTop16 returned a non-object payload")
        if _invalid_persisted_query(parsed):
            self.invalid_query = True
            raise AdapterInactive("EDHTop16 persisted query is invalid")
        return parsed


def _invalid_persisted_query(payload: dict) -> bool:
    errors = payload.get("errors")
    if not isinstance(errors, list):
        return False
    blob = json.dumps(errors).lower()
    return any(marker in blob for marker in INVALID_QUERY_MARKERS)


def _challenge(response: HttpResponse) -> bool:
    text = response.body[:200].decode("utf-8", "replace").lower()
    return "attention required" in text or "cf-challenge" in text or "cloudflare" in text
