"""The EDHTop16 GraphQL API for tournaments the HTML crawl did not store.

The token is an ``Authorization: Bearer`` value. It is read from the environment and is never
put in an error, a log line, or a database row.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Callable

from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.parse import ORIGIN, commander_tuple, decklist_url, parse_tournament_page, tournament_page_url
from cedh_brain.tournaments.scrape import SOURCE, Blocked, FetchFailed, _cards, challenge_note

GRAPHQL = f"{ORIGIN}/api/graphql"
STANDINGS_QUERY = "322251efd680b7e40862267b0e00aab6"
DECK_QUERY = "736c6c2b742a00ec57da2b4f5ddabb76"
TOKEN_ENV = "EDHTOP16_API_TOKEN"

Opener = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]


def token_from_env(environ: dict[str, str] | None = None) -> str:
    """The bearer token, or an error that does not include a value."""
    env = os.environ if environ is None else environ
    token = env.get(TOKEN_ENV, "").strip()
    if not token:
        raise ValueError(f"{TOKEN_ENV} is not set")
    return token


def entries_from_standings(payload: dict) -> list[dict]:
    """Standings rows for ``save_tournament``. A TopDeck deck link is not an EDHTop16 decklist."""
    tournament = (payload.get("data") or {}).get("tournament") if isinstance(payload, dict) else None
    raw_entries = tournament.get("entries") if isinstance(tournament, dict) else None
    if not isinstance(raw_entries, list):
        return []
    rows = []
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            continue
        player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
        commander = raw.get("commander") if isinstance(raw.get("commander"), dict) else {}
        player_id = player.get("id") or raw.get("id") or f"entry-{index}"
        link = raw.get("decklistUrl")
        if not isinstance(link, str) or not link:
            other = raw.get("decklist")
            link = other if isinstance(other, str) and "edhtop16.com" in other else None
        rows.append(
            {
                "player_id": str(player_id),
                "player": player.get("name") if isinstance(player.get("name"), str) else "",
                "standing": _int(raw.get("standing")),
                "wins": _int(raw.get("wins")),
                "draws": _int(raw.get("draws")),
                "losses": _int(raw.get("losses")),
                "commanders": commander_tuple(commander.get("name")),
                "decklist_url": decklist_url({"decklistUrl": link}) if link else None,
            }
        )
    return rows


def cards_from_deck(payload: dict) -> list[tuple[str, str | None, int]]:
    """Card rows ``(name, scryfall id or None, count)`` from one decklist response."""
    entry = (payload.get("data") or {}).get("tournamentEntry") if isinstance(payload, dict) else None
    items = entry.get("decklistItems") if isinstance(entry, dict) else None
    if not isinstance(items, list):
        return []
    cards = []
    for item in items:
        if not isinstance(item, dict):
            continue
        card = item.get("card") if isinstance(item.get("card"), dict) else {}
        name = card.get("name")
        if not isinstance(name, str) or not name:
            continue
        count = _int(item.get("count")) or 1
        scryfall = card.get("id")
        cards.append((name, scryfall if isinstance(scryfall, str) else None, count))
    return cards


def profile_of(decklist: str) -> str | None:
    """The deck id at the end of an EDHTop16 decklist path."""
    parts = [part for part in decklist.split("/") if part]
    if len(parts) < 2 or parts[-2] != "decklist":
        return None
    return parts[-1]


class EdhApi:
    """Persisted EDHTop16 queries. A 403, 429, or Cloudflare challenge stops the caller."""

    def __init__(self, token: str, opener: Opener | None = None) -> None:
        self._token = token
        self._opener = opener or _urlopen

    def standings(self, tid: str) -> dict:
        return self._query(STANDINGS_QUERY, {"tid": tid}, f"{ORIGIN}/tournament/{tid}")

    def deck(self, tid: str, profile: str) -> dict:
        return self._query(DECK_QUERY, {"tid": tid, "profile": profile}, f"{ORIGIN}/tournament/{tid}/decklist/{profile}")

    def _query(self, query_id: str, variables: dict, referer: str) -> dict:
        payload = json.dumps({"query": None, "variables": variables, "extensions": {"pastoria-id": query_id}}).encode()
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "authorization": f"Bearer {self._token}",
            "user-agent": "cedh-brain/0.1 (local personal deck tool)",
            "origin": ORIGIN,
            "referer": referer,
        }
        try:
            status, body = self._opener(GRAPHQL, payload, headers)
        except OSError as error:
            raise FetchFailed(referer, "request failed") from error
        note = challenge_note(status, body)
        if note is not None:
            raise Blocked(referer, status, note)
        if status != 200:
            raise FetchFailed(referer, f"HTTP {status}")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as error:
            raise FetchFailed(referer, "not json") from error
        if not isinstance(parsed, dict):
            raise FetchFailed(referer, "not json")
        return parsed


def _urlopen(url: str, payload: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def store_tournament(database: Database, api: EdhApi, tid: str, name: str, started_at: int | None, lookup) -> None:
    """Store one tournament and its EDHTop16 decklists. A stored 200 page is not requested again."""
    page_url = tournament_page_url(tid)
    entries = _standings_from_archive(lookup(page_url))
    if entries is None:
        payload = api.standings(tid)
        database.put_page(page_url, source=SOURCE, status=200, body=_dump(payload), content_type="application/json")
        entries = entries_from_standings(payload)
    if not database.has_tournament(tid):
        database.save_tournament(tid, source=SOURCE, name=name, started_at=started_at, standings=entries)
    for entry in entries:
        url = entry["decklist_url"]
        if not url or database.has_cards(tid, entry["player_id"]):
            continue
        cards = _cards_from_archive(lookup(url), url)
        if cards is None:
            profile = profile_of(url)
            if profile is None:
                continue
            payload = api.deck(tid, profile)
            database.put_page(url, source=SOURCE, status=200, body=_dump(payload), content_type="application/json")
            cards = cards_from_deck(payload)
        if cards:
            database.save_cards(tid, entry["player_id"], cards)


def _standings_from_archive(saved: tuple[int, bytes] | None) -> list[dict] | None:
    if saved is None or saved[0] != 200 or challenge_note(saved[0], saved[1]) is not None:
        return None
    body = saved[1].lstrip()
    if body.startswith(b"{") or body.startswith(b"["):
        try:
            return entries_from_standings(json.loads(saved[1]))
        except json.JSONDecodeError:
            return None
    try:
        parsed = parse_tournament_page(saved[1].decode("utf-8", "replace"))
    except ValueError:
        return None
    return [
        {
            "player_id": entry.player_id,
            "player": entry.player,
            "standing": entry.standing,
            "wins": entry.wins,
            "draws": entry.draws,
            "losses": entry.losses,
            "commanders": entry.commanders,
            "decklist_url": entry.decklist_url,
        }
        for entry in parsed
    ]


def _cards_from_archive(saved: tuple[int, bytes] | None, url: str) -> list[tuple[str, str | None, int]] | None:
    if saved is None or saved[0] != 200 or challenge_note(saved[0], saved[1]) is not None:
        return None
    body = saved[1].lstrip()
    if body.startswith(b"{") or body.startswith(b"["):
        try:
            return cards_from_deck(json.loads(saved[1]))
        except json.JSONDecodeError:
            return None
    return _cards(saved[1].decode("utf-8", "replace"), url)


def _dump(payload: dict) -> bytes:
    return json.dumps(payload).encode()


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)
