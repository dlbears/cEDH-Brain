"""Mirrored events, late lists, corrections and equal lists at different registrations."""

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.refresh import RefreshWorker
from cedh_brain.pulse.schedule import BATCH_SECONDS
from tests.pulse_support import FakeEdhTop16, FakeTopDeck, edh_payload, topdeck_event, topdeck_standing

NOW = 1_800_000_000
DAY = 86_400


def test_a_mirrored_event_is_counted_once(tmp_path):
    clock = FakeClock(NOW)
    topdeck = FakeTopDeck(
        [
            topdeck_event(
                "shared-tid",
                start=NOW - DAY,
                standings=[
                    topdeck_standing("e1", cards=None),
                    topdeck_standing("e2", cards=None),
                ],
            )
        ]
    )
    edh = FakeEdhTop16({"shared-tid": edh_payload("shared-tid", start=NOW - DAY, topdeck_tid="shared-tid")})
    worker = RefreshWorker(
        tmp_path,
        clock=clock,
        topdeck=TopDeckAdapter("k", topdeck, clock, min_players=2),
        edhtop16=EdhTop16Adapter("token", edh, min_players=2),
    )
    worker.enable()
    events = worker.store.read_events()
    assert list(events) == ["shared-tid"]
    assert len(events["shared-tid"].entries) == 2
    worker.close()


def test_a_late_list_replaces_partial_results_only_data(tmp_path):
    clock = FakeClock(NOW)
    partial = topdeck_event(
        "late-list",
        start=NOW - DAY,
        standings=[topdeck_standing("e1", cards=None), topdeck_standing("e2", cards=None)],
    )
    api = FakeTopDeck([partial])
    worker = RefreshWorker(
        tmp_path,
        clock=clock,
        topdeck=TopDeckAdapter("k", api, clock, min_players=2),
    )
    worker.enable()
    first = worker.store.read_events()["late-list"]
    assert first.results_only is True
    assert first.entries[0].cards is None
    api.add(
        topdeck_event(
            "late-list",
            start=NOW - DAY,
            standings=[
                topdeck_standing("e1", cards=[("Sol Ring", 1), ("Forest", 99)]),
                topdeck_standing("e2", cards=[("Sol Ring", 1), ("Island", 99)]),
            ],
        )
    )
    clock.advance(BATCH_SECONDS)
    worker.tick()
    updated = worker.store.read_events()["late-list"]
    assert updated.results_only is False
    assert updated.entries[0].cards is not None
    worker.close()


def test_equal_lists_at_different_registrations_are_not_collapsed(tmp_path):
    clock = FakeClock(NOW)
    cards = [("Sol Ring", 1), ("Forest", 99)]
    api = FakeTopDeck(
        [
            topdeck_event(
                "twins",
                start=NOW - DAY,
                standings=[topdeck_standing("e1", cards=cards), topdeck_standing("e2", cards=cards)],
            )
        ]
    )
    worker = RefreshWorker(tmp_path, clock=clock, topdeck=TopDeckAdapter("k", api, clock, min_players=2))
    worker.enable()
    event = worker.store.read_events()["twins"]
    assert len(event.entries) == 2
    assert event.entries[0].cards == event.entries[1].cards
    worker.close()


def test_hint_match_without_a_shared_tid_is_not_pooled(tmp_path):
    clock = FakeClock(NOW)
    topdeck = FakeTopDeck([topdeck_event("alpha", start=NOW - DAY, name="Weekly cEDH")])
    edh = FakeEdhTop16(
        {"beta": edh_payload("beta", start=NOW - DAY, topdeck_tid=None, name="Weekly cEDH")}
    )
    # Force the EDH payload to omit a verified canonical TID.
    edh.events["beta"]["data"]["tournament"].pop("TID")
    edh.events["beta"]["data"]["tournament"].pop("topdeckTid")
    worker = RefreshWorker(
        tmp_path,
        clock=clock,
        topdeck=TopDeckAdapter("k", topdeck, clock, min_players=2),
        edhtop16=EdhTop16Adapter("token", edh, min_players=2),
    )
    worker.enable()
    events = worker.store.read_events()
    assert "alpha" in events
    assert "beta" not in events
    worker.close()
