"""Print one labelled comparison of two decks: their cards, compositions, mana, tags, combos and field ratings.

Each deck is a deck link, a path to a text file, or - for text on standard input (only one of the two may be -).
Field ratings need a snapshot, and each deck's commander field, from scripts/topdeck_fetch.py.
"""
from __future__ import annotations

import argparse
import json
import sys

from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.cli import SourceError, read_source
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.field.deck_compare import deck_comparison
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int

FETCH = default_fetch


def make_store() -> CardStore:
    return CardStore(data_dir() / "cards", FETCH)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", help="the first deck: a link, a path to a text file, or - for standard input")
    parser.add_argument("second", help="the second deck: a link, a path to a text file, or - for standard input")
    window = parser.add_mutually_exclusive_group()
    window.add_argument(
        "--since-days", type=positive_int, default=180, help="field window before the newest saved tournament"
    )
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--refresh-combos", action="store_true", help="ask Commander Spellbook again")
    parser.add_argument("--json", action="store_true", help="print the comparison as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        first, second = read_source(args.first), read_source(args.second)
    except SourceError as error:
        print(error, file=sys.stderr)
        return 1
    path = resolve_snapshot()
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    try:
        report = deck_comparison(
            first,
            second,
            make_store(),
            Snapshot(path),
            data_dir() / "combos",
            FETCH,
            since_days=None if args.all_time else args.since_days,
            min_players=args.min_players,
            refresh_combos=args.refresh_combos,
        )
    except ImportFailed as error:
        print(f"cannot load a deck: {error}", file=sys.stderr)
        return 1
    except CardDataError as error:
        print(f"cannot read card data: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print("\n".join(report.lines()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
