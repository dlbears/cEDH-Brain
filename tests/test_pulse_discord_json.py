"""PR 6: authorized local DiscordChatExporter JSON gates, schema and snapshot import."""

from __future__ import annotations

import json
import os
import socket
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cedh_brain.pulse.discord_json import DiscordJsonError, parse_dce_export
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider, default_fake_responder
from cedh_brain.pulse.grants import GrantError, GrantStore
from cedh_brain.pulse.retrieval import search
from tests.discord_json_support import (
    AS_OF,
    authorize_scope,
    dce_export,
    dce_message,
    default_messages,
    grant_row,
    open_stack,
    write_delivery,
)
from tests.pulse_support import owner_scope

ROOT = Path(__file__).resolve().parents[1]


def _import_default(tmp_path, **grant_overrides):
    worker, corpus, grants, clock = open_stack(tmp_path)
    row = grant_row(**grant_overrides)
    authorize_scope(grants, row, hosted=bool(row.get("outbound_ref")))
    worker.sync_grants()
    path = write_delivery(tmp_path / "files", dce_export(messages=default_messages()), scope_id=row["scope_id"])
    outcome = worker.import_path(path)
    return worker, corpus, grants, clock, path, outcome


def test_import_opens_no_discord_connection_and_invokes_no_exporter(tmp_path, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("network or exporter invoked")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "call", boom)
    monkeypatch.setattr(os, "system", boom)

    worker, corpus, grants, _clock, _path, outcome = _import_default(tmp_path)
    assert outcome.status == "imported"
    assert outcome.inserted == 3
    source = (ROOT / "src" / "cedh_brain" / "pulse" / "discord_json.py").read_text(encoding="utf-8")
    grants_source = (ROOT / "src" / "cedh_brain" / "pulse" / "grants.py").read_text(encoding="utf-8")
    for text in (source, grants_source):
        assert "discord.com" not in text
        assert "DiscordChatExporter.Cli" not in text
        assert "subprocess" not in text
    worker.close()
    grants.close()
    corpus.close()


def test_rejects_unverifiable_provenance_and_self_declared_file_metadata(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    row = grant_row(provenance_kind="unverifiable", last_verified=None)
    grants.put_grant(row)
    payload = dce_export(messages=default_messages(), extra={"authorized": True, "provenance": "bot_installation"})
    path = write_delivery(tmp_path / "files", payload, scope_id=row["scope_id"])
    outcome = worker.import_path(path)
    assert outcome.status == "rejected"
    assert "unverifiable provenance" in (outcome.reason or "")
    assert corpus.messages() == []
    worker.close()
    grants.close()
    corpus.close()


def test_rejects_missing_and_expired_grants(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    path = write_delivery(tmp_path / "files", dce_export(messages=default_messages()), scope_id="missing")
    missing = worker.import_path(path)
    assert missing.status == "rejected"
    assert "missing grant" in (missing.reason or "")

    row = grant_row(scope_id="s-expired", expires_at=datetime(2026, 12, 10, tzinfo=UTC))
    authorize_scope(grants, row)
    expired_path = write_delivery(tmp_path / "expired", dce_export(messages=default_messages()), scope_id="s-expired")
    expired = worker.import_path(expired_path)
    assert expired.status == "rejected"
    assert "expired grant" in (expired.reason or "")
    assert corpus.messages() == []
    worker.close()
    grants.close()
    corpus.close()


def test_rejects_categories_wrong_parents_unlisted_threads_and_truncated_input(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    channel = grant_row()
    thread = grant_row(
        "s1-t1",
        channel_id="C1",
        thread_id="T1",
        parent_channel_id="C1",
        access_ref="access-t1",
        use_ref="use-t1",
    )
    authorize_scope(grants, channel)
    authorize_scope(grants, thread)
    worker.sync_grants()

    category = write_delivery(
        tmp_path / "category",
        dce_export(channel_id="CAT1", channel_type="GuildCategory", messages=default_messages()),
        scope_id="s1-c1",
    )
    assert worker.import_path(category).reason == "categories are not imported"

    wrong_parent = write_delivery(
        tmp_path / "thread",
        dce_export(
            channel_id="T1",
            channel_type="GuildPublicThread",
            category_id="C-other",
            messages=default_messages(),
        ),
        scope_id="s1-t1",
    )
    assert worker.import_path(wrong_parent).reason == "wrong parent"

    unlisted = write_delivery(
        tmp_path / "unlisted",
        dce_export(
            channel_id="T-unlisted",
            channel_type="GuildPublicThread",
            category_id="C1",
            messages=default_messages(),
        ),
        scope_id="s1-c1",
    )
    assert worker.import_path(unlisted).reason == "unlisted thread"

    truncated = tmp_path / "truncated.json"
    truncated.write_text('{"guild": {"id": "S1"}, "messages": [', encoding="utf-8")
    sidecar = {
        "scope_id": "s1-c1",
        "interval_start": "2026-12-18T00:00:00Z",
        "interval_end": "2026-12-20T00:00:00Z",
        "snapshot_at": "2026-12-20T18:00:00Z",
        "format": "discordchatexporter-json-2.48",
        "content_hash": "",
        "complete": True,
    }
    truncated.with_name("truncated.delivery.json").write_text(json.dumps(sidecar), encoding="utf-8")
    outcome = worker.import_path(truncated)
    assert outcome.status == "rejected"
    assert outcome.reason == "truncated input"

    mismatch = dce_export(messages=default_messages())
    mismatch["messageCount"] = 99
    bad_count = write_delivery(tmp_path / "count", mismatch, scope_id="s1-c1")
    assert worker.import_path(bad_count).reason == "truncated input"
    assert corpus.messages() == []
    worker.close()
    grants.close()
    corpus.close()


def test_new_eligible_community_imports_without_a_code_change(tmp_path):
    worker, corpus, grants, _clock, _path, first = _import_default(tmp_path)
    assert first.status == "imported"
    new_row = grant_row(
        "s4-c9",
        guild_id="S4",
        channel_id="C9",
        access_ref="access-s4",
        use_ref="use-s4",
        commander_hints=("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"),
    )
    authorize_scope(grants, new_row)
    path = write_delivery(
        tmp_path / "s4",
        dce_export(
            guild_id="S4",
            channel_id="C9",
            messages=[
                dce_message(
                    "S4M1",
                    "RogSi list keeps City of Brass.",
                    sent_at=datetime(2026, 12, 18, 13, 0, tzinfo=UTC),
                )
            ],
        ),
        scope_id="s4-c9",
    )
    outcome = worker.import_path(path)
    assert outcome.status == "imported"
    assert outcome.inserted == 1
    assert {message.scope_id for message in corpus.messages()} == {"s1-c1", "s4-c9"}
    worker.close()
    grants.close()
    corpus.close()


def test_overlapping_and_reordered_files_do_not_duplicate_or_regress(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    row = grant_row()
    authorize_scope(grants, row)
    worker.sync_grants()
    first_messages = default_messages()[:2]
    second_messages = default_messages()[1:]
    newer = write_delivery(
        tmp_path / "newer",
        dce_export(messages=second_messages, exported_at=AS_OF + timedelta(hours=2)),
        scope_id="s1-c1",
        snapshot_at=AS_OF + timedelta(hours=2),
        name="later",
    )
    older = write_delivery(
        tmp_path / "older",
        dce_export(messages=first_messages, exported_at=AS_OF),
        scope_id="s1-c1",
        snapshot_at=AS_OF,
        name="earlier",
    )
    later_outcome = worker.import_path(newer)
    earlier_outcome = worker.import_path(older)
    assert later_outcome.status == "imported"
    assert earlier_outcome.status == "imported"
    ids = {message.message_id for message in corpus.messages()}
    assert ids == {"M2", "M3"}
    replay = worker.import_path(newer)
    assert replay.status == "unchanged"
    assert len(corpus.messages()) == 2
    worker.close()
    grants.close()
    corpus.close()


def test_same_name_edits_are_reconciled_from_content_hash(tmp_path):
    worker, corpus, grants, _clock, path, first = _import_default(tmp_path)
    assert first.inserted == 3
    edited = default_messages()
    edited[0] = dce_message(
        "M1",
        "Kinnan list A: keep Thran Dynamo and skip Basalt Monolith.",
        sent_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        edited_at=datetime(2026, 12, 19, 9, 0, tzinfo=UTC),
    )
    write_delivery(
        path.parent,
        dce_export(messages=edited, exported_at=AS_OF + timedelta(hours=1)),
        scope_id="s1-c1",
        snapshot_at=AS_OF + timedelta(hours=1),
        name=path.stem,
    )
    outcome = worker.import_path(path)
    assert outcome.status == "imported"
    assert outcome.updated == 1
    message = corpus.get_message("s1-c1", "C1", "M1")
    assert message is not None
    assert "skip Basalt Monolith" in message.body
    assert message.revision == 2
    worker.close()
    grants.close()
    corpus.close()


def test_omitted_messages_are_withheld_only_for_complete_overlapping_snapshots(tmp_path):
    worker, corpus, grants, _clock, path, first = _import_default(tmp_path)
    assert first.inserted == 3
    remaining = [default_messages()[0], default_messages()[2]]
    overlap = write_delivery(
        tmp_path / "overlap",
        dce_export(messages=remaining, exported_at=AS_OF + timedelta(hours=3)),
        scope_id="s1-c1",
        snapshot_at=AS_OF + timedelta(hours=3),
        name="overlap",
    )
    outcome = worker.import_path(overlap)
    assert outcome.status == "imported"
    assert outcome.omitted == 1
    assert corpus.get_message("s1-c1", "C1", "M2").withdrawn is True
    live = {message.message_id for message in corpus.messages()}
    assert live == {"M1", "M3"}

    later_window = write_delivery(
        tmp_path / "later-window",
        dce_export(
            messages=[
                dce_message("M9", "Later Kinnan note about Basalt Monolith.", sent_at=datetime(2026, 12, 21, 12, 0, tzinfo=UTC))
            ]
        ),
        scope_id="s1-c1",
        interval_start=datetime(2026, 12, 21, 0, 0, tzinfo=UTC),
        interval_end=datetime(2026, 12, 22, 0, 0, tzinfo=UTC),
        snapshot_at=AS_OF + timedelta(days=1),
        name="next",
    )
    follow = worker.import_path(later_window)
    assert follow.status == "imported"
    assert corpus.get_message("s1-c1", "C1", "M1").withdrawn is False
    worker.close()
    grants.close()
    corpus.close()


def test_partial_or_missing_files_never_mass_delete(tmp_path):
    worker, corpus, grants, _clock, _path, first = _import_default(tmp_path)
    assert len(corpus.messages()) == 3
    partial = write_delivery(
        tmp_path / "partial",
        dce_export(messages=default_messages()[:1]),
        scope_id="s1-c1",
        complete=False,
        name="partial",
        snapshot_at=AS_OF + timedelta(hours=4),
    )
    outcome = worker.import_path(partial)
    assert outcome.status == "rejected"
    assert {message.message_id for message in corpus.messages()} == {"M1", "M2", "M3"}
    worker.close()
    grants.close()
    corpus.close()


def test_late_expiry_skips_messages_past_retention(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    row = grant_row()
    authorize_scope(grants, row)
    worker.sync_grants()
    clock.advance(6 * 24 * 3600)
    path = write_delivery(
        tmp_path / "late",
        dce_export(messages=default_messages()),
        scope_id="s1-c1",
        snapshot_at=datetime.fromtimestamp(clock.now(), UTC),
    )
    outcome = worker.import_path(path)
    assert outcome.status == "imported"
    assert outcome.skipped_expired == 3
    assert corpus.messages() == []
    worker.close()
    grants.close()
    corpus.close()


def test_symlink_and_incomplete_writes_are_rejected(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    row = grant_row()
    authorize_scope(grants, row)
    real = write_delivery(tmp_path / "real", dce_export(messages=default_messages()), scope_id="s1-c1")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    sidecar = json.loads(real.with_name("run-1.delivery.json").read_text(encoding="utf-8"))
    link.with_name("link.delivery.json").write_text(json.dumps(sidecar), encoding="utf-8")
    assert worker.import_path(link).reason == "symlinks are not imported"
    partial = tmp_path / "writing.json.partial"
    partial.write_text("{}", encoding="utf-8")
    assert worker.import_path(partial).status == "rejected"
    worker.close()
    grants.close()
    corpus.close()


def test_blank_content_and_unrecognized_schema_are_rejected(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    row = grant_row()
    authorize_scope(grants, row)
    blank = write_delivery(
        tmp_path / "blank",
        dce_export(messages=[dce_message("M1", "   ", sent_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC))]),
        scope_id="s1-c1",
    )
    assert worker.import_path(blank).reason == "blank content"
    weird = dce_export(messages=default_messages())
    weird["schemaVersion"] = 3
    path = write_delivery(tmp_path / "schema", weird, scope_id="s1-c1")
    assert worker.import_path(path).reason == "unrecognized schema"
    with pytest.raises(DiscordJsonError):
        parse_dce_export(b'{"guild":{}}')
    worker.close()
    grants.close()
    corpus.close()


def test_parent_channel_grant_does_not_admit_its_thread(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    authorize_scope(grants, grant_row())
    path = write_delivery(
        tmp_path / "thread-file",
        dce_export(channel_id="T1", channel_type="GuildPublicThread", category_id="C1", messages=default_messages()),
        scope_id="s1-c1",
    )
    outcome = worker.import_path(path)
    assert outcome.status == "rejected"
    assert outcome.reason == "unlisted thread"
    worker.close()
    grants.close()
    corpus.close()


def test_minimized_rows_drop_authors_attachments_and_links(tmp_path):
    worker, corpus, grants, _clock = open_stack(tmp_path)
    authorize_scope(grants, grant_row())
    worker.sync_grants()
    path = write_delivery(
        tmp_path / "mini",
        dce_export(
            messages=[
                dce_message(
                    "M1",
                    "Kinnan list A mentions Basalt Monolith https://example.test/secret",
                    sent_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
                    author_name="should-not-persist",
                )
            ]
        ),
        scope_id="s1-c1",
    )
    assert worker.import_path(path).status == "imported"
    message = corpus.get_message("s1-c1", "C1", "M1")
    assert message is not None
    assert "https://" not in message.body
    assert "should-not-persist" not in message.body
    author = corpus.con.execute("SELECT author_ref FROM message_context WHERE message_id = 'M1'").fetchone()
    assert author[0] is None
    worker.close()
    grants.close()
    corpus.close()


def test_no_stale_indexes_after_import_edit_and_omission(tmp_path):
    worker, corpus, grants, _clock, path, first = _import_default(tmp_path)
    assert corpus.fts_is_fresh()
    hits = search(corpus, "Basalt Monolith", owner_scope(as_of=AS_OF, requested_scopes=("s1-c1",)))
    assert hits.hits
    edited = default_messages()
    edited[0] = dce_message(
        "M1",
        "Kinnan list A now mentions zircon instead.",
        sent_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        edited_at=datetime(2026, 12, 19, 8, 0, tzinfo=UTC),
    )
    write_delivery(path.parent, dce_export(messages=edited), scope_id="s1-c1", snapshot_at=AS_OF + timedelta(hours=1), name=path.stem)
    worker.import_path(path)
    assert corpus.fts_is_fresh()
    docs = " ".join(row[0] for row in corpus.con.execute("SELECT body FROM chunk_fts_s1_c1").fetchall())
    assert "zircon" in docs
    overlap = write_delivery(
        tmp_path / "omit",
        dce_export(messages=edited[1:]),
        scope_id="s1-c1",
        snapshot_at=AS_OF + timedelta(hours=2),
        name="omit",
    )
    worker.import_path(overlap)
    assert corpus.fts_is_fresh()
    rebuilt = " ".join(row[0] for row in corpus.con.execute("SELECT body FROM chunk_fts_s1_c1").fetchall())
    assert "zircon" not in rebuilt
    worker.close()
    grants.close()
    corpus.close()


def test_unauthorized_hosted_sends_are_blocked(tmp_path):
    worker, corpus, grants, _clock, _path, outcome = _import_default(tmp_path)
    assert outcome.status == "imported"
    provider = FakeGrokProvider(default_fake_responder)
    extractor = Extractor(corpus, provider)
    calls = worker.dispatch_hosted(extractor, as_of=AS_OF)
    assert calls == 0
    assert provider.calls == 0
    worker.close()
    grants.close()
    corpus.close()


def test_older_file_cannot_resurrect_an_omitted_message(tmp_path):
    worker, corpus, grants, _clock, path, first = _import_default(tmp_path)
    remaining = [default_messages()[0], default_messages()[2]]
    newer = write_delivery(
        tmp_path / "omit",
        dce_export(messages=remaining),
        scope_id="s1-c1",
        snapshot_at=AS_OF + timedelta(hours=5),
        name="omit",
    )
    worker.import_path(newer)
    assert corpus.get_message("s1-c1", "C1", "M2").withdrawn is True
    replay = worker.import_path(path)
    assert replay.status in {"imported", "unchanged"}
    assert corpus.get_message("s1-c1", "C1", "M2").withdrawn is True
    worker.close()
    grants.close()
    corpus.close()


def test_grant_store_rejects_wildcards_and_category_targets(tmp_path):
    store = GrantStore(tmp_path / "grants.sqlite")
    with pytest.raises(GrantError):
        store.put_grant(grant_row(guild_id="*"))
    with pytest.raises(GrantError):
        store.put_grant(grant_row(target_kind="category"))
    store.close()
