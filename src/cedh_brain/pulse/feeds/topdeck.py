"""Authorized TopDeck v2 discovery and TID fetches for Pulse."""

from __future__ import annotations

import json
import urllib.error
from typing import Iterable

from cedh_brain.fetch import USER_AGENT
from cedh_brain.pulse.clock import Clock, SystemClock
from cedh_brain.pulse.feeds.base import AccessDenied, AdapterInactive, HttpResponse, RateLimited, Transport
from cedh_brain.pulse.models import PulseEvent
from cedh_brain.pulse.normalize import excluded_event, from_topdeck
from cedh_brain.pulse.retry import retry_after_seconds, seconds_until_utc_midnight
from cedh_brain.pulse.schedule import MIN_PARTICIPANTS, SEARCH_GAP_SECONDS
from cedh_brain.sources.topdeck import GAME, TOURNAMENTS_URL

DISCOVERY_COLUMNS = ("name", "id", "wins", "draws", "losses")
DETAIL_COLUMNS = ("name", "id", "decklist", "wins", "draws", "losses")
TID_BATCH = 20
DAILY_DOCUMENT_CAP = 1_000_000


class TopDeckAdapter:
    key = "topdeck"

    def __init__(
        self,
        api_key: str | None,
        transport: Transport,
        clock: Clock | None = None,
        *,
        min_players: int = MIN_PARTICIPANTS,
        document_cap: int = DAILY_DOCUMENT_CAP,
    ) -> None:
        self.api_key = (api_key or "").strip() or None
        self.transport = transport
        self.clock = clock if clock is not None else SystemClock()
        self.min_players = min_players
        self.document_cap = document_cap
        self.documents_read = 0
        self.requests = 0
        self._last_request_at: int | None = None
        self.denied = False

    def active(self) -> bool:
        return bool(self.api_key) and not self.denied

    def discover(self, start: int, end: int) -> list[dict]:
        body = {
            "game": GAME,
            "format": "EDH",
            "participantMin": self.min_players,
            "start": int(start),
            "end": int(end),
            "columns": list(DISCOVERY_COLUMNS),
        }
        rows = self._post(body)
        kept = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            if excluded_event(item):
                continue
            kept.append(item)
        return kept

    def fetch_tids(self, tids: Iterable[str]) -> list[PulseEvent]:
        unique = [tid for tid in dict.fromkeys(tids) if tid]
        events: list[PulseEvent] = []
        for index in range(0, len(unique), TID_BATCH):
            batch = unique[index : index + TID_BATCH]
            rows = self._post(
                {
                    "TID": batch if len(batch) > 1 else batch[0],
                    "columns": list(DETAIL_COLUMNS),
                    "rounds": ["round", "tables"],
                    "tables": ["table", "players", "winner", "status"],
                    "players": ["name", "id"],
                }
            )
            for item in rows:
                if not isinstance(item, dict):
                    continue
                event = from_topdeck(item, item.get("rounds") or [], min_players=self.min_players)
                if event is not None:
                    events.append(event)
        return events

    def _pace(self) -> None:
        now = self.clock.now()
        if self._last_request_at is not None:
            wait = SEARCH_GAP_SECONDS - (now - self._last_request_at)
            if wait > 0:
                self.clock.sleep(wait)
        self._last_request_at = self.clock.now()

    def _post(self, body: dict) -> list[dict]:
        if not self.api_key:
            raise AdapterInactive("TopDeck key is not available")
        if self.denied:
            raise AccessDenied("TopDeck access was denied")
        if self.documents_read >= self.document_cap:
            raise RateLimited(seconds_until_utc_midnight(self.clock.now()), "daily document cap reached")
        self._pace()
        headers = {
            "Authorization": self.api_key,
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }
        payload = json.dumps(body).encode()
        self.requests += 1
        try:
            response = self.transport(TOURNAMENTS_URL, headers, payload)
        except urllib.error.HTTPError as error:
            response = HttpResponse(error.code, error.read() if hasattr(error, "read") else b"", error.headers or {})
        if response.status in {401, 403}:
            self.denied = True
            raise AccessDenied(f"TopDeck denied the request (HTTP {response.status})")
        if response.status == 429:
            delay = retry_after_seconds(response.headers, self.clock.now(), SEARCH_GAP_SECONDS)
            if delay <= SEARCH_GAP_SECONDS and not _has_retry_after(response.headers):
                delay = seconds_until_utc_midnight(self.clock.now())
            raise RateLimited(delay, "TopDeck returned HTTP 429")
        if response.status != 200:
            raise AdapterInactive(f"TopDeck returned HTTP {response.status}")
        try:
            data = json.loads(response.body)
        except json.JSONDecodeError as error:
            raise AdapterInactive("TopDeck returned invalid JSON") from error
        if not isinstance(data, list):
            raise AdapterInactive("TopDeck returned something other than a list of tournaments")
        self.documents_read += _document_count(data)
        return data


def _has_retry_after(headers) -> bool:
    if headers is None:
        return False
    if hasattr(headers, "get"):
        return bool(headers.get("Retry-After") or headers.get("retry-after"))
    return False


def _document_count(rows: list) -> int:
    count = 0
    for item in rows:
        if not isinstance(item, dict):
            continue
        standings = item.get("standings") or []
        count += len(standings) if isinstance(standings, list) else 1
        count += 1
    return count
