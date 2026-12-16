#!/usr/bin/env python3
"""Pull per-entry top cuts from stats.cedh.events onto the standings already stored.

Matches the tournament id to the EDHTop16 slug and each entry on standing plus wins, draws,
and losses. Writes this database's player id into ``cuts`` with ``top_cut`` and ``cut_known``.
A stored response is not requested again. Does not call TopDeck and does not read a token.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cedh_brain.config import tournament_bundle, tournament_cuts_path, tournament_db_path
from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.cedh_events import load_stored, pull_cuts, urlopen_get
from cedh_brain.tournaments.scrape import Blocked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=None, help="the cuts database (default: tournament-cuts.duckdb)")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between requests to stats.cedh.events")
    parser.add_argument("--workers", type=int, default=8, help="event requests in flight at once")
    args = parser.parse_args(argv)
    main_db = tournament_db_path()
    cuts_path = args.database or tournament_cuts_path(main_db)
    stored = load_stored(tournament_bundle(main_db))
    database = Database(cuts_path)
    try:
        from cedh_brain.tournaments.scrape import HostPace

        pace = HostPace(args.delay)

        def opener(url: str) -> tuple[int, bytes]:
            pace.wait()
            return urlopen_get(url)

        stats = pull_cuts(database, stored, opener, workers=max(1, args.workers))
    except Blocked as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 2
    finally:
        database.close()
    print(
        f"stored tournaments: {stats.stored}; listed: {stats.listed}; "
        f"not on the list: {stats.absent}; unmatched: {stats.unmatched}"
    )
    print(
        f"known top cuts: {stats.known_top_cuts} ({stats.cut_entries} entries); "
        f"known empty cuts: {stats.known_empty}; responses archived this run: {stats.archived}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
