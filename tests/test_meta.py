"""Meta index bands, cut lift, paging and the recorded-place flag."""
from cedh_brain.field.meta import band_for, commander_detail, commander_index, cut_lift, page
from cedh_brain.snapshot import Snapshot
from tests.workspace_support import KINNAN, KINNAN_SNAPSHOT, Client, start


def test_band_edges_are_inclusive_at_the_staple_and_flex_floors():
    assert band_for(0.75) == "staple"
    assert band_for(0.749) == "flex"
    assert band_for(0.30) == "flex"
    assert band_for(0.299) == "fringe"
    assert band_for(None) == "n/a"


def test_cut_lift_is_undefined_when_the_missed_cut_baseline_is_zero():
    lift = cut_lift(3, 10, 0, 8)
    assert lift["value"] is None and "zero baseline" in lift["reason"]
    defined = cut_lift(4, 10, 2, 10)
    assert defined["value"] == 2.0
    assert defined["card_given_cut"] == 0.4 and defined["card_given_miss"] == 0.2


def test_the_kinnan_index_and_detail_need_no_import(tmp_path):
    snapshot = Snapshot(KINNAN_SNAPSHOT)
    rows = commander_index(snapshot, since_days=180, min_players=None)
    assert rows and rows[0]["commander"] == KINNAN
    paged = page(rows, 0, 1)
    assert paged["total"] == len(rows) and len(paged["rows"]) == 1
    detail = commander_detail(snapshot, [KINNAN], since_days=180, min_players=None)
    assert detail["decks"] == 289
    assert detail["cards"]
    assert {card["band"] for card in detail["cards"]} <= {"staple", "flex", "fringe"}
    assert detail["place_available"] is False
    latest = commander_detail(snapshot, [KINNAN], since_days=180, min_players=None, latest_per_pilot=True)
    assert latest["decks"] <= detail["decks"]
    assert latest["unknown_ids"] >= 0


def test_meta_api_pages_and_does_not_need_a_deck(tmp_path):
    running = start(tmp_path, snapshot_source=KINNAN_SNAPSHOT)
    try:
        client = Client(running.base)
        status, data = client.get("/api/analysis/meta?since_days=180&sort=share")
        assert status == 200 and data["rows"]
        assert data["rows"][0]["commander"] == KINNAN
        status, detail = client.get("/api/analysis/meta/commander?commander=Kinnan,%20Bonder%20Prodigy&since_days=180")
        assert status == 200 and detail["decks"] == 289
        status, blocked = client.get(
            "/api/analysis/meta/commander?commander=Kinnan,%20Bonder%20Prodigy&since_days=180&place_max=4"
        )
        assert status == 200 and blocked["place_available"] is False and blocked["lists"] == []
    finally:
        running.close()
