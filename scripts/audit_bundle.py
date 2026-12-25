#!/usr/bin/env python3
"""Print a read-only audit of the local tournament bundle. Does not use the network."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cedh_brain.config import resolve_snapshot
from cedh_brain.tournaments.audit import audit_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=None, help="the tournament database or snapshot to audit")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    path = args.snapshot or resolve_snapshot()
    if not path.exists():
        print(f"no snapshot at {path}", file=sys.stderr)
        return 1
    report = audit_bundle(path).to_dict()
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"events: {report['events']} (exact)")
    print(f"entries: {report['entries']} (exact); named commanders: {report['named']}; complete decks: {report['complete']}")
    print(
        f"cuts: {report['positive_cuts']} positive, {report['zero_cuts']} verified zero, "
        f"{report['unknown_cuts']} unknown; memberships {report['cut_memberships']} (exact)"
    )
    print(
        f"discrepancies: {report['duplicate_events']} duplicate events, "
        f"{report['missing_player_ids']} missing player ids, "
        f"{report['unresolved_commanders']} entries without a commander, "
        f"{report['size_mismatches']} catalog size mismatches (exact)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
