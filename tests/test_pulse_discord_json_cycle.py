"""PR 6: 48-hour inbox cycle, missing delivery, expiry and revocation across restart."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.discord_json import LocalJsonInbox
from cedh_brain.pulse.grants import GrantStore
from cedh_brain.pulse.retrieval import search
from cedh_brain.pulse.schedule import BATCH_SECONDS, HOUR_SECONDS
from tests.discord_json_support import (
    AS_OF,
    NOW,
    authorize_scope,
    dce_export,
    default_messages,
    grant_row,
    open_stack,
    write_delivery,
)
from tests.pulse_support import owner_scope


def _seed_inbox(tmp_path: Path, worker: LocalJsonInbox, grants: GrantStore) -> Path:
    row = grant_row()
    authorize_scope(grants, row)
    worker.sync_grants()
    folder = worker.inbox / "exports" / "S1" / "C1" / "2026-12-18"
    return write_delivery(folder, dce_export(messages=default_messages()), scope_id="s1-c1")


def test_inbox_is_not_scanned_before_48_hours_then_one_due_batch(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    _seed_inbox(tmp_path, worker, grants)
    first = worker.enable()
    assert first.ran is True
    assert first.inbox_scans == 1
    assert len(corpus.messages()) == 3
    scans = worker.inbox_scans
    for _hour in range(1, 48):
        clock.advance(HOUR_SECONDS)
        idle = worker.tick()
        assert idle.ran is False
        assert idle.reason == "not_due"
        assert idle.inbox_scans == 0
        assert worker.inbox_scans == scans
    clock.advance(HOUR_SECONDS)
    due = worker.tick()
    assert due.ran is True
    assert due.inbox_scans == 1
    worker.close()
    grants.close()
    corpus.close()


def test_no_delivery_marks_stale_without_treating_silence_as_zero_activity(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    path = _seed_inbox(tmp_path, worker, grants)
    worker.enable()
    assert len(corpus.messages()) == 3
    path.unlink()
    path.with_name(path.stem + ".delivery.json").unlink()
    clock.advance(BATCH_SECONDS)
    due = worker.tick()
    assert due.ran is True
    assert "s1-c1" in due.stale_scopes
    assert worker.health("s1-c1")["status"] == "stale"
    assert {message.message_id for message in corpus.messages()} == {"M1", "M2", "M3"}
    worker.close()
    grants.close()
    corpus.close()


def test_revocation_survives_restart_and_blocks_reimport(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    path = _seed_inbox(tmp_path, worker, grants)
    worker.enable()
    assert search(corpus, "Basalt Monolith", owner_scope(as_of=AS_OF, requested_scopes=("s1-c1",))).hits
    withdrawn = worker.revoke("s1-c1")
    assert withdrawn == 3
    assert corpus.messages() == []
    assert search(corpus, "Basalt Monolith", owner_scope(as_of=AS_OF, requested_scopes=("s1-c1",))).hits == ()
    corpus_path = corpus.path
    grants_path = grants.path
    root = worker.root
    inbox = worker.inbox
    worker.close()
    grants.close()
    corpus.close()

    reopened_corpus = Corpus(corpus_path)
    reopened_grants = GrantStore(grants_path)
    restarted = LocalJsonInbox(root, inbox, reopened_corpus, reopened_grants, clock=clock)
    assert reopened_grants.get("s1-c1").revoked_at is not None
    assert reopened_corpus.messages() == []
    replay = restarted.import_path(path)
    assert replay.status == "rejected"
    assert reopened_corpus.messages() == []
    hits = search(reopened_corpus, "Basalt Monolith", owner_scope(as_of=AS_OF, requested_scopes=("s1-c1",)))
    assert hits.hits == ()
    restarted.close()
    reopened_grants.close()
    reopened_corpus.close()


def test_expiry_is_enforced_on_tick_without_waiting_for_the_next_inbox_scan(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    _seed_inbox(tmp_path, worker, grants)
    worker.enable()
    assert corpus.messages()
    clock.advance(BATCH_SECONDS)
    assert worker.tick().ran is True
    clock.advance(BATCH_SECONDS)
    assert worker.tick().ran is True
    scans = worker.inbox_scans
    clock.advance(19 * HOUR_SECONDS)
    idle = worker.tick()
    assert idle.ran is False
    assert idle.reason == "not_due"
    assert idle.inbox_scans == 0
    assert worker.inbox_scans == scans
    assert idle.purged >= 1
    assert corpus.messages() == []
    assert corpus.fts_is_fresh() or corpus.live_chunks() == []
    worker.close()
    grants.close()
    corpus.close()


def test_wake_purges_expired_work_before_any_due_batch(tmp_path):
    worker, corpus, grants, clock = open_stack(tmp_path)
    _seed_inbox(tmp_path, worker, grants)
    worker.enable()
    clock.advance(BATCH_SECONDS + 5 * 24 * 3600)
    result = worker.wake()
    assert result.purged >= 1
    assert corpus.messages() == []
    worker.close()
    grants.close()
    corpus.close()


def test_grant_expiry_hides_restricted_hits_after_restart(tmp_path):
    clock = FakeClock(NOW)
    worker, corpus, grants, _clock = open_stack(tmp_path, clock=clock)
    row = grant_row(expires_at=AS_OF + timedelta(hours=2))
    authorize_scope(grants, row)
    worker.sync_grants()
    folder = worker.inbox / "exports" / "S1" / "C1" / "2026-12-18"
    write_delivery(folder, dce_export(messages=default_messages()), scope_id="s1-c1")
    worker.enable()
    assert corpus.messages()
    clock.advance(3 * HOUR_SECONDS)
    worker.tick()
    assert corpus.messages() == []
    path = corpus.path
    worker.close()
    grants.close()
    corpus.close()
    reopened = Corpus(path)
    assert reopened.messages() == []
    reopened.close()
