"""Save tournament records from TopDeck.gg in a local snapshot, one date window at a time."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from cedh_brain.config import TOPDECK_KEY, MissingSecret, load_secret, snapshot_path
from cedh_brain.fieldstats import coverage
from cedh_brain.snapshot import Skipped, Snapshot, is_complete, normalise
from cedh_brain.sources.topdeck import SECONDS_BETWEEN_REQUESTS, TopDeckClient
from cedh_brain.windows import positive_int, split, unix_days_ago

ATTRIBUTION = "Data provided by TopDeck.gg"

UNITS = {
    "requests": "requests",
    "tournaments received": "tournaments",
    "seconds": "seconds",
    "bytes on disk": "bytes",
    "tournaments": "tournaments",
    "entries": "entries",
    "entries with a complete deck": "entries",
    "skipped malformed records": "records",
}


def fetch_snapshot(client: TopDeckClient, path: Path, *, days: int, window_days: int, now: int | None = None) -> dict:
    if days <= 0:
        raise ValueError("days must be positive")
    end = now if now is not None else int(time.time())
    start = unix_days_ago(days, now=end)
    snapshot = Snapshot(path)
    skipped = Skipped()
    requests = 0
    tournaments_received = 0
    started = time.monotonic()
    first = True
    for window_start, window_end in split(start, end, window_days):
        if not first:
            client.wait(SECONDS_BETWEEN_REQUESTS)
        first = False
        standings_raw = client.tournaments_between(window_start, window_end)
        client.wait(SECONDS_BETWEEN_REQUESTS)
        rounds_raw = client.tournaments_between(window_start, window_end, with_rounds=True)
        requests += 2
        tournaments_received += len(standings_raw) + len(rounds_raw)
        snapshot.merge(normalise(standings_raw, rounds_raw, now=end, skipped=skipped))
        snapshot.save()
    tournaments = snapshot.tournaments()
    standings = [standing for tournament in tournaments for standing in tournament.standings]
    return {
        "requests": requests,
        "tournaments received": tournaments_received,
        "seconds": round(time.monotonic() - started),
        "bytes on disk": path.stat().st_size if path.exists() else 0,
        "tournaments": len(tournaments),
        "entries": len(standings),
        "entries with a complete deck": sum(1 for standing in standings if is_complete(standing)),
        "coverage share": coverage(snapshot)["share"],
        "skipped malformed records": skipped.count,
    }


def print_summary(summary: dict) -> None:
    for name, value in summary.items():
        if name == "skipped malformed records":
            if value:
                print(f"{name}: {value} ({value} records, exact)")
            continue
        if name == "coverage share":
            print(
                f"{name}: {100 * value:.1f}% "
                f"({summary['entries with a complete deck']} of {summary['entries']} entries, exact)"
            )
            continue
        print(f"{name}: {value} ({value} {UNITS.get(name, name)}, exact)")
    print(ATTRIBUTION)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=positive_int, default=365, help="how many days back to download")
    parser.add_argument(
        "--window-days",
        type=positive_int,
        default=14,
        help="days per request; 45 is the proven ceiling and 60 returns HTTP 500",
    )
    parser.add_argument("--out", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, secret=load_secret, client_for=TopDeckClient) -> int:
    args = parse_args(argv)
    path = Path(args.out) if args.out else snapshot_path()
    try:
        key = secret(TOPDECK_KEY)
    except MissingSecret as error:
        print(f"cannot download tournament data: {error}", file=sys.stderr)
        return 1
    summary = fetch_snapshot(client_for(key), path, days=args.days, window_days=args.window_days)
    print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
