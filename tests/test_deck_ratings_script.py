import json
import shutil

import pytest

from scripts import deck_ratings as script
from tests.test_deck_report import TEXT, small_store
from tests.test_rating_report import SAMPLE, combo_fetch

TYMNA_TEXT = "// Commander\n1 Tymna the Weaver\n// Main\n1 Sol Ring\n1 Forest\n"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(script, "FETCH", combo_fetch)
    monkeypatch.setattr(script, "make_store", lambda: small_store())


def store_snapshot(tmp_path):
    path = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    path.parent.mkdir(parents=True)
    shutil.copyfile(SAMPLE, path)


def deck_file(tmp_path, text):
    path = tmp_path / "deck.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_snapshot_exits_one_with_the_exact_message(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    path = deck_file(tmp_path, TEXT)
    assert script.main([str(path)]) == 1
    path = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    literal = f"no snapshot at {path}; run scripts/topdeck_fetch.py first"
    assert literal in capsys.readouterr().err


def test_an_unreadable_deck_exits_one(tmp_path, capsys):
    store_snapshot(tmp_path)
    assert script.main([str(tmp_path / "missing.txt")]) == 1
    assert "no such file" in capsys.readouterr().err


def test_an_empty_deck_exits_one(tmp_path, capsys):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, "  \n")
    assert script.main([str(path)]) == 1
    assert "no cards found" in capsys.readouterr().err


def test_a_normal_run_prints_the_six_sections_and_credits(tmp_path, capsys):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TEXT)
    assert script.main([str(path)]) == 0
    out = capsys.readouterr().out
    headers = [line for line in out.splitlines() if line.startswith("== ")]
    assert headers == [
        "== Field [exact] ==",
        "== Composition against the field [counted] ==",
        "== Card ratings [estimate] ==",
        "== Insights [estimate] ==",
        "== Associations [estimate] ==",
        "== Combos against the field [estimate] ==",
    ]
    assert "Data provided by TopDeck.gg" in out
    assert "Combos from Commander Spellbook" in out
    assert "Card data from Scryfall" in out
    assert "decks: 289 (exact)" in out


def test_a_commander_absent_from_the_snapshot_exits_zero_and_says_so(tmp_path, capsys):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TYMNA_TEXT)
    assert script.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "no field data for Tymna the Weaver in the last 180 days (0 decks)" in out
    assert "Combos from Commander Spellbook" not in out


def test_the_window_flag_changes_the_reported_window(tmp_path, capsys):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TEXT)
    assert script.main([str(path), "--since-days", "30"]) == 0
    out = capsys.readouterr().out
    assert "(30 days, exact)" in out


def test_an_internal_error_propagates_out_of_main(monkeypatch, tmp_path):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TEXT)

    def broken(*args, **kwargs):
        raise ValueError("bug in the report")

    monkeypatch.setattr(script, "rating_report", broken)
    with pytest.raises(ValueError, match="bug in the report"):
        script.main([str(path)])


def test_a_negative_window_is_rejected_by_the_parser(tmp_path):
    path = deck_file(tmp_path, TEXT)
    with pytest.raises(SystemExit):
        script.main([str(path), "--since-days", "-5"])


def test_min_players_and_all_time_reach_the_report(monkeypatch, tmp_path):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TEXT)
    captured = {}

    class Report:
        credits = ()

        def sections(self):
            return []

    def fake(*args, **kwargs):
        captured.update(kwargs)
        return Report()

    monkeypatch.setattr(script, "rating_report", fake)
    assert script.main([str(path), "--min-players", "50", "--all-time"]) == 0
    assert captured["min_players"] == 50
    assert captured["since_days"] is None


def test_a_nonpositive_min_players_is_rejected_by_the_parser(tmp_path, capsys):
    path = deck_file(tmp_path, TEXT)
    with pytest.raises(SystemExit):
        script.main([str(path), "--min-players", "0"])
    assert "--min-players" in capsys.readouterr().err


def test_a_window_and_all_time_together_are_refused(tmp_path, capsys):
    path = deck_file(tmp_path, TEXT)
    with pytest.raises(SystemExit):
        script.main([str(path), "--since-days", "30", "--all-time"])
    assert "not allowed with argument" in capsys.readouterr().err


def test_json_carries_the_field_size_the_text_report_prints(tmp_path, capsys):
    store_snapshot(tmp_path)
    path = deck_file(tmp_path, TEXT)
    assert script.main([str(path)]) == 0
    assert "decks: 289 (exact)" in capsys.readouterr().out
    assert script.main([str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert set(data) >= {"field", "ratings", "insights", "associations", "composition", "deck_combos", "credits"}
    assert data["field"]["decks"] == 289
