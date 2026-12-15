"""Print a deck's mock primer: calculated sections regenerated now, narrative sections kept with the deck they were written for.

--set-section writes one narrative section (the builder agent's only write) stamped with the deck's current
fingerprint. Narrative sections are never rewritten here; a changed deck shows them marked STALE.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.cli import SourceError, read_source
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.deckstats.report import deck_report_of
from cedh_brain.field.rating_report import rating_report_of
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.importers.load import load_deck
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.primer import (
    NarrativeFileError,
    NarrativeSection,
    Primer,
    deck_fingerprint,
    read_narrative,
    render,
    write_narrative,
)
from cedh_brain.snapshot import Snapshot
from cedh_brain.store.decks import DeckStore
from cedh_brain.windows import positive_int


def deck_store() -> DeckStore:
    return DeckStore(data_dir() / "decks")

FETCH = default_fetch
NO_TEXT = "the section text is empty"
NO_NARRATIVE_FILE = "--set-section needs --narrative PATH"
NO_COMMANDER = "no commander"


@dataclass(frozen=True)
class Args:
    source: str | None
    deck_id: str | None
    version: int | None
    narrative: Path | None
    since_days: int | None
    min_players: int | None
    refresh_combos: bool


@dataclass(frozen=True)
class Loaded:
    deck: object
    source: str
    version: int | None


def _load(args: Args) -> Loaded:
    """A saved deck by id and version, or a deck from a link, a file or standard input."""
    if args.deck_id is not None:
        version = deck_store().load(args.deck_id, args.version)
        return Loaded(version.deck, f"saved deck {args.deck_id} version {version.number}", version.number)
    source = read_source(args.source)
    return Loaded(load_deck(source, FETCH), "standard input" if args.source == "-" else args.source, None)


def make_store() -> CardStore:
    return CardStore(data_dir() / "cards", FETCH)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", nargs="?", help="a deck link, a path to a text file, or - for text on standard input"
    )
    parser.add_argument("--deck-id", metavar="ID", help="a saved deck to prime instead of a source")
    parser.add_argument("--version", type=positive_int, metavar="N", help="which saved version (default: the latest)")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--since-days", type=positive_int, default=180, help="field window before the newest saved tournament")
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--refresh-combos", action="store_true", help="ask Commander Spellbook again")
    parser.add_argument("--narrative", type=Path, metavar="PATH", help="the narrative file for this deck")
    parser.add_argument("--set-section", metavar="TITLE", help="write one narrative section with this title")
    parser.add_argument("--text-file", metavar="PATH", help="the section text, from a file or - for standard input")
    return parser


def _reports(args: Args, deck):
    snapshot = resolve_snapshot()
    if not snapshot.exists():
        raise SourceError(NO_SNAPSHOT.format(path=snapshot))
    combos = data_dir() / "combos"
    deck_part = deck_report_of(deck, make_store(), combos, FETCH, args.refresh_combos)
    rating_part = rating_report_of(
        deck,
        Snapshot(snapshot),
        make_store(),
        combos,
        FETCH,
        since_days=args.since_days,
        refresh_combos=args.refresh_combos,
        min_players=args.min_players,
    )
    return deck_part, rating_part


def _build(args: Args) -> str:
    loaded = _load(args)
    deck, source, version = loaded.deck, loaded.source, loaded.version
    fingerprint = deck_fingerprint(deck)
    deck_part, rating_part = _reports(args, deck)
    credits = tuple(dict.fromkeys([*deck_part.credits, *rating_part.credits]))
    sections = tuple(
        (title, basis, tuple(lines)) for title, basis, lines in [*deck_part.sections(), *rating_part.sections()]
    )
    narrative = tuple(read_narrative(args.narrative)) if args.narrative else ()
    primer = Primer(
        title=" / ".join(entry.name for entry in deck.commanders) or NO_COMMANDER,
        source=source,
        fingerprint=fingerprint,
        version=version,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        sections=sections,
        credits=credits,
        narrative=narrative,
    )
    return render(primer)


def _set_section(args: Args, title: str, text_file: str) -> str:
    if args.narrative is None:
        raise SourceError(NO_NARRATIVE_FILE)
    text = sys.stdin.read() if text_file == "-" else Path(text_file).read_text(encoding="utf-8")
    if not text.strip():
        raise SourceError(NO_TEXT)
    loaded = _load(args)
    fingerprint = deck_fingerprint(loaded.deck)
    section = NarrativeSection(
        title=title,
        text=text.strip(),
        fingerprint=fingerprint,
        version=loaded.version,
        written_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    write_narrative(args.narrative, section)
    return f"saved the section {title!r} for deck fingerprint {fingerprint}"


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    raw = parser.parse_args(argv)
    if raw.text_file is not None and raw.set_section is None:
        parser.error("--text-file needs --set-section TITLE")
    if raw.source is None and raw.deck_id is None:
        parser.error("give a deck source or --deck-id ID")
    args = Args(
        source=raw.source,
        deck_id=raw.deck_id,
        version=raw.version,
        narrative=raw.narrative,
        since_days=None if raw.all_time else raw.since_days,
        min_players=raw.min_players,
        refresh_combos=raw.refresh_combos,
    )
    try:
        if raw.set_section is not None:
            print(_set_section(args, raw.set_section, raw.text_file or "-"))
        else:
            print(_build(args), end="")
    except (SourceError, ImportFailed, CardDataError, NarrativeFileError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
