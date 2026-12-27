"""Complete tournament lists of one commander, counted once per registration."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.commanders import commander_names
from cedh_brain.pulse.keys import commander_key, commander_tuple
from cedh_brain.pulse.windows import Window
from cedh_brain.snapshot import Snapshot, Standing, Tournament, front_face, is_complete


@dataclass(frozen=True)
class Registration:
    tid: str
    event_name: str
    started_at: int | None
    player_id: str
    commanders: tuple[str, ...]
    cards: frozenset[str]
    quantities: tuple[tuple[str, int], ...]
    complete: bool
    size: int
    wins: int | None
    draws: int | None
    losses: int | None
    cut: bool | None

    @property
    def fingerprint(self) -> frozenset[str]:
        return self.cards

    @property
    def commander_key(self) -> str:
        return commander_key(self.commanders)


def card_set(standing: Standing) -> frozenset[str]:
    if not standing.cards:
        return frozenset()
    return frozenset(front_face(name) for name, _, _ in standing.cards)


def quantities_of(standing: Standing) -> tuple[tuple[str, int], ...]:
    if not standing.cards:
        return ()
    totals: dict[str, int] = {}
    for name, _, count in standing.cards:
        face = front_face(name)
        totals[face] = totals.get(face, 0) + count
    return tuple(sorted(totals.items()))


def _cut(tournament: Tournament, standing: Standing) -> bool | None:
    if not tournament.top_cut or not tournament.cut_known or not standing.player_id:
        return None
    return standing.player_id in tournament.cut_player_ids


def registration_of(tournament: Tournament, standing: Standing) -> Registration:
    return Registration(
        tid=tournament.tid,
        event_name=tournament.name,
        started_at=tournament.started_at,
        player_id=standing.player_id,
        commanders=tuple(sorted(commander_names(standing.commanders))) if standing.commanders else (),
        cards=card_set(standing),
        quantities=quantities_of(standing),
        complete=is_complete(standing),
        size=len(tournament.standings),
        wins=standing.wins,
        draws=standing.draws,
        losses=standing.losses,
        cut=_cut(tournament, standing),
    )


def iter_registrations(
    snapshot: Snapshot,
    commander: str | Iterable[str] | None = None,
    *,
    window: Window | None = None,
    min_players: int | None = None,
    complete_only: bool = False,
    named_only: bool = False,
) -> list[Registration]:
    wanted = commander_names(commander_tuple(commander)) if commander is not None else None
    found: list[Registration] = []
    for tournament in snapshot.tournaments():
        if window is not None and not window.contains(tournament.started_at):
            continue
        if min_players is not None and len(tournament.standings) < min_players:
            continue
        for standing in tournament.standings:
            if named_only and not standing.commanders:
                continue
            if wanted is not None and commander_names(standing.commanders or ()) != wanted:
                continue
            row = registration_of(tournament, standing)
            if complete_only and not row.complete:
                continue
            found.append(row)
    return found


def inclusion(rows: Iterable[Registration], card: str) -> tuple[int, int]:
    face = front_face(card)
    complete = [row for row in rows if row.complete]
    return sum(1 for row in complete if face in row.cards), len(complete)
