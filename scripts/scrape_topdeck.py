#!/usr/bin/env python3
"""Archive TopDeck bracket and deck pages for one US Eastern year.

64 workers: 4 connect directly, one second apart, and the rest use the proxy, 0.06 seconds
apart. One worker writes each day file. A page already stored, or a bracket or deck EDHTop16
already has, is not requested. A 403, 429, or Cloudflare challenge stops the crawl.
"""

from __future__ import annotations

import argparse
import importlib.util
import multiprocessing
import sys
from pathlib import Path

import duckdb

from cedh_brain.config import tournament_bundle, tournament_db_path
from cedh_brain.tournaments.archive import ArchiveIndex, Database
from cedh_brain.tournaments.coverage import load_edh_coverage, select_topdeck_fetches
from cedh_brain.tournaments.scrape import (
    Blocked,
    FetchFailed,
    HostPace,
    _Crawl,
    _Halted,
    challenge_note,
    proxy_from_env,
    spread_days,
)
from cedh_brain.tournaments.topdeck_window import (
    eastern_day,
    event_day,
    parse_locs,
    sitemap_month,
    window_sitemaps,
)


def _browser_cls():
    """The headless browser lives in the sibling scrape script."""
    path = Path(__file__).resolve().parent / "scrape_tournaments.py"
    loaded = sys.modules.get("scrape_tournaments")
    if loaded is not None and getattr(loaded, "__file__", None) == str(path):
        return loaded._Browser
    spec = importlib.util.spec_from_file_location("scrape_tournaments", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["scrape_tournaments"] = module
    spec.loader.exec_module(module)
    return module._Browser


def _redact(text: str) -> str:
    import os

    for name in ("CEDH_PROXY_PASSWORD", "CEDH_PROXY_USERNAME", "EDHTOP16_API_TOKEN"):
        secret = os.environ.get(name, "")
        if secret:
            text = text.replace(secret, "***")
    return text


def _catalog_days(path: Path) -> dict[str, str]:
    connection = duckdb.connect(str(path), read_only=True)
    try:
        rows = connection.execute("select tid, started_at from catalog where started_at is not null").fetchall()
    finally:
        connection.close()
    return {str(tid).lower(): eastern_day(int(started)) for tid, started in rows}


def _coverage(path: Path):
    readable = []
    for file in tournament_bundle(path):
        # A writer leaves a WAL. Opening that file read-only waits on its lock.
        if Path(f"{file}.wal").exists():
            continue
        try:
            connection = duckdb.connect(str(file), read_only=True)
        except duckdb.Error:
            continue
        connection.close()
        readable.append(file)
    return load_edh_coverage(readable)


def _file_for(folder: Path, key: str, part: int) -> Path:
    stem = f"topdeck-{key}" if part == 1 else f"topdeck-{key}-{part}"
    return folder / f"{stem}.duckdb"


def _stored_body(paths: list[Path], url: str) -> bytes | None:
    """A stored 200 page. A file another writer has open is skipped."""
    import gzip

    for file in paths:
        try:
            connection = duckdb.connect(str(file), read_only=True)
        except duckdb.Error:
            continue
        try:
            row = connection.execute("select status, body from pages where url = ?", [url]).fetchone()
        finally:
            connection.close()
        if row is not None and int(row[0]) == 200:
            return gzip.decompress(row[1])
    return None


def _collect(browser, paths: list[Path]) -> list[tuple[str, str | None]]:
    """Sitemap locs as ``(url, month)``. A block stops the crawl. A missing sitemap is skipped."""
    found: list[tuple[str, str | None]] = []
    for url in window_sitemaps():
        body = _stored_body(paths, url)
        status = 200 if body is not None else None
        if body is None:
            try:
                status, body, _kind = browser.fetch(url)
            except FetchFailed as failed:
                print(f"failed {failed.note} {failed.url}", flush=True)
                continue
            note = challenge_note(status, body)
            if note is not None:
                raise Blocked(url, status, note)
        if status == 404:
            continue
        if status != 200 or body is None:
            print(f"failed HTTP {status} {url}", flush=True)
            continue
        month = sitemap_month(url)
        for loc in parse_locs(body.decode("utf-8", "replace")):
            if "/bracket/" in loc or "/deck/" in loc:
                found.append((loc, month))
    return found


def _process(keys, grouped, day_dir, archive_paths, delay, stop, lock, nxt, print_lock, results, use_proxy) -> None:
    browser = None
    fetched = 0
    try:
        pace = HostPace(delay, lock=lock, nxt=nxt)
        archive = ArchiveIndex()
        for file in archive_paths:
            try:
                archive.add_file(Path(file))
            except Exception:
                continue
        browser = _browser_cls()(proxy_from_env() if use_proxy else None)

        def wait() -> None:
            if stop.is_set():
                raise _Halted()
            pace.wait()

        for key in keys:
            urls = list(grouped[key])
            part = 1
            while urls and not stop.is_set():
                path = _file_for(Path(day_dir), key, part)
                while path.is_file() and path.stat().st_size >= 90_000_000:
                    part += 1
                    path = _file_for(Path(day_dir), key, part)
                database = Database(path)
                crawl = _Crawl(database, browser, wait, max_bytes=None, progress=None, archive=archive)
                try:
                    while urls and not stop.is_set():
                        if database.counts()["pages"] and database.file_size() >= 90_000_000:
                            break
                        url = urls.pop(0)
                        try:
                            crawl.text(url, "topdeck")
                            fetched += 1
                        except FetchFailed as failed:
                            with print_lock:
                                print(f"failed {_redact(failed.note)} {_redact(failed.url)}", flush=True)
                        except Blocked as blocked:
                            stop.set()
                            with print_lock:
                                print(f"TopDeck stopped: {blocked.note} {blocked.url}", flush=True)
                            break
                        except _Halted:
                            stop.set()
                            break
                finally:
                    empty = database.counts()["pages"] == 0
                    database.checkpoint()
                    database.close()
                    if empty and path.is_file():
                        path.unlink()
                if urls and not stop.is_set():
                    part += 1
        results.put((fetched, None))
    except Exception as error:
        results.put((fetched, f"{_redact(error.__class__.__name__)}: {_redact(str(error))}"))
    finally:
        if browser is not None:
            browser.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=None, help="the DuckDB file (default: tournaments.duckdb in the project)")
    parser.add_argument("--workers", type=int, default=64, help="how many day files to write at once")
    parser.add_argument("--direct-workers", type=int, default=4, help="how many of those workers connect directly; the rest use the proxy")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between request starts for the direct workers")
    parser.add_argument("--proxy-delay", type=float, default=0.06, help="seconds between request starts for the proxied workers")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    path = args.database if args.database is not None else tournament_db_path()
    if proxy_from_env() is None:
        print("proxied workers need CEDH_PROXY_SERVER, CEDH_PROXY_USERNAME, and CEDH_PROXY_PASSWORD", file=sys.stderr)
        return 2
    browser = _browser_cls()(proxy_from_env())
    try:
        # Sitemaps live in the main file. Day files are owned by the EDH writer.
        found = _collect(browser, [path])
    except Blocked as blocked:
        print(f"TopDeck stopped: {blocked.note} {blocked.url}", flush=True)
        return 1
    finally:
        browser.close()
    catalog = _catalog_days(path)
    coverage = _coverage(path)
    day_of: dict[str, str] = {}
    chosen: list[str] = []
    for url, month in found:
        day = event_day(url, catalog, month)
        if day is None or url in day_of:
            continue
        day_of[url] = day
        chosen.append(url)
    kept, skipped = select_topdeck_fetches(chosen, coverage, day_of)
    print(f"topdeck skipped {skipped} already stored by EDHTop16; fetching {len(kept)}", flush=True)
    grouped: dict[str, list[str]] = {}
    for url in kept:
        grouped.setdefault(day_of[url], []).append(url)
    keys = sorted(grouped, reverse=True)
    buckets = spread_days(keys, args.workers)
    if not buckets:
        print("fetched 0 pages")
        return 0
    direct_count = min(args.direct_workers, len(buckets))
    day_dir = path.parent / "tournament-days"
    context = multiprocessing.get_context("fork")
    stop = context.Event()
    print_lock = context.Lock()
    results = context.Queue()
    direct_lock, direct_next = context.Lock(), context.Value("d", 0.0)
    proxy_lock, proxy_next = context.Lock(), context.Value("d", 0.0)
    processes = []
    for index, bucket in enumerate(buckets):
        use_proxy = index >= direct_count
        subset = {key: grouped[key] for key in bucket}
        process = context.Process(
            target=_process,
            args=(
                bucket,
                subset,
                str(day_dir),
                [],
                args.proxy_delay if use_proxy else args.delay,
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
    total = 0
    error = None
    for _worker in processes:
        fetched, message = results.get()
        total += fetched
        if message and error is None:
            error = message
    print(f"fetched {total} pages", flush=True)
    if error:
        print(error, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
