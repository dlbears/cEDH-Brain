import json
import shutil

import pytest

from scripts import deck_compare as script
from tests.test_deck_report import small_store
from tests.test_rating_report import COMBOS, SAMPLE

FIRST = "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Sol Ring\n1 Counterspell\n2 Forest\n"
SECOND = "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n2 Sol Ring\n1 Beast Within\n1 Island\n"
THRASIOS = "// Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n// Main\n1 Sol Ring\n"


def combo_fetch(url, headers, body=None):
    assert "commanderspellbook" in url
    return COMBOS.read_bytes()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(script, "FETCH", combo_fetch)
    monkeypatch.setattr(script, "make_store", lambda: small_store())


def store_snapshot(tmp_path):
    path = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    path.parent.mkdir(parents=True)
    shutil.copyfile(SAMPLE, path)


def deck_file(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_snapshot_exits_one_with_the_exact_message(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(first), str(second)]) == 1
    path = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    assert f"no snapshot at {path}; run scripts/topdeck_fetch.py first" in capsys.readouterr().err


def test_an_unreadable_deck_exits_one(tmp_path, capsys):
    store_snapshot(tmp_path)
    second = deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(tmp_path / "missing.txt"), str(second)]) == 1
    assert "no such file" in capsys.readouterr().err


def test_an_empty_deck_exits_one(tmp_path, capsys):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", "  \n"), deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(first), str(second)]) == 1
    assert "no cards found" in capsys.readouterr().err


def test_a_normal_run_prints_each_section_and_the_credits(tmp_path, capsys):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(first), str(second)]) == 0
    out = capsys.readouterr().out
    headers = [line for line in out.splitlines() if line.startswith("== ")]
    assert headers == [
        "== Cards [exact] ==",
        "== Composition [counted] ==",
        "== Mana [counted] ==",
        "== Tags [counted] ==",
        "== Combos [exact] ==",
        "== Field ratings [estimate] ==",
    ]
    assert "only in first (1): Counterspell x1" in out
    assert "Combos from Commander Spellbook" in out
    assert "Card data from Scryfall" in out
    assert "Data provided by TopDeck.gg" in out


def test_json_is_the_report_as_plain_json(tmp_path, capsys):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(first), str(second), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["same_commanders"] is True
    assert [row["name"] for row in data["cards"]["only_first"]] == ["Counterspell"]
    assert data["cards"]["basic_lands"] == {"first": 2, "second": 1}
    expected = {"first", "second", "cards", "composition", "mana", "tags", "combos", "field_ratings", "credits"}
    assert set(data) >= expected


def test_different_commanders_are_reported_as_not_comparable(tmp_path, capsys):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", THRASIOS)
    assert script.main([str(first), str(second)]) == 0
    assert "not comparable with each other" in capsys.readouterr().out


def test_the_window_flags_reach_the_report(tmp_path, capsys):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    assert script.main([str(first), str(second), "--since-days", "30", "--min-players", "5"]) == 0
    assert "no ratings: field too small (0 decks, needs 30)" in capsys.readouterr().out
    assert script.main([str(first), str(second), "--all-time", "--min-players", "5"]) == 0
    assert "no ratings: field too small (0 decks, needs 30)" in capsys.readouterr().out
    assert script.main([str(first), str(second), "--all-time"]) == 0
    assert "(all time, exact)" in capsys.readouterr().out


def test_a_window_and_all_time_together_are_refused(tmp_path, capsys):
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    with pytest.raises(SystemExit):
        script.main([str(first), str(second), "--since-days", "30", "--all-time"])
    assert "not allowed with argument" in capsys.readouterr().err


def test_an_unsupported_link_exits_one_with_the_import_message(tmp_path, capsys):
    store_snapshot(tmp_path)
    second = deck_file(tmp_path, "b.txt", SECOND)
    assert script.main(["https://example.com/deck/123", str(second)]) == 1
    assert "cannot load a deck: unsupported link: https://example.com/deck/123" in capsys.readouterr().err


def test_a_nonpositive_min_players_is_rejected_by_the_parser(tmp_path, capsys):
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)
    with pytest.raises(SystemExit):
        script.main([str(first), str(second), "--min-players", "0"])
    assert "--min-players" in capsys.readouterr().err


def test_an_internal_error_propagates_out_of_main(monkeypatch, tmp_path):
    store_snapshot(tmp_path)
    first, second = deck_file(tmp_path, "a.txt", FIRST), deck_file(tmp_path, "b.txt", SECOND)

    def broken(*args, **kwargs):
        raise ValueError("bug in the comparison")

    monkeypatch.setattr(script, "deck_comparison", broken)
    with pytest.raises(ValueError, match="bug in the comparison"):
        script.main([str(first), str(second)])
