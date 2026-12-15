"""scripts/card_rules.py: text and JSON output for named cards and rule numbers, offline, from saved fixtures."""
from __future__ import annotations

import json

import pytest

from scripts import card_rules as script
from tests.test_card_rules import RULES_EXCERPT, _responses


def forbidden_fetch(url, headers, body=None):
    raise AssertionError(f"no network in tests: {url}")


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    monkeypatch.setattr(script, "FETCH", forbidden_fetch)
    return tmp_path


def run(monkeypatch, capsys, argv, responses=None):
    if responses is not None:
        monkeypatch.setattr(script, "FETCH", responses)
    code = script.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_text_output_labels_each_card_and_its_dates(data, monkeypatch, capsys):
    code, out, _ = run(
        monkeypatch, capsys, ["Kinnan, Bonder Prodigy", "--rules", str(RULES_EXCERPT)], _responses()
    )
    assert code == 0
    assert "== Kinnan, Bonder Prodigy [exact] ==" in out
    assert "Commander legality: legal" in out
    assert "- date not saved: You’re “tapping a permanent for mana”" in out
    assert "Card data and rulings from Scryfall" in out
    assert "Comprehensive Rules" not in out


def test_json_output_has_the_card_rules_and_dates(data, monkeypatch, capsys):
    code, out, _ = run(
        monkeypatch,
        capsys,
        ["Kinnan, Bonder Prodigy", "--rule", "704.5k", "--rules", str(RULES_EXCERPT), "--json"],
        _responses(),
    )
    data_out = json.loads(out)
    assert code == 0
    assert data_out["cards"][0]["oracle_text"].startswith("Whenever you tap")
    assert data_out["rules"][0]["lines"][0]["number"] == "704.5k"
    assert data_out["rules_effective"] == "November 6, 2026"


def test_an_unknown_card_is_reported_not_dropped(data, monkeypatch, capsys):
    code, out, _ = run(monkeypatch, capsys, ["Not A Card", "--rules", str(RULES_EXCERPT)], _responses())
    assert code == 0
    assert "== Not A Card [n/a] ==" in out
    assert "check the spelling" in out


def test_a_missing_rules_copy_is_said_with_its_path(data, monkeypatch, capsys):
    missing = data / "nowhere" / "rules.txt"
    code, out, _ = run(monkeypatch, capsys, ["--rule", "704.5k", "--rules", str(missing)], _responses())
    assert code == 0
    assert f"no saved copy of the Comprehensive Rules at {missing}" in out
    assert "download the TXT version from magic.wizards.com/en/rules and save it there" in out


def test_no_card_and_no_rule_is_a_usage_error(data, monkeypatch, capsys):
    with pytest.raises(SystemExit) as stop:
        script.main([])
    assert stop.value.code == 2


def test_the_default_rules_copy_is_in_the_data_folder(data, monkeypatch, capsys):
    copy = data / "rules" / "comprehensive-rules.txt"
    copy.parent.mkdir()
    copy.write_text(RULES_EXCERPT.read_text(encoding="utf-8"), encoding="utf-8")
    code, out, _ = run(monkeypatch, capsys, ["--rule", "704.5a"], forbidden_fetch)
    assert code == 0
    assert "704.5a: If a player has 0 or less life" in out


def test_a_card_lookup_failure_exits_one_with_the_reason(data, monkeypatch, capsys):
    def broken(url, headers, body=None):
        raise OSError("connection refused")

    code, _, err = run(monkeypatch, capsys, ["Sol Ring"], broken)
    assert code == 1
    assert "cannot read card data" in err
