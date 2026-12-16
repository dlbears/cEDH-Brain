"""Per-entry top cuts from stats.cedh.events, matched onto the standings already stored.

The tournament id is the EDHTop16 slug. An entry matches on standing plus wins, draws, and losses.
The stored player id is what ``cuts`` keeps. A Swiss standing alone is not a cut, and a top cut
size of 0 is recorded as known and stays out of conversion. Responses are archived in the cuts
database. This module does not call TopDeck and does not read the EDHTop16 token.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.scrape import Blocked, FetchFailed, challenge_note

ORIGIN = "https://stats.cedh.events"
SOURCE = "cedh.events"
LIST_LIMIT = 100

Opener = Callable[[str], tuple[int, bytes]]
Record = tuple[object, object, object, object]


@dataclass(frozen=True)
class StoredEntry:
    player_id: str
    standing: int | None
    wins: int | None
    draws: int | None
    losses: int | None


@dataclass(frozen=True)
class CutMatch:
    """A cut that matched every stored entry, or a refusal that writes nothing."""

    known: bool
    top_cut: int | None = None
    player_ids: tuple[str, ...] = ()
    reason: str | None = None


@dataclass
class PullStats:
    listed: int = 0
    stored: int = 0
    absent: int = 0
    known_top_cuts: int = 0
    known_empty: int = 0
    unmatched: int = 0
    cut_entries: int = 0
    archived: int = 0


def list_url(offset: int, limit: int = LIST_LIMIT) -> str:
    return f"{ORIGIN}/api/tournaments?limit={limit}&offset={offset}"


def event_url(tid: str) -> str:
    return f"{ORIGIN}/api/tournaments/{urllib.parse.quote(tid, safe='')}"


def _host_ok(url: str) -> None:
    host = urllib.parse.urlparse(url).hostname
    if host != "stats.cedh.events":
        raise ValueError(f"refusing {host}")


def urlopen_get(url: str) -> tuple[int, bytes]:
    """GET one stats.cedh.events URL. A TopDeck host is refused before the request."""
    _host_ok(url)
    request = urllib.request.Request(
        url,
        headers={"accept": "application/json", "user-agent": "cedh-brain/0.1 (local personal deck tool)"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _record(standing: object, wins: object, draws: object, losses: object) -> Record:
    return (standing, wins, draws, losses)


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def listed_top_cuts(payload: dict) -> dict[str, int]:
    """``tid`` to top-cut size from one list page. A missing size is left out."""
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ValueError("tournament list holds no data")
    found: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        tid = row.get("tid")
        size = _int(row.get("top_cut"))
        if isinstance(tid, str) and tid and size is not None:
            found[tid] = size
    return found


def event_fields(payload: dict) -> tuple[str, int, list[dict]]:
    """``(tid, top_cut, standings)`` from one event response."""
    tournament = payload.get("tournament")
    standings = payload.get("standings")
    if not isinstance(tournament, dict) or not isinstance(standings, list):
        raise ValueError("event response holds no standings")
    tid = tournament.get("tid")
    size = _int(tournament.get("top_cut"))
    if not isinstance(tid, str) or not tid or size is None:
        raise ValueError("event response holds no top cut")
    rows = [row for row in standings if isinstance(row, dict)]
    return tid, size, rows


def match_cut(stored: Iterable[StoredEntry], standings: list[dict], top_cut: int) -> CutMatch:
    """Match every stored entry to one API row on standing plus the win/draw/loss record.

    ``made_top_cut`` decides membership. Standing is only part of the key that finds the row.
    A duplicate key, a missing row, or a missing flag writes nothing.
    """
    api: dict[Record, bool] = {}
    for row in standings:
        if "made_top_cut" not in row:
            return CutMatch(False, reason="a standing has no made_top_cut flag")
        key = _record(row.get("standing"), row.get("wins"), row.get("draws"), row.get("losses"))
        if key in api:
            return CutMatch(False, reason="two standings share a record")
        api[key] = bool(row.get("made_top_cut"))
    seen: set[Record] = set()
    chosen: list[str] = []
    for entry in stored:
        key = _record(entry.standing, entry.wins, entry.draws, entry.losses)
        if key in seen:
            return CutMatch(False, reason="two stored entries share a record")
        seen.add(key)
        flag = api.get(key)
        if flag is None:
            return CutMatch(False, reason="a stored entry has no matching record")
        if flag:
            chosen.append(entry.player_id)
    if len(seen) != len(api):
        return CutMatch(False, reason="the event has an entry that is not stored")
    return CutMatch(True, top_cut, tuple(chosen))


def load_stored(paths: Iterable[Path]) -> dict[str, list[StoredEntry]]:
    """Standings already stored, keyed by tournament id. The cuts file is not a source of standings."""
    import duckdb

    stored: dict[str, list[StoredEntry]] = {}
    seen: dict[str, set[str]] = {}
    for path in paths:
        if not path.is_file() or path.name == "tournament-cuts.duckdb":
            continue
        connection = duckdb.connect(str(path), read_only=True)
        try:
            rows = connection.execute(
                "select tid, player_id, standing, wins, draws, losses from standings"
            ).fetchall()
        finally:
            connection.close()
        for tid, player_id, standing, wins, draws, losses in rows:
            players = seen.setdefault(tid, set())
            if player_id in players:
                continue
            players.add(player_id)
            stored.setdefault(tid, []).append(
                StoredEntry(str(player_id), standing, wins, draws, losses)
            )
    return stored


def write_known_cut(database: Database, tid: str, top_cut: int, player_ids: Iterable[str]) -> None:
    """Record a known cut size and the stored player ids who made it. A size of 0 keeps an empty list."""
    database.save_known_cut(tid, top_cut, list(dict.fromkeys(player_ids)))


def _archived(database: Database, url: str) -> dict | None:
    saved = database.get_page(url)
    if saved is None or saved[0] != 200:
        return None
    try:
        payload = json.loads(saved[1])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def fetch_json(database: Database, url: str, opener: Opener) -> tuple[dict, bool]:
    """The archived JSON, or a fresh GET that is then archived. The bool is True when this call stored it."""
    _host_ok(url)
    cached = _archived(database, url)
    if cached is not None:
        return cached, False
    try:
        status, body = opener(url)
    except OSError as error:
        raise FetchFailed(url, "request failed") from error
    note = challenge_note(status, body)
    if note is not None:
        database.put_block(url, status, note)
        raise Blocked(url, status, note)
    if status != 200:
        database.put_block(url, status, f"HTTP {status}")
        raise FetchFailed(url, f"HTTP {status}")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as error:
        raise FetchFailed(url, "not json") from error
    if not isinstance(payload, dict):
        raise FetchFailed(url, "not json")
    database.put_page(url, source=SOURCE, status=200, body=body, content_type="application/json")
    return payload, True


def _list_pages(database: Database, opener: Opener, stats: PullStats) -> dict[str, int]:
    found: dict[str, int] = {}
    offset = 0
    total = None
    while total is None or offset < total:
        payload, stored = fetch_json(database, list_url(offset), opener)
        if stored:
            stats.archived += 1
        page = listed_top_cuts(payload)
        if not page:
            break
        before = len(found)
        found.update(page)
        if len(found) == before:
            break
        reported = payload.get("total")
        total = reported if isinstance(reported, int) else offset + len(page)
        offset += len(page)
    stats.listed = len(found)
    return found


def _apply_event(stats: PullStats, database: Database, tid: str, entries: list[StoredEntry], payload: dict) -> None:
    try:
        event_tid, top_cut, standings = event_fields(payload)
    except ValueError:
        stats.unmatched += 1
        return
    if event_tid != tid:
        stats.unmatched += 1
        return
    matched = match_cut(entries, standings, top_cut)
    if not matched.known or matched.top_cut is None:
        stats.unmatched += 1
        return
    write_known_cut(database, tid, matched.top_cut, matched.player_ids)
    if matched.top_cut > 0:
        stats.known_top_cuts += 1
        stats.cut_entries += len(matched.player_ids)
    else:
        stats.known_empty += 1


def _take_body(database: Database, url: str, status: int, body: bytes) -> dict:
    note = challenge_note(status, body)
    if note is not None:
        database.put_block(url, status, note)
        raise Blocked(url, status, note)
    if status != 200:
        database.put_block(url, status, f"HTTP {status}")
        raise FetchFailed(url, f"HTTP {status}")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as error:
        raise FetchFailed(url, "not json") from error
    if not isinstance(payload, dict):
        raise FetchFailed(url, "not json")
    database.put_page(url, source=SOURCE, status=200, body=body, content_type="application/json")
    return payload


def pull_cuts(
    database: Database,
    stored: dict[str, list[StoredEntry]],
    opener: Opener,
    *,
    workers: int = 1,
) -> PullStats:
    """Archive the list and each stored event, then write a cut only when every entry matches."""
    stats = PullStats(stored=len(stored))
    listed = _list_pages(database, opener, stats)
    pending: list[str] = []
    for tid, entries in stored.items():
        if tid not in listed:
            stats.absent += 1
            continue
        cached = _archived(database, event_url(tid))
        if cached is None:
            pending.append(tid)
        else:
            _apply_event(stats, database, tid, entries, cached)
    if workers <= 1:
        for tid in pending:
            url = event_url(tid)
            try:
                status, body = opener(url)
            except OSError:
                stats.unmatched += 1
                continue
            try:
                payload = _take_body(database, url, status, body)
            except FetchFailed:
                stats.unmatched += 1
                continue
            stats.archived += 1
            _apply_event(stats, database, tid, stored[tid], payload)
            _progress(stats)
        return stats
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(opener, event_url(tid)): tid for tid in pending}
        for future, tid in futures.items():
            try:
                status, body = future.result()
            except OSError:
                stats.unmatched += 1
                continue
            try:
                payload = _take_body(database, event_url(tid), status, body)
            except FetchFailed:
                stats.unmatched += 1
                continue
            stats.archived += 1
            _apply_event(stats, database, tid, stored[tid], payload)
            _progress(stats)
    return stats


def _progress(stats: PullStats) -> None:
    done = stats.known_top_cuts + stats.known_empty + stats.unmatched
    if done % 1000 == 0:
        print(
            f"progress: {done} matched-or-skipped, {stats.known_top_cuts} known top cuts, "
            f"{stats.known_empty} empty",
            flush=True,
        )
