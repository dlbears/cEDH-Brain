#!/usr/bin/env python3
"""Fill EDHTop16 tournaments the HTML crawl left missing, using the GraphQL API.

Reads EDHTOP16_API_TOKEN from the environment. The token is not printed.
One process writes each day file. A stored page is not requested again.
"""

from __future__ import annotations

import argparse
import multiprocessing
import sys
from pathlib import Path

from cedh_brain.config import tournament_bundle, tournament_db_path
from cedh_brain.tournaments.archive import ArchiveIndex, Database
from cedh_brain.tournaments.edh_api import EdhApi, store_tournament, token_from_env
from cedh_brain.tournaments.scrape import (
    Blocked,
    FetchFailed,
    HostPace,
    _Halted,
    _pending_by_day,
    complete_tids,
    ordered_days,
    spread_days,
)


def _lookup(database: Database, archive: ArchiveIndex, url: str):
    local = database.get_page(url)
    if local is not None and local[0] == 200:
        return local
    if archive.location(url) not in (None, database.path):
        found = archive.get(url)
        if found is not None:
            return found
    return local


def _redact(text: str) -> str:
    import os

    for name in ("EDHTOP16_API_TOKEN", "CEDH_PROXY_PASSWORD", "CEDH_PROXY_USERNAME"):
        secret = os.environ.get(name, "")
        if secret:
            text = text.replace(secret, "***")
    return text


def _process(days, pending, day_dir, archive_paths, gap, stop, lock, nxt, print_lock, results) -> None:
    failures: list[str] = []
    try:
        pace = HostPace(gap, lock=lock, nxt=nxt)
        archive = ArchiveIndex()
        for file in archive_paths:
            try:
                archive.add_file(Path(file))
            except Exception:
                continue

        def opener(url, payload, headers):
            if stop.is_set():
                raise _Halted()
            pace.wait()
            from cedh_brain.tournaments.edh_api import _urlopen

            return _urlopen(url, payload, headers)

        api = EdhApi(token_from_env(), opener)
        for day in days:
            rows = list(pending[day])
            part = 1
            while rows and not stop.is_set():
                name = f"{day}.duckdb" if part == 1 else f"{day}-{part}.duckdb"
                path = Path(day_dir) / name
                while path.is_file() and path.stat().st_size >= 90_000_000:
                    part += 1
                    name = f"{day}-{part}.duckdb"
                    path = Path(day_dir) / name
                database = Database(path)
                try:
                    while rows and not stop.is_set():
                        if database.counts()["tournaments"] and database.file_size() >= 90_000_000:
                            break
                        tid, tournament_name, started_at = rows.pop(0)

                        def lookup(url, database=database):
                            return _lookup(database, archive, url)

                        try:
                            store_tournament(database, api, tid, tournament_name, started_at, lookup)
                        except _Halted:
                            stop.set()
                            break
                        except Blocked as blocked:
                            stop.set()
                            results.put((0, [f"blocked {blocked.status} {blocked.url}"], True))
                            return
                        except FetchFailed as failed:
                            failures.append(f"{failed.note} {failed.url}")
                            if len(failures) >= 5:
                                stop.set()
                                break
                        with print_lock:
                            print(f"tournament {day} {tid}", flush=True)
                finally:
                    database.checkpoint()
                    database.close()
                if rows:
                    part += 1
        results.put((1, failures, len(failures) >= 5))
    except Exception as error:
        results.put((0, [f"{_redact(error.__class__.__name__)}: {_redact(str(error))}"], True))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=None, help="the DuckDB file (default: tournaments.duckdb in the project)")
    parser.add_argument("--since", default="2025-12-13", help="skip tournaments whose UTC day is before YYYY-MM-DD")
    parser.add_argument("--until", default="2026-12-13", help="skip tournaments whose UTC day is after YYYY-MM-DD")
    parser.add_argument("--workers", type=int, default=8, help="how many day files to write at once")
    parser.add_argument("--delay", type=float, default=0.05, help="seconds between API request starts, shared by the workers")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        token_from_env()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    path = args.database if args.database is not None else tournament_db_path()
    done = complete_tids(tournament_bundle(path))
    by_day = _pending_by_day(path, done)
    days = ordered_days(by_day, args.since)
    days = [day for day in days if day <= args.until]
    workers = args.workers
    buckets = spread_days(days, workers)
    if not buckets:
        print("no missing tournaments")
        return 0
    print(f"api fill for {sum(len(by_day[day]) for day in days)} tournaments on {len(days)} days", flush=True)
    pending_days = set(days)
    day_dir = path.parent / "tournament-days"
    shared = []
    for file in tournament_bundle(path):
        stem = file.name.removesuffix(".duckdb")
        if stem[:10] in pending_days:
            continue
        shared.append(str(file))
    context = multiprocessing.get_context("fork")
    stop = context.Event()
    print_lock = context.Lock()
    results = context.Queue()
    lock, nxt = context.Lock(), context.Value("d", 0.0)
    processes = []
    for bucket in buckets:
        subset = {day: by_day[day] for day in bucket}
        process = context.Process(
            target=_process,
            args=(bucket, subset, str(day_dir), shared, args.delay, stop, lock, nxt, print_lock, results),
        )
        process.start()
        processes.append(process)
    for process in processes:
        process.join()
    failed = False
    for _worker in processes:
        _ok, messages, stopped = results.get()
        for message in messages:
            print(_redact(message), flush=True)
        failed = failed or stopped
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
