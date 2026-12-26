"""scripts/primer.py: the primer from the saved reports, narrative sections written and marked stale, offline."""
from __future__ import annotations

import pytest

from scripts import primer as script
from tests.test_deck_ratings_script import TEXT, deck_file, store_snapshot
from tests.test_deck_report import small_store
from tests.test_rating_report import combo_fetch

SECTION = "Play style"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(script, "FETCH", combo_fetch)
    monkeypatch.setattr(script, "make_store", lambda: small_store())


@pytest.fixture
def snapshot(tmp_path):
    store_snapshot(tmp_path)
    return tmp_path


def run(argv, capsys):
    code = script.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_the_primer_prints_the_calculated_sections_of_both_reports(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    code, out, _ = run([str(path)], capsys)
    assert code == 0
    headings = [line for line in out.splitlines() if line.startswith("## ")]
    assert "## Legality [exact]" in headings
    assert "## Composition [exact]" in headings
    assert "## Field [exact]" in headings
    assert "## Card ratings [estimate]" in headings
    assert "not saved" in out
    assert "No narrative sections yet." in out


def test_a_written_section_is_current_for_the_same_deck(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    narrative = snapshot / "primer.json"
    text = snapshot / "section.txt"
    text.write_text("Plays a compact combo shell.", encoding="utf-8")
    assert run([str(path), "--narrative", str(narrative), "--set-section", SECTION, "--text-file", str(text)], capsys)[0] == 0
    code, out, _ = run([str(path), "--narrative", str(narrative)], capsys)
    assert code == 0
    assert f"### {SECTION} (current: written for this deck)" in out
    assert "Plays a compact combo shell." in out


def test_a_changed_deck_recalculates_and_marks_the_narrative_stale(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    narrative = snapshot / "primer.json"
    text = snapshot / "section.txt"
    text.write_text("Plays a compact combo shell.", encoding="utf-8")
    run([str(path), "--narrative", str(narrative), "--set-section", SECTION, "--text-file", str(text)], capsys)
    before = run([str(path)], capsys)[1]
    path.write_text(TEXT + "1 Basalt Monolith\n", encoding="utf-8")
    code, after, _ = run([str(path), "--narrative", str(narrative)], capsys)
    assert code == 0
    assert f"### {SECTION} STALE: written for fingerprint" in after
    assert "Plays a compact combo shell." in after
    assert before.split("## Narrative")[0] != after.split("## Narrative")[0]


def test_setting_a_section_needs_the_narrative_file(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    text = snapshot / "section.txt"
    text.write_text("text", encoding="utf-8")
    code, _, err = run([str(path), "--set-section", SECTION, "--text-file", str(text)], capsys)
    assert code == 1
    assert "--set-section needs --narrative PATH" in err


def test_an_empty_section_text_is_refused(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    text = snapshot / "section.txt"
    text.write_text("   \n", encoding="utf-8")
    code, _, err = run([str(path), "--narrative", str(snapshot / "p.json"), "--set-section", SECTION, "--text-file", str(text)], capsys)
    assert code == 1
    assert "the section text is empty" in err


def test_a_text_file_without_a_section_title_is_a_usage_error(snapshot, capsys):
    path = deck_file(snapshot, TEXT)
    with pytest.raises(SystemExit) as stop:
        script.main([str(path), "--text-file", "x.txt"])
    assert stop.value.code == 2


def test_a_missing_snapshot_exits_one_with_the_message(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    path = deck_file(tmp_path, TEXT)
    code, _, err = run([str(path)], capsys)
    assert code == 1
    assert "no snapshot at" in err


def test_a_saved_deck_is_primed_from_the_store_with_its_version(snapshot, capsys):
    import dataclasses

    from cedh_brain.config import data_dir
    from cedh_brain.store.decks import DeckStore
    from tests.test_suggestions import Clock, hundred_cards

    store = DeckStore(data_dir() / "decks", clock=Clock())
    deck_id = store.create("Kinnan", hundred_cards(), source="pasted text").deck_id
    code, out, _ = run(["--deck-id", deck_id], capsys)
    assert code == 0
    assert "saved as version 1" in out
    narrative = data_dir() / "p.json"
    text = data_dir() / "s.txt"
    text.write_text("Compact and fast.", encoding="utf-8")
    run(["--deck-id", deck_id, "--narrative", str(narrative), "--set-section", SECTION, "--text-file", str(text)], capsys)
    latest = store.load(deck_id)
    changed = dataclasses.replace(latest.deck, cards=latest.deck.cards + (latest.deck.cards[-1],))
    store.save_version(deck_id, changed, note="a second Forest", base_version=1)
    code, out, _ = run(["--deck-id", deck_id, "--narrative", str(narrative)], capsys)
    assert code == 0
    assert "STALE: written for version 1" in out
    assert "Compact and fast." in out
