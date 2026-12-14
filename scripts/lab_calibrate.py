"""Run the statistics lab's calibration: do the interval, shrinkage, ratings and card pairs do what they claim?

Each table simulates fields with a known truth (cedh_brain.lab.simulate) and runs the real statistics on them. Text by
default, JSON with --json. --quick runs a few fields per table in seconds; the default runs --runs fields per
scenario, which takes a few minutes. --profile adds the Kinnan 180-day field's shape beside the simulated default
(needs the snapshot in CEDH_BRAIN_DATA).
"""

from __future__ import annotations

import argparse
import json
import sys

from cedh_brain.config import NO_SNAPSHOT, resolve_snapshot
from cedh_brain.field.field import CommanderField, build_field
from cedh_brain.lab.calibrate import DEFAULT_RUNS, profile_table, render, run_all
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import positive_int

KINNAN = "Kinnan, Bonder Prodigy"


def _kinnan_field() -> CommanderField:
    path = resolve_snapshot()
    if not path.exists():
        raise SystemExit(NO_SNAPSHOT.format(path=path))
    return build_field(Snapshot(path), [KINNAN], since_days=180)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="a few fields per table, in seconds")
    parser.add_argument("--runs", type=positive_int, default=DEFAULT_RUNS, help="simulated fields per scenario")
    parser.add_argument("--seed", type=int, default=1, help="the first seed; run i uses seed + i")
    parser.add_argument("--json", action="store_true", help="print the tables as JSON")
    parser.add_argument("--profile", action="store_true", help="add the Kinnan field's shape beside the default")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    tables = run_all(runs=args.runs, seed=args.seed, quick=args.quick)
    if args.profile:
        tables.append(profile_table(_kinnan_field(), seed=args.seed))
    if args.json:
        print(json.dumps([table.to_dict() for table in tables], indent=2))
    else:
        print("\n\n".join(render(table) for table in tables))
    return 0


if __name__ == "__main__":
    sys.exit(main())
