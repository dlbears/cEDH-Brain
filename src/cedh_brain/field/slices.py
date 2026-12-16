"""30-day slices of one commander's win rate, draw rate, and meta share.

The dated complete decks of the field are cut into slices of ``SLICE_DAYS`` counted back from the newest dated
deck, the same edges ``package_trend`` uses. Every slice from the newest back to the oldest dated deck is kept,
empty or not. Decks without a date are left out and only counted.

Win rate and draw rate are the complete decks in that slice: wins, or draws, over wins + draws + losses. Meta share
is entries of exactly this commander set over entries that name a commander, among tournaments dated in that slice.
Counts are counted. The rates are plain ratios of those counts, with no interval.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.commanders import commander_names
from cedh_brain.field.field import CommanderField, FieldEntry, build_field
from cedh_brain.field.insights import percent
from cedh_brain.field.presentation import day_text, round_value
from cedh_brain.field.trend import SLICE_RULE, WIDTH, Rate, slice_index
from cedh_brain.snapshot import Snapshot, Tournament

NO_DATED_DECK = "no dated deck of this commander"
NO_GAMES_IN_SLICE = "no games in this slice"
NO_NAMED_ENTRIES = "no entries naming a commander"
BASIS = (
    "counted for the counts; win rate, draw rate and meta share are plain ratios of those counts, with no interval"
)


@dataclass(frozen=True)
class CommanderSlice:
    older_edge: int
    newer_edge: int
    decks: int
    games: int
    wins: int
    draws: int
    win_rate: Rate
    draw_rate: Rate
    meta_share: Rate

    def to_dict(self) -> dict:
        return {
            "from": day_text(self.older_edge),
            "to": day_text(self.newer_edge),
            "decks": self.decks,
            "games": self.games,
            "wins": self.wins,
            "draws": self.draws,
            "win_rate": _rate_dict(self.win_rate),
            "draw_rate": _rate_dict(self.draw_rate),
            "meta_share": _rate_dict(self.meta_share),
        }


@dataclass(frozen=True)
class CommanderSlices:
    newest: int | None
    undated_decks: int
    slices: tuple[CommanderSlice, ...]
    rule: str = SLICE_RULE
    basis: str = BASIS

    @property
    def reason(self) -> str | None:
        return None if self.newest is not None else NO_DATED_DECK

    def to_dict(self) -> dict:
        return {
            "newest": day_text(self.newest),
            "undated_decks": self.undated_decks,
            "rule": self.rule,
            "basis": self.basis,
            "reason": self.reason,
            "slices": [item.to_dict() for item in self.slices],
        }


def _rate_dict(rate: Rate) -> dict:
    return {
        "value": round_value(rate.value),
        "numerator": rate.numerator,
        "denominator": rate.denominator,
        "basis": rate.basis,
    }


def _games(entries: Iterable[FieldEntry]) -> tuple[int, int, int]:
    wins = draws = games = 0
    for entry in entries:
        if None in (entry.wins, entry.draws, entry.losses):
            continue
        played = entry.wins + entry.draws + entry.losses
        if played <= 0:
            continue
        wins += entry.wins
        draws += entry.draws
        games += played
    return wins, draws, games


def _meta(tournaments: Iterable[Tournament], wanted: frozenset[str]) -> tuple[int, int]:
    matching = submitted = 0
    for tournament in tournaments:
        for standing in tournament.standings:
            if not standing.commanders:
                continue
            submitted += 1
            if commander_names(standing.commanders) == wanted:
                matching += 1
    return matching, submitted


def _by_slice(started: int | None, newest: int) -> int | None:
    if started is None:
        return None
    age = newest - started
    if age < 0:
        return None
    return slice_index(age)


def _one_slice(
    index: int,
    newest: int,
    entries: list[FieldEntry],
    tournaments: list[Tournament],
    wanted: frozenset[str],
) -> CommanderSlice:
    wins, draws, games = _games(entries)
    matching, submitted = _meta(tournaments, wanted)
    return CommanderSlice(
        older_edge=newest - (index + 1) * WIDTH,
        newer_edge=newest - index * WIDTH,
        decks=len(entries),
        games=games,
        wins=wins,
        draws=draws,
        win_rate=Rate.of(wins, games),
        draw_rate=Rate.of(draws, games),
        meta_share=Rate.of(matching, submitted),
    )


def commander_slices(
    window: Snapshot,
    commanders: Iterable[str],
    *,
    field: CommanderField | None = None,
) -> CommanderSlices:
    """Win rate, draw rate, and meta share of ``commanders`` in 30-day slices of ``window``."""
    if field is None:
        field = build_field(window, commanders, since_days=None, min_players=None)
    wanted = commander_names(field.commanders)
    dated = [entry for entry in field.entries if entry.started_at is not None]
    undated = len(field.entries) - len(dated)
    if not dated:
        return CommanderSlices(None, undated, ())
    newest = max(entry.started_at for entry in dated)
    deck_groups: dict[int, list[FieldEntry]] = {}
    for entry in dated:
        deck_groups.setdefault(slice_index(newest - entry.started_at), []).append(entry)
    event_groups: dict[int, list[Tournament]] = {}
    for tournament in window.tournaments():
        index = _by_slice(tournament.started_at, newest)
        if index is not None and index <= max(deck_groups):
            event_groups.setdefault(index, []).append(tournament)
    slices = tuple(
        _one_slice(index, newest, deck_groups.get(index, []), event_groups.get(index, []), wanted)
        for index in range(max(deck_groups), -1, -1)
    )
    return CommanderSlices(newest, undated, slices)


def _rate_text(rate: Rate, empty: str) -> str:
    if rate.value is None:
        return f"n/a ({empty})"
    return f"{percent(rate.value)} ({rate.numerator} of {rate.denominator}, counted)"


def slice_lines(result: CommanderSlices) -> list[str]:
    """The slice lines a field report prints. A field with no dated deck is n/a, with the reason."""
    if result.reason:
        return [f"30-day slices: n/a ({result.reason})"]
    lines = [f"30-day slices: {result.rule} ({result.basis})"]
    if result.undated_decks:
        lines.append(f"undated decks left out of the slices: {result.undated_decks} (exact)")
    for item in result.slices:
        lines.append(
            f"  {day_text(item.older_edge)} to {day_text(item.newer_edge)}: {item.decks} decks (counted); "
            f"win rate {_rate_text(item.win_rate, NO_GAMES_IN_SLICE)}; "
            f"draw rate {_rate_text(item.draw_rate, NO_GAMES_IN_SLICE)}; "
            f"meta share {_rate_text(item.meta_share, NO_NAMED_ENTRIES)}"
        )
    return lines
