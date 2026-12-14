"""Which TopDeck URLs EDHTop16 already answered.

EDHTop16 copies TopDeck events. A bracket whose slug is a stored tournament, and a
deck whose list is already stored, are not requested again. The match uses the
tournament id, its date, and the decklist.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import duckdb

ET = ZoneInfo("America/New_York")


class EdhCoverage:
    """Tournaments and decklists already stored from EDHTop16."""

    def __init__(self) -> None:
        self.tournaments: dict[str, tuple[str, int]] = {}
        self.names: dict[str, list[tuple[str, int]]] = {}
        self.decks: set[tuple[str, str]] = set()


def _norm(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())


def _calendar_days(started_at: int) -> set[str]:
    """The UTC day and the US Eastern day. TopDeck often shows the local date."""
    moment = datetime.fromtimestamp(started_at, tz=timezone.utc)
    return {
        moment.strftime("%Y-%m-%d"),
        moment.astimezone(ET).strftime("%Y-%m-%d"),
    }


def _date_ok(started_at: int, day: str | None) -> bool:
    if day is None:
        return True
    return day in _calendar_days(started_at)


def parse_topdeck(url: str) -> tuple[str, ...] | None:
    """``("bracket", slug)`` or ``("deck", slug, deck_id)`` for a TopDeck event URL."""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower().removeprefix("www.")
    if host != "topdeck.gg":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) >= 2 and parts[0] == "bracket":
        return ("bracket", parts[1])
    if len(parts) >= 3 and parts[0] == "deck":
        return ("deck", parts[1], parts[2])
    return None


def _deck_key(tid: str, decklist_url: str) -> tuple[str, str] | None:
    parts = [part for part in urlparse(decklist_url).path.split("/") if part]
    if not parts:
        return None
    return (tid.lower(), parts[-1])


def load_edh_coverage(paths: list[Path]) -> EdhCoverage:
    """Read stored EDHTop16 tournaments and the decklists that already have a page or cards."""
    coverage = EdhCoverage()
    for path in paths:
        if not Path(path).is_file():
            continue
        connection = duckdb.connect(str(path), read_only=True)
        try:
            rows = connection.execute(
                """
                select tid, name, started_at
                from tournaments
                where source = 'edhtop16'
                  and started_at is not null
                  and exists (select 1 from standings s where s.tid = tournaments.tid)
                """
            ).fetchall()
            stored = connection.execute(
                """
                select s.tid, s.decklist_url
                from standings s
                where s.decklist_url is not null
                  and (
                    exists (
                        select 1 from standing_cards c
                        where c.tid = s.tid and c.player_id = s.player_id
                    )
                    or exists (select 1 from pages p where p.url = s.decklist_url)
                  )
                """
            ).fetchall()
        finally:
            connection.close()
        for tid, name, started_at in rows:
            key = str(tid).lower()
            coverage.tournaments[key] = (str(name), int(started_at))
            coverage.names.setdefault(_norm(str(name)), []).append((key, int(started_at)))
        for tid, decklist_url in stored:
            key = _deck_key(str(tid), str(decklist_url))
            if key is not None:
                coverage.decks.add(key)
    return coverage


def covers_topdeck(url: str, coverage: EdhCoverage, *, day: str | None = None) -> bool:
    """True when EDHTop16 already stored this TopDeck tournament or decklist.

    ``day`` is the event date TopDeck showed, ``YYYY-MM-DD``. When it is present it has
    to be the stored UTC day or the US Eastern day. A slug that is the stored tournament
    id matches with no extra date. A display name matches only when the date picks one event.
    """
    parsed = parse_topdeck(url)
    if parsed is None:
        return False
    if parsed[0] == "bracket":
        return _covers_bracket(parsed[1], coverage, day)
    return _covers_deck(parsed[1], parsed[2], coverage, day)


def _covers_bracket(slug: str, coverage: EdhCoverage, day: str | None) -> bool:
    found = coverage.tournaments.get(slug.lower())
    if found is not None:
        return _date_ok(found[1], day)
    norm = _norm(slug)
    named = coverage.names.get(norm, [])
    if day is None:
        return len({tid for tid, _started in named}) == 1
    matched = [tid for tid, started in named if _date_ok(started, day)]
    return len(matched) == 1


def _covers_deck(slug: str, deck_id: str, coverage: EdhCoverage, day: str | None) -> bool:
    if (slug.lower(), deck_id) not in coverage.decks:
        return False
    found = coverage.tournaments.get(slug.lower())
    if found is None:
        return day is None
    return _date_ok(found[1], day)


def select_topdeck_fetches(
    urls: list[str],
    coverage: EdhCoverage,
    days: dict[str, str] | None = None,
) -> tuple[list[str], int]:
    """The URLs still worth requesting, and how many EDHTop16 already covered."""
    kept: list[str] = []
    skipped = 0
    for url in urls:
        day = None if days is None else days.get(url)
        if covers_topdeck(url, coverage, day=day):
            skipped += 1
        else:
            kept.append(url)
    return kept, skipped
