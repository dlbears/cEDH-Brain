#!/usr/bin/env python3
"""Stage, promote or roll back a local tournament bundle. Owner-initiated; no network."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cedh_brain.tournaments.bundle_import import BundleImportError, promote, rollback, stage_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "promote", "rollback"))
    parser.add_argument("--source", type=Path, help="the bundle folder to stage")
    parser.add_argument("--work", type=Path, required=True, help="staging and last-good folder")
    parser.add_argument("--live", type=Path, required=True, help="the live bundle folder")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "stage":
            if args.source is None:
                parser.error("stage needs --source")
            result = stage_bundle(args.source, args.work)
        elif args.action == "promote":
            result = promote(args.work, args.live)
        else:
            result = rollback(args.work, args.live)
    except BundleImportError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2) if args.json or isinstance(result, dict) else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
