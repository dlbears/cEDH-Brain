"""Trusted local authorization records for Discord JSON scopes.

Provenance and permitted use are checked against reviewed local records. File
metadata, channel membership and editable booleans never grant access. One row
covers an exact server/channel/thread tuple; a thread is not implied by its parent.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

from cedh_brain.pulse.corpus import parse_time, require_time

DEFAULT_RETENTION = timedelta(days=7)
ACCEPTED_PROVENANCE = frozenset({"bot_installation", "authorized_local_delivery"})
REJECTED_PROVENANCE = frozenset(
    {
        "unverifiable",
        "self_bot",
        "personal_account",
        "personal_data_package",
        "membership_only",
        "moderator_toggle",
        "channel_membership",
    }
)
REQUIRED_USE = frozenset({"extraction", "storage", "embeddings", "longitudinal"})
BLOCKED_TARGET_KINDS = frozenset({"category", "dm", "group_dm", "guild", "server", "forum"})
WILDCARD = frozenset({"*", "any", "all"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS trusted_record (
    record_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scope_grant (
    scope_id TEXT PRIMARY KEY,
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    thread_id TEXT,
    parent_channel_id TEXT,
    commander_hints TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    access_ref TEXT,
    use_ref TEXT,
    outbound_ref TEXT,
    audience TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    retention_seconds INTEGER NOT NULL,
    last_verified TEXT,
    provenance_kind TEXT NOT NULL,
    target_kind TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS suppression (
    scope_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    snapshot_at TEXT,
    PRIMARY KEY (scope_id, channel_id, message_id)
);
"""


class GrantError(ValueError):
    """A grant, provenance record or use record was rejected."""


@dataclass(frozen=True)
class TrustedRecord:
    record_id: str
    kind: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class ScopeGrant:
    scope_id: str
    guild_id: str
    channel_id: str
    thread_id: str | None
    parent_channel_id: str | None
    commander_hints: tuple[str, ...]
    enabled: bool
    access_ref: str | None
    use_ref: str | None
    outbound_ref: str | None
    audience: str
    valid_from: datetime
    expires_at: datetime
    retention: timedelta
    last_verified: datetime | None
    provenance_kind: str
    target_kind: str | None
    revoked_at: datetime | None

    @property
    def actual_channel_id(self) -> str:
        return self.thread_id or self.channel_id

    def active_at(self, when: datetime) -> bool:
        if not self.enabled or self.revoked_at is not None:
            return False
        return self.valid_from <= when < self.expires_at


def _aware(value: datetime | str | None, field: str) -> datetime:
    parsed = parse_time(value) if not isinstance(value, datetime) else (value if value.tzinfo else value.replace(tzinfo=UTC))
    if parsed is None:
        raise GrantError(f"missing timestamp {field}")
    return parsed


def _optional_time(value: datetime | str | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return parse_time(value)


class GrantStore:
    """Owner-only SQLite store for reviewed grants, evidence records and suppressions."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()
        os.chmod(self.path, 0o600)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "GrantStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def put_record(self, record_id: str, kind: str, payload: Mapping[str, Any]) -> TrustedRecord:
        if kind not in {"access", "use", "outbound"}:
            raise GrantError(f"unknown trusted record kind {kind!r}")
        stored = dict(payload)
        self.db.execute(
            """
            INSERT INTO trusted_record VALUES (?, ?, ?)
            ON CONFLICT (record_id) DO UPDATE SET kind = excluded.kind, payload = excluded.payload
            """,
            [record_id, kind, json.dumps(stored, sort_keys=True)],
        )
        self.db.commit()
        return TrustedRecord(record_id, kind, stored)

    def record(self, record_id: str | None) -> TrustedRecord | None:
        if not record_id:
            return None
        row = self.db.execute("SELECT record_id, kind, payload FROM trusted_record WHERE record_id = ?", [record_id]).fetchone()
        if row is None:
            return None
        return TrustedRecord(row["record_id"], row["kind"], json.loads(row["payload"]))

    def put_grant(self, item: Mapping[str, Any]) -> ScopeGrant:
        grant = self._parse_grant(item)
        self._reject_ineligible_target(grant)
        self.db.execute(
            """
            INSERT INTO scope_grant VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                channel_id = excluded.channel_id,
                thread_id = excluded.thread_id,
                parent_channel_id = excluded.parent_channel_id,
                commander_hints = excluded.commander_hints,
                enabled = excluded.enabled,
                access_ref = excluded.access_ref,
                use_ref = excluded.use_ref,
                outbound_ref = excluded.outbound_ref,
                audience = excluded.audience,
                valid_from = excluded.valid_from,
                expires_at = excluded.expires_at,
                retention_seconds = excluded.retention_seconds,
                last_verified = excluded.last_verified,
                provenance_kind = excluded.provenance_kind,
                target_kind = excluded.target_kind,
                revoked_at = excluded.revoked_at
            """,
            [
                grant.scope_id,
                grant.guild_id,
                grant.channel_id,
                grant.thread_id,
                grant.parent_channel_id,
                json.dumps(list(grant.commander_hints)),
                int(grant.enabled),
                grant.access_ref,
                grant.use_ref,
                grant.outbound_ref,
                grant.audience,
                grant.valid_from.isoformat(),
                grant.expires_at.isoformat(),
                int(grant.retention.total_seconds()),
                None if grant.last_verified is None else grant.last_verified.isoformat(),
                grant.provenance_kind,
                grant.target_kind,
                None if grant.revoked_at is None else grant.revoked_at.isoformat(),
            ],
        )
        self.db.commit()
        return grant

    def grants(self) -> list[ScopeGrant]:
        rows = self.db.execute("SELECT * FROM scope_grant ORDER BY scope_id").fetchall()
        return [self._grant_from_row(row) for row in rows]

    def get(self, scope_id: str) -> ScopeGrant | None:
        row = self.db.execute("SELECT * FROM scope_grant WHERE scope_id = ?", [scope_id]).fetchone()
        return None if row is None else self._grant_from_row(row)

    def match(self, guild_id: str, channel_id: str) -> ScopeGrant | None:
        """Return the grant for this exact guild and actual channel or thread id."""
        for grant in self.grants():
            if grant.guild_id == guild_id and grant.actual_channel_id == channel_id:
                return grant
        return None

    def revoke(self, scope_id: str, when: datetime) -> ScopeGrant:
        grant = self.get(scope_id)
        if grant is None:
            raise GrantError(f"cannot revoke missing scope {scope_id}")
        self.db.execute(
            "UPDATE scope_grant SET enabled = 0, revoked_at = ? WHERE scope_id = ?",
            [when.isoformat(), scope_id],
        )
        self.db.commit()
        updated = self.get(scope_id)
        assert updated is not None
        return updated

    def suppress(
        self,
        scope_id: str,
        channel_id: str,
        message_id: str,
        reason: str,
        when: datetime,
        snapshot_at: datetime | None = None,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO suppression VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id, channel_id, message_id) DO UPDATE SET
                reason = excluded.reason,
                recorded_at = excluded.recorded_at,
                snapshot_at = excluded.snapshot_at
            """,
            [
                scope_id,
                channel_id,
                message_id,
                reason,
                when.isoformat(),
                None if snapshot_at is None else snapshot_at.isoformat(),
            ],
        )
        self.db.commit()

    def suppression(self, scope_id: str, channel_id: str, message_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            """
            SELECT scope_id, channel_id, message_id, reason, recorded_at, snapshot_at
            FROM suppression WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [scope_id, channel_id, message_id],
        ).fetchone()

    def suppressions(self, scope_id: str | None = None) -> list[sqlite3.Row]:
        if scope_id is None:
            return list(self.db.execute("SELECT * FROM suppression ORDER BY scope_id, message_id").fetchall())
        return list(self.db.execute("SELECT * FROM suppression WHERE scope_id = ? ORDER BY message_id", [scope_id]).fetchall())

    def clear_omission(self, scope_id: str, channel_id: str, message_id: str) -> None:
        row = self.suppression(scope_id, channel_id, message_id)
        if row is None or row["reason"] != "omission":
            return
        self.db.execute(
            "DELETE FROM suppression WHERE scope_id = ? AND channel_id = ? AND message_id = ?",
            [scope_id, channel_id, message_id],
        )
        self.db.commit()

    def check_intake(self, grant: ScopeGrant | None, when: datetime, interval_start: datetime, interval_end: datetime) -> ScopeGrant:
        if grant is None:
            raise GrantError("missing grant")
        if grant.revoked_at is not None or not grant.enabled:
            raise GrantError("grant revoked or disabled")
        if when < grant.valid_from:
            raise GrantError("grant is not yet valid")
        if when >= grant.expires_at:
            raise GrantError("expired grant")
        if grant.last_verified is None:
            raise GrantError("unverifiable provenance")
        self._check_provenance(grant, interval_start, interval_end)
        self._check_use(grant)
        return grant

    def hosted_allowed(self, grant: ScopeGrant, when: datetime) -> bool:
        if not grant.active_at(when) or not grant.outbound_ref:
            return False
        record = self.record(grant.outbound_ref)
        if record is None or record.kind != "outbound":
            return False
        payload = record.payload
        if not payload.get("hosted_grok"):
            return False
        if not payload.get("processor_terms") or not payload.get("retention") or not payload.get("deletion"):
            return False
        if str(payload.get("audience") or "") != grant.audience:
            return False
        if payload.get("training"):
            return False
        return True

    def display_allowed(self, scope_id: str, audience: str, when: datetime) -> bool:
        grant = self.get(scope_id)
        if grant is None or grant.audience != audience or not grant.active_at(when):
            return False
        try:
            self.check_intake(grant, when, grant.valid_from, grant.expires_at)
        except GrantError:
            return False
        return True

    def _check_provenance(self, grant: ScopeGrant, interval_start: datetime, interval_end: datetime) -> None:
        kind = grant.provenance_kind
        if kind in REJECTED_PROVENANCE or kind not in ACCEPTED_PROVENANCE:
            raise GrantError("unverifiable provenance")
        record = self.record(grant.access_ref)
        if record is None or record.kind != "access":
            raise GrantError("unverifiable provenance")
        payload = record.payload
        if payload.get("self_declared") or (payload.get("authorized") is True and not payload.get("reviewed")):
            raise GrantError("unverifiable provenance")
        if not payload.get("reviewed") or not payload.get("entitled"):
            raise GrantError("unverifiable provenance")
        if str(payload.get("provenance") or kind) != kind:
            raise GrantError("unverifiable provenance")
        if kind == "bot_installation":
            required = (
                "installation",
                "operator_approval",
                "channel_visibility",
                "history_rights",
                "message_content",
            )
            if any(not payload.get(name) for name in required):
                raise GrantError("unverifiable provenance")
            if grant.thread_id and not payload.get("thread_access"):
                raise GrantError("unverifiable provenance")
        permitted_start = _optional_time(payload.get("interval_start")) or grant.valid_from
        permitted_end = _optional_time(payload.get("interval_end")) or grant.expires_at
        if interval_start < permitted_start or interval_end > permitted_end:
            raise GrantError("scope outside the permitted interval")

    def _check_use(self, grant: ScopeGrant) -> None:
        record = self.record(grant.use_ref)
        if record is None or record.kind != "use":
            raise GrantError("missing use grant")
        payload = record.payload
        if not payload.get("reviewed") or not payload.get("cleared"):
            raise GrantError("missing use grant")
        purposes = {str(item) for item in payload.get("purposes") or ()}
        if not REQUIRED_USE <= purposes:
            raise GrantError("use grant does not cover required processing")
        if str(payload.get("audience") or "") != grant.audience:
            raise GrantError("use grant audience mismatch")
        for flag in ("authors_rights", "participant_notice", "privacy", "deletion"):
            if not payload.get(flag):
                raise GrantError("missing use grant")
        if payload.get("training") or payload.get("profiling") or payload.get("mining"):
            raise GrantError("prohibited use")

    def _reject_ineligible_target(self, grant: ScopeGrant) -> None:
        ids = (grant.scope_id, grant.guild_id, grant.channel_id, grant.thread_id or "", grant.parent_channel_id or "")
        if any(value.lower() in WILDCARD for value in ids if value):
            raise GrantError("wildcard scopes are not allowed")
        kind = (grant.target_kind or "").lower()
        if kind in BLOCKED_TARGET_KINDS:
            raise GrantError(f"ineligible target kind {grant.target_kind}")
        if grant.thread_id and not grant.parent_channel_id:
            raise GrantError("thread grant requires the parent channel")
        if grant.thread_id and grant.thread_id == grant.channel_id and grant.parent_channel_id is None:
            raise GrantError("thread grant requires the parent channel")

    def _parse_grant(self, item: Mapping[str, Any]) -> ScopeGrant:
        retention = item.get("retention_limit", DEFAULT_RETENTION)
        if isinstance(retention, timedelta):
            delta = retention
        else:
            delta = timedelta(seconds=int(retention))
        if delta <= timedelta(0) or delta > DEFAULT_RETENTION:
            delta = min(delta, DEFAULT_RETENTION) if delta > timedelta(0) else DEFAULT_RETENTION
        thread_id = item.get("thread_id")
        parent = item.get("parent_channel_id")
        channel_id = str(item["channel_id"])
        if thread_id and not parent:
            parent = channel_id
        return ScopeGrant(
            scope_id=str(item["scope_id"]),
            guild_id=str(item["guild_id"]),
            channel_id=channel_id,
            thread_id=None if thread_id in (None, "") else str(thread_id),
            parent_channel_id=None if parent in (None, "") else str(parent),
            commander_hints=tuple(item.get("commander_hints") or ()),
            enabled=bool(item.get("enabled", True)),
            access_ref=None if not item.get("access_ref") else str(item["access_ref"]),
            use_ref=None if not item.get("use_ref") else str(item["use_ref"]),
            outbound_ref=None if not item.get("outbound_ref") else str(item["outbound_ref"]),
            audience=str(item.get("audience") or "owner"),
            valid_from=_aware(item.get("valid_from"), "valid_from"),
            expires_at=_aware(item.get("expires_at"), "expires_at"),
            retention=delta,
            last_verified=_optional_time(item.get("last_verified")),
            provenance_kind=str(item.get("provenance_kind") or "unverifiable"),
            target_kind=None if not item.get("target_kind") else str(item["target_kind"]),
            revoked_at=_optional_time(item.get("revoked_at")),
        )

    def _grant_from_row(self, row: sqlite3.Row) -> ScopeGrant:
        return ScopeGrant(
            scope_id=row["scope_id"],
            guild_id=row["guild_id"],
            channel_id=row["channel_id"],
            thread_id=row["thread_id"],
            parent_channel_id=row["parent_channel_id"],
            commander_hints=tuple(json.loads(row["commander_hints"] or "[]")),
            enabled=bool(row["enabled"]),
            access_ref=row["access_ref"],
            use_ref=row["use_ref"],
            outbound_ref=row["outbound_ref"],
            audience=row["audience"],
            valid_from=require_time(row["valid_from"], "valid_from"),
            expires_at=require_time(row["expires_at"], "expires_at"),
            retention=timedelta(seconds=int(row["retention_seconds"])),
            last_verified=_optional_time(row["last_verified"]),
            provenance_kind=row["provenance_kind"],
            target_kind=row["target_kind"],
            revoked_at=_optional_time(row["revoked_at"]),
        )


def authorize_records(
    store: GrantStore,
    *,
    access_id: str,
    use_id: str,
    outbound_id: str | None = None,
    provenance: str = "bot_installation",
    audience: str = "owner",
    interval_start: datetime | None = None,
    interval_end: datetime | None = None,
    hosted: bool = False,
) -> None:
    """Write reviewed local evidence records used by tests and owner configuration."""
    access = {
        "reviewed": True,
        "entitled": True,
        "provenance": provenance,
        "installation": True,
        "operator_approval": True,
        "channel_visibility": True,
        "history_rights": True,
        "message_content": True,
        "thread_access": True,
    }
    if interval_start is not None:
        access["interval_start"] = interval_start.isoformat()
    if interval_end is not None:
        access["interval_end"] = interval_end.isoformat()
    store.put_record(access_id, "access", access)
    store.put_record(
        use_id,
        "use",
        {
            "reviewed": True,
            "cleared": True,
            "purposes": ["extraction", "storage", "embeddings", "graph", "longitudinal"],
            "audience": audience,
            "authors_rights": True,
            "participant_notice": True,
            "privacy": True,
            "deletion": True,
            "training": False,
            "profiling": False,
            "mining": False,
        },
    )
    if outbound_id:
        store.put_record(
            outbound_id,
            "outbound",
            {
                "hosted_grok": hosted,
                "processor_terms": hosted,
                "audience": audience,
                "retention": hosted,
                "deletion": hosted,
                "training": False,
            },
        )


def grant_from_mapping(store: GrantStore, item: Mapping[str, Any]) -> ScopeGrant:
    return store.put_grant(item)


def active_scope_ids(store: GrantStore, audience: str, when: datetime) -> tuple[str, ...]:
    return tuple(grant.scope_id for grant in store.grants() if grant.audience == audience and store.display_allowed(grant.scope_id, audience, when))


def iter_exact_targets(grants: Iterable[ScopeGrant]) -> tuple[tuple[str, str, str | None], ...]:
    return tuple((grant.guild_id, grant.channel_id, grant.thread_id) for grant in grants)
