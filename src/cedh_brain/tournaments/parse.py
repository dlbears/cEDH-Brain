"""Read EDHTop16 tournament pages. The input is saved HTML or the JSON the page asked for."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from cedh_brain.snapshot import front_face

ORIGIN = "https://edhtop16.com"


@dataclass(frozen=True)
class CatalogRow:
    tid: str
    name: str
    started_at: int | None
    player_count: int | None
    winner: str | None


@dataclass(frozen=True)
class IndexPage:
    rows: tuple[CatalogRow, ...]
    end_cursor: str | None
    has_next: bool


@dataclass(frozen=True)
class ParsedEntry:
    player_id: str
    player: str
    standing: int | None
    wins: int | None
    draws: int | None
    losses: int | None
    commanders: tuple[str, ...]
    decklist_url: str | None


def _object_at(text: str, start: int) -> str | None:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_object(text: str, needle: str) -> dict | None:
    """The JSON object that starts at ``needle``, or None when the page lacks it."""
    start = text.find(needle)
    if start < 0:
        return None
    blob = _object_at(text, start)
    if blob is None:
        return None
    try:
        loaded = json.loads(blob)
    except json.JSONDecodeError:
        return None
    return loaded if isinstance(loaded, dict) else None


def _payload(text: str, needle: str) -> dict | None:
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict):
            return loaded
    return extract_object(text, needle)


def _connection(payload: dict) -> dict:
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("tournaments"), dict):
        return data["tournaments"]
    tournaments = payload.get("tournaments")
    if isinstance(tournaments, dict):
        return tournaments
    raise ValueError("EDHTop16 tournament list holds no tournaments.")


def _unix(value: object) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _winner(node: dict) -> str | None:
    entries = node.get("entries")
    if not isinstance(entries, list) or not entries:
        return None
    player = entries[0].get("player") if isinstance(entries[0], dict) else None
    name = player.get("name") if isinstance(player, dict) else None
    return name if isinstance(name, str) and name else None


def _catalog_row(node: dict) -> CatalogRow | None:
    tid = node.get("TID")
    if not isinstance(tid, str) or not tid:
        return None
    name = node.get("name")
    return CatalogRow(
        tid=tid,
        name=name if isinstance(name, str) else tid,
        started_at=_unix(node.get("tournamentDate")),
        player_count=_int(node.get("size")),
        winner=_winner(node),
    )


def parse_index_page(text: str) -> IndexPage:
    """One page of the tournament list: the rows, and whether another page follows."""
    payload = _payload(text, '{"tournaments":')
    if payload is None:
        raise ValueError("EDHTop16 tournament list holds no tournaments.")
    connection = _connection(payload)
    edges = connection.get("edges") or []
    rows = []
    for edge in edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if isinstance(node, dict):
            row = _catalog_row(node)
            if row is not None:
                rows.append(row)
    info = connection.get("pageInfo") if isinstance(connection.get("pageInfo"), dict) else {}
    cursor = info.get("endCursor")
    return IndexPage(
        rows=tuple(rows),
        end_cursor=cursor if isinstance(cursor, str) and cursor else None,
        has_next=bool(info.get("hasNextPage")),
    )


def commander_tuple(label: object) -> tuple[str, ...]:
    """``"A / B"`` is two commanders; `` // `` stays one card and only its front face is kept."""
    if not isinstance(label, str):
        return ()
    return tuple(front_face(part.strip()) for part in label.split(" / ") if part.strip())


def decklist_url(entry: dict, origin: str = ORIGIN) -> str | None:
    """The EDHTop16 decklist path. A TopDeck deck link is not one: those pages are a different site."""
    path = entry.get("decklistUrl")
    if not isinstance(path, str) or not path:
        return None
    if path.startswith("http"):
        return path if "edhtop16.com" in path else None
    return origin + (path if path.startswith("/") else "/" + path)


def _entry(raw: dict, fallback: int) -> ParsedEntry | None:
    player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
    commander = raw.get("commander") if isinstance(raw.get("commander"), dict) else {}
    player_id = player.get("id") or raw.get("id")
    if not isinstance(player_id, str) or not player_id:
        player_id = f"entry-{fallback}"
    name = player.get("name")
    return ParsedEntry(
        player_id=player_id,
        player=name if isinstance(name, str) else "",
        standing=_int(raw.get("standing")),
        wins=_int(raw.get("wins")),
        draws=_int(raw.get("draws")),
        losses=_int(raw.get("losses")),
        commanders=commander_tuple(commander.get("name")),
        decklist_url=decklist_url(raw),
    )


def parse_tournament_page(html: str) -> tuple[ParsedEntry, ...]:
    """Every standing on one tournament page. Two entries that share a player id stay distinct."""
    payload = _payload(html, '{"tournament":')
    if payload is None:
        raise ValueError("EDHTop16 tournament page holds no standings.")
    tournament = payload.get("tournament")
    if not isinstance(tournament, dict):
        data = payload.get("data")
        tournament = data.get("tournament") if isinstance(data, dict) else None
    entries = tournament.get("entries") if isinstance(tournament, dict) else None
    if not isinstance(entries, list):
        raise ValueError("EDHTop16 tournament page holds no standings.")
    parsed = []
    seen: set[str] = set()
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            continue
        entry = _entry(raw, index)
        if entry is None:
            continue
        player_id = entry.player_id
        if player_id in seen:
            player_id = f"{player_id}:{entry.standing if entry.standing is not None else index}"
            entry = ParsedEntry(
                player_id=player_id,
                player=entry.player,
                standing=entry.standing,
                wins=entry.wins,
                draws=entry.draws,
                losses=entry.losses,
                commanders=entry.commanders,
                decklist_url=entry.decklist_url,
            )
        seen.add(player_id)
        parsed.append(entry)
    return tuple(parsed)


def index_page_url(cursor: str | None) -> str:
    """The archive key of one list page. The first page has no cursor."""
    if cursor is None:
        return f"{ORIGIN}/tournaments"
    return f"{ORIGIN}/tournaments?cursor={cursor}&count=48&minSize=0&sortBy=DATE&timePeriod=ALL_TIME"


def tournament_page_url(tid: str) -> str:
    return f"{ORIGIN}/tournament/{tid}"
