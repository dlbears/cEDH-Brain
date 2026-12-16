"""One DuckDB file holds the archived pages and the standings read from them."""

from __future__ import annotations

import gzip
from datetime import datetime, timezone
from pathlib import Path

import duckdb

SCHEMA = """
create table if not exists pages (
    url varchar primary key,
    fetched_url varchar,
    source varchar not null,
    fetched_at timestamp not null,
    status integer not null,
    content_type varchar,
    body blob not null
);
create table if not exists blocks (
    url varchar primary key,
    status integer not null,
    note varchar not null,
    observed_at timestamp not null
);
create table if not exists catalog (
    tid varchar primary key,
    name varchar not null,
    started_at bigint,
    player_count integer,
    winner varchar
);
create table if not exists tournaments (
    tid varchar primary key,
    source varchar not null,
    name varchar not null,
    started_at bigint,
    top_cut integer,
    cut_known boolean not null
);
create table if not exists standings (
    tid varchar not null,
    player_id varchar not null,
    player varchar not null,
    standing integer,
    wins integer,
    draws integer,
    losses integer,
    decklist_url varchar,
    primary key (tid, player_id)
);
create table if not exists standing_commanders (
    tid varchar not null,
    player_id varchar not null,
    position integer not null,
    name varchar not null,
    primary key (tid, player_id, position)
);
create table if not exists standing_cards (
    tid varchar not null,
    player_id varchar not null,
    position integer not null,
    name varchar not null,
    scryfall_id varchar,
    count integer not null,
    primary key (tid, player_id, position)
);
create table if not exists cuts (
    tid varchar not null,
    player_id varchar not null,
    primary key (tid, player_id)
);
create table if not exists meta (
    key varchar primary key,
    value varchar not null
);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ArchiveIndex:
    """Pages already stored in any tournament file. A hit is not fetched again."""

    def __init__(self) -> None:
        self._where: dict[str, Path] = {}
        self._status: dict[str, int] = {}

    def add_file(self, path: Path) -> None:
        file = Path(path)
        if not file.is_file():
            return
        connection = duckdb.connect(str(file), read_only=True)
        try:
            rows = connection.execute("select url, status from pages").fetchall()
        finally:
            connection.close()
        for url, status in rows:
            self._keep(url, int(status), file)

    def _keep(self, url: str, status: int, file: Path) -> None:
        """Remember where a page lives. A real page replaces an error response; a 200 is not replaced."""
        current = self._status.get(url)
        if current is None or (current != 200 and status == 200):
            self._status[url] = status
            self._where[url] = file

    def __contains__(self, url: str) -> bool:
        return url in self._where

    def location(self, url: str) -> Path | None:
        """The file that holds this page, if one was indexed."""
        return self._where.get(url)

    def get(self, url: str) -> tuple[int, bytes] | None:
        file = self._where.get(url)
        if file is None:
            return None
        connection = duckdb.connect(str(file), read_only=True)
        try:
            row = connection.execute("select status, body from pages where url = ?", [url]).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return int(row[0]), gzip.decompress(row[1])

    def remember(self, url: str, path: Path, *, status: int = 200) -> None:
        """A page just stored in ``path``. Later days must not request a stored 200."""
        self._keep(url, status, Path(path))


class Database:
    """The tournament file. Pages are stored gzipped; a page already stored is never fetched again."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._con = duckdb.connect(str(self.path))
        self._con.execute(SCHEMA)

    def close(self) -> None:
        self._con.execute("CHECKPOINT")
        self._con.close()

    def file_size(self) -> int:
        """Bytes of the database file plus its write-ahead log, if that log is still beside it."""
        total = self.path.stat().st_size if self.path.exists() else 0
        for extra in (Path(str(self.path) + ".wal"), self.path.with_suffix(self.path.suffix + ".wal")):
            if extra.exists():
                total += extra.stat().st_size
        return total

    def checkpoint(self) -> None:
        self._con.execute("CHECKPOINT")

    def get_page(self, url: str) -> tuple[int, bytes] | None:
        row = self._con.execute("select status, body from pages where url = ?", [url]).fetchone()
        if row is None:
            return None
        return int(row[0]), gzip.decompress(row[1])

    def has_page(self, url: str) -> bool:
        return self.get_page(url) is not None

    def put_page(
        self,
        url: str,
        *,
        source: str,
        status: int,
        body: bytes,
        fetched_url: str | None = None,
        content_type: str | None = None,
    ) -> None:
        self._con.execute(
            """
            insert into pages (url, fetched_url, source, fetched_at, status, content_type, body)
            values (?, ?, ?, ?, ?, ?, ?)
            on conflict (url) do update set
                fetched_url = excluded.fetched_url,
                source = excluded.source,
                fetched_at = excluded.fetched_at,
                status = excluded.status,
                content_type = excluded.content_type,
                body = excluded.body
            where pages.status <> 200 and excluded.status = 200
            """,
            [url, fetched_url or url, source, _now(), status, content_type, gzip.compress(body, compresslevel=6)],
        )

    def put_block(self, url: str, status: int, note: str) -> None:
        self._con.execute(
            """
            insert into blocks (url, status, note, observed_at) values (?, ?, ?, ?)
            on conflict (url) do nothing
            """,
            [url, status, note, _now()],
        )

    def blocks(self) -> list[tuple[str, int, str]]:
        return [(row[0], int(row[1]), row[2]) for row in self._con.execute("select url, status, note from blocks order by url").fetchall()]

    def set_meta(self, key: str, value: str) -> None:
        self._con.execute(
            "insert into meta (key, value) values (?, ?) on conflict (key) do update set value = excluded.value",
            [key, value],
        )

    def meta(self, key: str) -> str | None:
        row = self._con.execute("select value from meta where key = ?", [key]).fetchone()
        return None if row is None else row[0]

    def upsert_catalog(self, rows: list[tuple]) -> None:
        """Each row is (tid, name, started_at, player_count, winner)."""
        if not rows:
            return
        self._con.executemany(
            """
            insert into catalog (tid, name, started_at, player_count, winner) values (?, ?, ?, ?, ?)
            on conflict (tid) do update set
                name = excluded.name,
                started_at = excluded.started_at,
                player_count = excluded.player_count,
                winner = excluded.winner
            """,
            rows,
        )

    def catalog_newest_first(self) -> list[tuple]:
        return self._con.execute(
            """
            select tid, name, started_at, player_count
            from catalog
            order by started_at is null, started_at desc, tid
            """
        ).fetchall()

    def has_tournament(self, tid: str) -> bool:
        return self._con.execute("select 1 from tournaments where tid = ?", [tid]).fetchone() is not None

    def has_cards(self, tid: str, player_id: str) -> bool:
        row = self._con.execute(
            "select 1 from standing_cards where tid = ? and player_id = ? limit 1",
            [tid, player_id],
        ).fetchone()
        return row is not None

    def save_tournament(
        self,
        tid: str,
        *,
        source: str,
        name: str,
        started_at: int | None,
        standings: list[dict],
    ) -> None:
        """Replace this tournament's standings. Card rows are left for ``save_cards``."""
        self._con.execute("BEGIN")
        try:
            self._con.execute(
                """
                insert into tournaments (tid, source, name, started_at, top_cut, cut_known)
                values (?, ?, ?, ?, null, false)
                on conflict (tid) do update set
                    source = excluded.source,
                    name = excluded.name,
                    started_at = excluded.started_at
                """,
                [tid, source, name, started_at],
            )
            self._con.execute("delete from standings where tid = ?", [tid])
            self._con.execute("delete from standing_commanders where tid = ?", [tid])
            rows = []
            commanders = []
            for standing in standings:
                rows.append(
                    (
                        tid,
                        standing["player_id"],
                        standing["player"],
                        standing["standing"],
                        standing["wins"],
                        standing["draws"],
                        standing["losses"],
                        standing["decklist_url"],
                    )
                )
                for position, name in enumerate(standing["commanders"]):
                    commanders.append((tid, standing["player_id"], position, name))
            if rows:
                self._con.executemany(
                    """
                    insert into standings
                        (tid, player_id, player, standing, wins, draws, losses, decklist_url)
                    values (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            if commanders:
                self._con.executemany(
                    "insert into standing_commanders (tid, player_id, position, name) values (?, ?, ?, ?)",
                    commanders,
                )
            self._con.execute("COMMIT")
        except Exception:
            self._con.execute("ROLLBACK")
            raise

    def save_cards(self, tid: str, player_id: str, cards: list[tuple[str, str | None, int]]) -> None:
        self._con.execute("delete from standing_cards where tid = ? and player_id = ?", [tid, player_id])
        if not cards:
            return
        self._con.executemany(
            """
            insert into standing_cards (tid, player_id, position, name, scryfall_id, count)
            values (?, ?, ?, ?, ?, ?)
            """,
            [(tid, player_id, position, name, scryfall_id, count) for position, (name, scryfall_id, count) in enumerate(cards)],
        )

    def save_known_cut(self, tid: str, top_cut: int, player_ids: list[str]) -> None:
        """A known cut size and the stored player ids who made it. A size of 0 keeps an empty list."""
        self._con.execute("BEGIN")
        try:
            self._con.execute(
                """
                insert into tournaments (tid, source, name, started_at, top_cut, cut_known)
                values (?, ?, ?, null, ?, true)
                on conflict (tid) do update set
                    source = excluded.source,
                    top_cut = excluded.top_cut,
                    cut_known = true
                """,
                [tid, "cedh.events", tid, top_cut],
            )
            self._con.execute("delete from cuts where tid = ?", [tid])
            if top_cut > 0 and player_ids:
                self._con.executemany(
                    "insert into cuts (tid, player_id) values (?, ?)",
                    [(tid, player_id) for player_id in player_ids],
                )
            self._con.execute("COMMIT")
        except Exception:
            self._con.execute("ROLLBACK")
            raise

    def counts(self) -> dict[str, int]:
        names = ("pages", "blocks", "catalog", "tournaments", "standings", "standing_commanders", "standing_cards", "cuts")
        return {name: int(self._con.execute(f"select count(*) from {name}").fetchone()[0]) for name in names}
