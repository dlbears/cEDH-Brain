"""Serve the workspace page locally: saved decks, versions, suggestions and every analysis, on 127.0.0.1 only."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cedh_brain.config import NO_SNAPSHOT, data_dir, resolve_snapshot
from cedh_brain.server import create_server
from cedh_brain.windows import positive_int
from cedh_brain.workspace.service import Workspace


def missing_snapshot(path: Path) -> str | None:
    if path.exists():
        return None
    return NO_SNAPSHOT.format(path=path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default=None, help="the tournament snapshot (default: topdeck/snapshot.jsonl.gz in the data folder)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", type=Path, default=None, help="the data folder for decks, suggestions and caches (default: the project's)")
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--window-days", type=positive_int, default=None, help="the window the page starts with, before the newest tournament (default 180)")
    window.add_argument("--all-time", action="store_true", help="start the page with no window: every saved tournament")
    parser.add_argument("--since-days", type=positive_int, help="same starting window as --window-days; refused when the two disagree")
    args = parser.parse_args(argv)
    if args.since_days is not None and args.window_days is not None and args.since_days != args.window_days:
        parser.error("--since-days and --window-days must name the same starting window")
    if args.all_time and args.since_days is not None:
        parser.error("--since-days and --all-time exclude each other")
    window_days = None if args.all_time else (args.window_days if args.window_days is not None else (args.since_days if args.since_days is not None else 180))
    folder = args.data if args.data is not None else data_dir()
    path = resolve_snapshot(args.snapshot, folder)
    message = missing_snapshot(path)
    if message:
        print(message, file=sys.stderr)
        return 1
    workspace = Workspace(path, folder, default_window_days=window_days)
    server = create_server(path, args.port, workspace=workspace)
    host, port = server.server_address
    print(f"serving at http://{host}:{port} from {path}", flush=True)
    print(f"data folder: {folder}", flush=True)
    for credit in workspace.config()["credits"]:
        print(credit, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
