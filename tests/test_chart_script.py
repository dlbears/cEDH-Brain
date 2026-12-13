"""scripts/chart.py: the chat visuals, drawn from the same chart data and report numbers as the page."""
from __future__ import annotations

import json

import pytest

from cedh_brain.importers.load import load_deck
from scripts import chart as script
from tests.test_deck_ratings_script import TEXT, deck_file, store_snapshot
from tests.test_deck_report import small_store
from tests.test_rating_report import combo_fetch


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(script, "FETCH", combo_fetch)
    monkeypatch.setattr(script, "make_store", lambda: small_store())


@pytest.fixture
def deck(tmp_path):
    store_snapshot(tmp_path)
    return deck_file(tmp_path, TEXT)


def run(capsys, argv):
    code = script.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_ratings_draws_one_marker_per_card_with_its_number(deck, capsys):
    code, out, _ = run(capsys, ["ratings", str(deck)])
    assert code == 0
    assert "<svg" in out and "</svg>" in out
    labels = ["Sol Ring", "Counterspell", "Beast Within"]
    assert all(label in out for label in labels)
    assert "associated with" in out or "n/a" in out


def test_ratings_json_carries_the_report_numbers(deck, capsys):
    _, out, _ = run(capsys, ["ratings", str(deck), "--json"])
    chart = json.loads(out)
    assert chart["kind"] == "forest"
    assert chart["basis"] == "estimate"
    assert chart["unit"] == "points"
    # the drawn values are the report's shrunk differences, card for card
    from pathlib import Path

    from cedh_brain.config import data_dir, snapshot_path
    from cedh_brain.field.rating_report import rating_report_of
    from cedh_brain.snapshot import Snapshot

    deck_object = load_deck(Path(str(deck)).read_text(encoding="utf-8"), script.FETCH)
    report = rating_report_of(
        deck_object,
        Snapshot(snapshot_path()),
        small_store(),
        data_dir() / "combos",
        script.FETCH,
    )
    by_name = {row["name"]: row for row in report.to_dict()["ratings"]}
    for label, value in zip(chart["x"], chart["y"]):
        expected = by_name[label]["win_delta"]
        assert value == (None if expected is None else expected["shrunk"])


def test_composition_draws_the_type_bars_and_the_curve(deck, capsys):
    code, out, _ = run(capsys, ["composition", str(deck)])
    assert code == 0 and "<svg" in out
    code, out, _ = run(capsys, ["curve", str(deck)])
    assert code == 0 and "<svg" in out
    assert "Mana value" in out or "field mean" in out


def test_the_table_twin_keeps_unknown_rows_visible(deck, capsys):
    _, out, _ = run(capsys, ["ratings", str(deck), "--json"])
    chart = json.loads(out)
    assert chart["table"][0][0] == "label"
    labels_with_value = [label for label, value in zip(chart["x"], chart["y"]) if value is not None]
    labels_without = [label for label, value in zip(chart["x"], chart["y"]) if value is None]
    text = "\n".join(" | ".join(row) for row in chart["table"])
    assert all(label in text for label in labels_with_value)
    assert all("n/a (" in text for _ in labels_without) or not labels_without


def test_an_unknown_kind_is_a_usage_error(deck, capsys):
    with pytest.raises(SystemExit) as stop:
        script.main(["nope", str(deck)])
    assert stop.value.code == 2
