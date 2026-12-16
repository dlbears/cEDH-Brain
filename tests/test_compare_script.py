import io
from contextlib import redirect_stdout

from cedh_brain.snapshot import Snapshot, Standing, Tournament
from scripts import topdeck_compare

KINNAN = "Kinnan, Bonder Prodigy"


def saved(tmp_path, tournaments):
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge(tournaments)
    snapshot.save()
    return path


def test_compare_prints_statistics_with_sample_sizes(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    cut = frozenset(f"p{i}" for i in range(3))
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 4, standings, cut)])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    text = out.getvalue()
    assert "entries: 30" in text
    assert "not enough data" not in text
    assert "Data provided by TopDeck.gg" in text


def test_compare_does_not_read_a_swiss_win_as_a_top_cut(tmp_path):
    winner = Standing("p", "p", 3, 0, 0, (KINNAN,), (("Forest", "0c", 99),))
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, None, (winner,), frozenset(), cut_known=False)])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    text = out.getvalue()
    assert "draw rate: 0.0% (3 games, counted)" in text
    assert "conversion rate: n/a (no entries in tournaments with a known top cut; a Swiss standing is not a top cut)" in text
    assert "selection gap: n/a (no tournament has a known top cut; a Swiss standing is not a top cut)" in text
    assert "0 tournaments with a known top cut (exact)" in text


def test_compare_labels_a_small_sample(tmp_path):
    one = Standing("p0", "p0", 0, 0, 0, (KINNAN,), (("Forest", "0c", 99),))
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 0, (one,), frozenset())])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    assert "not enough data" in out.getvalue()


def test_compare_says_not_comparable_when_the_snapshot_is_shorter(tmp_path):
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 0, (), frozenset())])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN, reference_entries=3273, reference_days=180)
    assert "not comparable" in out.getvalue()


def test_compare_labels_every_number_with_its_sample(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 4, standings, frozenset({"p0"}))])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    text = out.getvalue()
    assert "2023-11-14" in text
    assert "entries, exact" in text
    assert "games, counted" in text
    assert "draw rate:" in text
    assert "entries with a deck, counted" in text
    assert "entries in tournaments with a known top cut, estimate" in text
    assert "30-day slices:" in text
    assert "window coverage:" in text
    assert "covered entries, estimate" in text
    assert "entries with a known cut, estimate" in text


def test_compare_says_no_tournaments_for_an_empty_snapshot(tmp_path):
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(tmp_path / "missing.jsonl.gz", KINNAN)
    text = out.getvalue()
    assert "no tournaments" in text
    assert "0 to 0" not in text


def test_compare_can_look_at_the_last_days_only(tmp_path):
    day = 86_400
    mine = lambda wins: Standing("p", "p", wins, 0, 0, (KINNAN,), (("Forest", "0c", 99),))
    path = saved(
        tmp_path,
        [
            Tournament("old", "Old", 1_700_000_000, 0, (mine(0),), frozenset()),
            Tournament("new", "New", 1_700_000_000 + 400 * day, 0, (mine(3),), frozenset()),
        ],
    )
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN, since_days=30)
    text = out.getvalue()
    assert "window: last 30 days" in text
    assert "entries: 1 (" in text
    assert "win rate: 100.0% (3 games" in text


THRASIOS = "Thrasios, Triton Hero"
TYMNA = "Tymna the Weaver"


def pair_tournament(tid, started_at, size):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 1, 0, 0, (THRASIOS, TYMNA), (("Forest", "0c", 98),)) for i in range(size)
    )
    return Tournament(tid, tid, started_at, 0, standings, frozenset())


def test_compare_accepts_a_pair_label(tmp_path):
    path = saved(tmp_path, [pair_tournament("big", 1_700_000_100, 30)])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, f"{THRASIOS} / {TYMNA}")
    text = out.getvalue()
    assert "entries: 30 (" in text
    assert f"{THRASIOS} / {TYMNA}" in text


def test_compare_accepts_a_pair_label_and_a_minimum_size(tmp_path):
    path = saved(
        tmp_path,
        [pair_tournament("small", 1_700_000_000, 4), pair_tournament("big", 1_700_000_100, 30)],
    )
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, f"{THRASIOS} / {TYMNA}", min_players=30)
    text = out.getvalue()
    assert "entries: 30 (" in text
    assert "tournaments of 30+ players" in text
    assert f"{THRASIOS} / {TYMNA}" in text


def test_compare_accepts_an_iterable_of_names(tmp_path):
    path = saved(tmp_path, [pair_tournament("big", 1_700_000_000, 30)])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, (THRASIOS, TYMNA))
    assert "entries: 30 (" in out.getvalue()


def test_compare_does_not_count_a_deck_that_shares_only_one_commander(tmp_path):
    standings = (
        Standing("solo", "solo", 1, 0, 0, (THRASIOS,), (("Forest", "0c", 99),)),
        Standing("pair", "pair", 1, 0, 0, (THRASIOS, TYMNA), (("Forest", "0c", 98),)),
    )
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 0, standings, frozenset())])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, f"{THRASIOS} / {TYMNA}")
    assert "entries: 1 (" in out.getvalue()


def test_the_minimum_size_also_filters_the_entries_compared_with_a_saved_page(tmp_path):
    day = 86_400
    path = saved(
        tmp_path,
        [
            pair_tournament("old", 1_700_000_000, 5),
            pair_tournament("small", 1_700_000_000 + 200 * day, 4),
            pair_tournament("big", 1_700_000_000 + 200 * day + 100, 30),
        ],
    )
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(
            path, (THRASIOS, TYMNA), reference_entries=40, reference_days=180, min_players=30
        )
    assert "last 180 days: 30 entries (30 entries, exact); reference 40" in out.getvalue()


def test_the_command_line_refuses_a_minimum_size_below_one(monkeypatch, capsys):
    import pytest

    monkeypatch.setattr("sys.argv", ["topdeck_compare", "--commander", KINNAN, "--min-players", "-3"])
    with pytest.raises(SystemExit):
        topdeck_compare.main()
    assert "--min-players" in capsys.readouterr().err


def test_a_missing_snapshot_exits_one_with_what_is_missing_and_how_to_get_it(tmp_path, capsys):
    path = tmp_path / "topdeck" / "snapshot.jsonl.gz"
    assert topdeck_compare.main(["--commander", KINNAN, "--snapshot", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"no snapshot at {path}; run scripts/topdeck_fetch.py first" in captured.err
    assert "TOPDECK_API_KEY" in captured.err and "README.md" in captured.err


def test_a_saved_snapshot_is_reported_and_exits_zero(tmp_path, capsys):
    standings = tuple(Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(3))
    path = saved(tmp_path, [Tournament("t1", "T1", 1_700_000_000, 0, standings, frozenset())])
    assert topdeck_compare.main(["--commander", KINNAN, "--snapshot", str(path)]) == 0
    assert "entries: 3 (3 entries, exact)" in capsys.readouterr().out
