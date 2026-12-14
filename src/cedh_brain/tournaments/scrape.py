"""Walk EDHTop16 one page at a time. A page already in the archive is not requested again."""

from __future__ import annotations

from dataclasses import dataclass

from cedh_brain.importers.edhtop16 import parse_decklist_page
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.tournaments.archive import Database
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
    def __init__(self, database: Database, client: PageClient, wait, max_bytes: int | None, progress) -> None:
        self.database = database
        self.client = client
        self.wait = wait
        self.max_bytes = max_bytes
        self.progress = progress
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

    def obtain(self, logical_url: str, source: str, post: dict | None = None) -> tuple[int, bytes]:
        saved = self.database.get_page(logical_url)
        if saved is not None:
            self.stats.from_archive += 1
            status, body = saved
            note = challenge_note(status, body)
            if note is not None:
                raise Blocked(logical_url, status, note)
            return status, body
        if self._over_budget():
            self.stats.stopped_for_size = True
            raise _SizeLimit
        status, body, content_type = self.client.fetch(logical_url, post)
        self.database.put_page(
            logical_url,
            source=source,
            status=status,
            body=body,
            fetched_url=GRAPHQL_URL if post is not None else logical_url,
            content_type=content_type,
        )
        self.stats.fetched += 1
        self._since_checkpoint += 1
        self.wait()
        note = challenge_note(status, body)
        if note is not None:
            self.database.put_block(logical_url, status, note)
            raise Blocked(logical_url, status, note)
        return status, body

    def text(self, logical_url: str, source: str, post: dict | None = None) -> str:
        _status, body = self.obtain(logical_url, source, post)
        return body.decode("utf-8")


class _SizeLimit(Exception):
    pass


class _TooManyFailures(Exception):
    pass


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
    try:
        html = crawl.text(tournament_page_url(tid), SOURCE)
    except FetchFailed as failed:
        crawl.fail(failed)
        return
    entries = parse_tournament_page(html)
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
