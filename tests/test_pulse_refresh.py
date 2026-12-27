"""PR 2 acceptance: 48-hour refresh with the UI closed, catch-up, and failure isolation."""

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.hooks import clear_profile_hooks, register_profile_hook
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.schedule import BATCH_SECONDS, HOUR_SECONDS
from tests.pulse_support import FakeTopDeck, topdeck_event

NOW = 1_800_000_000
DAY = 86_400


def worker_for(tmp_path, clock, topdeck_api, *, key="test-key", interrupt=False):
    topdeck = TopDeckAdapter(key, topdeck_api, clock, min_players=2)
    return RefreshWorker(tmp_path, clock=clock, topdeck=topdeck, interrupt_publish=interrupt)


def test_ui_closed_ticks_do_not_check_feeds_before_48_hours_then_run_one_batch(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("open-1", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    first = worker.enable()
    assert first.ran is True
    first_calls = len(api.calls)
    assert first_calls >= 1
    for hour in range(1, 48):
        clock.advance(HOUR_SECONDS)
        result = worker.tick()
        assert result.ran is False
        assert result.reason == "not_due"
        assert result.feed_checks == 0
        assert len(api.calls) == first_calls
    clock.advance(HOUR_SECONDS)
    due = worker.tick()
    assert due.ran is True
    assert due.reason == "batch"
    assert len(api.calls) > first_calls
    after_due = len(api.calls)
    clock.advance(HOUR_SECONDS)
    idle = worker.tick()
    assert idle.ran is False
    assert len(api.calls) == after_due
    worker.close()


def test_delayed_event_is_found_after_its_start_leaves_the_latest_fourteen_days(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("recent", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    worker.enable()
    assert "delayed" not in worker.store.read_events()
    clock.advance(BATCH_SECONDS)
    api.add(topdeck_event("delayed", start=NOW - 20 * DAY, name="Delayed close cEDH"))
    result = worker.tick()
    assert result.ran is True
    events = worker.store.read_events()
    assert "delayed" in events
    assert events["delayed"].started_at == NOW - 20 * DAY
    worker.close()


def test_multi_cycle_outage_beyond_fourteen_days_catches_up_in_one_batch(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("day-0", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    worker.enable()
    first_calls = len(api.calls)
    clock.advance(20 * DAY)
    api.add(topdeck_event("during-outage", start=NOW + 10 * DAY))
    result = worker.tick()
    assert result.ran is True
    assert result.reason == "batch"
    assert len(api.calls) > first_calls
    events = worker.store.read_events()
    assert "during-outage" in events
    idle = worker.tick()
    assert idle.ran is False
    worker.close()


def test_no_credential_mode_makes_no_feed_calls_and_marks_results_stale(tmp_path):
    clock = FakeClock(NOW)

    def unreachable(url, headers, body=None):
        raise AssertionError("no-credential mode must not contact a feed")

    topdeck = TopDeckAdapter(None, unreachable, clock, min_players=2)
    edh = EdhTop16Adapter(None, unreachable, min_players=2)
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=topdeck, edhtop16=edh)
    result = worker.enable()
    assert result.ran is True
    assert result.results_status == "stale"
    assert worker.results_status() == "stale"
    clock.advance(BATCH_SECONDS)
    again = worker.tick()
    assert again.ran is True
    assert again.results_status == "stale"
    worker.close()


def test_unavailable_key_preserves_the_previous_revision(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("kept", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api)
    first = worker.enable()
    previous = first.revision
    assert previous
    worker.topdeck.api_key = None
    clock.advance(BATCH_SECONDS)
    api.add(topdeck_event("new", start=clock.now() - DAY))
    result = worker.tick()
    assert result.revision == previous
    assert worker.store.current_revision() == previous
    assert "kept" in worker.store.read_events()
    assert "new" not in worker.store.read_events()
    worker.close()


def test_profile_hook_runs_after_a_successful_publish(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("hooked", start=NOW - DAY)])
    seen = []
    clear_profile_hooks()
    register_profile_hook(lambda event: seen.append(event))
    worker = worker_for(tmp_path, clock, api)
    result = worker.enable()
    assert seen
    assert seen[0].revision == result.revision
    assert "hooked" in seen[0].changed_tids
    worker.close()
    clear_profile_hooks()


def test_secrets_are_not_written_to_status(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("secret", start=NOW - DAY)])
    worker = worker_for(tmp_path, clock, api, key="super-secret-key")
    worker.enable()
    dumped = str(worker.status())
    assert "super-secret-key" not in dumped
    worker.close()
