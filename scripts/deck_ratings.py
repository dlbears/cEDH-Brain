"""Print one labelled report of a deck's card ratings, insights and its commander's field associations."""
from __future__ import annotations

import argparse
import json
import sys

from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.field.rating_report import rating_report
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int
from cedh_brain.cli import SourceError, print_report, read_source

FETCH = default_fetch


def make_store() -> CardStore:
    return CardStore(data_dir() / "cards", FETCH)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="a deck link, a path to a text file, or - for text on standard input")
    window = parser.add_mutually_exclusive_group()
    window.add_argument(
        "--since-days", type=positive_int, default=180, help="field window before the newest saved tournament"
    )
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--refresh-combos", action="store_true", help="ask Commander Spellbook again")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    try:
        source = read_source(args.source)
    except SourceError as error:
        print(error, file=sys.stderr)
        return 1
    path = resolve_snapshot()
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    try:
        report = rating_report(
            source,
            Snapshot(path),
            make_store(),
            data_dir() / "combos",
            FETCH,
            since_days=None if args.all_time else args.since_days,
            refresh_combos=args.refresh_combos,
            min_players=args.min_players,
        )
    except ImportFailed as error:
        print(f"cannot load the deck: {error}", file=sys.stderr)
        return 1
    except CardDataError as error:
        print(f"cannot read card data: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
