"""Walk EDHTop16 one page at a time. A page already in the archive is not requested again.

Several workers may write different days at once. Requests to one host still start
at least ``delay`` seconds apart, and a day file has only one writer.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from cedh_brain.importers.edhtop16 import parse_decklist_page
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.tournaments.archive import ArchiveIndex, Database
from cedh_brain.tournaments.parse import (
    ORIGIN,
    IndexPage,
    index_page_url,
    parse_index_page,
    parse_tournament_page,
    tournament_page_url,
)

GRAPHQL_URL = f"{ORIGIN}/api/graphql"
QUERY_ID = "091031f1b200cc8377ba7ab78a5e4b69"
LIST_COUNT = 48
SOURCE = "edhtop16"
TOPDECK_RESULTS = "https://topdeck.gg/results/magic-the-gathering"
TOPDECK_PROBE = "https://topdeck.gg/bracket/monday-night-cedh-591"


class Blocked(RuntimeError):
    """A site returned a challenge or an error status. The crawl of that site stops."""

    def __init__(self, url: str, status: int, note: str) -> None:
        super().__init__(f"{note} for {url}")
        self.url = url
        self.status = status
        self.note = note


class FetchFailed(RuntimeError):
    """One page did not load. The crawl skips it after the caller has retried."""

    def __init__(self, url: str, note: str) -> None:
        super().__init__(f"{note} for {url}")
        self.url = url
        self.note = note


class PageClient:
    """The browser. ``logical_url`` is the archive key; ``post`` is set for the list's later pages."""

    def fetch(self, logical_url: str, post: dict | None = None) -> tuple[int, bytes, str]:
        raise NotImplementedError


def challenge_note(status: int, body: bytes) -> str | None:
    """A block or a challenge page. A normal page that mentions Cloudflare's analytics is not one."""
    if status in (401, 403, 429, 503):
        return f"HTTP {status}"
    head = body[:8000].decode("utf-8", "replace").lower()
    if "attention required" in head or "cf-error-details" in head or "you have been blocked" in head:
        return "cloudflare challenge"
    if "just a moment" in head and "cloudflare" in head:
        return "cloudflare challenge"
    return None


@dataclass
class ScrapeStats:
    fetched: int = 0
    from_archive: int = 0
    stopped_for_size: bool = False
    stopped_for_failures: bool = False
    blocked: Blocked | None = None
    failures: list | None = None


class _Crawl:
    def __init__(
        self,
        database: Database,
        client: PageClient,
        wait,
        max_bytes: int | None,
        progress,
        archive: ArchiveIndex | None = None,
    ) -> None:
        self.database = database
        self.client = client
        self.wait = wait
        self.max_bytes = max_bytes
        self.progress = progress
        self.archive = archive
        self.stats = ScrapeStats(failures=[])
        self._since_checkpoint = 0
        self.failures = 0

    def note(self, message: str) -> None:
        if self.progress is not None:
            self.progress(message)

    def fail(self, failed: FetchFailed) -> None:
        """Count one page that did not load. Five of these end the crawl."""
        self.failures += 1
        self.stats.failures.append(f"{failed.note} {failed.url}")
        self.note(f"failed {failed.note} {failed.url}")
        self.database.set_meta("last_failure", f"{failed.note} {failed.url}")
        if self.failures >= 5:
            self.stats.stopped_for_failures = True
            raise _TooManyFailures

    def _over_budget(self) -> bool:
        if self.max_bytes is None:
            return False
        if self._since_checkpoint >= 10:
            self.database.checkpoint()
            self._since_checkpoint = 0
        return self.database.file_size() >= self.max_bytes

    def _elsewhere(self, logical_url: str) -> tuple[int, bytes] | None:
        """A copy in another file. The file being written is already visible through ``get_page``."""
        if self.archive is None or self.archive.location(logical_url) in (None, self.database.path):
            return None
        return self.archive.get(logical_url)

    def obtain(self, logical_url: str, source: str, post: dict | None = None) -> tuple[int, bytes]:
        """A stored 200 is not requested again. An error response is not the page, so it is fetched."""
        found: list[tuple[int, bytes]] = []
        local = self.database.get_page(logical_url)
        if local is not None and local[0] == 200 and challenge_note(local[0], local[1]) is None:
            self.stats.from_archive += 1
            return local
        if local is not None:
            found.append(local)
        archived = self._elsewhere(logical_url)
        if archived is not None:
            found.append(archived)
        for status, body in found:
            if status == 200 and challenge_note(status, body) is None:
                self.stats.from_archive += 1
                return status, body
        for status, body in found:
            note = challenge_note(status, body)
            if note is not None:
                raise Blocked(logical_url, status, note)
        if self._over_budget():
            self.stats.stopped_for_size = True
            raise _SizeLimit
        self.wait()
        status, body, content_type = self.client.fetch(logical_url, post)
        self.stats.fetched += 1
        self._since_checkpoint += 1
        note = challenge_note(status, body)
        if note is not None:
            self.database.put_page(
                logical_url,
                source=source,
                status=status,
                body=body,
                fetched_url=GRAPHQL_URL if post is not None else logical_url,
                content_type=content_type,
            )
            if self.archive is not None:
                self.archive.remember(logical_url, self.database.path, status=status)
            self.database.put_block(logical_url, status, note)
            raise Blocked(logical_url, status, note)
        if status != 200:
            raise FetchFailed(logical_url, f"HTTP {status}")
        self.database.put_page(
            logical_url,
            source=source,
            status=status,
            body=body,
            fetched_url=GRAPHQL_URL if post is not None else logical_url,
            content_type=content_type,
        )
        if self.archive is not None:
            self.archive.remember(logical_url, self.database.path, status=status)
        return status, body

    def text(self, logical_url: str, source: str, post: dict | None = None) -> str:
        _status, body = self.obtain(logical_url, source, post)
        return body.decode("utf-8")


class _SizeLimit(Exception):
    pass


class _TooManyFailures(Exception):
    pass


class _Halted(Exception):
    """Another worker was blocked, so this one stops before its next request."""


def proxy_from_env(environ: dict[str, str] | None = None) -> dict[str, str] | None:
    """Playwright proxy settings from the environment, or None when no proxy is configured.

    The error for a partial setup does not include the values.
    """
    env = os.environ if environ is None else environ
    server = env.get("CEDH_PROXY_SERVER", "").strip()
    username = env.get("CEDH_PROXY_USERNAME", "").strip()
    password = env.get("CEDH_PROXY_PASSWORD", "")
    if not server and not username and not password:
        return None
    if not server or not username or not password:
        raise ValueError("proxy settings are incomplete")
    if "://" not in server:
        server = "http://" + server
    return {"server": server, "username": username, "password": password}


class HostPace:
    """The earliest moment the next request to one host may start.

    The lock covers only the reservation. The request itself happens after ``wait`` returns,
    so workers overlap slow pages without starting two requests inside the gap.
    """

    def __init__(self, gap: float, lock=None, nxt=None, clock=None, sleep=None) -> None:
        self.gap = gap
        self._lock = lock if lock is not None else threading.Lock()
        self._local_next = 0.0
        self._shared = nxt
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            previous = self._shared.value if self._shared is not None else self._local_next
            slot = previous if previous > now else now
            nxt = slot + self.gap
            if self._shared is not None:
                self._shared.value = nxt
            else:
                self._local_next = nxt
            delay = slot - now
        if delay > 0:
            self._sleep(delay)


def _list_payload(cursor: str) -> dict:
    return {
        "query": None,
        "variables": {"count": LIST_COUNT, "cursor": cursor, "minSize": 0, "sortBy": "DATE", "timePeriod": "ALL_TIME"},
        "extensions": {"pastoria-id": QUERY_ID},
    }


def _remember_index(crawl: _Crawl, page: IndexPage) -> None:
    crawl.database.upsert_catalog(
        [(row.tid, row.name, row.started_at, row.player_count, row.winner) for row in page.rows]
    )


def _read_index(crawl: _Crawl) -> None:
    cursor = None
    while True:
        logical = index_page_url(cursor)
        post = None if cursor is None else _list_payload(cursor)
        try:
            text = crawl.text(logical, SOURCE, post)
        except _SizeLimit:
            return
        except FetchFailed as failed:
            crawl.fail(failed)
            return
        page = parse_index_page(text)
        _remember_index(crawl, page)
        crawl.note(f"list {logical} rows {len(page.rows)} next {page.has_next}")
        if not page.has_next or not page.end_cursor or page.end_cursor == cursor:
            return
        cursor = page.end_cursor


def _cards(html: str, url: str) -> list[tuple[str, str | None, int]] | None:
    try:
        deck = parse_decklist_page(html, url)
    except ImportFailed:
        return None
    return [(card.name, None, card.quantity) for card in deck.cards]


def _one_tournament(crawl: _Crawl, tid: str, name: str, started_at: int | None) -> None:
    url = tournament_page_url(tid)
    try:
        html = crawl.text(url, SOURCE)
    except FetchFailed as failed:
        crawl.fail(failed)
        return
    try:
        entries = parse_tournament_page(html)
    except ValueError:
        crawl.fail(FetchFailed(url, "no standings"))
        return
    if not crawl.database.has_tournament(tid):
        crawl.database.save_tournament(
            tid,
            source=SOURCE,
            name=name,
            started_at=started_at,
            standings=[
                {
                    "player_id": entry.player_id,
                    "player": entry.player,
                    "standing": entry.standing,
                    "wins": entry.wins,
                    "draws": entry.draws,
                    "losses": entry.losses,
                    "commanders": entry.commanders,
                    "decklist_url": entry.decklist_url,
                }
                for entry in entries
            ],
        )
    for entry in entries:
        if not entry.decklist_url or crawl.database.has_cards(tid, entry.player_id):
            continue
        try:
            page = crawl.text(entry.decklist_url, SOURCE)
        except FetchFailed as failed:
            crawl.fail(failed)
            continue
        cards = _cards(page, entry.decklist_url)
        if cards:
            crawl.database.save_cards(tid, entry.player_id, cards)


def _standings(crawl: _Crawl) -> None:
    for tid, name, started_at, _players in crawl.database.catalog_newest_first():
        try:
            _one_tournament(crawl, tid, name, started_at)
        except _SizeLimit:
            crawl.database.set_meta("stopped", "size")
            return
        except _TooManyFailures:
            crawl.database.set_meta("stopped", "fetch failures")
            return
        crawl.note(f"tournament {tid}")


def topdeck_urls_to_fetch(
    urls: list[str],
    paths: list[Path],
    days: dict[str, str] | None = None,
) -> tuple[list[str], int]:
    """Drop TopDeck URLs whose tournament or decklist is already stored from EDHTop16.

    The count is how many of ``urls`` were skipped for that reason. Call this before
    opening a TopDeck database, while the EDHTop16 files are closed.
    """
    from cedh_brain.tournaments.coverage import load_edh_coverage, select_topdeck_fetches

    return select_topdeck_fetches(urls, load_edh_coverage(paths), days)


def note_topdeck(database: Database, client: PageClient, wait) -> ScrapeStats:
    """Archive the public results page, then one bracket page. A block ends the TopDeck crawl."""
    crawl = _Crawl(database, client, wait, max_bytes=None, progress=None)
    try:
        crawl.text(TOPDECK_RESULTS, "topdeck")
        crawl.text(TOPDECK_PROBE, "topdeck")
    except Blocked as blocked:
        database.put_block(blocked.url, blocked.status, blocked.note)
        crawl.stats.blocked = blocked
    except FetchFailed as failed:
        crawl.fail(failed)
    return crawl.stats


def scrape(database: Database, client: PageClient, wait, *, max_bytes: int | None = None, progress=None) -> ScrapeStats:
    """The EDHTop16 list, then each tournament's standings and decklists, newest first."""
    crawl = _Crawl(database, client, wait, max_bytes, progress)
    try:
        _read_index(crawl)
        _standings(crawl)
    except Blocked as blocked:
        database.put_block(blocked.url, blocked.status, blocked.note)
        crawl.stats.blocked = blocked
        database.set_meta("stopped", f"blocked {blocked.status} {blocked.url}")
    except _TooManyFailures:
        crawl.stats.stopped_for_failures = True
        database.set_meta("stopped", "fetch failures")
    if crawl.stats.stopped_for_size:
        database.set_meta("stopped", "size")
    return crawl.stats


def _read_only(path: Path):
    return duckdb.connect(str(path), read_only=True)


def complete_tids(paths: list[Path]) -> set[str]:
    """Tournaments whose standings are stored and whose decklists, where the page named one, have cards."""
    done: set[str] = set()
    for path in paths:
        if not path.is_file():
            continue
        connection = _read_only(path)
        try:
            rows = connection.execute(
                """
                select tid from tournaments t
                where exists (select 1 from standings s0 where s0.tid = t.tid)
                  and not exists (
                    select 1 from standings s
                    where s.tid = t.tid
                      and s.decklist_url is not null
                      and not exists (
                          select 1 from standing_cards c
                          where c.tid = s.tid and c.player_id = s.player_id
                      )
                )
                """
            ).fetchall()
        finally:
            connection.close()
        done.update(row[0] for row in rows)
    return done


def _day_key(started_at: int) -> str:
    return datetime.fromtimestamp(started_at, tz=timezone.utc).strftime("%Y-%m-%d")


def _pending_by_day(catalog: Path, done: set[str]) -> dict[str, list[tuple]]:
    connection = _read_only(catalog)
    try:
        rows = connection.execute(
            "select tid, name, started_at from catalog where started_at is not null order by started_at desc, tid"
        ).fetchall()
    finally:
        connection.close()
    by_day: dict[str, list[tuple]] = {}
    for tid, name, started_at in rows:
        if tid in done:
            continue
        by_day.setdefault(_day_key(int(started_at)), []).append((tid, name, int(started_at)))
    return by_day


def _day_path(folder: Path, day: str, part: int) -> Path:
    name = f"{day}.duckdb" if part == 1 else f"{day}-{part}.duckdb"
    return folder / name


def _absorb(total: ScrapeStats, part: ScrapeStats) -> None:
    total.fetched += part.fetched
    total.from_archive += part.from_archive
    if part.failures:
        total.failures.extend(part.failures)
    total.stopped_for_failures = total.stopped_for_failures or part.stopped_for_failures
    if part.blocked is not None and total.blocked is None:
        total.blocked = part.blocked


def ordered_days(by_day: dict[str, list[tuple]], since: str | None) -> list[str]:
    """Newest day first. Days before ``since`` are left out."""
    days = sorted(by_day, reverse=True)
    if since is None:
        return days
    return [day for day in days if day >= since]


def spread_days(days: list[str], workers: int) -> list[list[str]]:
    """Give each worker its own days. A day is never in two lists."""
    count = min(workers, len(days))
    if count <= 0:
        return []
    buckets: list[list[str]] = [[] for _ in range(count)]
    for index, day in enumerate(days):
        buckets[index % count].append(day)
    return buckets


def scrape_assigned_days(
    days: list[str],
    by_day: dict[str, list[tuple]],
    day_dir: Path,
    client: PageClient,
    wait,
    archive: ArchiveIndex,
    *,
    max_bytes: int = 90_000_000,
    progress=None,
) -> ScrapeStats:
    """Write ``days`` only. The caller must not hand the same day to another writer."""
    total = ScrapeStats(failures=[])
    day_dir.mkdir(parents=True, exist_ok=True)
    for day in days:
        pending = list(by_day.get(day, []))
        part = 1
        stop = False
        while pending and not stop:
            path = _day_path(day_dir, day, part)
            while path.is_file() and path.stat().st_size >= max_bytes:
                part += 1
                path = _day_path(day_dir, day, part)
            database = Database(path)
            crawl = _Crawl(database, client, wait, max_bytes=None, progress=progress, archive=archive)
            try:
                while pending:
                    if database.counts()["tournaments"] and database.file_size() >= max_bytes:
                        break
                    tid, name, started_at = pending.pop(0)
                    _one_tournament(crawl, tid, name, started_at)
                    crawl.note(f"tournament {day} {tid}")
            except Blocked as blocked:
                database.put_block(blocked.url, blocked.status, blocked.note)
                crawl.stats.blocked = blocked
                database.set_meta("stopped", f"blocked {blocked.status} {blocked.url}")
                stop = True
            except _Halted:
                database.set_meta("stopped", "halted")
                stop = True
            except _TooManyFailures:
                crawl.stats.stopped_for_failures = True
                database.set_meta("stopped", "fetch failures")
                stop = True
            finally:
                _absorb(total, crawl.stats)
                counts = database.counts()
                size = database.file_size()
                database.checkpoint()
                database.close()
            if counts["tournaments"] == 0 and counts["pages"] == 0 and path.is_file():
                path.unlink()
            else:
                archive.add_file(path)
                if progress is not None:
                    progress(f"file {path} {size} bytes tournaments {counts['tournaments']} pages {counts['pages']}")
            if stop:
                return total
            if pending:
                part += 1
    return total


def scrape_days(
    catalog: Path,
    day_dir: Path,
    client: PageClient,
    wait,
    archive: ArchiveIndex,
    *,
    max_bytes: int = 90_000_000,
    since: str | None = None,
    progress=None,
) -> ScrapeStats:
    """The tournaments not already stored, one file per day, newest day first.

    ``catalog`` is only read. A page already in ``archive`` is not requested. The crawl stops on a block.
    A day that would pass ``max_bytes`` continues in a second file for that day.
    ``since`` is a UTC day ``YYYY-MM-DD``. Days before it are not fetched.
    """
    from cedh_brain.config import tournament_bundle

    done = complete_tids(tournament_bundle(catalog))
    by_day = _pending_by_day(catalog, done)
    days = ordered_days(by_day, since)
    return scrape_assigned_days(days, by_day, day_dir, client, wait, archive, max_bytes=max_bytes, progress=progress)
