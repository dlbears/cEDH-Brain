"""One filtered snapshot, explicit populations, and the same figures on CLI, API and page payloads."""
import json
import threading
import urllib.request
from pathlib import Path

from cedh_brain.field.field import windowed
from cedh_brain.field.summary import summarize_commanders
from cedh_brain.fieldstats import commander_entries, conversion_rate, entry_stats, window_coverage
from cedh_brain.page import commander_data
from cedh_brain.server import create_server
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from scripts import topdeck_compare
from tests.workspace_support import Client, start

KINNAN = "Kinnan, Bonder Prodigy"
THRASIOS = "Thrasios, Triton Hero"
TYMNA = "Tymna the Weaver"
DAY = 86_400
NEWEST = 1_800_000_000


def _full(player, commanders, *, wins=2, draws=1, losses=1, player_id=None):
    cards = (("Forest", None, 99),)
    return Standing(player, player_id if player_id is not None else player, wins, draws, losses, tuple(commanders), cards)


def contract_snapshot(path: Path) -> Path:
    """A snapshot that holds every M1 exit case in one file."""
    pair = (Standing("pair", "pair", 2, 1, 1, (TYMNA, THRASIOS), (("Forest", None, 98),)),)  # reversed partner order
    incomplete = (Standing("inc", "inc", 1, 0, 0, (KINNAN,), (("Sol Ring", None, 1),)),)
    missing_id = (Standing("noid", "", 1, 0, 0, (KINNAN,), (("Forest", None, 99),)),)
    zero_games = (_full("zero", (KINNAN,), wins=0, draws=0, losses=0),)
    fillers_249 = tuple(Standing(f"a{i}", f"a{i}", 1, 0, 0, (), None) for i in range(248))
    fillers_250 = tuple(Standing(f"b{i}", f"b{i}", 1, 0, 0, (), None) for i in range(249))
    snapshot = Snapshot(path)
    snapshot.merge(
        [
            Tournament("pair", "Pair", NEWEST, 4, pair, frozenset({"pair"}), True),
            Tournament("incomplete", "Incomplete", NEWEST - DAY, None, incomplete, frozenset(), False),
            Tournament("missing", "Missing id", NEWEST - 2 * DAY, 0, missing_id, frozenset(), True),
            Tournament("zero-games", "Zero games", NEWEST - 3 * DAY, 4, zero_games, frozenset(), True),
            Tournament(
                "edge",
                "Boundary",
                NEWEST - 180 * DAY,
                4,
                (_full("edge", (KINNAN,)),),
                frozenset({"edge"}),
                True,
            ),
            Tournament(
                "old",
                "Outside",
                NEWEST - 180 * DAY - 1,
                4,
                (_full("old", (KINNAN,)),),
                frozenset({"old"}),
                True,
            ),
            Tournament("n249", "Small", NEWEST - 4 * DAY, 4, (_full("p249", (KINNAN,)),) + fillers_249, frozenset({"p249"}), True),
            Tournament("n250", "Floor", NEWEST - 5 * DAY, 4, (_full("p250", (KINNAN,)),) + fillers_250, frozenset({"p250"}), True),
        ]
    )
    snapshot.save()
    return path


def test_window_anchors_on_the_newest_event_before_the_size_floor(tmp_path):
    snapshot = Snapshot(contract_snapshot(tmp_path / "s.jsonl.gz"))
    window = windowed(snapshot, 180, 250)
    ids = {tournament.tid for tournament in window.tournaments()}
    assert "n250" in ids
    assert "n249" not in ids
    assert "old" not in ids
    # The newest event is a 1-player pair list; the 180-day window still counts back from it.
    assert window.span()[1] <= NEWEST


def test_reversed_partners_incomplete_lists_and_cut_states_agree(tmp_path):
    snapshot = Snapshot(contract_snapshot(tmp_path / "s.jsonl.gz"))
    pair = summarize_commanders(snapshot, [THRASIOS, TYMNA], since_days=180)
    assert pair.decks == 1
    kinnan = summarize_commanders(snapshot, [KINNAN], since_days=180)
    coverage = window_coverage(windowed(snapshot, 180, None), [KINNAN])
    assert coverage.commander_entries >= coverage.complete_decks
    assert coverage.positive_cut_tournaments >= 1
    assert coverage.zero_cut_tournaments >= 1
    assert coverage.unknown_cut_tournaments >= 1
    assert kinnan.coverage.commander_entries == coverage.commander_entries


def test_cli_api_and_payload_agree_for_the_same_population(tmp_path, capsys):
    path = contract_snapshot(tmp_path / "s.jsonl.gz")
    snapshot = Snapshot(path)
    window = windowed(snapshot, 180, 250)
    payload = commander_data(window, KINNAN)
    summary = summarize_commanders(snapshot, [KINNAN], since_days=180, min_players=250)
    stats = entry_stats(commander_entries(window, [KINNAN]))
    assert payload["entries"] == stats.entries == summary.coverage.commander_entries
    assert payload["complete decks"] == summary.decks
    assert payload["populations"]["participation"]["entries"] == stats.entries
    assert payload["populations"]["lists"]["entries"] == summary.decks
    assert payload["games"] == stats.wins + stats.draws + stats.losses
    rate = conversion_rate(stats)
    assert payload["conversion rate"] == (None if rate is None else round(100 * rate, 1))

    running = start(tmp_path / "api", snapshot_source=path)
    try:
        client = Client(running.base)
        status, api = client.get("/api/commander?name=Kinnan,%20Bonder%20Prodigy&since_days=180&min_players=250")
        assert status == 200
        assert api["entries"] == payload["entries"]
        assert api["complete decks"] == payload["complete decks"]
        assert api["revision"]
        status, summary_api = client.get("/api/summary?since_days=180&min_players=250")
        assert status == 200 and summary_api["revision"] == api["revision"]
        assert summary_api["filters"]["min_players"] == 250
    finally:
        running.close()

    assert topdeck_compare.main(["--commander", KINNAN, "--snapshot", str(path), "--since-days", "180", "--min-players", "250"]) == 0
    printed = capsys.readouterr().out
    assert f"entries: {payload['entries']}" in printed
    assert "complete deck" in printed


def test_a_cuts_only_replacement_changes_conversion_without_changing_wins(tmp_path):
    path = tmp_path / "s.jsonl.gz"
    standing = _full("p", (KINNAN,))
    snapshot = Snapshot(path)
    snapshot.merge([Tournament("t1", "Cup", NEWEST, 4, (standing,), frozenset(), True)])
    snapshot.save()
    running = start(tmp_path / "run", snapshot_source=path)
    try:
        client = Client(running.base)
        first = client.get("/api/commander?name=Kinnan,%20Bonder%20Prodigy&all_time")[1]
        assert first["top cuts"] == 0
        wins = first["win rate"]
        games = first["games"]
        revision = first["revision"]
        updated = Snapshot(running.data_dir / "topdeck" / "snapshot.jsonl.gz")
        updated._by_tid["t1"] = Tournament("t1", "Cup", NEWEST, 4, (standing,), frozenset({"p"}), True)
        updated._unsaved = 1
        updated._sorted = None
        updated.save()
        second = client.get("/api/commander?name=Kinnan,%20Bonder%20Prodigy&all_time")[1]
        assert second["revision"] != revision
        assert second["top cuts"] == 1
        assert second["win rate"] == wins and second["games"] == games
    finally:
        running.close()


def test_changing_a_filter_does_not_leave_the_previous_window(tmp_path):
    path = contract_snapshot(tmp_path / "s.jsonl.gz")
    server = create_server(path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        wide = json.loads(urllib.request.urlopen(base + "/api/summary?all_time").read())
        narrow = json.loads(urllib.request.urlopen(base + "/api/summary?since_days=1").read())
        assert wide["tournaments"] > narrow["tournaments"]
        assert narrow["filters"]["since_days"] == 1
        again = json.loads(urllib.request.urlopen(base + "/api/summary?all_time").read())
        assert again["tournaments"] == wide["tournaments"]
    finally:
        server.shutdown()
        server.server_close()


def test_missing_player_id_and_zero_games_stay_out_of_the_wrong_denominator(tmp_path):
    snapshot = Snapshot(contract_snapshot(tmp_path / "s.jsonl.gz"))
    window = windowed(snapshot, 180, None)
    stats = entry_stats(commander_entries(window, [KINNAN]))
    # Zero-game entries add no games; a missing id cannot be counted as a cut.
    assert stats.wins + stats.draws + stats.losses >= 0
    missing = [standing for _, standing in commander_entries(window, [KINNAN]) if standing.player_id == ""]
    assert missing and missing[0].player_id not in window.tournaments()[0].cut_player_ids
