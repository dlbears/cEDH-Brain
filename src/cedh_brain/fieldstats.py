"""Field statistics computed from the local tournament snapshot.

Formulas, stated once:
- an entry is one player's standings row in one tournament;
- win rate = wins / (wins + draws + losses), so draws count in the denominator, and entries
  whose result record is unknown add no games. The ratio is counted. A Swiss standing is not a top cut;
- draw rate = draws / (wins + draws + losses), for the same entries and the same games as the win rate;
- conversion rate = top cuts / entries in tournaments with a known top cut, where a top cut is
  a player id in ``cuts`` for a tournament with ``top_cut > 0`` and ``cut_known``. Final standing is not
  that list, and a top cut size of 0 stays out of the denominator;
- conversion score = 100 * top cuts / expected top cuts, where each entry in a tournament with a
  cut adds top_cut_size / field_size to the expected count;
- play rate = entries running the card / entries with a complete 100-card deck;
- meta share = entries whose commander set is exactly the asked-for one / entries with a submitted deck.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.commanders import commander_names
from cedh_brain.snapshot import Snapshot, Standing, Tournament, is_complete

RELIABLE_ENTRIES = 30


@dataclass(frozen=True)
class EntryStats:
    entries: int
    wins: int
    draws: int
    losses: int
    top_cuts: int
    expected_top_cuts: float
    known_cut_entries: int = 0
    cut_unknown: int = 0


def commander_entries(
    snapshot: Snapshot, commanders: Iterable[str]
) -> list[tuple[Tournament, Standing]]:
    """The standings whose commander set is exactly ``commanders`` (front-face names)."""
    wanted = commander_names(commanders)
    return [
        (tournament, standing)
        for tournament in snapshot.tournaments()
        for standing in tournament.standings
        if commander_names(standing.commanders) == wanted
    ]


def deck_entries(snapshot: Snapshot) -> list[Standing]:
    return [standing for tournament in snapshot.tournaments() for standing in tournament.standings if standing.commanders]


def _has_record(standing: Standing) -> bool:
    return standing.wins is not None and standing.draws is not None and standing.losses is not None


def entry_stats(pairs: Iterable[tuple[Tournament, Standing]]) -> EntryStats | None:
    pairs = list(pairs)
    if not pairs:
        return None
    with_a_cut = [pair for pair in pairs if pair[0].top_cut]
    known = [pair for pair in with_a_cut if pair[0].cut_known]
    recorded = [standing for _, standing in pairs if _has_record(standing)]
    expected = sum(
        tournament.top_cut / len(tournament.standings) for tournament, _ in known if tournament.standings
    )
    return EntryStats(
        entries=len(pairs),
        wins=sum(standing.wins for standing in recorded),
        draws=sum(standing.draws for standing in recorded),
        losses=sum(standing.losses for standing in recorded),
        top_cuts=sum(1 for tournament, standing in known if standing.player_id in tournament.cut_player_ids),
        known_cut_entries=len(known),
        cut_unknown=len(with_a_cut) - len(known),
        expected_top_cuts=expected,
    )


def _games(stats: EntryStats) -> int:
    return stats.wins + stats.draws + stats.losses


def win_rate(stats: EntryStats) -> float | None:
    games = _games(stats)
    return stats.wins / games if games else None


def draw_rate(stats: EntryStats) -> float | None:
    """Draws over the same games as ``win_rate``. Counted. None when those entries played no games."""
    games = _games(stats)
    return stats.draws / games if games else None


def conversion_rate(stats: EntryStats) -> float | None:
    return stats.top_cuts / stats.known_cut_entries if stats.known_cut_entries else None


def conversion_score(stats: EntryStats) -> float | None:
    return 100 * stats.top_cuts / stats.expected_top_cuts if stats.expected_top_cuts else None


def coverage(snapshot: Snapshot) -> dict:
    entries = [standing for tournament in snapshot.tournaments() for standing in tournament.standings]
    with_deck = sum(1 for standing in entries if is_complete(standing))
    return {"entries": len(entries), "with a deck": with_deck, "share": with_deck / len(entries) if entries else 0.0}


@dataclass(frozen=True)
class WindowCoverage:
    """Exact counts for one commander inside an already-windowed snapshot.

    ``known_cut_tournaments`` counts tournaments whose top cut size is known and positive.
    A recorded standing, including first place, is not a cut, and a cut size of 0 is not a top cut.
    ``complete_decks`` is this commander's complete lists, not every complete list in the window.
    """

    tournaments: int
    entries: int
    commander_entries: int
    complete_decks: int
    known_cut_tournaments: int
    positive_cut_tournaments: int = 0
    zero_cut_tournaments: int = 0
    unknown_cut_tournaments: int = 0
    basis: str = "exact"

    def to_dict(self) -> dict:
        return {
            "tournaments": self.tournaments,
            "entries": self.entries,
            "commander_entries": self.commander_entries,
            "complete_decks": self.complete_decks,
            "known_cut_tournaments": self.known_cut_tournaments,
            "positive_cut_tournaments": self.positive_cut_tournaments,
            "zero_cut_tournaments": self.zero_cut_tournaments,
            "unknown_cut_tournaments": self.unknown_cut_tournaments,
            "basis": self.basis,
        }


def window_coverage(snapshot: Snapshot, commanders: Iterable[str]) -> WindowCoverage:
    """The window's tournaments, entries, this commander's entries, complete decks, and known top cuts."""
    tournaments = snapshot.tournaments()
    entries = [standing for tournament in tournaments for standing in tournament.standings]
    named = commander_entries(snapshot, commanders)
    positive = sum(1 for tournament in tournaments if tournament.cut_known and tournament.top_cut)
    zero = sum(1 for tournament in tournaments if tournament.cut_known and not tournament.top_cut)
    unknown = sum(1 for tournament in tournaments if not tournament.cut_known)
    return WindowCoverage(
        tournaments=len(tournaments),
        entries=len(entries),
        commander_entries=len(named),
        complete_decks=sum(1 for _, standing in named if is_complete(standing)),
        known_cut_tournaments=positive,
        positive_cut_tournaments=positive,
        zero_cut_tournaments=zero,
        unknown_cut_tournaments=unknown,
    )


def _count(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def coverage_text(covered: WindowCoverage) -> str:
    """One exact line: the window, this commander, complete decks, and tournaments with a known top cut."""
    return (
        "window coverage: "
        f"{_count(covered.tournaments, 'tournament', 'tournaments')}, "
        f"{_count(covered.entries, 'entry', 'entries')}, "
        f"{_count(covered.commander_entries, 'entry naming this commander', 'entries naming this commander')}, "
        f"{_count(covered.complete_decks, 'complete deck of this commander', 'complete decks of this commander')}, "
        f"{_count(covered.known_cut_tournaments, 'tournament with a known top cut', 'tournaments with a known top cut')} "
        "(exact)"
    )


def _cut_rates(pairs: list[tuple[Tournament, Standing]]) -> dict:
    recorded = [standing for _, standing in pairs if _has_record(standing)]
    games = sum(standing.wins + standing.draws + standing.losses for standing in recorded)
    wins = sum(standing.wins for standing in recorded)
    cuts = sum(1 for tournament, standing in pairs if standing.player_id in tournament.cut_player_ids)
    return {"win rate": wins / games if games else None, "conversion": cuts / len(pairs)}


def selection_gap(snapshot: Snapshot) -> dict | None:
    in_cut_tournaments = [
        (tournament, standing)
        for tournament in snapshot.tournaments()
        if tournament.top_cut and tournament.cut_known
        for standing in tournament.standings
    ]
    covered = [pair for pair in in_cut_tournaments if is_complete(pair[1])]
    if not in_cut_tournaments or not covered:
        return None
    theirs, ours = _cut_rates(in_cut_tournaments), _cut_rates(covered)
    return {
        "covered win rate": ours["win rate"],
        "all entries win rate": theirs["win rate"],
        "covered conversion": ours["conversion"],
        "all entries conversion": theirs["conversion"],
    }


def meta_share(snapshot: Snapshot, commanders: Iterable[str]) -> float:
    wanted = commander_names(commanders)
    entries = deck_entries(snapshot)
    if not entries:
        return 0.0
    return sum(1 for standing in entries if commander_names(standing.commanders) == wanted) / len(entries)


def is_reliable(entries: int) -> bool:
    return entries >= RELIABLE_ENTRIES
