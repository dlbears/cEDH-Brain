"""Draw one chat visual for a deck from the same chart data and report numbers the page uses.

Kinds: `ratings` (the cards' shrunk win-rate differences as a forest), `composition` (card types and lands against
the field's middle half), `curve` (the mana curve against the field's middle half). Every number comes from the
library; an unknown value stays "n/a (reason)" and is never drawn as 0.
"""
from __future__ import annotations

import argparse
import json
import sys

from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.charts.data import composition_curve, composition_type_bars, ratings_forest
from cedh_brain.charts.svg import to_svg
from cedh_brain.cli import SourceError, read_source
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.field.rating_report import rating_report_of
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.importers.load import load_deck
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int

FETCH = default_fetch


def make_store() -> CardStore:
    return CardStore(data_dir() / "cards", FETCH)


def _chart(kind: str, deck, args: argparse.Namespace, path) -> dict:
    payload = rating_report_of(
        deck,
        Snapshot(path),
        make_store(),
        data_dir() / "combos",
        FETCH,
        since_days=None if args.all_time else args.since_days,
        min_players=args.min_players,
    ).to_dict()
    if kind == "ratings":
        return ratings_forest(payload["ratings"])
    if kind == "composition":
        return composition_type_bars(payload["composition"])
    return composition_curve(payload["composition"])


def _table(chart: dict) -> str:
    header, *rows = chart["table"]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    notes = chart.get("notes") or []
    return "\n".join([*lines, *(f"- {note}" for note in notes)])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("ratings", "composition", "curve"), help="which visual to draw")
    parser.add_argument("source", help="a deck link, a path to a text file, or - for text on standard input")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--since-days", type=positive_int, default=180, help="field window before the newest saved tournament")
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--width", type=int, default=640, help="the SVG's width")
    parser.add_argument("--height", type=int, default=360, help="the SVG's height")
    parser.add_argument("--json", action="store_true", help="print the chart data instead of the drawing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    path = resolve_snapshot()
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    try:
        deck = load_deck(read_source(args.source), FETCH)
        chart = _chart(args.kind, deck, args, path)
    except (SourceError, ImportFailed, CardDataError) as error:
        print(error, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(chart, indent=2, ensure_ascii=False))
    else:
        print(to_svg(chart, args.width, args.height))
        print()
        print(_table(chart))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
