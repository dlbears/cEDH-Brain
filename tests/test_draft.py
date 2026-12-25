"""Build-specific drafts from observed lists. No network."""
from pathlib import Path

from cedh_brain.field.draft import build_draft
from cedh_brain.snapshot import Snapshot
from tests.workspace_support import KINNAN, PAIR, Client, start

PAIRS = Path(__file__).parent / "fixtures" / "field" / "pairs-sample.jsonl.gz"
KINNAN_SAMPLE = Path(__file__).parent / "fixtures" / "field" / "kinnan-sample.jsonl.gz"


def _snapshot(tmp_path, source):
    path = tmp_path / "snapshot.jsonl.gz"
    path.write_bytes(source.read_bytes())
    return Snapshot(path)


def test_kinnan_draft_is_a_verified_100_from_an_observed_list(tmp_path):
    report = build_draft(_snapshot(tmp_path, KINNAN_SAMPLE), [KINNAN], since_days=None, min_players=None)
    assert report["abstain"] is False
    assert report["card_count"] == 100
    names = {card["name"] for card in report["deck"]["cards"]} | {card["name"] for card in report["deck"]["commanders"]}
    assert KINNAN in names
    assert report["representative"]["tid"]
    assert all(slot["origin"] for slot in report["slots"])
    assert report["held_out"]["draft"]["held_out_lists"] >= 1
    assert "causes" not in report["note"]


def test_partner_draft_keeps_both_commanders(tmp_path):
    report = build_draft(_snapshot(tmp_path, PAIRS), PAIR, since_days=None, min_players=None)
    if report["abstain"]:
        assert report["reason"].startswith("n/a")
        return
    commanders = {card["name"] for card in report["deck"]["commanders"]}
    assert set(PAIR) <= commanders
    assert report["card_count"] == 100


def test_unknown_lock_abstains_without_inventing_a_card(tmp_path):
    report = build_draft(
        _snapshot(tmp_path, KINNAN_SAMPLE), [KINNAN], since_days=None, min_players=None, locked=("Black Lotus",)
    )
    assert report["abstain"] is True
    assert "never observed" in report["reason"]
    assert report["deck"] is None


def test_sparse_field_abstains_or_returns_100(tmp_path):
    report = build_draft(_snapshot(tmp_path, KINNAN_SAMPLE), ["Nobody, the Unplayed"], since_days=None, min_players=None)
    assert report["abstain"] is True
    assert report["reason"].startswith("n/a")


def test_draft_api_uses_the_window(tmp_path):
    running = start(tmp_path)
    try:
        client = Client(running.base)
        status, report = client.get("/api/analysis/draft?commander=Kinnan%2C%20Bonder%20Prodigy&all_time=1")
        assert status == 200
        assert report["abstain"] is False
        assert report["card_count"] == 100
        assert report["provenance"]
    finally:
        running.close()
