"""SQLite health and DuckDB result revisions under the local data root."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

import duckdb

from cedh_brain.pulse.models import PulseEntry, PulseEvent, SourceHealth

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS source (
    key TEXT PRIMARY KEY,
    cursor TEXT,
    etag TEXT,
    due INTEGER,
    last_attempt INTEGER,
    last_ok INTEGER,
    covered_from INTEGER,
    covered_through INTEGER,
    oldest_rotated INTEGER,
    error TEXT,
    disabled INTEGER,
    status TEXT,
    documents INTEGER,
    latest_event_at INTEGER,
    latest_complete_list_at INTEGER
);
CREATE TABLE IF NOT EXISTS item (
    source TEXT,
    external_id TEXT,
    revision TEXT,
    published_at INTEGER,
    first_seen INTEGER,
    url TEXT,
    topic TEXT,
    PRIMARY KEY (source, external_id, revision)
);
CREATE TABLE IF NOT EXISTS coverage_gap (
    source TEXT,
    start INTEGER,
    end INTEGER,
    reason TEXT
);
"""


def pulse_root(data_dir: Path) -> Path:
    return Path(data_dir) / "pulse"


class PulseStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = pulse_root(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.sqlite_path = self.root / "pulse.sqlite"
        self.revisions = self.root / "revisions"
        self.staging = self.root / "staging"
        self.revisions.mkdir(exist_ok=True)
        self.staging.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self._connect_sqlite()

    def _connect_sqlite(self) -> None:
        self.db = sqlite3.connect(self.sqlite_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        os.chmod(self.sqlite_path, 0o600)

    def close(self) -> None:
        self.db.close()

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return default if row is None else row["value"]

    def set_meta(self, key: str, value: str | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM meta WHERE key = ?", (key,))
        else:
            self.db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        self.db.commit()

    def enabled(self) -> bool:
        return self.get_meta("enabled") == "1"

    def set_enabled(self, enabled: bool) -> None:
        self.set_meta("enabled", "1" if enabled else "0")

    def next_due(self) -> int | None:
        raw = self.get_meta("next_due")
        return int(raw) if raw is not None else None

    def set_next_due(self, when: int) -> None:
        self.set_meta("next_due", str(int(when)))

    def current_revision(self) -> str | None:
        return self.get_meta("current_revision")

    def last_good_revision(self) -> str | None:
        return self.get_meta("last_good_revision")

    def set_current_revision(self, revision: str) -> None:
        previous = self.current_revision()
        if previous:
            self.set_meta("last_good_revision", previous)
        self.set_meta("current_revision", revision)

    def source(self, key: str) -> SourceHealth:
        row = self.db.execute("SELECT * FROM source WHERE key = ?", (key,)).fetchone()
        if row is None:
            return SourceHealth(key=key)
        return SourceHealth(
            key=key,
            status=row["status"] or "inactive",
            last_attempt=row["last_attempt"],
            last_ok=row["last_ok"],
            covered_from=row["covered_from"],
            covered_through=row["covered_through"],
            oldest_rotated=row["oldest_rotated"],
            due=row["due"],
            error=row["error"],
            disabled=bool(row["disabled"]),
            documents=row["documents"] or 0,
            latest_event_at=row["latest_event_at"],
            latest_complete_list_at=row["latest_complete_list_at"],
        )

    def save_source(self, health: SourceHealth) -> None:
        self.db.execute(
            """
            INSERT INTO source(
                key, due, last_attempt, last_ok, covered_from, covered_through, oldest_rotated,
                error, disabled, status, documents, latest_event_at, latest_complete_list_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                due = excluded.due,
                last_attempt = excluded.last_attempt,
                last_ok = excluded.last_ok,
                covered_from = excluded.covered_from,
                covered_through = excluded.covered_through,
                oldest_rotated = excluded.oldest_rotated,
                error = excluded.error,
                disabled = excluded.disabled,
                status = excluded.status,
                documents = excluded.documents,
                latest_event_at = excluded.latest_event_at,
                latest_complete_list_at = excluded.latest_complete_list_at
            """,
            (
                health.key,
                health.due,
                health.last_attempt,
                health.last_ok,
                health.covered_from,
                health.covered_through,
                health.oldest_rotated,
                health.error,
                1 if health.disabled else 0,
                health.status,
                health.documents,
                health.latest_event_at,
                health.latest_complete_list_at,
            ),
        )
        self.db.commit()

    def add_gap(self, source: str, start: int, end: int, reason: str) -> None:
        self.db.execute(
            "INSERT INTO coverage_gap(source, start, end, reason) VALUES (?, ?, ?, ?)",
            (source, start, end, reason),
        )
        self.db.commit()

    def gaps(self, source: str | None = None) -> list[tuple[str, int, int, str]]:
        if source is None:
            rows = self.db.execute("SELECT source, start, end, reason FROM coverage_gap").fetchall()
        else:
            rows = self.db.execute(
                "SELECT source, start, end, reason FROM coverage_gap WHERE source = ?", (source,)
            ).fetchall()
        return [(row["source"], row["start"], row["end"], row["reason"]) for row in rows]

    def remember_item(self, source: str, external_id: str, revision: str, first_seen: int, url: str | None) -> bool:
        """Return True when this revision is new."""
        existing = self.db.execute(
            "SELECT 1 FROM item WHERE source = ? AND external_id = ? AND revision = ?",
            (source, external_id, revision),
        ).fetchone()
        if existing:
            return False
        self.db.execute(
            "INSERT INTO item(source, external_id, revision, first_seen, url, topic) VALUES (?, ?, ?, ?, ?, ?)",
            (source, external_id, revision, first_seen, url, "results"),
        )
        self.db.commit()
        return True

    def revision_path(self, revision: str) -> Path:
        return self.revisions / f"{revision}.duckdb"

    def staging_path(self, revision: str) -> Path:
        return self.staging / f"{revision}.duckdb"

    def write_revision(self, path: Path, events: dict[str, PulseEvent], separate: list[PulseEvent], meta: dict) -> None:
        if path.exists():
            path.unlink()
        connection = duckdb.connect(str(path))
        try:
            connection.execute(
                """
                CREATE TABLE events (
                    tid VARCHAR, name VARCHAR, started_at BIGINT, top_cut INTEGER, source VARCHAR,
                    competitive VARCHAR, filter_version VARCHAR, cut_known BOOLEAN, results_only BOOLEAN,
                    source_revision VARCHAR, canonical_tid VARCHAR, pooled BOOLEAN, coverage_note VARCHAR,
                    venue VARCHAR, fingerprint VARCHAR
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE entries (
                    tid VARCHAR, source VARCHAR, entry_id VARCHAR, standing INTEGER, wins INTEGER, draws INTEGER,
                    losses INTEGER, commanders VARCHAR, cards VARCHAR, in_cut BOOLEAN, deleted_user BOOLEAN,
                    list_status VARCHAR
                )
                """
            )
            connection.execute("CREATE TABLE revision_meta (key VARCHAR, value VARCHAR)")
            for event in list(events.values()) + separate:
                connection.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        event.tid,
                        event.name,
                        event.started_at,
                        event.top_cut,
                        event.source,
                        event.competitive,
                        event.filter_version,
                        event.cut_known,
                        event.results_only,
                        event.source_revision,
                        event.canonical_tid,
                        event.pooled,
                        event.coverage_note,
                        event.venue,
                        event.fingerprint(),
                    ],
                )
                for entry in event.entries:
                    connection.execute(
                        "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [
                            event.tid,
                            event.source,
                            entry.entry_id,
                            entry.standing,
                            entry.wins,
                            entry.draws,
                            entry.losses,
                            json.dumps(list(entry.commanders)),
                            None if entry.cards is None else json.dumps([list(card) for card in entry.cards]),
                            entry.in_cut,
                            entry.deleted_user,
                            entry.list_status,
                        ],
                    )
            for key, value in meta.items():
                connection.execute("INSERT INTO revision_meta VALUES (?, ?)", [key, json.dumps(value)])
        finally:
            connection.close()
        os.chmod(path, 0o600)

    def read_events(self, revision: str | None = None) -> dict[str, PulseEvent]:
        revision = revision or self.current_revision()
        if not revision:
            return {}
        path = self.revision_path(revision)
        if not path.is_file():
            return {}
        connection = duckdb.connect(str(path), read_only=True)
        try:
            event_rows = connection.execute("SELECT * FROM events WHERE pooled = TRUE").fetchall()
            columns = [item[0] for item in connection.description]
            events: dict[str, PulseEvent] = {}
            for row in event_rows:
                record = dict(zip(columns, row))
                entries = self._read_entries(connection, record["tid"], record["source"])
                event = PulseEvent(
                    tid=record["tid"],
                    name=record["name"],
                    started_at=record["started_at"],
                    top_cut=record["top_cut"],
                    source=record["source"],
                    competitive=record["competitive"],
                    filter_version=record["filter_version"],
                    entries=entries,
                    cut_known=bool(record["cut_known"]),
                    results_only=bool(record["results_only"]),
                    source_revision=record["source_revision"],
                    canonical_tid=record["canonical_tid"],
                    pooled=bool(record["pooled"]),
                    coverage_note=record["coverage_note"],
                    venue=record["venue"],
                )
                key = event.canonical_tid or event.tid
                events[key] = event
            return events
        finally:
            connection.close()

    def _read_entries(self, connection, tid: str, source: str) -> tuple[PulseEntry, ...]:
        rows = connection.execute("SELECT * FROM entries WHERE tid = ? AND source = ?", [tid, source]).fetchall()
        columns = [item[0] for item in connection.description]
        entries = []
        for row in rows:
            record = dict(zip(columns, row))
            cards = None if record["cards"] is None else tuple(tuple(card) for card in json.loads(record["cards"]))
            commanders = tuple(json.loads(record["commanders"] or "[]"))
            entries.append(
                PulseEntry(
                    entry_id=record["entry_id"],
                    standing=record["standing"],
                    wins=record["wins"],
                    draws=record["draws"],
                    losses=record["losses"],
                    commanders=commanders,
                    cards=cards,
                    in_cut=record["in_cut"],
                    deleted_user=bool(record["deleted_user"]),
                )
            )
        return tuple(entries)

    def validate_revision(self, path: Path) -> None:
        if not path.is_file():
            raise ValueError("staged revision is missing")
        connection = duckdb.connect(str(path), read_only=True)
        try:
            events = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            entries = connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            if events < 0 or entries < 0:
                raise ValueError("staged revision has invalid counts")
            missing = connection.execute(
                "SELECT COUNT(*) FROM entries e LEFT JOIN events v ON e.tid = v.tid WHERE v.tid IS NULL"
            ).fetchone()[0]
            if missing:
                raise ValueError("staged revision has entries without events")
        finally:
            connection.close()

    def discard_staging(self) -> None:
        if not self.staging.exists():
            return
        for path in self.staging.glob("*"):
            if path.is_file():
                path.unlink()

    def known_tids(self) -> list[str]:
        return list(self.read_events())

    def incomplete_tids(self) -> list[str]:
        return [tid for tid, event in self.read_events().items() if event.results_only or not event.complete]
