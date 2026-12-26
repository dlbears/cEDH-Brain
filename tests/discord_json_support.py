"""Synthetic DiscordChatExporter 2.48 fixtures. Nothing here contacts Discord or runs an exporter."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.discord_json import DCE_FORMAT, LocalJsonInbox, file_hash
from cedh_brain.pulse.grants import GrantStore, authorize_records

AS_OF = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
NOW = int(AS_OF.timestamp())
VALID_FROM = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
EXPIRES = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)
WINDOW_START = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
WINDOW_END = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)


def iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def dce_message(
    message_id: str,
    content: str,
    *,
    sent_at: datetime,
    edited_at: datetime | None = None,
    reply_to: str | None = None,
    reply_channel: str | None = None,
    author_name: str = "invented-pilot",
) -> dict:
    payload = {
        "id": message_id,
        "type": "Default",
        "timestamp": iso(sent_at),
        "timestampEdited": None if edited_at is None else iso(edited_at),
        "callEndedTimestamp": None,
        "isPinned": False,
        "content": content,
        "author": {
            "id": "author-hidden",
            "name": author_name,
            "discriminator": "0000",
            "nickname": author_name,
            "color": None,
            "isBot": False,
            "roles": [],
            "avatarUrl": "https://cdn.example.test/avatar.png",
        },
        "attachments": [{"id": "att-1", "url": "https://cdn.example.test/file.png", "fileName": "secret.png", "fileSizeBytes": 12}],
        "embeds": [],
        "stickers": [],
        "reactions": [],
        "mentions": [],
        "inlineEmojis": [],
    }
    if reply_to:
        payload["reference"] = {
            "type": "Default",
            "messageId": reply_to,
            "channelId": reply_channel,
            "guildId": "S1",
        }
    return payload


def dce_export(
    *,
    guild_id: str = "S1",
    channel_id: str = "C1",
    channel_type: str = "GuildTextChat",
    category_id: str | None = "CAT1",
    messages: list[dict] | None = None,
    exported_at: datetime | None = None,
    extra: dict | None = None,
) -> dict:
    rows = list(messages or [])
    payload = {
        "guild": {"id": guild_id, "name": "Invented Guild", "iconUrl": None},
        "channel": {
            "id": channel_id,
            "type": channel_type,
            "categoryId": category_id,
            "category": "invented-parent",
            "name": "brew",
            "topic": None,
        },
        "dateRange": {"after": None, "before": None},
        "exportedAt": iso(exported_at or AS_OF),
        "messages": rows,
        "messageCount": len(rows),
    }
    if extra:
        payload.update(extra)
    return payload


def write_delivery(
    folder: Path,
    payload: dict,
    *,
    scope_id: str,
    interval_start: datetime = WINDOW_START,
    interval_end: datetime = WINDOW_END,
    snapshot_at: datetime | None = None,
    complete: bool = True,
    name: str = "run-1",
    errors: list[str] | None = None,
    format_name: str = DCE_FORMAT,
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    sidecar = {
        "scope_id": scope_id,
        "interval_start": iso(interval_start),
        "interval_end": iso(interval_end),
        "snapshot_at": iso(snapshot_at or AS_OF),
        "format": format_name,
        "content_hash": file_hash(path),
        "complete": complete,
        "errors": errors or [],
    }
    path.with_name(path.stem + ".delivery.json").write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
    return path


def grant_row(
    scope_id: str = "s1-c1",
    *,
    guild_id: str = "S1",
    channel_id: str = "C1",
    thread_id: str | None = None,
    parent_channel_id: str | None = None,
    provenance_kind: str = "bot_installation",
    access_ref: str | None = "access-s1",
    use_ref: str | None = "use-s1",
    outbound_ref: str | None = None,
    enabled: bool = True,
    expires_at: datetime = EXPIRES,
    last_verified: datetime | None = AS_OF,
    target_kind: str | None = None,
    commander_hints: tuple[str, ...] = ("Kinnan, Bonder Prodigy",),
) -> dict:
    return {
        "scope_id": scope_id,
        "guild_id": guild_id,
        "channel_id": channel_id,
        "thread_id": thread_id,
        "parent_channel_id": parent_channel_id,
        "commander_hints": list(commander_hints),
        "enabled": enabled,
        "access_ref": access_ref,
        "use_ref": use_ref,
        "outbound_ref": outbound_ref,
        "audience": "owner",
        "valid_from": VALID_FROM,
        "expires_at": expires_at,
        "retention_limit": timedelta(days=7),
        "last_verified": last_verified,
        "provenance_kind": provenance_kind,
        "target_kind": target_kind,
    }


def open_stack(tmp_path: Path, *, clock: FakeClock | None = None) -> tuple[LocalJsonInbox, Corpus, GrantStore, FakeClock]:
    fake = clock or FakeClock(NOW)
    corpus = Corpus(tmp_path / "pulse.duckdb")
    grants = GrantStore(tmp_path / "grants.sqlite")
    inbox_dir = tmp_path / "inbox"
    inbox_dir.mkdir()
    worker = LocalJsonInbox(tmp_path / "restricted", inbox_dir, corpus, grants, clock=fake)
    return worker, corpus, grants, fake


def authorize_scope(grants: GrantStore, row: dict, *, hosted: bool = False) -> None:
    access_id = row["access_ref"] or f"access-{row['scope_id']}"
    use_id = row["use_ref"] or f"use-{row['scope_id']}"
    outbound_id = row.get("outbound_ref")
    authorize_records(
        grants,
        access_id=access_id,
        use_id=use_id,
        outbound_id=outbound_id,
        provenance=row.get("provenance_kind") or "bot_installation",
        hosted=hosted,
    )
    stored = dict(row)
    stored["access_ref"] = access_id
    stored["use_ref"] = use_id
    grants.put_grant(stored)


def default_messages() -> list[dict]:
    return [
        dce_message("M1", "Kinnan list A: cut Thran Dynamo for Basalt Monolith.", sent_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC)),
        dce_message("M2", "Kinnan list A repeats the Basalt Monolith swap.", sent_at=datetime(2026, 12, 18, 12, 4, tzinfo=UTC)),
        dce_message("M3", "Watching the same Kinnan Basalt line.", sent_at=datetime(2026, 12, 18, 12, 8, tzinfo=UTC)),
    ]
