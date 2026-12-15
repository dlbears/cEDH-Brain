"""Print the threat report of a pod: each commander's combos, play rates and win conditions, and the combos they share.

Give --commander 1 to 4 times: a commander, or a partner pair as "A / B". Each commander is read in its own field
over the same window; a commander with no field data says so, and the others still print.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cedh_brain.cli import print_report
from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.field.threat import pod_sets, threat_analysis
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int

FETCH = default_fetch


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--commander",
        action="append",
        required=True,
        metavar="NAME",
        help='a commander, or a partner pair as "A / B"; give 1 to 4 times',
    )
    window = parser.add_mutually_exclusive_group()
    window.add_argument(
        "--since-days", type=positive_int, default=180, help="field window before the newest saved tournament"
    )
    window.add_argument("--all-time", action="store_true", help="no window: every saved tournament")
    parser.add_argument("--min-players", type=positive_int, help="only tournaments of at least N players")
    parser.add_argument("--top", type=positive_int, help="the first N combos of each commander (default: every combo)")
    parser.add_argument("--refresh-combos", action="store_true", help="ask Commander Spellbook again")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--data", type=Path, metavar="DIR", help="data directory holding topdeck/snapshot.jsonl.gz (default: the project's)"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        pod_sets(args.commander)
    except ValueError as error:
        print(f"cannot analyse the threats: {error}", file=sys.stderr)
        return 1
    root = data_dir() if args.data is None else args.data
    path = resolve_snapshot(None, root)
    if not path.exists():
        print(NO_SNAPSHOT.format(path=path), file=sys.stderr)
        return 1
    report = threat_analysis(
        Snapshot(path),
        args.commander,
        cache_dir=root / "combos",
        fetch=FETCH,
        refresh=args.refresh_combos,
        since_days=None if args.all_time else args.since_days,
        min_players=args.min_players,
        top=args.top,
    )
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
