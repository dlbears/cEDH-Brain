"""PR 8: 48-hour catch-up, digests, alerts, cooldowns, DST, budget and model failure."""
from __future__ import annotations

from cedh_brain.pulse.budget import DispatchBudget, DispatchLog, dispatch_hosted
from cedh_brain.pulse.clock import FakeClock, et_instant
from cedh_brain.pulse.delivery import COOLDOWN_SECONDS, Delivery, Lead
from cedh_brain.pulse.effective import apply_effective_dates
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.schedule import BATCH_SECONDS
from cedh_brain.pulse.scheduler import PulseScheduler
from cedh_brain.pulse.settings import load_settings, save_settings
from tests.pulse_support import FakeTopDeck, topdeck_event, topdeck_standing

NOW = 1_800_000_000
DAY = 86_400
KINNAN = "Kinnan, Bonder Prodigy"


def worker_for(tmp_path, clock, api):
    topdeck = TopDeckAdapter("test-key", api, clock, min_players=2)
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=topdeck)
    save_settings(worker.store, load_settings(worker.store).__class__(enabled=True, notifications=True))
    worker.store.set_enabled(True)
    return worker


def sample_leads(now):
    return [
        Lead(KINNAN, "ban-griselbrand", "warned", "ban", "Commander legality change", discovered_at=now, legality=True),
        Lead(KINNAN, "basalt-line", "broken", "broken_line", "Basalt line broken", discovered_at=now),
        Lead(KINNAN, "one-away", "open", "one_away", "Playable one-away combo", discovered_at=now),
        Lead(KINNAN, "rok-tahk", "rising", "recurring", "Rok-Tahk recurring change", discovered_at=now, cards=("Rok-Tahk, Budding Scientist",)),
        Lead(KINNAN, "stale-topic", "open", "recurring", "Stale lead", discovered_at=now, stale=True),
    ]


def test_sleep_across_three_deadlines_runs_one_catch_up_and_one_digest(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    scheduler = PulseScheduler(worker, clock=clock, leads=lambda: sample_leads(clock.now()))
    first = scheduler.tick()
    assert first.ran is True
    clock.advance(3 * BATCH_SECONDS)
    wake = scheduler.wake()
    assert wake.ran is True
    assert wake.catch_up is True
    assert wake.missed_deadlines >= 3
    assert wake.digest is not None
    assert worker.store.next_due() == int(worker.store.get_meta("last_batch_started_at")) + BATCH_SECONDS
    idle = scheduler.tick()
    assert idle.ran is False
    digest_rows = worker.store.db.execute("SELECT count(*) FROM digest").fetchone()[0]
    assert digest_rows == 2  # first enable batch and one catch-up
    notes = scheduler.delivery.notifications()
    keys = [(row["commander_key"], row["topic"], row["state"], row["created_at"]) for row in notes]
    assert len(keys) == len(set(keys))
    worker.close()


def test_empty_digest_and_intermediate_catch_up_are_suppressed(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    delivery = Delivery(worker.store)
    assert delivery.issue_digest([], now=NOW, batch_started_at=NOW, notifications=True) is None
    assert delivery.issue_digest(sample_leads(NOW), now=NOW, batch_started_at=NOW, notifications=True, intermediate=True) is None
    worker.close()


def test_inbox_works_when_notifications_are_disabled(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    save_settings(worker.store, load_settings(worker.store).__class__(enabled=True, notifications=False))
    scheduler = PulseScheduler(worker, clock=clock, leads=lambda: sample_leads(clock.now()))
    result = scheduler.tick()
    assert result.digest is not None
    assert scheduler.delivery.inbox()
    assert scheduler.delivery.notifications() == []
    worker.close()


def test_alert_cooldown_corrections_legality_and_deck_version(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    delivery = Delivery(worker.store)
    lead = Lead(KINNAN, "rok-tahk", "rising", "recurring", "Rok-Tahk rising", cards=("Rok-Tahk, Budding Scientist",))
    assert delivery._maybe_alert(lead, NOW, notifications=True, deck_cards=None) is True
    assert delivery._maybe_alert(lead, NOW + DAY, notifications=True, deck_cards=None) is False
    v8 = {KINNAN: {"Rok-Tahk, Budding Scientist", "Sol Ring"}}
    assert delivery._maybe_alert(lead, NOW + COOLDOWN_SECONDS + 1, notifications=True, deck_cards=v8) is False
    correction = Lead(KINNAN, "rok-tahk", "rising", "recurring", "corrected", correction=True)
    assert delivery._maybe_alert(correction, NOW + DAY + 10, notifications=True, deck_cards=None) is True
    legality = Lead(KINNAN, "ban", "effective", "ban", "Ban now effective", legality=True)
    assert delivery._maybe_alert(legality, NOW + DAY + 20, notifications=True, deck_cards=None) is True
    stale = Lead(KINNAN, "old", "open", "recurring", "stale", stale=True)
    assert delivery._maybe_alert(stale, NOW + DAY + 30, notifications=True, deck_cards=None) is False
    contradicted = Lead(KINNAN, "rok-tahk", "rising", "recurring", "nope", contradicted=True)
    delivery.recompute([contradicted], now=NOW + DAY + 40, notifications=True)
    assert all(item["topic"] != "rok-tahk" or item["withdrawn"] for item in delivery.inbox(include_withdrawn=True) if item["kind"] == "alert")
    worker.close()


def test_daylight_saving_keeps_forty_eight_elapsed_hours(tmp_path):
    start = et_instant(2026, 3, 7, 12)
    clock = FakeClock(start)
    api = FakeTopDeck([topdeck_event("open-1", start=start - DAY)])
    worker = worker_for(tmp_path, clock, api)
    scheduler = PulseScheduler(worker, clock=clock, leads=lambda: [])
    scheduler.tick()
    due = worker.store.next_due()
    assert due == start + BATCH_SECONDS
    fall = et_instant(2026, 10, 31, 12)
    clock._now = fall
    worker.store.set_next_due(fall)
    clock.advance(BATCH_SECONDS)
    result = scheduler.tick()
    assert result.ran is True
    assert worker.store.next_due() == int(worker.store.get_meta("last_batch_started_at")) + BATCH_SECONDS
    worker.close()


def test_known_effective_dates_apply_on_wake_without_a_poll(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    future = NOW + 3600
    extra = [{"card": "Test Ban", "status": "banned", "effective_at": future, "source": "fixture"}]
    before = apply_effective_dates(worker.store, NOW, extra=extra)
    assert any(row["card"] == "Test Ban" and row["pending"] for row in before)
    clock.advance(3600)
    after = apply_effective_dates(worker.store, clock.now(), extra=extra)
    assert any(row["card"] == "Test Ban" and row["newly_applied"] for row in after)
    again = apply_effective_dates(worker.store, clock.now(), extra=extra)
    assert all(not row["newly_applied"] for row in again if row["card"] == "Test Ban")
    worker.close()


def test_corrected_finish_withdraws_the_prior_topic(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    scheduler = PulseScheduler(worker, clock=clock, leads=lambda: sample_leads(clock.now()))
    scheduler.tick()
    scheduler.delivery._record_inbox(
        "alert",
        Lead("results", "event:open-1", "open", "recurring", "finish"),
        clock.now(),
    )
    clock.advance(BATCH_SECONDS)
    api.add(
        topdeck_event(
            "open-1",
            start=NOW - DAY,
            standings=[
                topdeck_standing("e1", wins=2, cards=[("Sol Ring", 1), ("Forest", 99)]),
                topdeck_standing("e2", wins=0, cards=[("Sol Ring", 1), ("Island", 99)], commander="Thrasios, Triton Hero"),
            ],
        )
    )
    result = scheduler.tick()
    assert result.ran is True
    inbox = scheduler.delivery.inbox()
    assert any(item["kind"] == "correction" for item in inbox)
    worker.close()


def test_model_failure_keeps_deterministic_results(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)

    def boom():
        raise RuntimeError("model down")

    scheduler = PulseScheduler(worker, clock=clock, leads=lambda: sample_leads(clock.now()), model_step=boom)
    result = scheduler.tick()
    assert result.ran is True
    assert result.revision
    assert worker.store.get_meta("model_status") == "failed"
    assert worker.store.current_revision() == result.revision
    worker.close()


def test_incompatible_retention_or_missing_quota_dispatches_nothing():
    log = DispatchLog()
    calls = []

    def hosted(payload):
        calls.append(payload)
        return {"ok": True}

    assert dispatch_hosted(DispatchBudget(False, True), hosted, {"q": 1}, log) is None
    assert dispatch_hosted(DispatchBudget(True, False), hosted, {"q": 1}, log) is None
    assert dispatch_hosted(DispatchBudget(True, True, overage=True), hosted, {"q": 1}, log) is None
    assert dispatch_hosted(DispatchBudget(True, True, paid_fallback=True), hosted, {"q": 1}, log) is None
    assert calls == []
    assert log.dispatches == 0
    assert log.paid_fallback == 0
    assert dispatch_hosted(DispatchBudget(True, True), hosted, {"q": 1}, log) == {"ok": True}
    assert log.dispatches == 1
