"""Editable five-commander field watch, seeded by named registrations rather than wins."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from cedh_brain.pulse.keys import commander_key, nickname
from cedh_brain.pulse.lists import iter_registrations
from cedh_brain.pulse.windows import SEED_DAYS, SEED_MIN_PLAYERS, seed_window
from cedh_brain.snapshot import Snapshot, is_complete


# Documented archive seed. Monthly rankings never overwrite a personal selection.
ARCHIVE_SEED: tuple[str, ...] = (
    "Kraum, Ludevic's Opus / Tymna the Weaver",
    "Kinnan, Bonder Prodigy",
    "Rograkh, Son of Rohgahh / Thrasios, Triton Hero",
    "Sisay, Weatherlight Captain",
    "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept",
)

INVESTIGATE: dict[str, str] = {
    "Kraum, Ludevic's Opus / Tymna the Weaver": "Opposition Agent",
    "Kinnan, Bonder Prodigy": "Rok-Tahk, Budding Scientist",
    "Rograkh, Son of Rohgahh / Thrasios, Triton Hero": "City of Brass",
    "Sisay, Weatherlight Captain": "Colossal Skyturtle",
    "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept": "Scheming Symmetry",
}


@dataclass(frozen=True)
class SeedRow:
    commander_key: str
    nickname: str | None
    named: int
    complete: int
    pilots_with_lists: int
    investigate: str | None = None


def rank_commanders(
    snapshot: Snapshot, *, days: int = SEED_DAYS, min_players: int = SEED_MIN_PLAYERS, top_n: int = 5
) -> list[SeedRow]:
    """Named registrations at events with at least ``min_players`` standings in the trailing window."""
    window = seed_window(snapshot, days=days, min_players=min_players)
    named: Counter[str] = Counter()
    complete: Counter[str] = Counter()
    pilots: dict[str, set[str]] = defaultdict(set)
    for tournament in window.tournaments():
        for standing in tournament.standings:
            if not standing.commanders:
                continue
            key = commander_key(standing.commanders)
            named[key] += 1
            if is_complete(standing):
                complete[key] += 1
                if standing.player_id:
                    pilots[key].add(standing.player_id)
    ordered = sorted(named, key=lambda key: (-named[key], key))
    rows = []
    for key in ordered[:top_n]:
        rows.append(
            SeedRow(
                commander_key=key,
                nickname=nickname(key),
                named=named[key],
                complete=complete[key],
                pilots_with_lists=len(pilots[key]),
                investigate=INVESTIGATE.get(key),
            )
        )
    return rows


def archive_coverage(snapshot: Snapshot, *, days: int = SEED_DAYS, min_players: int = SEED_MIN_PLAYERS) -> dict[str, int]:
    window = seed_window(snapshot, days=days, min_players=min_players)
    events = window.tournaments()
    standings = named = complete = unnamed = 0
    for tournament in events:
        for standing in tournament.standings:
            standings += 1
            if not standing.commanders:
                unnamed += 1
                continue
            named += 1
            if is_complete(standing):
                complete += 1
    return {
        "events": len(events),
        "standings": standings,
        "named": named,
        "complete_named": complete,
        "unnamed": unnamed,
    }


def seed_share(snapshot: Snapshot, keys: tuple[str, ...] = ARCHIVE_SEED) -> tuple[int, int]:
    window = seed_window(snapshot)
    named = 0
    watched = 0
    wanted = set(keys)
    for row in iter_registrations(window, named_only=True):
        named += 1
        if row.commander_key in wanted:
            watched += 1
    return watched, named
