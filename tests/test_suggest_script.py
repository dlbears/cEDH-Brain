"""scripts/suggest.py: the builder's pending suggestions for a saved deck, offline, through the real store."""
from __future__ import annotations

import pytest

from scripts import suggest as script
from tests.test_suggestions import hundred_cards


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture
def deck_id(data):
    store = script.deck_store()
    return store.create("Kinnan", hundred_cards(), source="pasted text").deck_id


def run(capsys, argv):
    code = script.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_add_stores_a_pending_suggestion_and_leaves_the_deck_alone(data, deck_id, capsys):
    before = script.deck_store().history(deck_id)
    code, out, _ = run(
        capsys,
        ["add", deck_id, "--out", "Llanowar Elves", "--in", "Sol Ring", "--reason", "sol ring ramps harder", "--author", "builder"],
    )
    assert code == 0
    assert "pending" in out and "Llanowar Elves" in out and "Sol Ring" in out
    assert "builder" in out
    after = script.deck_store().history(deck_id)
    assert after.versions == before.versions  # creating a suggestion changes nothing about the deck


def test_add_defaults_the_author_to_the_builder(data, deck_id, capsys):
    code, out, _ = run(capsys, ["add", deck_id, "--out", "Llanowar Elves", "--in", "Sol Ring", "--reason", "more ramp"])
    assert code == 0
    assert "builder" in out


def test_list_shows_the_reason_and_the_base_version(data, deck_id, capsys):
    script.main(["add", deck_id, "--out", "Forest", "--in", "Island", "--reason", "blue sources for Kinnan"])
    code, out, _ = run(capsys, ["list", deck_id])
    assert code == 0
    assert "pending" in out and "base version 1" in out
    assert "blue sources for Kinnan" in out
    code, out, _ = run(capsys, ["list", deck_id, "--status", "applied"])
    assert code == 0 and out.strip() == ""


def test_show_names_the_base_version_and_the_status(data, deck_id, capsys):
    script.main(["add", deck_id, "--out", "Forest", "--in", "Island", "--reason", "blue sources"])
    code, out, _ = run(capsys, ["show", deck_id, "s0001"])
    assert code == 0
    assert "base version 1" in out and "pending" in out and "s0001" in out


def test_an_unknown_deck_is_refused_with_its_id(data, capsys):
    code, _, err = run(capsys, ["list", "no-such-deck"])
    assert code == 1
    assert "no-such-deck" in err


def test_both_cards_empty_is_refused(data, deck_id, capsys):
    code, _, err = run(capsys, ["add", deck_id, "--reason", "just a note"])
    assert code == 1
    assert "a suggestion needs a card to take out or a card to put in" in err


def test_a_missing_reason_is_refused(data, deck_id, capsys):
    code, _, err = run(capsys, ["add", deck_id, "--out", "Forest", "--in", "Island"])
    assert code == 1
    assert "reason" in err


def test_an_unknown_suggestion_id_is_refused(data, deck_id, capsys):
    script.main(["add", deck_id, "--out", "Forest", "--in", "Island", "--reason", "blue sources"])
    code, _, err = run(capsys, ["show", deck_id, "s9999"])
    assert code == 1
    assert "s9999" in err


def test_a_bad_status_filter_is_a_usage_error(data, deck_id, capsys):
    with pytest.raises(SystemExit) as stop:
        script.main(["list", deck_id, "--status", "maybe"])
    assert stop.value.code == 2


def test_add_needs_a_subcommand(data, capsys):
    with pytest.raises(SystemExit) as stop:
        script.main([])
    assert stop.value.code == 2
