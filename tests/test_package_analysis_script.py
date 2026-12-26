"""scripts/package_analysis.py: the package report from a snapshot in a data directory, text or JSON, from --commander or --deck."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cedh_brain.snapshot import Snapshot, Standing, Tournament
from scripts import package_analysis as script

PAIR_LABEL = "Thrasios, Triton Hero / Tymna the Weaver"
PAIR_NAMES = ("Thrasios, Triton Hero", "Tymna the Weaver")
OTAWARA = "Otawara, Soaring City"
SOL_RING = "Sol Ring"
HEADERS = [
    "== Filter [exact] ==",
    "== Package [counted] ==",
    "== Matching versus the rest [estimate] ==",
    "== Trend [counted] ==",
    "== Best results [exact] ==",
    "== Elsewhere [estimate] ==",
]
DECK_TEXT = "// Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n// Main\n1 Sol Ring\n1 Otawara, Soaring City\n1 Forest\n"


def forbidden_fetch(url, headers, body=None):
    raise AssertionError(f"no network in tests: {url}")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(script, "FETCH", forbidden_fetch)


def standing(player, names, wins=2, draws=1, losses=1):
    """A complete 100-card standing of the pair: its named cards, then filler unique to the player."""
    cards = [(name, "", 1) for name in names] + [(f"Filler {player} {n}", "", 1) for n in range(98 - len(names))]
    return Standing(player, player, wins, draws, losses, PAIR_NAMES, tuple(cards))


def data_dir_with_snapshot(tmp_path: Path) -> Path:
    """Three decks of the pair: p0 holds Otawara, p1 Sol Ring, p2 both."""
    snapshot = Snapshot(tmp_path / "topdeck" / "snapshot.jsonl.gz")
    tournament = Tournament(
        "t1",
        "Cup",
        1_700_000_000,
        0,
        (standing("p0", [OTAWARA]), standing("p1", [SOL_RING]), standing("p2", [SOL_RING, OTAWARA])),
        frozenset(),
    )
    snapshot.merge([tournament])
    snapshot.save()
    return tmp_path


def deck_file(tmp_path: Path, text: str = DECK_TEXT) -> Path:
    path = tmp_path / "deck.txt"
    path.write_text(text, encoding="utf-8")
    return path


def headers(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("== ")]


def test_a_missing_snapshot_exits_one_with_the_exact_message(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    assert script.main(["--commander", PAIR_LABEL, "--include", OTAWARA, "--data", str(tmp_path)]) == 1
    path = tmp_path / "topdeck" / "snapshot.jsonl.gz"
    assert f"no snapshot at {path}; run scripts/topdeck_fetch.py first" in capsys.readouterr().err


def test_a_text_run_prints_the_six_sections_and_the_credit(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, "--include", OTAWARA, "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert headers(out) == HEADERS
    assert "matching decks: 2 of 3 in the field (counted)" in out
    assert "commander: Thrasios, Triton Hero / Tymna the Weaver" in out
    assert out.rstrip().endswith("Data provided by TopDeck.gg")


def test_the_json_run_prints_the_same_report_as_plain_data(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, "--include", OTAWARA, "--json", "--data", str(data)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["package"]["matching_decks"] == 2
    assert payload["package"]["field_decks"] == 3
    assert payload["filter"]["include"] == [OTAWARA]
    assert payload["filter"]["all_time"] is False
    assert payload["filter"]["since_days"] == 180
    assert payload["credits"] == ["Data provided by TopDeck.gg"]


def test_the_window_and_the_minimum_size_are_printed(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, "--include", OTAWARA, "--since-days", "30", "--min-players", "3", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "(last 30 days, exact)" in out
    assert "tournaments: at least 3 players (exact)" in out


def test_a_deck_takes_its_commanders_and_its_non_basic_cards_as_the_include_list(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    deck = deck_file(tmp_path)
    assert script.main(["--deck", str(deck), "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "commander: Thrasios, Triton Hero / Tymna the Weaver" in out
    assert f"includes: {OTAWARA}, {SOL_RING} (the deck must hold all of them)" in out
    assert "include source: the deck's main-deck cards, without basic lands and commanders" in out
    assert "matching decks: 1 of 3 in the field (counted)" in out


def test_include_on_the_command_line_replaces_the_deck_cards(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    deck = deck_file(tmp_path)
    assert script.main(["--deck", str(deck), "--include", SOL_RING, "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert f"includes: {SOL_RING} (the deck must hold all of them)" in out
    assert "include source" not in out


def test_a_deck_list_that_matches_no_deck_says_so_plainly(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    deck = deck_file(tmp_path, "// Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n// Main\n1 Ghost Card\n")
    assert script.main(["--deck", str(deck), "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "matching decks: 0 of 3 in the field (counted)" in out
    assert "note: Ghost Card: never seen in this field" in out
    assert "note: no deck matches this package, so there are no figures for it" in out


def test_a_commander_with_no_decks_prints_n_a_for_the_share(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", "Kinnan, Bonder Prodigy", "--include", OTAWARA, "--all-time", "--data", str(data)]) == 0
    assert "share of the field's decks: n/a (the field has no decks)" in capsys.readouterr().out


@pytest.mark.parametrize("filter_args", [[], ["--any", OTAWARA]])
def test_a_package_with_no_include_or_exclude_card_exits_one(tmp_path, capsys, filter_args):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, *filter_args, "--all-time", "--data", str(data)]) == 1
    assert "name at least one --include or --exclude card" in capsys.readouterr().err


def test_a_deck_with_only_basic_lands_exits_one_and_says_why(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    deck = deck_file(tmp_path, "// Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n// Main\n1 Forest\n")
    assert script.main(["--deck", str(deck), "--all-time", "--data", str(data)]) == 1
    assert "the deck has no main-deck non-basic cards: name at least one --include or --exclude card" in capsys.readouterr().err


def test_an_exclude_card_alone_is_a_filter_and_runs(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, "--exclude", OTAWARA, "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert f"excludes: {OTAWARA} (the deck must hold none of them)" in out
    assert "matching decks: 1 of 3 in the field (counted)" in out


def test_a_deck_with_no_commander_exits_one(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    deck = deck_file(tmp_path, "// Main\n1 Sol Ring\n")
    assert script.main(["--deck", str(deck), "--data", str(data)]) == 1
    assert "the deck names no commander" in capsys.readouterr().err


def test_an_empty_commander_exits_one(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", " / ", "--data", str(data)]) == 1
    assert "the commander is empty" in capsys.readouterr().err


def test_a_basic_land_in_the_include_list_exits_one_with_the_reason(tmp_path, capsys):
    data = data_dir_with_snapshot(tmp_path)
    assert script.main(["--commander", PAIR_LABEL, "--include", "Forest", "--data", str(data)]) == 1
    assert "basic lands are not tracked" in capsys.readouterr().err


def test_commander_and_deck_are_mutually_exclusive(tmp_path, capsys):
    deck = deck_file(tmp_path)
    with pytest.raises(SystemExit):
        script.main(["--commander", PAIR_LABEL, "--deck", str(deck)])
    assert "not allowed with argument" in capsys.readouterr().err


def test_one_of_commander_or_deck_is_required(capsys):
    with pytest.raises(SystemExit):
        script.main([])
    assert "--commander" in capsys.readouterr().err


def test_since_days_and_all_time_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit):
        script.main(["--commander", PAIR_LABEL, "--since-days", "30", "--all-time"])
    assert "not allowed with argument" in capsys.readouterr().err


def test_a_nonpositive_min_players_is_rejected_by_the_parser(capsys):
    with pytest.raises(SystemExit):
        script.main(["--commander", PAIR_LABEL, "--min-players", "0"])
    assert "--min-players" in capsys.readouterr().err
