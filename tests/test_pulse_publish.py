"""Atomic publish: an interrupted swap keeps the previous revision."""

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.hooks import clear_profile_hooks, register_profile_hook
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.schedule import BATCH_SECONDS
from tests.pulse_support import FakeTopDeck, topdeck_event

NOW = 1_800_000_000
DAY = 86_400


def test_an_interrupted_publish_preserves_the_previous_revision(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("held", start=NOW - DAY)])
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=TopDeckAdapter("k", api, clock, min_players=2))
    first = worker.enable()
    previous = first.revision
    assert previous
    api.add(topdeck_event("newer", start=NOW + DAY))
    worker.interrupt_publish = True
    clock.advance(BATCH_SECONDS)
    seen = []
    clear_profile_hooks()
    register_profile_hook(lambda event: seen.append(event.revision))
    result = worker.tick()
    assert result.reason == "publish_interrupted"
    assert result.revision == previous
    assert worker.store.current_revision() == previous
    assert "held" in worker.store.read_events()
    assert "newer" not in worker.store.read_events()
    assert seen == []
    leftovers = list((tmp_path / "pulse" / "staging").glob("*"))
    assert leftovers == []
    worker.close()
    clear_profile_hooks()


def test_pulse_does_not_write_the_committed_tournament_database(tmp_path):
    clock = FakeClock(NOW)
    api = FakeTopDeck([topdeck_event("local", start=NOW - DAY)])
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=TopDeckAdapter("k", api, clock, min_players=2))
    worker.enable()
    assert (tmp_path / "pulse" / "pulse.sqlite").is_file()
    assert not (tmp_path / "tournaments.duckdb").exists()
    worker.close()
