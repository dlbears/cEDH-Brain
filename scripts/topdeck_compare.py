"""Print field statistics for one commander from the local snapshot and compare with a saved page."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Iterable

from cedh_brain.commanders import commander_identity, commander_label
from cedh_brain.config import NO_SNAPSHOT, snapshot_path
from cedh_brain.field.presentation import day_text
from cedh_brain.fieldstats import (
    commander_entries,
    conversion_rate,
    conversion_score,
    coverage,
    deck_entries,
    entry_stats,
    is_reliable,
    meta_share,
    win_rate,
)
from cedh_brain.page import gap_with_samples
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import DAY_SECONDS, positive_int

ATTRIBUTION = "Data provided by TopDeck.gg"


def _share(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _points(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


def _print_gap(gap: dict | None) -> None:
    if gap is None:
        print("selection gap: none (no covered entries in a tournament with a known cut, exact)")
        return
    print("selection gap:")
    print(f"  covered win rate: {_points(gap['covered win rate'])} ({gap['covered entries']} covered entries, estimate)")
    print(
        f"  all entries win rate: {_points(gap['all entries win rate'])} "
        f"({gap['all entries']} entries with a known cut, estimate)"
    )
    print(f"  covered conversion: {_points(gap['covered conversion'])} ({gap['covered entries']} covered entries, estimate)")
    print(
        f"  all entries conversion: {_points(gap['all entries conversion'])} "
        f"({gap['all entries']} entries with a known cut, estimate)"
    )


def _print_header(snapshot: Snapshot) -> None:
    window = snapshot.span()
    tournaments = len(snapshot.tournaments())
    if window is None:
        print("snapshot: no tournaments")
        return
    print(
        f"snapshot: {tournaments} tournaments, from {day_text(window[0])} to {day_text(window[1])} "
        f"({tournaments} tournaments, exact)"
    )


def _print_commander(snapshot: Snapshot, commanders: frozenset[str]) -> None:
    print(f"commander: {commander_label(commanders)}")
    stats = entry_stats(commander_entries(snapshot, commanders))
    if stats is None:
        print("no entries in this snapshot (0 entries, exact)")
        return
    note = "" if is_reliable(stats.entries) else " (not enough data to be reliable)"
    print(f"entries: {stats.entries} ({stats.entries} entries, exact){note}")
    print(
        f"meta share: {_share(meta_share(snapshot, commanders))} "
        f"({stats.entries} of {len(deck_entries(snapshot))} entries with a deck, estimate)"
    )
    selectors = f"{stats.known_cut_entries} entries in tournaments with a known top cut"
    print(f"win rate: {_share(win_rate(stats))} ({stats.wins + stats.draws + stats.losses} games, estimate)")
    print(f"conversion rate: {_share(conversion_rate(stats))} ({selectors}, estimate)")
    score = conversion_score(stats)
    print(f"conversion score: {'n/a' if score is None else round(score, 1)} ({selectors}, estimate)")


def _sized(snapshot: Snapshot, min_players: int | None) -> Snapshot:
    return snapshot if min_players is None else snapshot.min_players(min_players)


def _print_reference(
    full: Snapshot, commanders: frozenset[str], reference_entries: int, reference_days: int, min_players: int | None
) -> None:
    span = full.span()
    covered_days = 0 if span is None else (span[1] - span[0]) // DAY_SECONDS
    if covered_days < reference_days:
        print(
            f"not comparable: the snapshot covers {covered_days} days (exact), "
            f"the reference {reference_days} days (exact)"
        )
        return
    ours = entry_stats(commander_entries(_sized(full.last_days(reference_days), min_players), commanders))
    count = ours.entries if ours else 0
    print(
        f"last {reference_days} days: {count} entries ({count} entries, exact); "
        f"reference {reference_entries} ({reference_entries} entries, exact); "
        f"difference {count - reference_entries:+d} (exact)"
    )


def report(
    path: Path,
    commander: str | Iterable[str],
    *,
    reference_entries: int | None = None,
    reference_days: int | None = None,
    since_days: int | None = None,
    min_players: int | None = None,
) -> None:
    commanders = commander_identity(commander)
    full = Snapshot(path)
    snapshot = full if since_days is None else full.last_days(since_days)
    if since_days is not None:
        print(f"window: last {since_days} days before the newest saved tournament (exact)")
    if min_players is not None:
        print(f"filter: tournaments of {min_players}+ players (exact)")
        snapshot = _sized(snapshot, min_players)
    _print_header(snapshot)
    deck_coverage = coverage(snapshot)
    print(
        f"coverage: {100 * deck_coverage['share']:.1f}% "
        f"({deck_coverage['with a deck']} of {deck_coverage['entries']} entries, exact)"
    )
    _print_gap(gap_with_samples(snapshot))
    _print_commander(snapshot, commanders)
    if reference_entries is not None and reference_days is not None:
        _print_reference(full, commanders, reference_entries, reference_days, min_players)
    print(ATTRIBUTION)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--commander", required=True, help='a commander, or a partner pair as "Thrasios, Triton Hero / Tymna the Weaver"'
    )
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--reference-entries", type=int)
    parser.add_argument("--reference-days", type=int)
    parser.add_argument("--since-days", type=positive_int, help="only count tournaments from the last N days")
    parser.add_argument("--min-players", type=positive_int, help="only count tournaments of at least N players")
    args = parser.parse_args(argv)
    path = Path(args.snapshot) if args.snapshot else snapshot_path()
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    report(
        path,
        args.commander,
        reference_entries=args.reference_entries,
        reference_days=args.reference_days,
        since_days=args.since_days,
        min_players=args.min_players,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
