"""The local replay script reads the archive and writes an editable watchlist. It never opens chat."""
from __future__ import annotations

import json

from cedh_brain.config import tournament_db_path
from cedh_brain.snapshot import Snapshot
from scripts.pulse_replay import main
from tests.pulse_support import KINNAN, complete_cards, standing, tournament


def test_replay_prints_the_kinnan_archive_movement(tmp_path, capsys):
    code = main(["--snapshot", str(tournament_db_path()), "--data", str(tmp_path), "--commander", "Kinnan, Bonder Prodigy", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["chat"] == "off"
    profile = payload["profiles"][0]
    assert profile["movement"]["previous"]["lists"] == 13
    assert profile["movement"]["previous"]["of"] == 310
    assert profile["movement"]["recent"]["lists"] == 71
    assert profile["movement"]["recent"]["of"] == 328
    assert profile["pairs"]["distinct_pairs"] == 1
    assert (tmp_path / "pulse" / "watchlist.json").is_file()


def test_replay_watchlist_edits_persist(tmp_path, capsys):
    start = 1_790_000_000
    rows = [standing(f"p{i}", KINNAN, complete_cards("Sol Ring"), player_id=f"p{i}") for i in range(32)]
    snap = Snapshot(tmp_path / "s.jsonl.gz")
    snap.merge([tournament("e1", start, rows)])
    snap.save()
    assert main(["--snapshot", str(tmp_path / "s.jsonl.gz"), "--data", str(tmp_path), "--seed", "--json"]) == 0
    capsys.readouterr()
    assert main(["--snapshot", str(tmp_path / "s.jsonl.gz"), "--data", str(tmp_path), "--pause", "Kinnan, Bonder Prodigy", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    paused = [watch for watch in payload["watches"] if watch["commander_key"] == "Kinnan, Bonder Prodigy"]
    assert paused and paused[0]["paused"] is True
