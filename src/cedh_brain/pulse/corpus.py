"""Typed fixture messages and chunks stored in a local DuckDB corpus.

The committed tournament database is never opened here. Restricted fixture rows live in the
caller-supplied DuckDB file. Author names from fixtures are dropped; ``author_ref`` stays null.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import duckdb

FIXTURE_SCHEMA = "cedh-brain.pulse.fixture.v1"
EMBEDDING_DIM = 384
SILENCE = timedelta(minutes=30)
MAX_CHUNK_MESSAGES = 24
MAX_CHUNK_TOKENS = 4000
PARENT_HOPS = 2
ADJACENT = 3
TOKEN = re.compile(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?")
SAFE_SCOPE = re.compile(r"[^A-Za-z0-9_]")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS corpus_meta (
    key VARCHAR PRIMARY KEY,
    value VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS grant_scope (
    scope_id VARCHAR PRIMARY KEY,
    server_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    thread_id VARCHAR,
    parent_channel_id VARCHAR,
    audience VARCHAR NOT NULL,
    enabled BOOLEAN NOT NULL,
    valid_from TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    commander_hints VARCHAR[] NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_card (
    oracle_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    faces VARCHAR[] NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_alias (
    alias VARCHAR PRIMARY KEY,
    oracle_ids VARCHAR[] NOT NULL,
    commanders VARCHAR[] NOT NULL,
    requires_context BOOLEAN NOT NULL
);
CREATE TABLE IF NOT EXISTS source_run (
    run_id VARCHAR PRIMARY KEY,
    scope_id VARCHAR NOT NULL,
    range_start TIMESTAMPTZ,
    range_end TIMESTAMPTZ,
    observed_at TIMESTAMPTZ NOT NULL,
    source_version VARCHAR NOT NULL,
    content_hash VARCHAR NOT NULL,
    message_count INTEGER NOT NULL,
    coverage_status VARCHAR NOT NULL,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS message (
    scope_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    message_id VARCHAR NOT NULL,
    server_id VARCHAR NOT NULL,
    thread_id VARCHAR,
    category_id VARCHAR,
    parent_channel_id VARCHAR,
    sent_at TIMESTAMPTZ NOT NULL,
    edited_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    reply_channel_id VARCHAR,
    reply_message_id VARCHAR,
    body VARCHAR NOT NULL,
    content_hash VARCHAR NOT NULL,
    revision INTEGER NOT NULL,
    withdrawn BOOLEAN NOT NULL,
    PRIMARY KEY (scope_id, channel_id, message_id)
);
CREATE TABLE IF NOT EXISTS message_context (
    scope_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    message_id VARCHAR NOT NULL,
    commander_key VARCHAR NOT NULL,
    hint_or_resolved VARCHAR NOT NULL,
    role VARCHAR NOT NULL,
    uncertainty VARCHAR,
    author_ref VARCHAR,
    PRIMARY KEY (scope_id, channel_id, message_id, commander_key, hint_or_resolved)
);
CREATE TABLE IF NOT EXISTS chunk (
    chunk_id VARCHAR PRIMARY KEY,
    scope_id VARCHAR NOT NULL,
    root_channel_id VARCHAR NOT NULL,
    root_message_id VARCHAR NOT NULL,
    time_start TIMESTAMPTZ NOT NULL,
    time_end TIMESTAMPTZ NOT NULL,
    revision INTEGER NOT NULL,
    expires_at TIMESTAMPTZ,
    text_hash VARCHAR NOT NULL,
    withdrawn BOOLEAN NOT NULL
);
CREATE TABLE IF NOT EXISTS chunk_member (
    chunk_id VARCHAR NOT NULL,
    position INTEGER NOT NULL,
    scope_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    message_id VARCHAR NOT NULL,
    message_revision INTEGER NOT NULL,
    role VARCHAR NOT NULL,
    span_start INTEGER NOT NULL,
    span_end INTEGER NOT NULL,
    PRIMARY KEY (chunk_id, position)
);
CREATE TABLE IF NOT EXISTS vector (
    text_hash VARCHAR NOT NULL,
    encoder_fingerprint VARCHAR NOT NULL,
    slice_no INTEGER NOT NULL,
    embedding FLOAT[384] NOT NULL,
    PRIMARY KEY (text_hash, encoder_fingerprint, slice_no)
);
CREATE TABLE IF NOT EXISTS work (
    work_key VARCHAR PRIMARY KEY,
    chunk_id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    lease_until TIMESTAMPTZ,
    result_json VARCHAR,
    attempts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS support (
    support_id VARCHAR PRIMARY KEY,
    chunk_id VARCHAR NOT NULL,
    chunk_revision INTEGER NOT NULL,
    scope_id VARCHAR NOT NULL,
    channel_id VARCHAR NOT NULL,
    message_id VARCHAR NOT NULL,
    message_revision INTEGER NOT NULL,
    claim_id VARCHAR
);
CREATE TABLE IF NOT EXISTS observation (
    observation_id VARCHAR PRIMARY KEY,
    scope_id VARCHAR NOT NULL,
    source_key VARCHAR NOT NULL,
    revision INTEGER NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ,
    citation_locator VARCHAR NOT NULL,
    span VARCHAR NOT NULL,
    model_version VARCHAR NOT NULL,
    prompt_version VARCHAR NOT NULL,
    catalog_version VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS claim (
    claim_id VARCHAR PRIMARY KEY,
    topic_key VARCHAR NOT NULL,
    commander_ids VARCHAR[] NOT NULL,
    proposition_type VARCHAR NOT NULL,
    oracle_ids VARCHAR[] NOT NULL,
    direction VARCHAR,
    condition VARCHAR,
    predicate VARCHAR NOT NULL,
    stance VARCHAR NOT NULL,
    first_seen TIMESTAMPTZ NOT NULL,
    last_seen TIMESTAMPTZ NOT NULL,
    uncertainty VARCHAR
);
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id VARCHAR PRIMARY KEY,
    claim_id VARCHAR NOT NULL,
    observation_id VARCHAR NOT NULL,
    origin_group VARCHAR NOT NULL,
    stance VARCHAR NOT NULL,
    firsthand BOOLEAN NOT NULL,
    relation VARCHAR NOT NULL,
    scope_id VARCHAR NOT NULL,
    expires_at TIMESTAMPTZ
);
"""


class CorpusError(ValueError):
    """A fixture or corpus write was rejected."""


@dataclass(frozen=True)
class Grant:
    scope_id: str
    server_id: str
    channel_id: str
    thread_id: str | None
    parent_channel_id: str | None
    audience: str
    enabled: bool
    valid_from: datetime
    expires_at: datetime
    commander_hints: tuple[str, ...]

    def active_at(self, when: datetime) -> bool:
        return self.enabled and self.valid_from <= when < self.expires_at


@dataclass(frozen=True)
class Message:
    scope_id: str
    channel_id: str
    message_id: str
    server_id: str
    thread_id: str | None
    parent_channel_id: str | None
    sent_at: datetime
    edited_at: datetime | None
    expires_at: datetime | None
    reply_channel_id: str | None
    reply_message_id: str | None
    body: str
    content_hash: str
    revision: int
    withdrawn: bool

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.scope_id, self.channel_id, self.message_id)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    scope_id: str
    root_channel_id: str
    root_message_id: str
    time_start: datetime
    time_end: datetime
    revision: int
    expires_at: datetime | None
    text_hash: str
    withdrawn: bool


@dataclass(frozen=True)
class ChunkMember:
    chunk_id: str
    position: int
    scope_id: str
    channel_id: str
    message_id: str
    message_revision: int
    role: str
    span_start: int
    span_end: int


@dataclass(frozen=True)
class ResolvedName:
    surface: str
    oracle_id: str | None
    canonical: str
    commander_key: str | None
    kind: str


@dataclass(frozen=True)
class ImportResult:
    revision: int
    inserted: int
    updated: int
    unchanged: int
    withdrawn: int
    dirty_chunks: tuple[str, ...]
    unchanged_chunks: tuple[str, ...]


def parse_time(value: str | datetime | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def require_time(value: str | datetime | None, field: str) -> datetime:
    parsed = parse_time(value)
    if parsed is None:
        raise CorpusError(f"missing timestamp {field}")
    return parsed


def content_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text)


def fts_table_name(scope_id: str) -> str:
    return "chunk_fts_" + SAFE_SCOPE.sub("_", scope_id)


def fts_schema_name(scope_id: str) -> str:
    return "fts_main_" + fts_table_name(scope_id)


class Catalog:
    """Local Oracle names, faces and versioned aliases."""

    def __init__(self, cards: Sequence[Mapping[str, Any]], aliases: Sequence[Mapping[str, Any]]):
        self.cards = {str(card["oracle_id"]): dict(card) for card in cards}
        self.aliases = [dict(alias) for alias in aliases]
        names: list[tuple[str, str, str]] = []
        for card in self.cards.values():
            names.append((card["name"], card["oracle_id"], card["name"]))
            for face in card.get("faces", ()):
                names.append((str(face), card["oracle_id"], card["name"]))
        for alias in self.aliases:
            names.append((str(alias["alias"]), "", str(alias["alias"])))
        self._surfaces = sorted({item[0] for item in names}, key=lambda text: (-len(text), text.lower()))

    @classmethod
    def from_connection(cls, con: duckdb.DuckDBPyConnection) -> "Catalog":
        cards = [
            {"oracle_id": row[0], "name": row[1], "faces": list(row[2] or [])}
            for row in con.execute("SELECT oracle_id, name, faces FROM catalog_card ORDER BY oracle_id").fetchall()
        ]
        aliases = [
            {
                "alias": row[0],
                "oracle_ids": list(row[1] or []),
                "commanders": list(row[2] or []),
                "requires_context": bool(row[3]),
            }
            for row in con.execute(
                "SELECT alias, oracle_ids, commanders, requires_context FROM catalog_alias ORDER BY alias"
            ).fetchall()
        ]
        return cls(cards, aliases)

    def resolve(self, text: str) -> list[ResolvedName]:
        found: list[ResolvedName] = []
        occupied = [False] * len(text)
        lowered = text.lower()
        for surface in self._surfaces:
            needle = surface.lower()
            start = 0
            while True:
                index = lowered.find(needle, start)
                if index < 0:
                    break
                end = index + len(needle)
                if self._boundary(text, index, end) and not any(occupied[index:end]):
                    resolved = self._resolve_surface(surface, text)
                    if resolved is not None:
                        for item in resolved:
                            found.append(item)
                        for pos in range(index, end):
                            occupied[pos] = True
                start = index + 1
        return found

    def index_terms(self, text: str) -> list[str]:
        terms: list[str] = []
        for item in self.resolve(text):
            terms.append(item.canonical)
            if item.oracle_id:
                terms.append(item.oracle_id)
            terms.append(item.surface)
        return list(dict.fromkeys(terms))

    def _resolve_surface(self, surface: str, text: str) -> list[ResolvedName] | None:
        for card in self.cards.values():
            faces = [card["name"], *card.get("faces", ())]
            if any(surface.lower() == str(face).lower() for face in faces):
                return [
                    ResolvedName(surface, card["oracle_id"], card["name"], None, "card"),
                ]
        for alias in self.aliases:
            if surface.lower() != str(alias["alias"]).lower():
                continue
            if alias.get("requires_context") and not self._alias_context(alias, text):
                return None
            resolved: list[ResolvedName] = []
            commanders = tuple(sorted(alias.get("commanders") or ()))
            commander_key = " / ".join(commanders) if commanders else None
            oracle_ids = list(alias.get("oracle_ids") or [])
            if commander_key and not oracle_ids:
                resolved.append(ResolvedName(surface, None, commander_key, commander_key, "commander"))
            for oracle_id in oracle_ids:
                card = self.cards.get(oracle_id)
                if card is None:
                    continue
                resolved.append(ResolvedName(surface, oracle_id, card["name"], commander_key, "alias"))
            if commander_key and oracle_ids:
                resolved.append(ResolvedName(surface, None, commander_key, commander_key, "commander"))
            return resolved or None
        return None

    def _alias_context(self, alias: Mapping[str, Any], text: str) -> bool:
        lowered = text.lower()
        if "kinnan" in lowered or "list" in lowered or "slot" in lowered or "shell" in lowered:
            return True
        for oracle_id in alias.get("oracle_ids") or []:
            card = self.cards.get(oracle_id)
            if card and card["name"].lower() in lowered:
                return True
        return False

    @staticmethod
    def _boundary(text: str, start: int, end: int) -> bool:
        before = text[start - 1] if start else " "
        after = text[end] if end < len(text) else " "
        return not (before.isalnum() or after.isalnum())


class Corpus:
    """One DuckDB writer for typed fixture ingestion."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self._lock_handle = self._lock_path.open("a")
        fcntl.flock(self._lock_handle, fcntl.LOCK_EX)
        self.con = duckdb.connect(str(self.path))
        self.con.execute(SCHEMA_SQL)
        self._ensure_meta()
        self.catalog = Catalog.from_connection(self.con)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.con.close()
        with contextlib.suppress(Exception):
            fcntl.flock(self._lock_handle, fcntl.LOCK_UN)
            self._lock_handle.close()

    def __enter__(self) -> "Corpus":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def revision(self) -> int:
        return int(self._meta("source_revision", "0"))

    def fts_revision(self) -> int:
        return int(self._meta("fts_revision", "0"))

    def fts_is_fresh(self) -> bool:
        return self.revision() > 0 and self.revision() == self.fts_revision() and self._fts_available()

    def grants(self) -> list[Grant]:
        rows = self.con.execute(
            """
            SELECT scope_id, server_id, channel_id, thread_id, parent_channel_id, audience, enabled,
                   valid_from, expires_at, commander_hints
            FROM grant_scope ORDER BY scope_id
            """
        ).fetchall()
        return [
            Grant(
                scope_id=row[0],
                server_id=row[1],
                channel_id=row[2],
                thread_id=row[3],
                parent_channel_id=row[4],
                audience=row[5],
                enabled=bool(row[6]),
                valid_from=parse_time(row[7]),
                expires_at=parse_time(row[8]),
                commander_hints=tuple(row[9] or ()),
            )
            for row in rows
        ]

    def authorized_scopes(self, audience: str, as_of: datetime) -> tuple[str, ...]:
        return tuple(grant.scope_id for grant in self.grants() if grant.audience == audience and grant.active_at(as_of))

    def import_fixture(self, source: Path | str | Mapping[str, Any], *, observed_at: datetime | None = None) -> ImportResult:
        payload = self._load_payload(source)
        if payload.get("schema") != FIXTURE_SCHEMA:
            raise CorpusError(f"unsupported fixture schema {payload.get('schema')!r}")
        observed = observed_at or require_time(payload.get("as_of"), "as_of")
        self._set_meta("as_of", observed.isoformat())
        self._write_catalog(payload.get("catalog") or {})
        self.catalog = Catalog.from_connection(self.con)
        scopes = [self._parse_scope(item) for item in payload.get("scopes") or []]
        if not scopes:
            raise CorpusError("fixture has no scopes")
        for grant in scopes:
            self._upsert_grant(grant)
        messages = [self._parse_message(item, scopes) for item in payload.get("messages") or []]
        inserted = updated = unchanged = 0
        dirty_scopes: set[str] = set()
        for message in messages:
            change = self._upsert_message(message)
            if change == "inserted":
                inserted += 1
                dirty_scopes.add(message.scope_id)
            elif change == "updated":
                updated += 1
                dirty_scopes.add(message.scope_id)
            else:
                unchanged += 1
        self._write_runs(payload, scopes, messages, observed)
        dirty_chunks, unchanged_chunks = self._rebuild_chunks(dirty_scopes or {grant.scope_id for grant in scopes})
        if inserted or updated:
            self._bump_revision()
        elif self.revision() == 0:
            self._bump_revision()
        return ImportResult(
            revision=self.revision(),
            inserted=inserted,
            updated=updated,
            unchanged=unchanged,
            withdrawn=0,
            dirty_chunks=tuple(dirty_chunks),
            unchanged_chunks=tuple(unchanged_chunks),
        )

    def upsert_message(self, message: Mapping[str, Any]) -> ImportResult:
        scopes = {grant.scope_id: grant for grant in self.grants()}
        parsed = self._parse_message(message, list(scopes.values()))
        change = self._upsert_message(parsed)
        dirty, clean = self._rebuild_chunks({parsed.scope_id})
        if change != "unchanged":
            self._bump_revision()
        return ImportResult(self.revision(), int(change == "inserted"), int(change == "updated"), int(change == "unchanged"), 0, tuple(dirty), tuple(clean))

    def edit_message(self, scope_id: str, channel_id: str, message_id: str, body: str, *, edited_at: datetime) -> ImportResult:
        current = self.get_message(scope_id, channel_id, message_id)
        if current is None or current.withdrawn:
            raise CorpusError("cannot edit a missing message")
        payload = {
            "scope_id": scope_id,
            "server_id": current.server_id,
            "channel_id": channel_id,
            "message_id": message_id,
            "sent_at": current.sent_at,
            "edited_at": edited_at,
            "expires_at": current.expires_at,
            "reply_channel_id": current.reply_channel_id,
            "reply_message_id": current.reply_message_id,
            "revision": current.revision + 1,
            "body": body,
        }
        return self.upsert_message(payload)

    def delete_message(self, scope_id: str, channel_id: str, message_id: str) -> ImportResult:
        current = self.get_message(scope_id, channel_id, message_id)
        if current is None:
            raise CorpusError("cannot delete a missing message")
        affected = self.chunks_for_message(scope_id, channel_id, message_id)
        for chunk_id in affected:
            self._withdraw_chunk(chunk_id)
        self.con.execute(
            """
            UPDATE message SET withdrawn = TRUE, body = '', content_hash = ?, revision = revision + 1
            WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [content_hash(""), scope_id, channel_id, message_id],
        )
        dirty, clean = self._rebuild_chunks({scope_id})
        self._bump_revision()
        return ImportResult(self.revision(), 0, 0, 0, 1, tuple(dict.fromkeys([*affected, *dirty])), tuple(clean))

    def rebuild_fts(self) -> None:
        if not self._ensure_fts():
            raise CorpusError("DuckDB FTS is unavailable")
        for grant in self.grants():
            table = fts_table_name(grant.scope_id)
            self.con.execute(f"CREATE TABLE IF NOT EXISTS {table} (chunk_id VARCHAR PRIMARY KEY, body VARCHAR, aliases VARCHAR)")
            self.con.execute(f"DELETE FROM {table}")
            for chunk in self.live_chunks(grant.scope_id):
                text = self.chunk_text(chunk.chunk_id)
                aliases = " ".join(self.catalog.index_terms(text))
                self.con.execute(f"INSERT INTO {table} VALUES (?, ?, ?)", [chunk.chunk_id, text, aliases])
            with contextlib.suppress(Exception):
                self.con.execute(f"PRAGMA drop_fts_index('{table}')")
            self.con.execute(
                f"""
                PRAGMA create_fts_index(
                    '{table}', 'chunk_id', 'body', 'aliases',
                    stemmer = 'none', stopwords = 'none', ignore = '[^a-z0-9]+',
                    overwrite = 1, incremental = 0
                )
                """
            )
        self._set_meta("fts_revision", str(self.revision()))

    def fts_document_ids(self, scope_id: str) -> tuple[str, ...]:
        if not self._ensure_fts():
            return ()
        schema = fts_schema_name(scope_id)
        try:
            rows = self.con.execute(f"SELECT name FROM {schema}.docs ORDER BY name").fetchall()
        except Exception:
            return ()
        return tuple(row[0] for row in rows)

    def live_chunks(self, scope_id: str | None = None) -> list[Chunk]:
        sql = "SELECT chunk_id, scope_id, root_channel_id, root_message_id, time_start, time_end, revision, expires_at, text_hash, withdrawn FROM chunk WHERE withdrawn = FALSE"
        params: list[Any] = []
        if scope_id is not None:
            sql += " AND scope_id = ?"
            params.append(scope_id)
        sql += " ORDER BY chunk_id"
        return [self._chunk_from_row(row) for row in self.con.execute(sql, params).fetchall()]

    def get_chunk(self, chunk_id: str) -> Chunk | None:
        row = self.con.execute(
            """
            SELECT chunk_id, scope_id, root_channel_id, root_message_id, time_start, time_end, revision,
                   expires_at, text_hash, withdrawn
            FROM chunk WHERE chunk_id = ?
            """,
            [chunk_id],
        ).fetchone()
        return None if row is None else self._chunk_from_row(row)

    def chunk_members(self, chunk_id: str) -> list[ChunkMember]:
        rows = self.con.execute(
            """
            SELECT chunk_id, position, scope_id, channel_id, message_id, message_revision, role, span_start, span_end
            FROM chunk_member WHERE chunk_id = ? ORDER BY position
            """,
            [chunk_id],
        ).fetchall()
        return [ChunkMember(*row) for row in rows]

    def chunk_text(self, chunk_id: str) -> str:
        parts: list[str] = []
        for member in self.chunk_members(chunk_id):
            message = self.get_message(member.scope_id, member.channel_id, member.message_id)
            if message is None or message.withdrawn:
                continue
            parts.append(message.body[member.span_start : member.span_end])
        return "\n".join(parts)

    def get_message(self, scope_id: str, channel_id: str, message_id: str) -> Message | None:
        row = self.con.execute(
            """
            SELECT scope_id, channel_id, message_id, server_id, thread_id, parent_channel_id, sent_at, edited_at,
                   expires_at, reply_channel_id, reply_message_id, body, content_hash, revision, withdrawn
            FROM message WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [scope_id, channel_id, message_id],
        ).fetchone()
        return None if row is None else self._message_from_row(row)

    def messages(self, scope_id: str | None = None, *, include_withdrawn: bool = False) -> list[Message]:
        sql = """
            SELECT scope_id, channel_id, message_id, server_id, thread_id, parent_channel_id, sent_at, edited_at,
                   expires_at, reply_channel_id, reply_message_id, body, content_hash, revision, withdrawn
            FROM message
        """
        clauses = []
        params: list[Any] = []
        if scope_id is not None:
            clauses.append("scope_id = ?")
            params.append(scope_id)
        if not include_withdrawn:
            clauses.append("withdrawn = FALSE")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY sent_at, message_id"
        return [self._message_from_row(row) for row in self.con.execute(sql, params).fetchall()]

    def chunks_for_message(self, scope_id: str, channel_id: str, message_id: str) -> tuple[str, ...]:
        rows = self.con.execute(
            """
            SELECT DISTINCT chunk_id FROM chunk_member
            WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            ORDER BY chunk_id
            """,
            [scope_id, channel_id, message_id],
        ).fetchall()
        return tuple(row[0] for row in rows)

    def vector_count(self, fingerprint: str | None = None) -> int:
        if fingerprint is None:
            return int(self.con.execute("SELECT count(*) FROM vector").fetchone()[0])
        return int(self.con.execute("SELECT count(*) FROM vector WHERE encoder_fingerprint = ?", [fingerprint]).fetchone()[0])

    def work_count(self) -> int:
        return int(self.con.execute("SELECT count(*) FROM work WHERE status = 'done'").fetchone()[0])

    def _ensure_meta(self) -> None:
        if self._meta("source_revision") is None:
            self._set_meta("source_revision", "0")
        if self._meta("fts_revision") is None:
            self._set_meta("fts_revision", "0")
        if self._meta("catalog_version") is None:
            self._set_meta("catalog_version", "1")

    def _meta(self, key: str, default: str | None = None) -> str | None:
        row = self.con.execute("SELECT value FROM corpus_meta WHERE key = ?", [key]).fetchone()
        return default if row is None else row[0]

    def _set_meta(self, key: str, value: str) -> None:
        self.con.execute(
            "INSERT INTO corpus_meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            [key, value],
        )

    def _bump_revision(self) -> None:
        self._set_meta("source_revision", str(self.revision() + 1))

    def _load_payload(self, source: Path | str | Mapping[str, Any]) -> dict[str, Any]:
        if isinstance(source, Mapping):
            return dict(source)
        path = Path(source)
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_catalog(self, catalog: Mapping[str, Any]) -> None:
        for card in catalog.get("cards") or []:
            self.con.execute(
                """
                INSERT INTO catalog_card VALUES (?, ?, ?)
                ON CONFLICT (oracle_id) DO UPDATE SET name = excluded.name, faces = excluded.faces
                """,
                [card["oracle_id"], card["name"], list(card.get("faces") or [card["name"]])],
            )
        for alias in catalog.get("aliases") or []:
            self.con.execute(
                """
                INSERT INTO catalog_alias VALUES (?, ?, ?, ?)
                ON CONFLICT (alias) DO UPDATE SET
                    oracle_ids = excluded.oracle_ids,
                    commanders = excluded.commanders,
                    requires_context = excluded.requires_context
                """,
                [
                    alias["alias"],
                    list(alias.get("oracle_ids") or []),
                    list(alias.get("commanders") or []),
                    bool(alias.get("requires_context")),
                ],
            )
        self._set_meta("catalog_version", content_hash(json.dumps(catalog, sort_keys=True)))

    def _parse_scope(self, item: Mapping[str, Any]) -> Grant:
        return Grant(
            scope_id=str(item["scope_id"]),
            server_id=str(item["server_id"]),
            channel_id=str(item["channel_id"]),
            thread_id=item.get("thread_id"),
            parent_channel_id=item.get("parent_channel_id"),
            audience=str(item.get("audience") or "owner"),
            enabled=bool(item.get("enabled", True)),
            valid_from=require_time(item.get("valid_from"), "valid_from"),
            expires_at=require_time(item.get("expires_at"), "expires_at"),
            commander_hints=tuple(item.get("commander_hints") or ()),
        )

    def _parse_message(self, item: Mapping[str, Any], scopes: Sequence[Grant]) -> Message:
        scope_id = str(item["scope_id"])
        grant = next((scope for scope in scopes if scope.scope_id == scope_id), None)
        if grant is None:
            raise CorpusError(f"message scope {scope_id} is not granted")
        body = str(item.get("body") or "")
        if not body.strip():
            raise CorpusError("message body is empty")
        channel_id = str(item["channel_id"])
        if grant.thread_id and channel_id != grant.thread_id:
            raise CorpusError("thread fixture channel does not match the grant")
        if not grant.thread_id and channel_id != grant.channel_id:
            raise CorpusError("channel fixture does not match the grant")
        return Message(
            scope_id=scope_id,
            channel_id=channel_id,
            message_id=str(item["message_id"]),
            server_id=str(item.get("server_id") or grant.server_id),
            thread_id=grant.thread_id,
            parent_channel_id=grant.parent_channel_id,
            sent_at=require_time(item.get("sent_at"), "sent_at"),
            edited_at=parse_time(item.get("edited_at")),
            expires_at=parse_time(item.get("expires_at")),
            reply_channel_id=item.get("reply_channel_id"),
            reply_message_id=None if item.get("reply_message_id") is None else str(item.get("reply_message_id")),
            body=body,
            content_hash=content_hash(body),
            revision=int(item.get("revision") or 1),
            withdrawn=False,
        )

    def _upsert_grant(self, grant: Grant) -> None:
        self.con.execute(
            """
            INSERT INTO grant_scope VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id) DO UPDATE SET
                server_id = excluded.server_id,
                channel_id = excluded.channel_id,
                thread_id = excluded.thread_id,
                parent_channel_id = excluded.parent_channel_id,
                audience = excluded.audience,
                enabled = excluded.enabled,
                valid_from = excluded.valid_from,
                expires_at = excluded.expires_at,
                commander_hints = excluded.commander_hints
            """,
            [
                grant.scope_id,
                grant.server_id,
                grant.channel_id,
                grant.thread_id,
                grant.parent_channel_id,
                grant.audience,
                grant.enabled,
                grant.valid_from,
                grant.expires_at,
                list(grant.commander_hints),
            ],
        )

    def _upsert_message(self, message: Message) -> str:
        current = self.get_message(message.scope_id, message.channel_id, message.message_id)
        if current is not None and not current.withdrawn:
            if message.revision < current.revision:
                raise CorpusError("stale message revision")
            if message.revision == current.revision and message.content_hash == current.content_hash:
                return "unchanged"
            if message.revision == current.revision and message.content_hash != current.content_hash:
                raise CorpusError("conflicting message revision")
        self.con.execute(
            """
            INSERT INTO message VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE)
            ON CONFLICT (scope_id, channel_id, message_id) DO UPDATE SET
                server_id = excluded.server_id,
                thread_id = excluded.thread_id,
                parent_channel_id = excluded.parent_channel_id,
                sent_at = excluded.sent_at,
                edited_at = excluded.edited_at,
                expires_at = excluded.expires_at,
                reply_channel_id = excluded.reply_channel_id,
                reply_message_id = excluded.reply_message_id,
                body = excluded.body,
                content_hash = excluded.content_hash,
                revision = excluded.revision,
                withdrawn = FALSE
            """,
            [
                message.scope_id,
                message.channel_id,
                message.message_id,
                message.server_id,
                message.thread_id,
                None,
                message.parent_channel_id,
                message.sent_at,
                message.edited_at,
                message.expires_at,
                message.reply_channel_id,
                message.reply_message_id,
                message.body,
                message.content_hash,
                message.revision,
            ],
        )
        self._write_message_context(message)
        return "inserted" if current is None or current.withdrawn else "updated"

    def _write_message_context(self, message: Message) -> None:
        self.con.execute(
            "DELETE FROM message_context WHERE scope_id = ? AND channel_id = ? AND message_id = ?",
            [message.scope_id, message.channel_id, message.message_id],
        )
        grant = next(item for item in self.grants() if item.scope_id == message.scope_id)
        resolved = self.catalog.resolve(message.body)
        commander_keys = {item.commander_key for item in resolved if item.commander_key}
        for hint in grant.commander_hints:
            self.con.execute(
                "INSERT INTO message_context VALUES (?, ?, ?, ?, 'hint', 'channel', NULL, NULL)",
                [message.scope_id, message.channel_id, message.message_id, hint],
            )
        for key in sorted(commander_keys):
            self.con.execute(
                "INSERT INTO message_context VALUES (?, ?, ?, ?, 'resolved', 'mentioned', NULL, NULL)",
                [message.scope_id, message.channel_id, message.message_id, key],
            )

    def _write_runs(
        self,
        payload: Mapping[str, Any],
        scopes: Sequence[Grant],
        messages: Sequence[Message],
        observed: datetime,
    ) -> None:
        digest = content_hash(json.dumps(payload, sort_keys=True, default=str))
        revision = self.revision() + 1
        for grant in scopes:
            scoped = [message for message in messages if message.scope_id == grant.scope_id]
            start = min((message.sent_at for message in scoped), default=None)
            end = max((message.sent_at for message in scoped), default=None)
            self.con.execute(
                "INSERT INTO source_run VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    str(uuid.uuid4()),
                    grant.scope_id,
                    start,
                    end,
                    observed,
                    FIXTURE_SCHEMA,
                    digest,
                    len(scoped),
                    "complete",
                    revision,
                ],
            )

    def _rebuild_chunks(self, scope_ids: Iterable[str]) -> tuple[list[str], list[str]]:
        dirty: list[str] = []
        clean: list[str] = []
        for scope_id in scope_ids:
            planned = self._plan_chunks(scope_id)
            existing = {chunk.chunk_id: chunk for chunk in self.live_chunks(scope_id)}
            planned_ids = {item["chunk_id"] for item in planned}
            for chunk_id, chunk in existing.items():
                if chunk_id not in planned_ids:
                    self._withdraw_chunk(chunk_id)
                    dirty.append(chunk_id)
            for item in planned:
                previous = existing.get(item["chunk_id"])
                if previous is not None and previous.text_hash == item["text_hash"] and previous.revision == item["revision"]:
                    clean.append(item["chunk_id"])
                    continue
                self._write_chunk(item)
                dirty.append(item["chunk_id"])
        return dirty, clean

    def _plan_chunks(self, scope_id: str) -> list[dict[str, Any]]:
        messages = [message for message in self.messages(scope_id) if not self._expired(message)]
        by_key = {(message.channel_id, message.message_id): message for message in messages}
        consumed: set[tuple[str, str]] = set()
        planned: list[dict[str, Any]] = []
        for message in messages:
            if (message.channel_id, message.message_id) in consumed:
                continue
            if message.reply_message_id:
                continue
            exchange = self._exchange_from(message, messages, by_key)
            for piece in self._split_exchange(exchange):
                planned.append(self._chunk_record(scope_id, piece, by_key, messages))
                for member in piece:
                    consumed.add((member.channel_id, member.message_id))
        for message in messages:
            key = (message.channel_id, message.message_id)
            if key in consumed:
                continue
            exchange = self._reply_exchange(message, by_key)
            planned.append(self._chunk_record(scope_id, exchange, by_key, messages))
            consumed.add(key)
        return planned

    def _exchange_from(
        self,
        root: Message,
        messages: Sequence[Message],
        by_key: Mapping[tuple[str, str], Message],
    ) -> list[Message]:
        exchange = [root]
        for message in messages:
            if message.message_id == root.message_id:
                continue
            if message.reply_message_id == root.message_id and (message.reply_channel_id or message.channel_id) == root.channel_id:
                exchange.append(message)
                continue
            if message.reply_message_id:
                continue
            if message.channel_id != root.channel_id:
                continue
            if message.sent_at < root.sent_at:
                continue
            gap = message.sent_at - exchange[-1].sent_at
            if gap <= SILENCE and self._topically_related(root, message):
                exchange.append(message)
        exchange.sort(key=lambda item: (item.sent_at, item.message_id))
        return exchange

    def _reply_exchange(self, message: Message, by_key: Mapping[tuple[str, str], Message]) -> list[Message]:
        members = [message]
        current = message
        for _ in range(PARENT_HOPS):
            if not current.reply_message_id:
                break
            parent = by_key.get((current.reply_channel_id or current.channel_id, current.reply_message_id))
            if parent is None:
                break
            members.append(parent)
            current = parent
        members.sort(key=lambda item: (item.sent_at, item.message_id))
        return members

    def _split_exchange(self, exchange: Sequence[Message]) -> list[list[Message]]:
        pieces: list[list[Message]] = []
        current: list[Message] = []
        tokens = 0
        for message in exchange:
            count = max(1, len(tokenize(message.body)))
            if current and (len(current) >= MAX_CHUNK_MESSAGES or tokens + count > MAX_CHUNK_TOKENS):
                pieces.append(current)
                overlap = current[-1:]
                current = list(overlap)
                tokens = sum(max(1, len(tokenize(item.body))) for item in current)
            current.append(message)
            tokens += count
        if current:
            pieces.append(current)
        return pieces

    def _chunk_record(
        self,
        scope_id: str,
        members: Sequence[Message],
        by_key: Mapping[tuple[str, str], Message],
        messages: Sequence[Message],
    ) -> dict[str, Any]:
        primary = list(members)
        context = self._context_members(primary, by_key, messages)
        ordered = self._ordered_members(primary, context)
        root = min(primary, key=lambda item: (item.sent_at, item.message_id))
        boundary = f"{primary[0].message_id}:{primary[-1].message_id}:{len(primary)}"
        chunk_id = hashlib.sha256(f"{scope_id}|{root.channel_id}|{root.message_id}|{boundary}".encode()).hexdigest()[:24]
        text = "\n".join(item.body for item, _role in ordered)
        revisions = ",".join(f"{item.message_id}:{item.revision}" for item, _role in ordered)
        previous = self.get_chunk(chunk_id)
        revision = 1 if previous is None else previous.revision + int(previous.text_hash != content_hash(text + revisions))
        if previous is not None and previous.text_hash == content_hash(text + revisions):
            revision = previous.revision
        expires = [item.expires_at for item, _role in ordered if item.expires_at is not None]
        return {
            "chunk_id": chunk_id,
            "scope_id": scope_id,
            "root_channel_id": root.channel_id,
            "root_message_id": root.message_id,
            "time_start": min(item.sent_at for item, _role in ordered),
            "time_end": max(item.sent_at for item, _role in ordered),
            "revision": revision,
            "expires_at": min(expires) if expires else None,
            "text_hash": content_hash(text + revisions),
            "members": ordered,
        }

    def _context_members(
        self,
        primary: Sequence[Message],
        by_key: Mapping[tuple[str, str], Message],
        messages: Sequence[Message],
    ) -> list[Message]:
        primary_keys = {(item.channel_id, item.message_id) for item in primary}
        context: list[Message] = []
        for message in primary:
            current = message
            for _ in range(PARENT_HOPS):
                if not current.reply_message_id:
                    break
                parent = by_key.get((current.reply_channel_id or current.channel_id, current.reply_message_id))
                if parent is None:
                    break
                if (parent.channel_id, parent.message_id) not in primary_keys:
                    context.append(parent)
                current = parent
        root = primary[0]
        same = [item for item in messages if item.channel_id == root.channel_id and not item.reply_message_id]
        index = next((i for i, item in enumerate(same) if item.message_id == root.message_id), None)
        if index is not None:
            for neighbor in same[max(0, index - ADJACENT) : index] + same[index + 1 : index + 1 + ADJACENT]:
                if (neighbor.channel_id, neighbor.message_id) in primary_keys:
                    continue
                if self._topically_related(root, neighbor) and abs(neighbor.sent_at - root.sent_at) <= SILENCE:
                    context.append(neighbor)
        unique: dict[tuple[str, str], Message] = {}
        for item in context:
            unique[(item.channel_id, item.message_id)] = item
        return list(unique.values())

    def _ordered_members(self, primary: Sequence[Message], context: Sequence[Message]) -> list[tuple[Message, str]]:
        roles = {(item.channel_id, item.message_id): "primary" for item in primary}
        for item in context:
            roles.setdefault((item.channel_id, item.message_id), "context")
        combined = { (item.channel_id, item.message_id): item for item in [*primary, *context] }
        ordered = sorted(combined.values(), key=lambda item: (item.sent_at, item.message_id))
        return [(item, roles[(item.channel_id, item.message_id)]) for item in ordered]

    def _write_chunk(self, item: Mapping[str, Any]) -> None:
        previous = self.get_chunk(item["chunk_id"])
        if previous is not None:
            self._drop_chunk_derivatives(item["chunk_id"], previous.text_hash)
        self.con.execute("DELETE FROM chunk_member WHERE chunk_id = ?", [item["chunk_id"]])
        self.con.execute(
            """
            INSERT INTO chunk VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE)
            ON CONFLICT (chunk_id) DO UPDATE SET
                time_start = excluded.time_start,
                time_end = excluded.time_end,
                revision = excluded.revision,
                expires_at = excluded.expires_at,
                text_hash = excluded.text_hash,
                withdrawn = FALSE
            """,
            [
                item["chunk_id"],
                item["scope_id"],
                item["root_channel_id"],
                item["root_message_id"],
                item["time_start"],
                item["time_end"],
                item["revision"],
                item["expires_at"],
                item["text_hash"],
            ],
        )
        for position, (message, role) in enumerate(item["members"]):
            self.con.execute(
                "INSERT INTO chunk_member VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    item["chunk_id"],
                    position,
                    message.scope_id,
                    message.channel_id,
                    message.message_id,
                    message.revision,
                    role,
                    0,
                    len(message.body),
                ],
            )
            support_id = content_hash(f"{item['chunk_id']}|{message.channel_id}|{message.message_id}|{message.revision}")
            self.con.execute(
                """
                INSERT INTO support VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT (support_id) DO UPDATE SET chunk_revision = excluded.chunk_revision
                """,
                [
                    support_id,
                    item["chunk_id"],
                    item["revision"],
                    message.scope_id,
                    message.channel_id,
                    message.message_id,
                    message.revision,
                ],
            )

    def _withdraw_chunk(self, chunk_id: str) -> None:
        chunk = self.get_chunk(chunk_id)
        if chunk is None:
            return
        self.con.execute("UPDATE chunk SET withdrawn = TRUE WHERE chunk_id = ?", [chunk_id])
        self._drop_chunk_derivatives(chunk_id, chunk.text_hash)

    def _drop_chunk_derivatives(self, chunk_id: str, text_hash: str) -> None:
        self.con.execute("DELETE FROM work WHERE chunk_id = ?", [chunk_id])
        self.con.execute("DELETE FROM support WHERE chunk_id = ?", [chunk_id])
        still_used = self.con.execute(
            "SELECT count(*) FROM chunk WHERE text_hash = ? AND withdrawn = FALSE AND chunk_id <> ?",
            [text_hash, chunk_id],
        ).fetchone()[0]
        if not still_used:
            self.con.execute("DELETE FROM vector WHERE text_hash = ?", [text_hash])

    def _topically_related(self, left: Message, right: Message) -> bool:
        if left.reply_message_id == right.message_id or right.reply_message_id == left.message_id:
            return True
        left_ids = {item.oracle_id or item.canonical for item in self.catalog.resolve(left.body)}
        right_ids = {item.oracle_id or item.canonical for item in self.catalog.resolve(right.body)}
        if left_ids and right_ids and left_ids & right_ids:
            return True
        return left.content_hash == right.content_hash

    def _expired(self, message: Message) -> bool:
        return bool(message.withdrawn)

    def _ensure_fts(self) -> bool:
        try:
            self.con.execute("LOAD fts")
            return True
        except Exception:
            try:
                self.con.execute("INSTALL fts")
                self.con.execute("LOAD fts")
                return True
            except Exception:
                return False

    def _fts_available(self) -> bool:
        try:
            self.con.execute("LOAD fts")
            return True
        except Exception:
            return False

    def _chunk_from_row(self, row: Sequence[Any]) -> Chunk:
        return Chunk(
            chunk_id=row[0],
            scope_id=row[1],
            root_channel_id=row[2],
            root_message_id=row[3],
            time_start=parse_time(row[4]),
            time_end=parse_time(row[5]),
            revision=int(row[6]),
            expires_at=parse_time(row[7]),
            text_hash=row[8],
            withdrawn=bool(row[9]),
        )

    def _message_from_row(self, row: Sequence[Any]) -> Message:
        return Message(
            scope_id=row[0],
            channel_id=row[1],
            message_id=row[2],
            server_id=row[3],
            thread_id=row[4],
            parent_channel_id=row[5],
            sent_at=parse_time(row[6]),
            edited_at=parse_time(row[7]),
            expires_at=parse_time(row[8]),
            reply_channel_id=row[9],
            reply_message_id=row[10],
            body=row[11],
            content_hash=row[12],
            revision=int(row[13]),
            withdrawn=bool(row[14]),
        )
