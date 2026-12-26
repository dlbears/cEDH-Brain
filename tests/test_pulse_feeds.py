"""Feed adapters: 429 deferral, invalid persisted queries, filters and Retry-After."""

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.retry import retry_after_seconds
from cedh_brain.pulse.schedule import BATCH_SECONDS
from tests.pulse_support import FakeEdhTop16, FakeTopDeck, edh_payload, topdeck_event

NOW = 1_800_000_000
DAY = 86_400


def test_retry_after_is_honored_past_the_shared_300_second_clamp():
    assert retry_after_seconds({"Retry-After": "90000"}, NOW, 13) == 90000


def test_a_429_defers_the_source_and_keeps_the_previous_revision(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("held", start=NOW - DAY)])
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=TopDeckAdapter("k", api, clock, min_players=2))
    first = worker.enable()
    previous = first.revision
    api.status = 429
    api.retry_after = 200_000
    clock.advance(BATCH_SECONDS)
    deferred = worker.tick()
    assert deferred.revision == previous
    assert worker.store.current_revision() == previous
    health = worker.store.source("topdeck")
    assert health.status == "deferred"
    assert health.due == clock.now() + 200_000
    calls_after_429 = len(api.calls)
    clock.advance(BATCH_SECONDS)
    later = worker.tick()
    assert later.ran is True
    assert len(api.calls) == calls_after_429
    assert worker.store.current_revision() == previous
    worker.close()


def test_an_invalid_persisted_query_preserves_the_previous_revision(tmp_path):
    clock = FakeClock(NOW)
    topdeck = FakeTopDeck([topdeck_event("held", start=NOW - DAY)])
    edh = FakeEdhTop16({"held": edh_payload("held", start=NOW - DAY)})
    worker = RefreshWorker(
        tmp_path,
        clock=clock,
        topdeck=TopDeckAdapter("k", topdeck, clock, min_players=2),
        edhtop16=EdhTop16Adapter("token", edh, min_players=2),
    )
    first = worker.enable()
    previous = first.revision
    worker.topdeck.api_key = None
    edh.invalid_query = True
    clock.advance(BATCH_SECONDS)
    result = worker.tick()
    assert result.revision == previous
    assert worker.store.current_revision() == previous
    assert worker.store.source("edhtop16").disabled is True
    worker.close()


def test_leagues_team_and_casual_events_are_excluded(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck(
        [
            topdeck_event("keep", start=NOW - DAY),
            topdeck_event("league", start=NOW - DAY, league=True),
            topdeck_event("team", start=NOW - DAY, team=True),
            topdeck_event("casual", start=NOW - DAY, name="Friday casual EDH", fmt="Casual EDH"),
        ]
    )
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=TopDeckAdapter("k", api, clock, min_players=2))
    worker.enable()
    events = worker.store.read_events()
    assert "keep" in events
    assert "league" not in events
    assert "team" not in events
    assert "casual" not in events
    worker.close()


def test_search_requests_are_at_least_thirteen_seconds_apart(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("pace", start=NOW - DAY)])
    adapter = TopDeckAdapter("k", api, clock, min_players=2)
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=adapter)
    worker.enable()
    assert clock.sleeps
    assert all(wait >= 13 for wait in clock.sleeps)
    worker.close()
