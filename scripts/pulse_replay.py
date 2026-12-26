"""Replay commander histories from the local tournament archive. Chat stays off; saved decks are optional."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.pulse.profiles import build_profile, profiles_for
from cedh_brain.pulse.watchlist import Watchlist, load_watchlist, save_watchlist, watchlist_path
from cedh_brain.snapshot import Snapshot


def missing_snapshot(path: Path) -> str | None:
    if path.exists():
        return None
    return NO_SNAPSHOT.format(path=path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default=None, help="the tournament snapshot (default: the usual field snapshot)")
    parser.add_argument("--data", type=Path, default=None, help="the data folder for the watchlist (default: the project's)")
    parser.add_argument("--commander", default=None, help="one commander or partner pair; default: every active watch")
    parser.add_argument("--as-of", type=int, default=None, help="replay as of this Unix instant")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--seed", action="store_true", help="replace the watchlist with the archive seed")
    parser.add_argument("--add", default=None, help="add a commander to the watchlist")
    parser.add_argument("--remove", default=None, help="remove a commander from the watchlist")
    parser.add_argument("--pause", default=None, help="pause a commander")
    parser.add_argument("--pin", default=None, help="pin a commander")
    parser.add_argument("--top-n", type=int, default=None, help="change the seed size for a watched commander")
    parser.add_argument("--min-players", type=int, default=None, help="change the size floor for a watched commander")
    args = parser.parse_args(argv)
    folder = args.data if args.data is not None else data_dir()
    path = resolve_snapshot(args.snapshot, folder)
    message = missing_snapshot(path)
    if message:
        print(message, file=sys.stderr)
        return 1
    snapshot = Snapshot(path)
    store = watchlist_path(folder)
    watches = Watchlist.seed(snapshot) if args.seed or not store.is_file() else load_watchlist(store, snapshot)
    if args.seed:
        watches = Watchlist.seed(snapshot)
    if args.add:
        watches.add(args.add)
    if args.remove:
        watches.remove(args.remove)
    if args.pause:
        watches.pause(args.pause)
    if args.pin:
        watches.pin(args.pin)
    target = args.commander or args.pin or args.pause
    if target and (args.top_n is not None or args.min_players is not None):
        changes = {}
        if args.top_n is not None:
            changes["top_n"] = args.top_n
        if args.min_players is not None:
            changes["min_players"] = args.min_players
        watches.update(target, **changes)
    save_watchlist(watches, store)
    if args.commander:
        profiles = [build_profile(snapshot, args.commander, as_of=args.as_of)]
    else:
        profiles = profiles_for(snapshot, [watch.commander_key for watch in watches.active()], as_of=args.as_of)
    payload = {
        "chat": "off",
        "watches": watches.to_dicts(),
        "profiles": [profile.to_dict() for profile in profiles],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print(f"{len(profiles)} commander profiles from the archive; chat off")
    for profile in profiles:
        movement = profile.movement
        line = f"{profile.commander_key}: {profile.named} named, {profile.complete} complete"
        if movement:
            prev = movement["previous"]
            recent = movement["recent"]
            line += f"; {movement['card']} {prev['lists']}/{prev['of']} → {recent['lists']}/{recent['of']}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
