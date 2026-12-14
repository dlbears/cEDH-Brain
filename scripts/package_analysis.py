"""Print the package report of one commander: the decks that hold (and do not hold) some cards, against the field.

The commander is --commander ("A / B" for a partner pair) or the commanders of --deck. Without --include, a deck's
main-deck non-basic cards are the include list, so a whole 99-card list usually matches no deck, and the report says so.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cedh_brain.cli import SourceError, print_report, read_source
from cedh_brain.commanders import commander_names, commander_set
from cedh_brain.config import NO_SNAPSHOT, resolve_snapshot
from cedh_brain.field.field import normalise_cards
from cedh_brain.field.package_report import package_report
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.importers.load import load_deck
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int

FETCH = default_fetch
NO_COMMANDER = 'the commander is empty: give a name, or a partner pair as "A / B"'
NO_FILTER_CARD = "name at least one --include or --exclude card"
DECK_WITHOUT_CARDS = "the deck has no main-deck non-basic cards"


def _deck_subject(source: str) -> tuple[frozenset[str], list[str]]:
    """The commanders of a deck and its main-deck non-basic cards, the default include list."""
    deck = load_deck(source, FETCH)
    if not deck.commanders:
        raise ImportFailed("the deck names no commander")
    commanders = commander_names(entry.name for entry in deck.commanders)
    return commanders, sorted(normalise_cards((entry.name for entry in deck.cards), commanders))


def _subject(args: argparse.Namespace) -> tuple[frozenset[str], list[str], bool]:
    """The commander set, the include list, and whether the include list came from the deck."""
    if args.commander is not None:
        return commander_set(args.commander), args.include, False
    commanders, deck_cards = _deck_subject(read_source(args.deck))
    if args.include:
        return commanders, args.include, False
    return commanders, deck_cards, True


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--commander", help='a commander, or a partner pair as "Thrasios, Triton Hero / Tymna the Weaver"')
    who.add_argument("--deck", help="a deck link, a path to a text file, or - for text on standard input")
    parser.add_argument("--include", action="append", default=[], metavar="CARD", help="a card every matching deck holds")
    parser.add_argument("--exclude", action="append", default=[], metavar="CARD", help="a card no matching deck holds")
    parser.add_argument("--any", dest="any_", action="append", default=[], metavar="CARD", help="a card shown, never a filter")
    window = parser.add_mutually_exclusive_group()
    window.add_argument(
        "--since-days", type=positive_int, default=180, help="field window before the newest saved tournament"
    )
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--data", type=Path, metavar="DIR", help="data directory holding topdeck/snapshot.jsonl.gz (default: the project's)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        commanders, include, from_deck = _subject(args)
    except SourceError as error:
        print(error, file=sys.stderr)
        return 1
    except ImportFailed as error:
        print(f"cannot load the deck: {error}", file=sys.stderr)
        return 1
    if not commanders:
        print(NO_COMMANDER, file=sys.stderr)
        return 1
    if not include and not args.exclude:
        reason = f"{DECK_WITHOUT_CARDS}: {NO_FILTER_CARD}" if from_deck else NO_FILTER_CARD
        print(reason, file=sys.stderr)
        return 1
    path = resolve_snapshot(None, args.data)
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    try:
        report = package_report(
            Snapshot(path),
            commanders,
            include=include,
            exclude=args.exclude,
            any_=args.any_,
            since_days=None if args.all_time else args.since_days,
            min_players=args.min_players,
            from_deck=from_deck,
        )
    except ValueError as error:
        print(f"cannot analyse the package: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
