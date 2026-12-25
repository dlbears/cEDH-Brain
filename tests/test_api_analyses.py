"""The analysis endpoints: each is a report object's own plain data plus the provenance the page's top bar shows."""
import json
import os
import threading
import time

import pytest

from cedh_brain.field.deck_compare import deck_comparison
from cedh_brain.field.package_report import package_report
from cedh_brain.field.rating_report import rating_report
from cedh_brain.field.threat import threat_analysis
from cedh_brain.snapshot import Snapshot
from cedh_brain.workspace import analyses
from tests.workspace_support import (
    KINNAN,
    KINNAN_TEXT,
    KINNAN_TEXT_2,
    PAIR_LABEL,
    PAIR_TEXT,
    Net,
    start,
    Client,
)


def save(api, text=KINNAN_TEXT, name="My Kinnan"):
    status, deck = api.post("/api/decks", {"source": text, "name": name})
    assert status == 201, deck
    return deck["deck_id"]


def preview(api, text):
    return "preview:" + api.post("/api/decks/preview", {"source": text})[1]["token"]


def without_provenance(payload):
    return {key: value for key, value in payload.items() if key != "provenance"}


def as_served(report):
    """A report's plain data as the page receives it: through JSON, so tuples are lists."""
    return json.loads(json.dumps(report.to_dict()))


def rated(payload):
    return [row["name"] for row in payload["ratings"]]


# --- provenance ----------------------------------------------------------------------------

def test_a_rating_report_carries_what_the_top_bar_shows(api):
    deck_id = save(api)
    status, report = api.get(f"/api/analysis/ratings?deck={deck_id}")
    assert status == 200
    bar = report["provenance"]
    assert bar["deck"] == {
        "kind": "saved", "deck_id": deck_id, "version": 1, "name": "My Kinnan", "legal": False, "commander": KINNAN
    }
    assert bar["filters"] == {"since_days": 180, "all_time": False, "min_players": None}
    assert bar["snapshot"]["file"] == "snapshot.jsonl.gz" and bar["snapshot"]["tournaments"] == 290
    assert bar["snapshot"]["span"] == {"start": "2026-06-13", "end": "2026-12-09"}
    assert bar["snapshot"]["mtime"] > 0
    assert bar["window"]["start"] and bar["window"]["end"]
    assert bar["window"]["tournaments"] > 0
    assert "Data provided by TopDeck.gg" in bar["credits"] and "Card data from Scryfall" in bar["credits"]
    assert bar["fields"] == [{"commander": KINNAN, "decks": report["field"]["decks"]}]
    assert bar["small_sample"] is False and bar["problems"] == []
    assert report["commander"] == KINNAN and report["ratings"] and "insights" in report and "composition" in report


def test_the_window_and_size_filters_change_the_field_and_the_bar_together(api):
    deck_id = save(api)
    wide = api.get(f"/api/analysis/ratings?deck={deck_id}&all_time")[1]
    narrow = api.get(f"/api/analysis/ratings?deck={deck_id}&since_days=30")[1]
    big = api.get(f"/api/analysis/ratings?deck={deck_id}&all_time&min_players=40")[1]
    assert wide["provenance"]["filters"] == {"since_days": None, "all_time": True, "min_players": None}
    assert narrow["provenance"]["filters"]["since_days"] == 30
    assert big["provenance"]["filters"]["min_players"] == 40
    assert narrow["field"]["decks"] < wide["field"]["decks"]
    assert big["field"]["decks"] < wide["field"]["decks"]
    assert narrow["provenance"]["fields"][0]["decks"] == narrow["field"]["decks"]
    assert narrow["provenance"]["window"] != wide["provenance"]["window"]
    assert narrow["provenance"]["window"]["tournaments"] < wide["provenance"]["window"]["tournaments"]


@pytest.mark.parametrize(
    "query",
    ["since_days=0", "since_days=x", "since_days=7&all_time", "min_players=0", "min_players=-3", "since_days=1&since_days=2"],
)
def test_bad_filters_are_400(api, query):
    deck_id = save(api)
    status, payload = api.get(f"/api/analysis/ratings?deck={deck_id}&{query}")
    assert (status, payload["error"]) == (400, "bad input")


def test_a_small_field_is_flagged_as_a_small_sample(api):
    deck_id = save(api, PAIR_TEXT, "Pair")
    report = api.get(f"/api/analysis/ratings?deck={deck_id}")[1]
    decks = report["field"]["decks"]
    assert 0 < decks < 30
    assert report["provenance"]["fields"] == [{"commander": PAIR_LABEL, "decks": decks}]
    assert report["provenance"]["small_sample"] is True
    big = api.get(f"/api/analysis/ratings?deck={save(api)}")[1]
    assert big["provenance"]["small_sample"] is False


def without_charts(payload):
    """The payload without the chart dicts: they are cedh_brain.charts' own rendering of the report rows,
    checked for equality against the library in test_the_rating_payload_carries_the_librarys_chart_dicts."""
    return {key: value for key, value in payload.items() if key not in ("provenance", "charts")}


def test_the_report_is_the_librarys_own_with_nothing_added_or_computed(api, running, snapshot_file):
    deck_id = save(api)
    served = api.get(f"/api/analysis/ratings?deck={deck_id}&since_days=60")[1]
    library = as_served(rating_report(
        KINNAN_TEXT, Snapshot(snapshot_file), running.workspace.store, running.workspace.combo_cache, Net(), since_days=60
    ))
    assert without_charts(served) == library


# --- decks as analysis subjects --------------------------------------------------------------

def test_an_analysis_names_a_version_and_defaults_to_the_latest(api):
    deck_id = save(api)
    api.post(f"/api/decks/{deck_id}/edit", {"operation": {"kind": "remove", "name": "Mana Vault"}, "base_version": 1})
    latest = api.get(f"/api/analysis/ratings?deck={deck_id}")[1]
    first = api.get(f"/api/analysis/ratings?deck={deck_id}&version=1")[1]
    assert "Mana Vault" not in rated(latest) and latest["provenance"]["deck"]["version"] == 2
    assert "Mana Vault" in rated(first) and first["provenance"]["deck"]["version"] == 1


def test_an_unsaved_preview_is_analysed_read_only(api):
    token = preview(api, KINNAN_TEXT)
    report = api.get(f"/api/analysis/ratings?deck={token}")[1]
    assert report["provenance"]["deck"]["kind"] == "preview"
    assert "Sol Ring" in rated(report)
    assert api.get("/api/decks")[1]["decks"] == []


@pytest.mark.parametrize("path", ["ratings", "combos", "card?name=Sol%20Ring"])
def test_an_analysis_of_an_unknown_deck_is_404_and_without_a_deck_400(api, path):
    joiner = "&" if "?" in path else "?"
    assert api.get(f"/api/analysis/{path}{joiner}deck=nope-1")[0] == 404
    assert api.get(f"/api/analysis/{path}{joiner}deck=preview:nope")[0] == 404
    assert api.get(f"/api/analysis/{path}{joiner}deck=")[0] == 400
    assert api.get(f"/api/analysis/{path}")[0] == 400


def test_a_deck_without_a_commander_is_unloadable_for_analysis(api):
    token = preview(api, "1 Sol Ring\n1 Forest\n")
    status, payload = api.get(f"/api/analysis/ratings?deck={token}")
    assert (status, payload["error"]) == (422, "unloadable deck")
    assert "commander" in payload["detail"]


# --- failures of a data source ---------------------------------------------------------------

def test_a_spellbook_failure_leaves_the_rating_report_with_a_note_but_makes_the_combo_endpoint_502(tmp_path, snapshot_file):
    running = start(tmp_path, Net(down=("spellbook",)), snapshot_file)
    try:
        api = Client(running.base)
        deck_id = save(api)
        status, report = api.get(f"/api/analysis/ratings?deck={deck_id}")
        assert status == 200 and report["ratings"]
        parts = [problem["part"] for problem in report["provenance"]["problems"]]
        assert "combos against the field" in parts and "the deck's own combos" in parts
        assert all(problem["detail"] for problem in report["provenance"]["problems"])
        status, payload = api.get(f"/api/analysis/combos?deck={deck_id}")
        assert (status, payload["error"]) == (502, "data source failed")
        assert "spellbook is down" in payload["detail"]
    finally:
        running.close()


def test_a_scryfall_outage_leaves_legality_unknown_and_stops_only_what_needs_the_cards(tmp_path, snapshot_file):
    net = Net()
    running = start(tmp_path, net, snapshot_file)
    try:
        api = Client(running.base)
        deck_id = save(api)
        net.down.add("scryfall")
        running.workspace.store._store._on_disk.clear()
        for card in (running.data_dir / "cards").glob("*.json"):
            card.unlink()
        shown = api.get(f"/api/decks/{deck_id}")[1]
        assert shown["version"]["deck"]["cards"], "a saved deck can still be read"
        assert shown["warnings"] is None and shown["legal"] is None
        assert "scryfall is down" in shown["warnings_unavailable"]
        status, previewed = api.post("/api/decks/preview", {"source": KINNAN_TEXT})
        assert status == 200 and previewed["legal"] is None and previewed["warnings"] is None
        status, saved = api.post("/api/decks", {"source": KINNAN_TEXT, "name": "Offline"})
        assert status == 201 and saved["legal"] is None
        assert api.get("/api/decks/offline-2/versions")[1]["versions"][0]["legal"] is None
        status, payload = api.post(f"/api/decks/{deck_id}/edit", {"operation": {"kind": "remove", "name": "Sol Ring"}, "base_version": 1})
        assert (status, payload["error"]) == (502, "data source failed") and "scryfall is down" in payload["detail"]
        assert len(api.get(f"/api/decks/{deck_id}/versions")[1]["versions"]) == 1
        status, payload = api.get(f"/api/analysis/ratings?deck={deck_id}")
        assert (status, payload["error"]) == (502, "data source failed")
    finally:
        running.close()


# --- combos, card detail ---------------------------------------------------------------------

def test_the_decks_combos_come_with_the_field_figures(api):
    deck_id = save(api)
    status, payload = api.get(f"/api/analysis/combos?deck={deck_id}")
    assert status == 200
    assert payload["combos"]["reason"] is None and payload["combos"]["counts"] is not None
    assert "Combos from Commander Spellbook" in payload["provenance"]["credits"]


def test_a_card_shows_its_oracle_text_and_its_rating_row(api):
    deck_id = save(api)
    status, detail = api.get(f"/api/analysis/card?deck={deck_id}&name=Sol%20Ring")
    assert status == 200
    assert detail["card"]["found"] is True and detail["card"]["oracle_text"] == "{T}: Add {C}{C}."
    assert detail["usage"]["name"] == "Sol Ring" and detail["usage"]["decks_with"] > 0
    assert detail["usage"]["play_rate"] is not None and detail["usage_reason"] is None
    assert detail["provenance"]["subject"] == {"card": "Sol Ring", "deck": KINNAN}


def test_a_card_nobody_plays_has_a_real_zero_count_and_an_unknown_card_says_so(api):
    deck_id = save(api)
    detail = api.get(f"/api/analysis/card?deck={deck_id}&name=Nonexistent%20Card")[1]
    assert detail["card"]["found"] is False and detail["card"]["reason"]
    assert detail["usage"]["decks_with"] == 0 and detail["usage"]["decks_without"] > 0
    assert api.get(f"/api/analysis/card?deck={deck_id}&name=")[0] == 400


def test_a_card_in_a_commanders_empty_field_has_no_usage_and_a_reason(api):
    token = preview(api, "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Sol Ring\n")
    detail = api.get(f"/api/analysis/card?deck={token}&name=Sol%20Ring&since_days=1&min_players=100000")[1]
    assert detail["usage"] is None and "no field decks" in detail["usage_reason"]


# --- package ---------------------------------------------------------------------------------

def test_a_package_report_is_the_librarys_for_the_same_filter(api, snapshot_file):
    status, served = api.get(
        "/api/analysis/package?commander=Kinnan, Bonder Prodigy&include=Sol Ring&include=Mana Vault&since_days=90"
    )
    assert status == 200
    library = as_served(package_report(
        Snapshot(snapshot_file), [KINNAN], include=["Sol Ring", "Mana Vault"], since_days=90
    ))
    assert without_provenance(served) == library
    bar = served["provenance"]
    assert bar["subject"] == {"commander": KINNAN} and bar["filters"]["since_days"] == 90
    assert bar["fields"] == [{"commander": KINNAN, "decks": library["package"]["field_decks"]}]


def test_a_partner_pair_package_and_exclude_and_any(api):
    status, served = api.get(
        f"/api/analysis/package?commander={PAIR_LABEL}&include=Sol Ring&exclude=Force of Will&any=Mana Vault&all_time"
    )
    assert status == 200
    assert served["commander"] == PAIR_LABEL and served["filter"]["exclude"] == ["Force of Will"]
    assert served["filter"]["any"] == ["Mana Vault"] and served["provenance"]["small_sample"] is True


def test_a_package_from_a_deck_uses_its_non_basic_cards_when_none_are_named(api):
    deck_id = save(api)
    served = api.get(f"/api/analysis/package?deck={deck_id}")[1]
    assert served["filter"]["from_deck"] is True and served["filter"]["include"] == ["Mana Vault", "Sol Ring"]
    assert served["provenance"]["deck"] == {"kind": "given deck"}


def test_a_package_refuses_a_basic_land_with_the_librarys_reason(api):
    status, payload = api.get("/api/analysis/package?commander=Kinnan, Bonder Prodigy&include=Forest")
    assert (status, payload["error"]) == (400, "bad input") and "basic land" in payload["detail"]


def test_a_package_needs_a_subject_and_a_card_to_filter_on(api):
    assert api.get("/api/analysis/package")[0] == 400
    assert api.get("/api/analysis/package?commander=Kinnan, Bonder Prodigy")[0] == 400
    assert api.get("/api/analysis/package?commander=%20&include=Sol Ring")[0] == 400
    token = preview(api, "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n2 Forest\n")
    status, payload = api.get(f"/api/analysis/package?deck={token}")
    assert (status, payload["error"]) == (400, "bad input") and "non-basic" in payload["detail"]


def test_devoted_druid_package_is_matching_versus_rest_on_the_kinnan_only_fixture(tmp_path):
    """Regression on the bundled Kinnan-only sample: matching versus rest, not versus the field average."""
    from tests.workspace_support import KINNAN_SNAPSHOT

    running = start(tmp_path, snapshot_source=KINNAN_SNAPSHOT)
    try:
        client = Client(running.base)
        status, data = client.get(
            "/api/analysis/package?commander=Kinnan, Bonder Prodigy"
            "&include=Devoted Druid&include=Machine God's Effigy&since_days=180"
        )
        assert status == 200, data
        package = data["package"]
        win = data["matching_versus_rest"]["win_rate"]
        assert package["matching_decks"] == 39 and package["field_decks"] == 289
        assert win["matching"]["numerator"] == 39 and win["matching"]["denominator"] == 185
        assert win["rest"]["numerator"] == 262 and win["rest"]["denominator"] == 1114
        assert win["difference"]["value"] == pytest.approx(-0.02438, abs=5e-5)
        field_delta = win["matching"]["value"] - win["field_average"]["value"]
        assert field_delta == pytest.approx(-0.0209, abs=5e-4)
        assert win["difference"]["value"] != pytest.approx(field_delta, abs=1e-3)
        assert "matching versus the rest" in data["matching_versus_rest"]["reading"]
    finally:
        running.close()


# --- threat ----------------------------------------------------------------------------------

def test_a_pod_threat_report_is_the_librarys_and_covers_each_commander(api, running, snapshot_file):
    status, served = api.get(f"/api/analysis/threat?commander={KINNAN}&commander={PAIR_LABEL}&since_days=90")
    assert status == 200
    assert served["commanders"] == [KINNAN, PAIR_LABEL] and len(served["threats"]) == 2
    library = as_served(threat_analysis(
        Snapshot(snapshot_file), [KINNAN, PAIR_LABEL], cache_dir=running.workspace.combo_cache, fetch=Net(), since_days=90
    ))
    assert without_provenance(served) == library
    assert [field["commander"] for field in served["provenance"]["fields"]] == [KINNAN, PAIR_LABEL]


@pytest.mark.parametrize(
    "query",
    ["", "commander=%20", f"commander={KINNAN}&commander={KINNAN}", "&".join(f"commander=Card{n}" for n in range(5))],
)
def test_a_pod_needs_one_to_four_distinct_commanders(api, query):
    status, payload = api.get(f"/api/analysis/threat?{query}")
    assert (status, payload["error"]) == (400, "bad input")


# --- compare ---------------------------------------------------------------------------------

def test_two_decks_are_compared_and_the_second_may_be_an_unsaved_preview(api, running, snapshot_file):
    first_id = save(api)
    second = preview(api, KINNAN_TEXT_2)
    status, served = api.get(f"/api/analysis/compare?first={first_id}&second={second}")
    assert status == 200
    assert served["cards"]["only_first"] and served["cards"]["only_second"]
    library = as_served(deck_comparison(
        KINNAN_TEXT, KINNAN_TEXT_2, running.workspace.store, Snapshot(snapshot_file), running.workspace.combo_cache, Net(),
        since_days=180,
    ))
    assert without_provenance(served) == library
    assert served["provenance"]["subject"]["decks"] == [KINNAN, KINNAN]


def test_a_comparison_pins_each_decks_version(api):
    first_id = save(api)
    api.post(f"/api/decks/{first_id}/edit", {"operation": {"kind": "remove", "name": "Mana Vault"}, "base_version": 1})
    second = preview(api, KINNAN_TEXT_2)
    old = api.get(f"/api/analysis/compare?first={first_id}&first_version=1&second={second}")[1]
    new = api.get(f"/api/analysis/compare?first={first_id}&second={second}")[1]
    assert old["cards"]["only_first"] != new["cards"]["only_first"]


def test_a_comparison_needs_two_known_decks(api):
    first_id = save(api)
    assert api.get(f"/api/analysis/compare?first={first_id}")[0] == 400
    assert api.get(f"/api/analysis/compare?first={first_id}&second=nope-1")[0] == 404
    assert api.get(f"/api/analysis/compare?first=nope-1&second={first_id}")[0] == 404


# --- caching ---------------------------------------------------------------------------------

@pytest.fixture
def computed(monkeypatch):
    """Counts how often the rating payload is actually computed; the cache must keep it to one per key."""
    calls = []
    real = analyses.ratings_payload

    def counting(*args, **kwargs):
        calls.append(args[1]["version"] if args[1].get("version") else None)
        return real(*args, **kwargs)

    monkeypatch.setattr(analyses, "ratings_payload", counting)
    return calls


def test_an_identical_analysis_is_served_from_the_cache(api, running, computed):
    deck_id = save(api)
    first = api.get(f"/api/analysis/ratings?deck={deck_id}")[1]
    after_first = len(running.net.calls)
    second = api.get(f"/api/analysis/ratings?deck={deck_id}")[1]
    assert second == first and len(computed) == 1
    assert len(running.net.calls) == after_first, "the fakes were not called again"


def test_a_different_filter_or_snapshot_or_deck_version_is_not_served_from_the_cache(api, running, computed):
    deck_id = save(api)
    api.get(f"/api/analysis/ratings?deck={deck_id}")
    api.get(f"/api/analysis/ratings?deck={deck_id}&since_days=60")
    assert len(computed) == 2
    api.post(f"/api/decks/{deck_id}/edit", {"operation": {"kind": "remove", "name": "Mana Vault"}, "base_version": 1})
    after_edit = api.get(f"/api/analysis/ratings?deck={deck_id}")[1]
    assert len(computed) == 3 and "Mana Vault" not in rated(after_edit), "an edit is never answered with the old result"
    path = running.workspace.snapshot_path
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 10))
    api.get(f"/api/analysis/ratings?deck={deck_id}")
    assert len(computed) == 4, "a changed snapshot file invalidates the cache"


def test_a_rename_is_shown_by_the_next_analysis(api, computed):
    deck_id = save(api)
    api.get(f"/api/analysis/ratings?deck={deck_id}")
    api.post(f"/api/decks/{deck_id}/rename", {"name": "Renamed"})
    assert api.get(f"/api/analysis/ratings?deck={deck_id}")[1]["provenance"]["deck"]["name"] == "Renamed"


def test_the_same_slow_analysis_asked_twice_at_once_is_computed_once(api, monkeypatch):
    deck_id = save(api)
    started = []
    real = analyses.ratings_payload

    def slow(*args, **kwargs):
        started.append(time.monotonic())
        time.sleep(0.6)
        return real(*args, **kwargs)

    monkeypatch.setattr(analyses, "ratings_payload", slow)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(api.get(f"/api/analysis/ratings?deck={deck_id}"))) for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(started) == 1 and [status for status, _ in results] == [200, 200, 200]
    assert results[0][1] == results[1][1] == results[2][1]


def test_a_long_analysis_does_not_block_other_requests(api, monkeypatch):
    deck_id = save(api)
    real = analyses.ratings_payload

    def slow(*args, **kwargs):
        time.sleep(1.5)
        return real(*args, **kwargs)

    monkeypatch.setattr(analyses, "ratings_payload", slow)
    worker = threading.Thread(target=lambda: api.get(f"/api/analysis/ratings?deck={deck_id}"))
    worker.start()
    time.sleep(0.3)
    began = time.monotonic()
    assert api.get("/api/decks")[0] == 200
    assert time.monotonic() - began < 1.0
    worker.join()


def test_a_failed_analysis_is_not_cached(tmp_path, snapshot_file):
    net = Net(down=("spellbook",))
    running = start(tmp_path, net, snapshot_file)
    try:
        api = Client(running.base)
        deck_id = save(api)
        assert api.get(f"/api/analysis/combos?deck={deck_id}")[0] == 502
        net.down.clear()
        assert api.get(f"/api/analysis/combos?deck={deck_id}")[0] == 200
    finally:
        running.close()


# --- the dashboard summary -----------------------------------------------------------

def test_the_summary_carries_the_commander_figures_and_the_deck_package(api):
    deck_id = save(api)
    status, data = api.get(f"/api/analysis/summary?deck={deck_id}")
    assert status == 200, data
    commander = data["commander"]
    assert commander["commanders"] == [KINNAN]
    assert commander["decks"] > 0 and commander["games"] > 0
    assert commander["win"]["value"] is not None and commander["win"]["players"] > 0
    share = commander["meta_share"]
    assert share["submitted"] > 0 and 0 < share["share"] <= 1 and share["matching"] > 0
    deck = data["deck"]
    assert deck["field_decks"] == commander["decks"]
    assert deck["matching_decks"] >= 0
    for side in (deck["win_rate"], deck["conversion_score"]):
        assert side["difference"]["value"] is not None or side["difference"]["reason"]
    assert data["commander_cards"][0]["name"] == KINNAN and data["commander_cards"][0]["found"]
    assert "provenance" in data


def test_the_summary_of_an_unsaved_preview_deck_is_served(api):
    ref = preview(api, KINNAN_TEXT)
    status, data = api.get(f"/api/analysis/summary?deck={ref}")
    assert status == 200 and data["commander"]["decks"] > 0


def test_the_summary_of_a_deck_without_a_commander_is_unloadable(api):
    status, body = api.post("/api/decks/preview", {"source": "// Main\n1 Sol Ring\n"})
    assert status == 200
    status, data = api.get(f"/api/analysis/summary?deck=preview:{body['token']}")
    assert status == 422 and data["error"]


def test_the_summary_matches_the_field_summary_for_the_same_filters(api, running):
    deck_id = save(api)
    status, data = api.get(f"/api/analysis/summary?deck={deck_id}&all_time")
    assert status == 200
    from cedh_brain.field.summary import summarize_commanders
    from cedh_brain.commanders import commander_set
    reference = summarize_commanders(
        running.workspace.snapshot(), tuple(sorted(commander_set(KINNAN))), since_days=None
    ).to_dict()
    assert data["commander"] == reference


def test_the_summary_reports_the_evidence_word_of_the_deck_package(api):
    deck_id = save(api)
    status, data = api.get(f"/api/analysis/summary?deck={deck_id}")
    assert status == 200
    assert data["deck"]["evidence"] == "solid"


def test_the_summary_carries_the_commanders_best_lists_and_one_opens_as_a_preview(api):
    deck_id = save(api)
    status, data = api.get(f"/api/analysis/summary?deck={deck_id}&all_time")
    assert status == 200
    lists = data["best_lists"]
    assert lists and lists[0]["player"] and lists[0]["record"]
    assert lists[0]["commanders"] == [KINNAN]
    top = lists[0]
    status, entry = api.get(f"/api/decks/entry?tid={top['tid']}&player={top['player_id']}")
    assert status == 200 and entry["token"]
    assert entry["deck"]["commanders"][0]["quantity"] == 1
    assert len(entry["deck"]["cards"]) > 90
    total = sum(card["quantity"] for card in entry["deck"]["commanders"]) + sum(card["quantity"] for card in entry["deck"]["cards"])
    assert total == 100
    basics = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"}
    assert any(card["name"].split(" // ")[0] in basics for card in entry["deck"]["cards"])
    front = lambda name: name.split(" // ")[0].strip()
    served = {front(card["name"]) for card in entry["deck"]["cards"]}
    assert {front(card["name"]) for card in top["cards"]} <= served
    status, stats = api.get(f"/api/analysis/stats?deck=preview:{entry['token']}")
    assert status == 200 and stats["provenance"]["deck"]["commander"] == KINNAN


def test_an_unknown_tournament_entry_is_404(api):
    status, data = api.get("/api/decks/entry?tid=nope&player=nope")
    assert status == 404


def test_the_search_endpoint_finds_a_typed_card(api):
    deck_id = save(api)
    status, data = api.get(f"/api/search?deck={deck_id}&q=Sol")
    assert status == 200
    names = [hit["name"] for hit in data["hits"]]
    assert any("Sol Ring" in name for name in names)


def test_a_preview_source_must_be_text_and_a_dismiss_note_must_be_text(api):
    status, data = api.post("/api/decks/preview", {"source": 123})
    assert status == 400
    deck_id = save(api)
    status, suggestion = api.post(f"/api/decks/{deck_id}/suggestions",
                                  {"base_version": 1, "card_out": "Sol Ring", "card_in": "Mana Vault", "reason": "why", "author": "owner"})
    assert status == 201
    status, data = api.post(f"/api/decks/{deck_id}/suggestions/{suggestion['id']}/dismiss", {"note": 123})
    assert status == 400


def test_copying_a_saved_deck_notes_where_it_came_from(api, running):
    deck_id = save(api)
    status, copy = api.post("/api/decks", {"copy_of": {"deck_id": deck_id}, "name": "The copy"})
    assert status == 201
    assert running.workspace.decks.get(copy["deck_id"]).source == "copy of My Kinnan version 1"


def test_deleting_needs_the_id_again_as_text(api):
    deck_id = save(api)
    status, data = api.post(f"/api/decks/{deck_id}/delete", {"confirm_id": 123})
    assert status == 400
    status, data = api.post(f"/api/decks/{deck_id}/delete", {"confirm_id": deck_id})
    assert status == 200


def test_a_dismiss_without_a_note_is_allowed(api):
    deck_id = save(api)
    status, suggestion = api.post(f"/api/decks/{deck_id}/suggestions",
                                  {"base_version": 1, "card_out": "Sol Ring", "card_in": "Mana Vault", "reason": "why", "author": "owner"})
    assert status == 201
    status, data = api.post(f"/api/decks/{deck_id}/suggestions/{suggestion['id']}/dismiss", {})
    assert status == 200


def test_a_commander_line_alone_is_a_loadable_deck(api):
    status, body = api.post("/api/decks/preview", {"source": "// Commander\n1 Kinnan, Bonder Prodigy\n"})
    assert status == 200 and body["deck"]["commanders"]


def test_the_rating_payload_carries_the_librarys_chart_dicts(api):
    deck_id = save(api)
    status, report = api.get(f"/api/analysis/ratings?deck={deck_id}&all_time")
    assert status == 200
    from cedh_brain.charts.data import composition_curve, composition_type_bars, ratings_forest
    expected = [ratings_forest(report["ratings"])]
    if report.get("composition") and report["composition"].get("rows"):
        expected += [composition_curve(report["composition"]), composition_type_bars(report["composition"])]
    assert report["charts"] == json.loads(json.dumps(expected))
    kinds = [chart["kind"] for chart in report["charts"]]
    assert kinds[0] == "forest"
    assert all(chart["ticks"] and chart["table"][0] for chart in report["charts"])
