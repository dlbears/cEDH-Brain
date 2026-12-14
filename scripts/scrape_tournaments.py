"""Scrape TopDeck and EDHTop16 into the tournament database, one page at a time.

Pages already in the database are not requested again. A TopDeck tournament or decklist
already stored from EDHTop16 is not requested either. A block or a challenge stops that site.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from cedh_brain.config import tournament_bundle, tournament_db_path
from cedh_brain.fetch import USER_AGENT
from cedh_brain.snapshot import Snapshot, is_complete
from cedh_brain.tournaments.archive import ArchiveIndex, Database
from cedh_brain.tournaments.parse import index_page_url
from cedh_brain.tournaments.scrape import (
    GRAPHQL_URL,
    ORIGIN,
    FetchFailed,
    HostPace,
    PageClient,
    ScrapeStats,
    _Halted,
    proxy_from_env,
    _pending_by_day,
    complete_tids,
    note_topdeck,
    ordered_days,
    scrape,
    scrape_assigned_days,
    scrape_days,
    spread_days,
)
from cedh_brain.windows import positive_int

# Pages fetched while learning the sites, so this run does not ask for them again.
_SEEDS = (
    ("https://edhtop16.com/", "/tmp/cedh-probe/edhtop16.com_.html", 200, "edhtop16", None),
    ("https://edhtop16.com/tournaments", "/tmp/cedh-probe/edhtop16.com_tournaments.html", 200, "edhtop16", None),
    ("https://edhtop16.com/tournament/grindhain-i-day-2", "/tmp/cedh-probe/edhtop16-grindhain.html", 200, "edhtop16", None),
    (
        "https://edhtop16.com/tournament/mana-masters-winter-2026/decklist/1N4T28IVAAM7AP2SFVI1ceizYt73",
        "/tmp/cedh-probe/edhtop16.com_tournament_mana-masters-winter-2026_decklist_1N4T28IVAAM7AP2SFVI1ceizYt73.html",
        200,
        "edhtop16",
        None,
    ),
    (index_page_url("100"), "/tmp/cedh-probe/load-more.bin", 200, "edhtop16", GRAPHQL_URL),
    (index_page_url("148"), "/tmp/cedh-probe/cursor-148.json", 200, "edhtop16", GRAPHQL_URL),
    ("https://topdeck.gg/results/magic-the-gathering", "/tmp/cedh-probe/topdeck.gg_results_magic-the-gathering.html", 200, "topdeck", None),
    ("https://topdeck.gg/sitemaps/pages.xml", "/tmp/cedh-probe/pages.xml", 200, "topdeck", None),
    ("https://topdeck.gg/sitemaps/events/2026-12.xml", "/tmp/cedh-probe/2026-12.xml", 200, "topdeck", None),
    ("https://topdeck.gg/sitemaps/events/2026-11.xml", "/tmp/cedh-probe/2026-11.xml", 200, "topdeck", None),
    ("https://topdeck.gg/bracket/monday-night-cedh-591", "/tmp/cedh-probe/topdeck.gg_bracket_monday-night-cedh-591.html", 403, "topdeck", None),
    (
        "https://topdeck.gg/deck/the-wizards-of-oss-2/MNGFFwe4fWgKSAGW50hg9ahuVJl2",
        "/tmp/cedh-probe/topdeck.gg_deck_the-wizards-of-oss-2_MNGFFwe4fWgKSAGW50hg9ahuVJl2.html",
        403,
        "topdeck",
        None,
    ),
)


def _seed(database: Database) -> None:
    for url, path, status, source, fetched_url in _SEEDS:
        file = Path(path)
        if not file.is_file() or database.get_page(url) is not None:
            continue
        body = file.read_bytes()
        database.put_page(url, source=source, status=status, body=body, fetched_url=fetched_url, content_type=None)
        if status == 403:
            database.put_block(url, status, "HTTP 403")


class _Browser(PageClient):
    def __init__(self, proxy: dict[str, str] | None = None) -> None:
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        launch = {"headless": True}
        if proxy is not None:
            launch["proxy"] = proxy
        self._browser = self._playwright.chromium.launch(**launch)
        self._context = self._browser.new_context(user_agent=USER_AGENT, locale="en-US")

    def close(self) -> None:
        self._browser.close()
        self._playwright.stop()

    def _once(self, logical_url: str, post: dict | None) -> tuple[int, bytes, str]:
        if post is None:
            response = self._context.request.get(
                logical_url,
                headers={"user-agent": USER_AGENT, "accept": "text/html"},
                timeout=45_000,
            )
            return response.status, response.body(), response.headers.get("content-type", "text/html")
        response = self._context.request.post(
            GRAPHQL_URL,
            data=json.dumps(post),
            headers={
                "content-type": "application/json",
                "accept": "application/json",
                "user-agent": USER_AGENT,
                "origin": ORIGIN,
                "referer": f"{ORIGIN}/tournaments",
            },
            timeout=45_000,
        )
        return response.status, response.body(), response.headers.get("content-type", "application/json")

    def fetch(self, logical_url: str, post: dict | None = None) -> tuple[int, bytes, str]:
        from playwright.sync_api import Error as PlaywrightError

        note = "timeout"
        for attempt in (1, 2):
            try:
                return self._once(logical_url, post)
            except PlaywrightError as error:
                note = "timeout" if error.__class__.__name__ == "TimeoutError" else str(error)
            if attempt == 1:
                time.sleep(2)
        raise FetchFailed(logical_url, note)


def _add(total: ScrapeStats, part: ScrapeStats) -> None:
    total.fetched += part.fetched
    total.from_archive += part.from_archive
    total.stopped_for_size = total.stopped_for_size or part.stopped_for_size
    if part.blocked is not None and total.blocked is None:
        total.blocked = part.blocked


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=None, help="the DuckDB file (default: tournaments.duckdb in the project)")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds to wait after each fetched page")
    parser.add_argument(
        "--max-bytes",
        type=positive_int,
        default=90_000_000,
        help="stop before fetching another page once the database is at least this many bytes; useful under GitHub's 100 MB limit",
    )
    parser.add_argument(
        "--by-day",
        action="store_true",
        help="write the remaining tournaments into tournament-days, one day per file, and leave the main database unchanged",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="with --by-day, skip tournaments whose UTC day is before YYYY-MM-DD",
    )
    parser.add_argument(
        "--workers",
        type=positive_int,
        default=1,
        help="with --by-day, how many days to write at once; requests to one host still start at least --delay seconds apart",
    )
    parser.add_argument(
        "--direct-workers",
        type=int,
        default=0,
        help="with --workers, how many of those workers connect directly; the rest use CEDH_PROXY_SERVER when it is set",
    )
    parser.add_argument(
        "--proxy-delay",
        type=float,
        default=None,
        help="seconds between request starts for the proxied workers; defaults to --delay",
    )
    return parser


def _report(path: Path, counts: dict[str, int], size: int, blocks: list[tuple[str, int, str]], stats: ScrapeStats) -> None:
    print(f"fetched {stats.fetched} pages; served {stats.from_archive} from the archive")
    print("tables: " + ", ".join(f"{name} {count}" for name, count in counts.items()))
    print(f"database {path} is {size} bytes")
    for url, status, note in blocks:
        print(f"blocked {status} {url} ({note})")
    for failure in stats.failures or ():
        print(f"failed {failure}")
    if stats.stopped_for_size:
        done = counts["tournaments"]
        catalog = counts["catalog"]
        print(f"stopped for size after {done} of {catalog} tournaments in the list")
        if done and catalog > done:
            projected = size * catalog // done
            print(f"at this size per tournament, all {catalog} would be about {projected} bytes")
    if path.is_file() and counts["tournaments"]:
        snapshot = Snapshot(path)
        span = snapshot.span()
        tournaments = snapshot.tournaments()
        complete = sum(1 for tournament in tournaments for standing in tournament.standings if is_complete(standing))
        entries = sum(len(tournament.standings) for tournament in tournaments)
        print(f"snapshot {len(tournaments)} tournaments, {entries} entries, {complete} complete decks, credit {snapshot.credit}")
        if span is not None:
            print(f"span {span[0]} to {span[1]}")


def _pending_file(path: Path, pending_days: set[str]) -> bool:
    stem = path.name.removesuffix(".duckdb")
    day = stem[:10]
    return len(stem) >= 10 and day in pending_days


def _redact(text: str) -> str:
    for name in ("CEDH_PROXY_PASSWORD", "CEDH_PROXY_USERNAME"):
        secret = os.environ.get(name, "")
        if secret:
            text = text.replace(secret, "***")
    return text


def _day_process(days, pending, day_dir, archive_paths, delay, max_bytes, stop, lock, nxt, print_lock, results, use_proxy) -> None:
    """One process, its own browser, and only its own day files."""
    browser = None
    try:
        pace = HostPace(delay, lock=lock, nxt=nxt)
        archive = ArchiveIndex()
        for file in archive_paths:
            archive.add_file(Path(file))
        for day in days:
            part = 1
            while True:
                name = f"{day}.duckdb" if part == 1 else f"{day}-{part}.duckdb"
                file = Path(day_dir) / name
                if not file.is_file():
                    break
                archive.add_file(file)
                part += 1

        def wait() -> None:
            if stop.is_set():
                raise _Halted()
            pace.wait()

        def progress(message: str) -> None:
            with print_lock:
                print(message, flush=True)

        browser = _Browser(proxy_from_env() if use_proxy else None)
        stats = scrape_assigned_days(
            list(days),
            pending,
            Path(day_dir),
            browser,
            wait,
            archive,
            max_bytes=max_bytes,
            progress=progress,
        )
        if stats.blocked is not None:
            stop.set()
        blocked = None if stats.blocked is None else (stats.blocked.status, stats.blocked.note, stats.blocked.url)
        results.put((stats.fetched, stats.from_archive, list(stats.failures or []), blocked, stats.stopped_for_failures))
    except Exception as error:
        results.put((0, 0, [f"{_redact(error.__class__.__name__)}: {_redact(str(error))}"], None, True))
    finally:
        if browser is not None:
            browser.close()


def _main_parallel(args, path: Path) -> int:
    """Several day writers. TopDeck is not contacted, and no two writers open the same file."""
    done = complete_tids(tournament_bundle(path))
    by_day = _pending_by_day(path, done)
    days = ordered_days(by_day, args.since)
    buckets = spread_days(days, args.workers)
    if not buckets:
        print("fetched 0 pages; served 0 from the archive")
        return 0
    pending_days = set(days)
    shared = [str(file) for file in tournament_bundle(path) if not _pending_file(file, pending_days)]
    day_dir = path.parent / "tournament-days"
    direct_count = min(max(args.direct_workers, 0), len(buckets))
    proxy_count = len(buckets) - direct_count
    if proxy_count and proxy_from_env() is None:
        print("proxied workers need CEDH_PROXY_SERVER, CEDH_PROXY_USERNAME, and CEDH_PROXY_PASSWORD", file=sys.stderr)
        return 2
    if args.proxy_delay is not None and args.proxy_delay < 0:
        print("proxy delay must be zero or more", file=sys.stderr)
        return 2
    proxy_delay = args.delay if args.proxy_delay is None else args.proxy_delay
    context = multiprocessing.get_context("fork")
    stop = context.Event()
    print_lock = context.Lock()
    results = context.Queue()
    direct_lock, direct_next = context.Lock(), context.Value("d", 0.0)
    proxy_lock, proxy_next = context.Lock(), context.Value("d", 0.0)
    processes = []
    for index, bucket in enumerate(buckets):
        use_proxy = index >= direct_count
        subset = {day: by_day[day] for day in bucket}
        process = context.Process(
            target=_day_process,
            args=(
                bucket,
                subset,
                str(day_dir),
                shared,
                proxy_delay if use_proxy else args.delay,
                args.max_bytes,
                stop,
                proxy_lock if use_proxy else direct_lock,
                proxy_next if use_proxy else direct_next,
                print_lock,
                results,
                use_proxy,
            ),
        )
        process.start()
        processes.append(process)
    for process in processes:
        process.join()
    fetched = 0
    served = 0
    failures: list[str] = []
    blocked = None
    stopped = False
    for _process in processes:
        part_fetched, part_served, part_failures, part_blocked, part_stopped = results.get()
        fetched += part_fetched
        served += part_served
        failures.extend(part_failures)
        stopped = stopped or part_stopped
        if part_blocked is not None and blocked is None:
            blocked = part_blocked
    crashed = any(process.exitcode not in (0, None) for process in processes)
    print(f"fetched {fetched} pages; served {served} from the archive")
    for failure in failures:
        print(f"failed {failure}")
    if blocked is not None:
        status, note, url = blocked
        print(f"EDHTop16 stopped: {note} {url}")
        return 1
    if stopped or crashed:
        return 1
    return 0


def _main_days(args, path: Path) -> int:
    """EDHTop16 only. Pages already in any tournament file are not requested, and TopDeck is not contacted."""
    archive = ArchiveIndex()
    for file in tournament_bundle(path):
        archive.add_file(file)
    browser = _Browser()
    stats = ScrapeStats(failures=[])
    try:

        def wait() -> None:
            time.sleep(args.delay)

        stats = scrape_days(
            path,
            path.parent / "tournament-days",
            browser,
            wait,
            archive,
            max_bytes=args.max_bytes,
            since=args.since,
            progress=lambda message: print(message, flush=True),
        )
    finally:
        browser.close()
    print(f"fetched {stats.fetched} pages; served {stats.from_archive} from the archive")
    for failure in stats.failures or ():
        print(f"failed {failure}")
    if stats.blocked is not None:
        print(f"EDHTop16 stopped: {stats.blocked.note} {stats.blocked.url}")
        return 1
    if stats.stopped_for_failures:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.delay < 0:
        print("delay must be zero or more", file=sys.stderr)
        return 2
    if args.since is not None:
        try:
            datetime.strptime(args.since, "%Y-%m-%d")
        except ValueError:
            print("since must be YYYY-MM-DD", file=sys.stderr)
            return 2
    path = args.database if args.database is not None else tournament_db_path()
    if args.direct_workers < 0:
        print("direct workers must be zero or more", file=sys.stderr)
        return 2
    if args.workers > 1 and not args.by_day:
        print("workers are only used with --by-day", file=sys.stderr)
        return 2
    if args.by_day:
        if args.workers > 1:
            return _main_parallel(args, path)
        return _main_days(args, path)
    database = Database(path)
    browser = _Browser()
    stats = ScrapeStats()
    try:
        _seed(database)

        def wait() -> None:
            time.sleep(args.delay)

        topdeck = note_topdeck(database, browser, wait)
        _add(stats, topdeck)
        if topdeck.blocked is not None:
            print(f"TopDeck stopped: {topdeck.blocked.note} {topdeck.blocked.url}", flush=True)
        edh = scrape(database, browser, wait, max_bytes=args.max_bytes, progress=lambda message: print(message, flush=True))
        _add(stats, edh)
        if edh.blocked is not None:
            print(f"EDHTop16 stopped: {edh.blocked.note} {edh.blocked.url}", flush=True)
    finally:
        browser.close()
        database.checkpoint()
        counts = database.counts()
        size = database.file_size()
        blocks = database.blocks()
        path_done = database.path
        database.close()
        _report(path_done, counts, size, blocks, stats)
    if edh.blocked is not None or edh.stopped_for_failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
