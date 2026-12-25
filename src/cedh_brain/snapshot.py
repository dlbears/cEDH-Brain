"""Tournament records saved locally in a small, normal form."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from cedh_brain.field.presentation import TOP_DECK_CREDIT
from cedh_brain.windows import DAY_SECONDS

DECK_SIZE = 100


@dataclass
class Skipped:
    """Malformed records left out of a normalisation run."""

    count: int = 0

    def add(self) -> None:
        self.count += 1


@dataclass(frozen=True)
class Standing:
    player: str
    player_id: str
    wins: int | None
    draws: int | None
    losses: int | None
    commanders: tuple[str, ...]
    cards: tuple[tuple[str, str | None, int], ...] | None
    place: int | None = None


@dataclass(frozen=True)
class Tournament:
    tid: str
    name: str
    started_at: int | None
    top_cut: int | None
    standings: tuple[Standing, ...]
    cut_player_ids: frozenset[str]
    cut_known: bool = True


def front_face(name: str) -> str:
    return name.split(" // ")[0].strip()


def is_complete(standing: Standing) -> bool:
    if standing.cards is None or not standing.commanders:
        return False
    return sum(count for _, _, count in standing.cards) + len(standing.commanders) == DECK_SIZE


def _card(skipped: Skipped, name: str, data: object) -> tuple[str, str | None, int] | None:
    if not name or not isinstance(data, dict):
        skipped.add()
        return None
    count = data.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        skipped.add()
        return None
    return (name, data.get("id"), count)


def _standing(row: dict, skipped: Skipped) -> Standing:
    deck = row.get("deckObj") or {}
    main = deck.get("Mainboard") or {}
    cards = (
        tuple(entry for name, data in main.items() if (entry := _card(skipped, name, data)) is not None)
        if deck
        else None
    )
    return Standing(
        player=row.get("name", ""),
        player_id=row.get("id", ""),
        wins=row.get("wins"),
        draws=row.get("draws"),
        losses=row.get("losses"),
        commanders=tuple(front_face(name) for name in (deck.get("Commanders") or {}).keys()),
        cards=cards,
        place=row.get("standing"),
    )


def _cut_ids(rounds: list[dict]) -> frozenset[str]:
    ids = set()
    for played in rounds:
        if not str(played.get("round", "")).lower().startswith("top"):
            continue
        for table in played.get("tables", []):
            for player in table.get("players", []):
                if player.get("id"):
                    ids.add(player["id"])
    return frozenset(ids)


def _has_top_round(rounds: list[dict]) -> bool:
    return any(str(played.get("round", "")).lower().startswith("top") for played in rounds)


def _tournament(item: dict, rounds: list[dict], skipped: Skipped) -> Tournament | None:
    tid = item.get("TID")
    if not tid:
        skipped.add()
        return None
    top_cut = item.get("topCut")
    standings = tuple(_standing(row, skipped) for row in item.get("standings") or [])
    cut_ids = _cut_ids(rounds)
    return Tournament(
        tid=tid,
        name=item.get("tournamentName") or "",
        started_at=item.get("startDate"),
        top_cut=top_cut,
        standings=standings,
        cut_player_ids=cut_ids,
        cut_known=_cut_is_known(top_cut, rounds, standings, cut_ids),
    )


def _cut_is_known(top_cut: int | None, rounds: list[dict], standings: tuple[Standing, ...], cut_ids: frozenset[str]) -> bool:
    if top_cut == 0:
        return True
    if top_cut is None or not _has_top_round(rounds):
        return False
    return any(standing.player_id in cut_ids for standing in standings)


def _within_window(started: int | None, now: int | None) -> bool:
    return now is None or started is None or started <= now


def normalise(
    raw: list[dict],
    rounds_raw: list[dict] | None = None,
    *,
    now: int | None = None,
    skipped: Skipped | None = None,
) -> list[Tournament]:
    skipped = skipped if skipped is not None else Skipped()
    rounds_by_tid = {item.get("TID"): item.get("rounds") or [] for item in rounds_raw or []}
    tournaments = []
    for item in raw:
        if not _within_window(item.get("startDate"), now):
            continue
        tournament = _tournament(item, rounds_by_tid.get(item.get("TID"), []), skipped)
        if tournament is not None:
            tournaments.append(tournament)
    return tournaments


def to_records(tournaments: Iterable[Tournament]) -> list[dict]:
    records = []
    for tournament in tournaments:
        standings = []
        for standing in tournament.standings:
            standings.append(
                {
                    "player": standing.player,
                    "player_id": standing.player_id,
                    "wins": standing.wins,
                    "draws": standing.draws,
                    "losses": standing.losses,
                    "commanders": list(standing.commanders),
                    "cards": [list(card) for card in standing.cards] if standing.cards is not None else None,
                    "place": standing.place,
                }
            )
        records.append(
            {
                "tid": tournament.tid,
                "name": tournament.name,
                "started_at": tournament.started_at,
                "top_cut": tournament.top_cut,
                "cut": sorted(tournament.cut_player_ids),
                "cut_known": tournament.cut_known,
                "standings": standings,
            }
        )
    return records


def _shared_card(cache: dict[tuple, tuple], card: list) -> tuple:
    key = (card[0], card[1], card[2])
    entry = cache.get(key)
    if entry is None:
        entry = key
        cache[key] = entry
    return entry


def from_records(records: Iterable[dict], *, card_cache: dict[tuple, tuple] | None = None) -> list[Tournament]:
    cache = card_cache if card_cache is not None else {}
    tournaments = []
    for record in records:
        standings = []
        for row in record["standings"]:
            cards = tuple(_shared_card(cache, card) for card in row["cards"]) if row["cards"] is not None else None
            standings.append(
                Standing(
                    player=row["player"],
                    player_id=row["player_id"],
                    wins=row.get("wins"),
                    draws=row.get("draws"),
                    losses=row.get("losses"),
                    commanders=tuple(row["commanders"]),
                    cards=cards,
                    place=row.get("place", row.get("standing")),
                )
            )
        tournaments.append(
            Tournament(
                tid=record["tid"],
                name=record["name"],
                started_at=record.get("started_at"),
                top_cut=record.get("top_cut"),
                standings=tuple(standings),
                cut_player_ids=frozenset(record.get("cut", ())),
                cut_known=record.get("cut_known", True),
            )
        )
    return tournaments


class Snapshot:
    def __init__(self, path: Path, tournaments: Iterable[Tournament] | None = None) -> None:
        self.path = path
        self.credit = TOP_DECK_CREDIT
        saved = self._read() if tournaments is None else tournaments
        self._by_tid: dict[str, Tournament] = {t.tid: t for t in saved}
        self._sorted: list[Tournament] | None = None
        self._unsaved = 0

    def _read(self) -> list[Tournament]:
        if self.path.suffix == ".duckdb":
            from cedh_brain.config import tournament_bundle
            from cedh_brain.tournaments.load import read_tournaments, read_tournaments_many

            paths = tournament_bundle(self.path)
            if len(paths) == 1:
                tournaments, self.credit = read_tournaments(paths[0])
            else:
                tournaments, self.credit = read_tournaments_many(paths)
            return tournaments
        if not self.path.exists():
            return []
        with gzip.open(self.path, "rt", encoding="utf-8") as handle:
            return from_records((json.loads(line) for line in handle), card_cache={})

    def tournaments(self) -> list[Tournament]:
        if self._sorted is None:
            self._sorted = sorted(
                self._by_tid.values(),
                key=lambda t: (t.started_at is None, t.started_at, t.tid),
            )
        return self._sorted

    def merge(self, tournaments: Iterable[Tournament]) -> int:
        added = 0
        for tournament in tournaments:
            if tournament.tid not in self._by_tid:
                self._by_tid[tournament.tid] = tournament
                added += 1
        self._unsaved += added
        if added:
            self._sorted = None
        return added

    def save(self) -> None:
        if not self._unsaved:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=6) as handle:
            for record in to_records(self.tournaments()):
                handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        temporary.replace(self.path)
        self._unsaved = 0

    def _copy(self, tournaments: Iterable[Tournament]) -> Snapshot:
        copy = Snapshot(self.path, tournaments)
        copy.credit = self.credit
        return copy

    def since(self, start: int) -> Snapshot:
        """A copy holding tournaments that began at or after start; undated ones cannot be placed and are left out."""
        return self._copy(t for t in self._by_tid.values() if t.started_at is not None and t.started_at >= start)

    def last_days(self, days: int) -> Snapshot:
        """The last days before the newest saved tournament, the same anchor the comparison with a saved page uses."""
        span = self.span()
        return self if span is None else self.since(span[1] - days * DAY_SECONDS)

    def min_players(self, players: int) -> Snapshot:
        """A copy holding tournaments with at least ``players`` standings, whether or not a standing has a deck."""
        return self._copy(t for t in self._by_tid.values() if len(t.standings) >= players)

    def span(self) -> tuple[int, int] | None:
        starts = [t.started_at for t in self._by_tid.values() if t.started_at is not None]
        return (min(starts), max(starts)) if starts else None
