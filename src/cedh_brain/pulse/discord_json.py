"""Import authorized local DiscordChatExporter 2.48 JSON from a designated inbox.

The application never connects to Discord and never installs, invokes or schedules
an exporter. Coverage comes from trusted delivery metadata, not filenames or the
first and last messages in a snapshot.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping

from cedh_brain.pulse.clock import Clock, SystemClock
from cedh_brain.pulse.corpus import Corpus, CorpusError, content_hash, parse_time, require_time
from cedh_brain.pulse.extraction import Extractor
from cedh_brain.pulse.grants import DEFAULT_RETENTION, GrantError, GrantStore, ScopeGrant
from cedh_brain.pulse.schedule import is_due, next_due_after

DCE_VERSION = "2.48"
DCE_FORMAT = "discordchatexporter-json-2.48"
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_MESSAGES = 100_000
INCOMPLETE_SUFFIXES = (".tmp", ".partial", ".incomplete", ".crdownload", ".part")
THREAD_TYPES = frozenset({"GuildPublicThread", "GuildPrivateThread", "GuildNewsThread"})
CHANNEL_TYPES = frozenset({"GuildTextChat", "GuildNews", "GuildVoiceChat", "GuildStageVoice"})
REJECTED_TYPES = frozenset(
    {
        "GuildCategory",
        "DirectTextChat",
        "DirectGroupTextChat",
        "GuildForum",
        "GuildDirectory",
    }
)
ENVELOPE_KEYS = frozenset({"guild", "channel", "dateRange", "exportedAt", "messages", "messageCount"})
GUILD_KEYS = frozenset({"id", "name", "iconUrl"})
CHANNEL_KEYS = frozenset({"id", "type", "categoryId", "category", "name", "topic", "iconUrl"})
RANGE_KEYS = frozenset({"after", "before"})
MESSAGE_KEYS = frozenset(
    {
        "id",
        "type",
        "timestamp",
        "timestampEdited",
        "callEndedTimestamp",
        "isPinned",
        "content",
        "author",
        "attachments",
        "embeds",
        "stickers",
        "reactions",
        "mentions",
        "reference",
        "forwardedMessage",
        "interaction",
        "inlineEmojis",
    }
)
URL = re.compile(r"https?://\S+", re.IGNORECASE)
DELIVERY_SUFFIX = ".delivery.json"

STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS processed_file (
    path TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    processed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coverage_interval (
    scope_id TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    PRIMARY KEY (scope_id, start, end, snapshot_at)
);
CREATE TABLE IF NOT EXISTS snapshot_history (
    scope_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    interval_start TEXT NOT NULL,
    interval_end TEXT NOT NULL,
    message_ids TEXT NOT NULL,
    complete INTEGER NOT NULL,
    PRIMARY KEY (scope_id, snapshot_at, interval_start, interval_end)
);
CREATE TABLE IF NOT EXISTS message_meta (
    scope_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    edited_at TEXT,
    first_seen TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (scope_id, channel_id, message_id)
);
CREATE TABLE IF NOT EXISTS scope_health (
    scope_id TEXT PRIMARY KEY,
    last_attempt TEXT,
    last_ok TEXT,
    status TEXT NOT NULL,
    error TEXT,
    expected INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quarantine (
    path TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
"""


class DiscordJsonError(ValueError):
    """A local JSON delivery was rejected."""


@dataclass(frozen=True)
class DeliveryMeta:
    scope_id: str
    interval_start: datetime
    interval_end: datetime
    snapshot_at: datetime
    format: str
    content_hash: str
    complete: bool
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedMessage:
    message_id: str
    sent_at: datetime
    edited_at: datetime | None
    body: str
    reply_channel_id: str | None
    reply_message_id: str | None
    digest: str


@dataclass(frozen=True)
class ParsedExport:
    guild_id: str
    channel_id: str
    channel_type: str
    parent_id: str | None
    exported_at: datetime
    messages: tuple[ParsedMessage, ...]
    message_count: int
    raw_hash: str


@dataclass
class ImportOutcome:
    status: str
    reason: str | None = None
    scope_id: str | None = None
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    omitted: int = 0
    skipped_expired: int = 0
    path: str | None = None


@dataclass
class CycleResult:
    ran: bool
    reason: str
    inbox_scans: int = 0
    imported: int = 0
    rejected: int = 0
    stale_scopes: tuple[str, ...] = ()
    outcomes: tuple[ImportOutcome, ...] = ()
    next_due: int | None = None
    purged: int = 0
    hosted_calls: int = 0
    extras: dict[str, Any] = field(default_factory=dict)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def minimize_body(content: str) -> str:
    text = URL.sub("", content or "")
    return " ".join(text.split())


def message_digest(body: str, reply_channel_id: str | None, reply_message_id: str | None) -> str:
    material = json.dumps(
        {"body": body, "reply_channel_id": reply_channel_id, "reply_message_id": reply_message_id},
        sort_keys=True,
    )
    return content_hash(material)


def parse_delivery(payload: Mapping[str, Any]) -> DeliveryMeta:
    try:
        start = require_time(payload.get("interval_start"), "interval_start")
        end = require_time(payload.get("interval_end"), "interval_end")
        snapshot = require_time(payload.get("snapshot_at"), "snapshot_at")
    except Exception as error:
        raise DiscordJsonError("delivery metadata is missing reliable bounds") from error
    if end <= start:
        raise DiscordJsonError("delivery interval must be half-open and non-empty")
    errors = tuple(str(item) for item in payload.get("errors") or ())
    return DeliveryMeta(
        scope_id=str(payload.get("scope_id") or ""),
        interval_start=start,
        interval_end=end,
        snapshot_at=snapshot,
        format=str(payload.get("format") or ""),
        content_hash=str(payload.get("content_hash") or ""),
        complete=bool(payload.get("complete")),
        errors=errors,
    )


def parse_dce_export(raw: bytes) -> ParsedExport:
    if not raw.strip():
        raise DiscordJsonError("truncated input")
    try:
        text = raw.decode("utf-8")
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DiscordJsonError("truncated input") from error
    if not isinstance(payload, dict):
        raise DiscordJsonError("unrecognized schema")
    extra = set(payload) - ENVELOPE_KEYS
    missing = ENVELOPE_KEYS - set(payload)
    if extra or missing:
        raise DiscordJsonError("unrecognized schema")
    guild = payload.get("guild")
    channel = payload.get("channel")
    date_range = payload.get("dateRange")
    messages = payload.get("messages")
    if not isinstance(guild, dict) or set(guild) - GUILD_KEYS or "id" not in guild:
        raise DiscordJsonError("unrecognized schema")
    if not isinstance(channel, dict) or set(channel) - CHANNEL_KEYS or "id" not in channel or "type" not in channel:
        raise DiscordJsonError("unrecognized schema")
    if not isinstance(date_range, dict) or set(date_range) - RANGE_KEYS:
        raise DiscordJsonError("unrecognized schema")
    if not isinstance(messages, list):
        raise DiscordJsonError("truncated input")
    if "messageCount" not in payload or not isinstance(payload["messageCount"], int):
        raise DiscordJsonError("truncated input")
    if payload["messageCount"] != len(messages):
        raise DiscordJsonError("truncated input")
    if len(messages) > MAX_MESSAGES:
        raise DiscordJsonError("export exceeds message limit")
    exported_at = require_time(payload.get("exportedAt"), "exportedAt")
    parsed_messages = tuple(_parse_message(item) for item in messages)
    return ParsedExport(
        guild_id=str(guild["id"]),
        channel_id=str(channel["id"]),
        channel_type=str(channel["type"]),
        parent_id=None if channel.get("categoryId") in (None, "") else str(channel.get("categoryId")),
        exported_at=exported_at,
        messages=parsed_messages,
        message_count=int(payload["messageCount"]),
        raw_hash=hashlib.sha256(raw).hexdigest(),
    )


def _parse_message(item: Any) -> ParsedMessage:
    if not isinstance(item, dict):
        raise DiscordJsonError("unrecognized schema")
    extra = set(item) - MESSAGE_KEYS
    if extra or "id" not in item or "timestamp" not in item or "content" not in item or "type" not in item:
        raise DiscordJsonError("unrecognized schema")
    sent_at = require_time(item.get("timestamp"), "timestamp")
    edited_at = parse_time(item.get("timestampEdited"))
    reference = item.get("reference") if isinstance(item.get("reference"), dict) else None
    reply_channel = None
    reply_message = None
    if reference:
        reply_channel = None if reference.get("channelId") in (None, "") else str(reference.get("channelId"))
        reply_message = None if reference.get("messageId") in (None, "") else str(reference.get("messageId"))
    body = minimize_body(str(item.get("content") or ""))
    return ParsedMessage(
        message_id=str(item["id"]),
        sent_at=sent_at,
        edited_at=edited_at,
        body=body,
        reply_channel_id=reply_channel,
        reply_message_id=reply_message,
        digest=message_digest(body, reply_channel, reply_message),
    )


def union_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item[0], item[1]))
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def intervals_overlap(left: tuple[datetime, datetime], right: tuple[datetime, datetime]) -> bool:
    return left[0] < right[1] and right[0] < left[1]


class LocalJsonInbox:
    """48-hour local JSON intake over a designated inbox and the typed DuckDB corpus."""

    def __init__(
        self,
        root: Path | str,
        inbox: Path | str,
        corpus: Corpus,
        grants: GrantStore,
        *,
        clock: Clock | None = None,
    ):
        self.root = Path(root)
        self.inbox = Path(inbox)
        self.corpus = corpus
        self.grants = grants
        self.clock = clock if clock is not None else SystemClock()
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.staging = self.root / "staging"
        self.staging.mkdir(exist_ok=True)
        os.chmod(self.staging, 0o700)
        self.state_path = self.root / "local_json.sqlite"
        self.db = sqlite3.connect(self.state_path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(STATE_SCHEMA)
        self.db.commit()
        os.chmod(self.state_path, 0o600)
        self.inbox_scans = 0
        self._scavenge_staging()
        self.sync_grants()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "LocalJsonInbox":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.clock.now(), UTC)

    def next_due(self) -> int | None:
        value = self._meta("next_due")
        return None if value is None else int(value)

    def enabled(self) -> bool:
        return self._meta("enabled") == "1"

    def enable(self) -> CycleResult:
        purged = self.enforce_privacy()
        self._set_meta("enabled", "1")
        if self.next_due() is None:
            result = self._run_batch()
            result.purged = purged
            return result
        result = self.tick()
        result.purged += purged
        return result

    def tick(self) -> CycleResult:
        purged = self.enforce_privacy()
        due_at = self.next_due()
        if not is_due(self.clock.now(), due_at, enabled=self.enabled()):
            return CycleResult(
                ran=False,
                reason="disabled" if not self.enabled() else "not_due",
                inbox_scans=0,
                next_due=due_at,
                purged=purged,
            )
        result = self._run_batch()
        result.purged = purged
        return result

    def wake(self) -> CycleResult:
        return self.tick()

    def revoke(self, scope_id: str, *, when: datetime | None = None) -> int:
        instant = when or self.now()
        self.grants.revoke(scope_id, instant)
        withdrawn = self._withdraw_scope(scope_id, instant, reason="revocation")
        self.sync_grants()
        self._rebuild_indexes()
        self._set_health(scope_id, instant, status="revoked", error="revoked", ok=False)
        return withdrawn

    def enforce_privacy(self) -> int:
        instant = self.now()
        purged = 0
        for grant in self.grants.grants():
            if grant.revoked_at is not None or instant >= grant.expires_at or not grant.enabled:
                purged += self._withdraw_scope(grant.scope_id, instant, reason="expiry" if instant >= grant.expires_at else "revocation")
        for message in list(self.corpus.messages(include_withdrawn=False)):
            if message.expires_at is not None and message.expires_at <= instant:
                self._withdraw_message(message.scope_id, message.channel_id, message.message_id, instant, "expiry")
                purged += 1
        if purged:
            self.sync_grants()
            self._rebuild_indexes()
        else:
            self.sync_grants()
        return purged

    def sync_grants(self) -> None:
        instant = self.now()
        for grant in self.grants.grants():
            active = grant.active_at(instant) and self.grants.display_allowed(grant.scope_id, grant.audience, instant)
            self.corpus.con.execute(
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
                    grant.guild_id,
                    grant.actual_channel_id,
                    grant.thread_id,
                    grant.parent_channel_id,
                    grant.audience,
                    active,
                    grant.valid_from,
                    grant.expires_at,
                    list(grant.commander_hints),
                ],
            )

    def scan_inbox(self) -> list[ImportOutcome]:
        self.inbox_scans += 1
        self._scavenge_staging()
        deliveries = self._discover_deliveries()
        deliveries.sort(key=lambda item: (item[1].snapshot_at, str(item[0])))
        outcomes = [self.import_path(path, meta) for path, meta in deliveries]
        self._mark_missing_deliveries(outcomes)
        return outcomes

    def import_path(self, path: Path | str, delivery: DeliveryMeta | Mapping[str, Any] | None = None) -> ImportOutcome:
        source = Path(path)
        instant = self.now()
        staged: Path | None = None
        try:
            meta = delivery if isinstance(delivery, DeliveryMeta) else parse_delivery(delivery or self._read_sidecar(source))
            self._reject_unsafe_path(source)
            digest = file_hash(source)
            if meta.content_hash and meta.content_hash != digest:
                raise DiscordJsonError("delivery hash does not match file content")
            if not meta.content_hash:
                meta = DeliveryMeta(
                    scope_id=meta.scope_id,
                    interval_start=meta.interval_start,
                    interval_end=meta.interval_end,
                    snapshot_at=meta.snapshot_at,
                    format=meta.format,
                    content_hash=digest,
                    complete=meta.complete,
                    errors=meta.errors,
                )
            previous = self.db.execute("SELECT content_hash FROM processed_file WHERE path = ?", [str(source)]).fetchone()
            grant = self.grants.get(meta.scope_id) if meta.scope_id else None
            self.grants.check_intake(grant, instant, meta.interval_start, meta.interval_end)
            assert grant is not None
            self.sync_grants()
            if previous is not None and previous["content_hash"] == digest:
                self._set_health(grant.scope_id, instant, status="ok", error=None, ok=True)
                return ImportOutcome(status="unchanged", scope_id=grant.scope_id, path=str(source), unchanged=0)
            staged = self._stage(source)
            raw = staged.read_bytes()
            export = parse_dce_export(raw)
            self._validate_export(export, grant, meta)
            outcome = self._commit_export(source, export, grant, meta, instant)
            self.db.execute(
                """
                INSERT INTO processed_file VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (path) DO UPDATE SET
                    content_hash = excluded.content_hash,
                    scope_id = excluded.scope_id,
                    snapshot_at = excluded.snapshot_at,
                    processed_at = excluded.processed_at
                """,
                [str(source), digest, grant.scope_id, meta.snapshot_at.isoformat(), instant.isoformat()],
            )
            self.db.commit()
            return outcome
        except (DiscordJsonError, GrantError, CorpusError, OSError, json.JSONDecodeError) as error:
            reason = str(error)
            scope_id = None
            if isinstance(delivery, DeliveryMeta):
                scope_id = delivery.scope_id
            elif isinstance(delivery, Mapping):
                scope_id = str(delivery.get("scope_id") or "") or None
            self.db.execute(
                "INSERT INTO quarantine VALUES (?, ?, ?)",
                [str(source), reason, instant.isoformat()],
            )
            self.db.commit()
            if scope_id:
                self._set_health(scope_id, instant, status="stale", error=reason, ok=False)
            return ImportOutcome(status="rejected", reason=reason, scope_id=scope_id, path=str(source))
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
            self._scavenge_staging()

    def dispatch_hosted(self, extractor: Extractor, *, as_of: datetime | None = None) -> int:
        instant = as_of or self.now()
        self.enforce_privacy()
        before = getattr(extractor.provider, "calls", 0)
        for chunk in self.corpus.live_chunks():
            grant = self.grants.get(chunk.scope_id)
            if grant is None or not self.grants.hosted_allowed(grant, instant):
                continue
            if not self.grants.display_allowed(chunk.scope_id, grant.audience, instant):
                continue
            extractor._extract_chunk(chunk)
        after = getattr(extractor.provider, "calls", before)
        return after - before

    def coverage(self, scope_id: str) -> list[tuple[datetime, datetime]]:
        rows = self.db.execute(
            "SELECT start, end FROM coverage_interval WHERE scope_id = ? ORDER BY start, end",
            [scope_id],
        ).fetchall()
        return union_intervals([(require_time(row["start"], "start"), require_time(row["end"], "end")) for row in rows])

    def health(self, scope_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM scope_health WHERE scope_id = ?", [scope_id]).fetchone()
        if row is None:
            return {"scope_id": scope_id, "status": "inactive", "expected": False}
        return dict(row)

    def visible_messages(self, audience: str, as_of: datetime | None = None) -> list[Any]:
        instant = as_of or self.now()
        self.enforce_privacy()
        visible = []
        for message in self.corpus.messages():
            if not self.grants.display_allowed(message.scope_id, audience, instant):
                continue
            if message.expires_at is not None and message.expires_at <= instant:
                continue
            visible.append(message)
        return visible

    def _run_batch(self) -> CycleResult:
        started = self.clock.now()
        outcomes = self.scan_inbox()
        imported = sum(1 for item in outcomes if item.status == "imported")
        rejected = sum(1 for item in outcomes if item.status == "rejected")
        stale = tuple(
            grant.scope_id
            for grant in self.grants.grants()
            if self.health(grant.scope_id).get("status") == "stale"
        )
        due = next_due_after(started)
        self._set_meta("next_due", str(due))
        self._set_meta("last_batch_started_at", str(started))
        if imported or any(item.status == "imported" for item in outcomes):
            self._rebuild_indexes()
        elif self.corpus.revision() > 0 and not self.corpus.fts_is_fresh():
            self._rebuild_indexes()
        return CycleResult(
            ran=True,
            reason="batch",
            inbox_scans=1,
            imported=imported,
            rejected=rejected,
            stale_scopes=stale,
            outcomes=tuple(outcomes),
            next_due=due,
        )

    def _discover_deliveries(self) -> list[tuple[Path, DeliveryMeta]]:
        found: list[tuple[Path, DeliveryMeta]] = []
        if not self.inbox.exists():
            return found
        if self.inbox.is_symlink():
            raise DiscordJsonError("inbox must not be a symlink")
        for dirpath, dirnames, filenames in os.walk(self.inbox, followlinks=False):
            dirnames[:] = [name for name in dirnames if not (Path(dirpath) / name).is_symlink()]
            for name in filenames:
                path = Path(dirpath) / name
                if path.suffix != ".json" or name.endswith(DELIVERY_SUFFIX):
                    continue
                if name.endswith(INCOMPLETE_SUFFIXES) or any(name.endswith(suffix) for suffix in INCOMPLETE_SUFFIXES):
                    continue
                if path.is_symlink():
                    continue
                sidecar = path.with_name(path.stem + DELIVERY_SUFFIX)
                if not sidecar.is_file() or sidecar.is_symlink():
                    self.db.execute(
                        "INSERT INTO quarantine VALUES (?, ?, ?)",
                        [str(path), "missing trusted delivery metadata", self.now().isoformat()],
                    )
                    continue
                try:
                    meta = parse_delivery(json.loads(sidecar.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError, DiscordJsonError):
                    continue
                found.append((path, meta))
        self.db.commit()
        return found

    def _read_sidecar(self, path: Path) -> dict[str, Any]:
        sidecar = path.with_name(path.stem + DELIVERY_SUFFIX)
        if not sidecar.is_file():
            raise DiscordJsonError("missing trusted delivery metadata")
        return json.loads(sidecar.read_text(encoding="utf-8"))

    def _reject_unsafe_path(self, path: Path) -> None:
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            raise DiscordJsonError("symlinks are not imported")
        if not path.is_file():
            raise DiscordJsonError("missing delivery")
        if path.name.endswith(INCOMPLETE_SUFFIXES) or any(path.name.endswith(suffix) for suffix in INCOMPLETE_SUFFIXES):
            raise DiscordJsonError("incomplete write")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise DiscordJsonError("export exceeds size limit")

    def _stage(self, path: Path) -> Path:
        target = self.staging / f"{file_hash(path)}.json"
        shutil.copyfile(path, target, follow_symlinks=False)
        os.chmod(target, 0o600)
        return target

    def _validate_export(self, export: ParsedExport, grant: ScopeGrant, meta: DeliveryMeta) -> None:
        if meta.format not in {DCE_FORMAT, "json", DCE_VERSION}:
            raise DiscordJsonError("unrecognized schema")
        if not meta.complete:
            raise DiscordJsonError("incomplete delivery")
        if meta.errors:
            raise DiscordJsonError("per-target export error")
        if export.channel_type in REJECTED_TYPES:
            if export.channel_type == "GuildCategory":
                raise DiscordJsonError("categories are not imported")
            raise DiscordJsonError("ineligible channel type")
        if export.guild_id != grant.guild_id:
            raise DiscordJsonError("unexpected target")
        if export.channel_id != grant.actual_channel_id:
            if export.channel_type in THREAD_TYPES:
                raise DiscordJsonError("unlisted thread")
            raise DiscordJsonError("unexpected target")
        if grant.thread_id:
            if export.channel_type not in THREAD_TYPES:
                raise DiscordJsonError("wrong parent")
            if export.parent_id != (grant.parent_channel_id or grant.channel_id):
                raise DiscordJsonError("wrong parent")
        else:
            if export.channel_type in THREAD_TYPES:
                raise DiscordJsonError("unlisted thread")
            if export.channel_type not in CHANNEL_TYPES:
                raise DiscordJsonError("unexpected target")
        if export.messages and all(not message.body for message in export.messages):
            raise DiscordJsonError("blank content")
        for message in export.messages:
            if message.sent_at < meta.interval_start or message.sent_at >= meta.interval_end:
                raise DiscordJsonError("message outside agreed interval")

    def _commit_export(
        self,
        source: Path,
        export: ParsedExport,
        grant: ScopeGrant,
        meta: DeliveryMeta,
        instant: datetime,
    ) -> ImportOutcome:
        latest = self._latest_overlapping_snapshot(grant.scope_id, meta.interval_start, meta.interval_end)
        historical = latest is not None and meta.snapshot_at < latest
        inserted = updated = unchanged = omitted = skipped_expired = 0
        seen_ids: list[str] = []
        for parsed in export.messages:
            if not parsed.body:
                continue
            expires_at = self._message_expiry(parsed.sent_at, grant)
            if parsed.sent_at < grant.valid_from or parsed.sent_at >= grant.expires_at or expires_at <= instant:
                skipped_expired += 1
                continue
            seen_ids.append(parsed.message_id)
            change = self._upsert_parsed(grant, parsed, expires_at, meta, instant, historical=historical)
            if change == "inserted":
                inserted += 1
            elif change == "updated":
                updated += 1
            elif change == "unchanged":
                unchanged += 1
        if meta.complete and not historical:
            omitted = self._withhold_omissions(grant, meta, set(seen_ids), instant)
            self._record_coverage(grant.scope_id, meta)
        self._record_snapshot(grant.scope_id, meta, seen_ids)
        if inserted or updated or omitted:
            self._rebuild_indexes()
        elif self.corpus.revision() == 0:
            self.corpus._bump_revision()
            self._rebuild_indexes()
        self._set_health(grant.scope_id, instant, status="ok", error=None, ok=True, expected=True)
        return ImportOutcome(
            status="imported",
            scope_id=grant.scope_id,
            inserted=inserted,
            updated=updated,
            unchanged=unchanged,
            omitted=omitted,
            skipped_expired=skipped_expired,
            path=str(source),
        )

    def _upsert_parsed(
        self,
        grant: ScopeGrant,
        parsed: ParsedMessage,
        expires_at: datetime,
        meta: DeliveryMeta,
        instant: datetime,
        *,
        historical: bool,
    ) -> str:
        channel_id = grant.actual_channel_id
        suppression = self.grants.suppression(grant.scope_id, channel_id, parsed.message_id)
        current = self.corpus.get_message(grant.scope_id, channel_id, parsed.message_id)
        meta_row = self.db.execute(
            """
            SELECT first_seen, expires_at, content_hash, snapshot_at, revision, edited_at
            FROM message_meta WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [grant.scope_id, channel_id, parsed.message_id],
        ).fetchone()
        if suppression is not None:
            reason = suppression["reason"]
            suppressed_at = parse_time(suppression["snapshot_at"])
            if reason in {"revocation", "expiry"}:
                return "unchanged"
            if reason == "omission":
                if historical or (suppressed_at is not None and meta.snapshot_at <= suppressed_at):
                    return "unchanged"
                self.grants.clear_omission(grant.scope_id, channel_id, parsed.message_id)
        if current is not None and current.withdrawn and (suppression is None or suppression["reason"] != "omission"):
            return "unchanged"
        if historical and self._omitted_by_newer_snapshot(grant.scope_id, parsed.message_id, meta):
            return "unchanged"
        if meta_row is not None:
            previous_snapshot = require_time(meta_row["snapshot_at"], "snapshot_at")
            previous_edited = parse_time(meta_row["edited_at"])
            if historical or meta.snapshot_at < previous_snapshot:
                return "unchanged"
            if parsed.digest == meta_row["content_hash"] and parsed.edited_at == previous_edited:
                self._touch_meta(grant, parsed, meta_row, instant, meta.snapshot_at)
                return "unchanged"
            if (
                parsed.digest != meta_row["content_hash"]
                and parsed.edited_at == previous_edited
                and meta.snapshot_at == previous_snapshot
            ):
                self.db.execute(
                    "INSERT INTO quarantine VALUES (?, ?, ?)",
                    [parsed.message_id, "ambiguous conflict", instant.isoformat()],
                )
                self.db.commit()
                return "unchanged"
            if previous_edited and parsed.edited_at and parsed.edited_at < previous_edited:
                return "unchanged"
        first_seen = instant if meta_row is None else require_time(meta_row["first_seen"], "first_seen")
        kept_expiry = expires_at if meta_row is None else require_time(meta_row["expires_at"], "expires_at")
        if current is None or current.withdrawn:
            revision = 1 if current is None else current.revision + 1
        elif current.content_hash == content_hash(parsed.body) and current.reply_message_id == parsed.reply_message_id:
            revision = current.revision
        else:
            revision = current.revision + 1
        payload = {
            "scope_id": grant.scope_id,
            "server_id": grant.guild_id,
            "channel_id": channel_id,
            "message_id": parsed.message_id,
            "sent_at": parsed.sent_at,
            "edited_at": parsed.edited_at,
            "expires_at": kept_expiry,
            "reply_channel_id": parsed.reply_channel_id,
            "reply_message_id": parsed.reply_message_id,
            "revision": revision,
            "body": parsed.body,
        }
        if current is not None and not current.withdrawn and revision == current.revision:
            change = "unchanged"
        else:
            result = self.corpus.upsert_message(payload)
            change = "inserted" if result.inserted else "updated" if result.updated else "unchanged"
        self.db.execute(
            """
            INSERT INTO message_meta VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id, channel_id, message_id) DO UPDATE SET
                sent_at = excluded.sent_at,
                edited_at = excluded.edited_at,
                processed_at = excluded.processed_at,
                content_hash = excluded.content_hash,
                snapshot_at = excluded.snapshot_at,
                revision = excluded.revision
            """,
            [
                grant.scope_id,
                channel_id,
                parsed.message_id,
                parsed.sent_at.isoformat(),
                None if parsed.edited_at is None else parsed.edited_at.isoformat(),
                first_seen.isoformat(),
                instant.isoformat(),
                kept_expiry.isoformat(),
                parsed.digest,
                meta.snapshot_at.isoformat(),
                int(payload["revision"]),
            ],
        )
        self.db.commit()
        return change

    def _touch_meta(self, grant: ScopeGrant, parsed: ParsedMessage, meta_row: sqlite3.Row, instant: datetime, snapshot_at: datetime) -> None:
        self.db.execute(
            """
            UPDATE message_meta SET processed_at = ?, snapshot_at = ?
            WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [instant.isoformat(), snapshot_at.isoformat(), grant.scope_id, grant.actual_channel_id, parsed.message_id],
        )
        self.db.commit()

    def _withhold_omissions(self, grant: ScopeGrant, meta: DeliveryMeta, present: set[str], instant: datetime) -> int:
        omitted = 0
        window = (meta.interval_start, meta.interval_end)
        covered = self.coverage(grant.scope_id)
        if not any(intervals_overlap(window, item) for item in covered):
            return 0
        prior = [
            message
            for message in self.corpus.messages(grant.scope_id)
            if meta.interval_start <= message.sent_at < meta.interval_end
        ]
        for message in prior:
            if message.message_id in present:
                continue
            self._withdraw_message(
                grant.scope_id,
                message.channel_id,
                message.message_id,
                instant,
                "omission",
                meta.snapshot_at,
            )
            omitted += 1
        return omitted

    def _message_expiry(self, sent_at: datetime, grant: ScopeGrant) -> datetime:
        retention = min(grant.retention, DEFAULT_RETENTION)
        return min(sent_at + retention, grant.expires_at)

    def _omitted_by_newer_snapshot(self, scope_id: str, message_id: str, meta: DeliveryMeta) -> bool:
        rows = self.db.execute(
            """
            SELECT snapshot_at, interval_start, interval_end, message_ids
            FROM snapshot_history WHERE scope_id = ? AND complete = 1
            """,
            [scope_id],
        ).fetchall()
        window = (meta.interval_start, meta.interval_end)
        for row in rows:
            stamp = require_time(row["snapshot_at"], "snapshot_at")
            if stamp <= meta.snapshot_at:
                continue
            other = (
                require_time(row["interval_start"], "interval_start"),
                require_time(row["interval_end"], "interval_end"),
            )
            if not intervals_overlap(window, other):
                continue
            present = set(json.loads(row["message_ids"] or "[]"))
            if message_id not in present:
                return True
        return False

    def _latest_overlapping_snapshot(self, scope_id: str, start: datetime, end: datetime) -> datetime | None:
        rows = self.db.execute(
            "SELECT snapshot_at, interval_start, interval_end FROM snapshot_history WHERE scope_id = ? AND complete = 1",
            [scope_id],
        ).fetchall()
        latest = None
        window = (start, end)
        for row in rows:
            other = (require_time(row["interval_start"], "interval_start"), require_time(row["interval_end"], "interval_end"))
            if not intervals_overlap(window, other):
                continue
            stamp = require_time(row["snapshot_at"], "snapshot_at")
            if latest is None or stamp > latest:
                latest = stamp
        return latest

    def _record_coverage(self, scope_id: str, meta: DeliveryMeta) -> None:
        self.db.execute(
            """
            INSERT INTO coverage_interval VALUES (?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            [scope_id, meta.interval_start.isoformat(), meta.interval_end.isoformat(), meta.snapshot_at.isoformat()],
        )
        self.db.commit()

    def _record_snapshot(self, scope_id: str, meta: DeliveryMeta, message_ids: list[str]) -> None:
        self.db.execute(
            """
            INSERT INTO snapshot_history VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id, snapshot_at, interval_start, interval_end) DO UPDATE SET
                message_ids = excluded.message_ids,
                complete = excluded.complete
            """,
            [
                scope_id,
                meta.snapshot_at.isoformat(),
                meta.interval_start.isoformat(),
                meta.interval_end.isoformat(),
                json.dumps(message_ids),
                int(meta.complete),
            ],
        )
        self.db.commit()

    def _withdraw_scope(self, scope_id: str, when: datetime, reason: str) -> int:
        withdrawn = 0
        for message in list(self.corpus.messages(scope_id, include_withdrawn=False)):
            self._withdraw_message(scope_id, message.channel_id, message.message_id, when, reason)
            withdrawn += 1
        return withdrawn

    def _withdraw_message(
        self,
        scope_id: str,
        channel_id: str,
        message_id: str,
        when: datetime,
        reason: str,
        snapshot_at: datetime | None = None,
    ) -> None:
        current = self.corpus.get_message(scope_id, channel_id, message_id)
        if current is not None and not current.withdrawn:
            self.corpus.delete_message(scope_id, channel_id, message_id)
        self.grants.suppress(scope_id, channel_id, message_id, reason, when, snapshot_at)

    def _rebuild_indexes(self) -> None:
        if self.corpus.revision() == 0:
            self.corpus._bump_revision()
        self.corpus.rebuild_fts()

    def _mark_missing_deliveries(self, outcomes: list[ImportOutcome]) -> None:
        seen = {item.scope_id for item in outcomes if item.scope_id and item.status in {"imported", "unchanged"}}
        instant = self.now()
        for grant in self.grants.grants():
            health = self.health(grant.scope_id)
            expected = bool(health.get("expected"))
            if grant.scope_id in seen:
                continue
            if expected and grant.active_at(instant):
                self._set_health(grant.scope_id, instant, status="stale", error="missing expected delivery", ok=False, expected=True)

    def _set_health(
        self,
        scope_id: str,
        instant: datetime,
        *,
        status: str,
        error: str | None,
        ok: bool,
        expected: bool | None = None,
    ) -> None:
        previous = self.db.execute("SELECT expected, last_ok FROM scope_health WHERE scope_id = ?", [scope_id]).fetchone()
        flag = int(expected) if expected is not None else int(previous["expected"]) if previous else 0
        last_ok = instant.isoformat() if ok else (previous["last_ok"] if previous else None)
        self.db.execute(
            """
            INSERT INTO scope_health VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id) DO UPDATE SET
                last_attempt = excluded.last_attempt,
                last_ok = excluded.last_ok,
                status = excluded.status,
                error = excluded.error,
                expected = excluded.expected
            """,
            [scope_id, instant.isoformat(), last_ok, status, error, flag],
        )
        self.db.commit()

    def _scavenge_staging(self) -> None:
        if not self.staging.exists():
            return
        for path in self.staging.iterdir():
            if path.is_file():
                path.unlink(missing_ok=True)

    def _meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", [key]).fetchone()
        return None if row is None else row[0]

    def _set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            [key, value],
        )
        self.db.commit()
