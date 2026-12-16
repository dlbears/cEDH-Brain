import json
import threading
import urllib.request

from cedh_brain.page import commander_data, summary_data
from cedh_brain.server import create_server
from cedh_brain.snapshot import Snapshot, Standing, Tournament

KINNAN = "Kinnan, Bonder Prodigy"


def snapshot_at(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    cut = frozenset(f"p{i}" for i in range(3))
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge([Tournament("t1", "Cup", 1_700_000_000, 4, standings, cut)])
    snapshot.save()
    return path


def test_summary_data_reports_tournaments_and_coverage(tmp_path):
    snapshot = Snapshot(snapshot_at(tmp_path))
    data = summary_data(snapshot)
    assert data["tournaments"] == 1
    assert data["coverage"]["with a deck"] == 30


def test_commander_data_lists_card_play_rates(tmp_path):
    data = commander_data(Snapshot(snapshot_at(tmp_path)), KINNAN)
    assert data["reliable"] is True and data["entries"] == 30
    assert data["cards"][0] == {"name": "Forest", "with": 30, "of": 30}
    assert data["win rate"] == 50.0
    assert data["draw rate"] == 25.0
    assert data["coverage"]["known_cut_tournaments"] == 1
    assert data["slices"]["slices"] and "low" not in data["slices"]["slices"][0]["win_rate"]


def test_commander_data_is_none_for_an_unknown_commander(tmp_path):
    assert commander_data(Snapshot(snapshot_at(tmp_path)), "Tymna the Weaver") is None


def test_rates_with_no_games_are_unknown_not_zero(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 0, 0, 0, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge([Tournament("t1", "Cup", 1_700_000_000, 4, standings, frozenset("p0"))])
    snapshot.save()
    gap = summary_data(snapshot)["selection gap"]
    assert gap["covered win rate"] is None
    assert gap["all entries win rate"] is None
    assert commander_data(snapshot, KINNAN)["win rate"] is None


def test_serve_refuses_a_missing_snapshot(tmp_path, capsys):
    from scripts import serve

    missing = tmp_path / "nope.jsonl.gz"
    code = serve.main(["--snapshot", str(missing), "--port", "0"])
    assert code == 1
    assert "no snapshot at" in capsys.readouterr().err


def test_commander_data_limits_cards_and_reports_samples(tmp_path):
    data = commander_data(Snapshot(snapshot_at(tmp_path)), KINNAN, limit=0)
    assert data["cards"] == []
    assert data["top cuts"] == 3
    assert data["games"] == 120
    assert data["complete decks"] == 30


def test_the_page_credits_topdeck_and_labels_its_numbers(tmp_path):
    path = snapshot_at(tmp_path)
    server = create_server(path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        response = urllib.request.urlopen(base)
        assert response.headers["Content-Type"].startswith("text/html")
        front = response.read().decode()
        assert "Data provided by TopDeck.gg" in front
        scripts = "".join(urllib.request.urlopen(base + "/static/" + name).read().decode() for name in ("ui.js", "deck.js"))
        for word in ("exact", "estimate", "sample", "not enough data", "unknown", "could not load data"):
            assert word in scripts, word
    finally:
        server.shutdown()
        server.server_close()


def test_the_server_serves_the_page_and_the_endpoints(tmp_path):
    path = snapshot_at(tmp_path)
    server = create_server(path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        page = urllib.request.urlopen(base).read().decode()
        assert "cedh" in page
        summary = json.loads(urllib.request.urlopen(base + "/api/summary").read())
        assert summary["tournaments"] == 1
        commander = json.loads(urllib.request.urlopen(base + "/api/commander?name=Kinnan%2C%20Bonder%20Prodigy").read())
        assert commander["entries"] == 30
        doubled = json.loads(
            urllib.request.urlopen(base + "/api/commander?name=Kinnan%2C%20Bonder%20Prodigy%20%2F%2F%20X").read()
        )
        assert doubled["entries"] == 30
        unknown = json.loads(urllib.request.urlopen(base + "/api/commander?name=Nobody").read())
        assert unknown is None
    finally:
        server.shutdown()
        server.server_close()


def test_commander_data_matches_the_front_face_of_the_requested_name(tmp_path):
    data = commander_data(Snapshot(snapshot_at(tmp_path)), KINNAN + " // Back Half")
    assert data is not None
    assert data["entries"] == 30


def test_two_summary_requests_compute_the_summary_once(tmp_path, monkeypatch):
    from cedh_brain import server as server_module

    calls = []
    real = server_module.summary_data

    def counting(snapshot):
        calls.append(1)
        return real(snapshot)

    monkeypatch.setattr(server_module, "summary_data", counting)
    server = create_server(snapshot_at(tmp_path), 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        urllib.request.urlopen(base + "/api/summary").read()
        urllib.request.urlopen(base + "/api/summary").read()
        assert len(calls) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_the_server_can_be_limited_to_the_last_days(tmp_path):
    day = 86_400
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    mine = Standing("p", "p", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),))
    snapshot.merge(
        [
            Tournament("old", "Old", 1_700_000_000, 0, (mine,), frozenset()),
            Tournament("new", "New", 1_700_000_000 + 400 * day, 0, (mine,), frozenset()),
        ]
    )
    snapshot.save()
    server = create_server(path, 0, since_days=30)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert json.loads(urllib.request.urlopen(base + "/api/summary").read())["tournaments"] == 1
    finally:
        server.shutdown()
        server.server_close()


THRASIOS = "Thrasios, Triton Hero"
TYMNA = "Tymna the Weaver"


def test_commander_data_accepts_a_pair_label(tmp_path):
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    pair = Standing("p", "p", 2, 1, 1, (THRASIOS, TYMNA), (("Forest", "0c", 98),))
    snapshot.merge([Tournament("t1", "Cup", 1_700_000_000, 0, (pair,), frozenset())])
    snapshot.save()
    data = commander_data(Snapshot(path), f"{THRASIOS} / {TYMNA}")
    assert data["commander"] == f"{THRASIOS} / {TYMNA}"
    assert data["entries"] == 1 and data["complete decks"] == 1


def test_rates_scores_and_expected_cuts_are_rounded_to_one_decimal(tmp_path):
    # three Kinnan entries in a seven-player tournament with a cut of four: 3 * 4 / 7 = 1.714 expected cuts
    standings = (
        Standing("p0", "p0", 1, 0, 2, (KINNAN,), None),
        Standing("p1", "p1", 1, 0, 2, (KINNAN,), None),
        Standing("p2", "p2", 1, 0, 2, (KINNAN,), None),
    ) + tuple(Standing(f"o{i}", f"o{i}", 0, 0, 0, ("Tymna the Weaver",), None) for i in range(4))
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge([Tournament("t1", "Cup", 1_700_000_000, 4, standings, frozenset({"p0"}))])
    data = commander_data(snapshot, KINNAN)
    assert data["win rate"] == 33.3
    assert data["expected top cuts"] == 1.7
    assert data["conversion score"] == 58.3  # 100 * 1 cut / 1.714


def test_the_selection_gap_counts_only_tournaments_with_a_known_cut(tmp_path):
    def entries(prefix, count):
        return tuple(Standing(f"{prefix}{i}", f"{prefix}{i}", 1, 0, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(count))

    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    snapshot.merge(
        [
            Tournament("known", "A", 1_700_000_000, 4, entries("k", 30), frozenset({"k0"})),
            Tournament("nocut", "B", 1_700_000_100, 0, entries("n", 7), frozenset()),
            Tournament("unreported", "C", 1_700_000_200, 4, entries("u", 5), frozenset(), cut_known=False),
        ]
    )
    gap = summary_data(snapshot)["selection gap"]
    assert gap["all entries"] == 30 and gap["covered entries"] == 30
