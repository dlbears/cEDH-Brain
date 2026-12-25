"""Local bundle audit, staged import, replay and rollback. No network."""
import json
from pathlib import Path

import pytest

from cedh_brain.snapshot import Snapshot
from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.audit import audit_bundle
from cedh_brain.tournaments.bundle_import import BundleImportError, promote, rollback, stage_bundle
from cedh_brain.tournaments.cedh_events import write_known_cut
from scripts import audit_bundle as audit_script
from scripts import import_bundle as import_script

KINNAN = "Kinnan, Bonder Prodigy"


def _standing(player_id, standing, wins, draws, losses):
    return {
        "player_id": player_id,
        "player": player_id,
        "standing": standing,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "decklist_url": None,
        "commanders": (KINNAN,),
    }


def write_event(root: Path, tid: str, standings: list[dict], *, top_cut=None, members=()):
    root.mkdir(parents=True, exist_ok=True)
    database = Database(root / "tournaments.duckdb")
    database.save_tournament(tid, source="edhtop16", name=tid, started_at=1_800_000_000, standings=standings)
    database.close()
    if top_cut is not None:
        cuts = Database(root / "tournament-cuts.duckdb")
        write_known_cut(cuts, tid, top_cut, members)
        cuts.close()


def test_audit_counts_cut_states_without_printing_player_names(tmp_path, capsys):
    write_event(
        tmp_path / "bundle",
        "rumble",
        [_standing("a", 1, 2, 0, 0), _standing("b", 2, 1, 0, 1)],
        top_cut=1,
        members=("a",),
    )
    report = audit_bundle(tmp_path / "bundle" / "tournaments.duckdb")
    assert report.events == 1 and report.positive_cuts == 1 and report.cut_memberships == 1
    assert audit_script.main(["--snapshot", str(tmp_path / "bundle" / "tournaments.duckdb")]) == 0
    printed = capsys.readouterr().out
    assert "positive" in printed and "Ada" not in printed


def test_royal_rumble_membership_is_the_flagged_cut_not_a_round_roster():
    from cedh_brain.config import resolve_snapshot

    path = resolve_snapshot()
    if path.name != "tournaments.duckdb" or not path.exists():
        pytest.skip("committed bundle is not the active snapshot")
    snapshot = Snapshot(path)
    rumble = next(t for t in snapshot.tournaments() if t.tid == "the-royal-rumble-the-second-showdown-cedh-12k")
    grind = next(t for t in snapshot.tournaments() if t.tid == "grindhain-i-day-2")
    assert rumble.top_cut == 40 and rumble.cut_known and len(rumble.cut_player_ids) == 40
    assert grind.top_cut == 0 and grind.cut_known and grind.cut_player_ids == frozenset()


def test_replay_promote_and_rollback_restore_the_same_audit(tmp_path):
    live = tmp_path / "live"
    work = tmp_path / "work"
    first = tmp_path / "first"
    second = tmp_path / "second"
    write_event(first, "cup", [_standing("a", 1, 2, 0, 0)], top_cut=0)
    write_event(second, "cup", [_standing("a", 1, 2, 0, 0), _standing("b", 2, 1, 0, 1)], top_cut=1, members=("a",))
    stage_bundle(first, work)
    promote(work, live)
    before = audit_bundle(live / "tournaments.duckdb").to_dict()
    stage_bundle(first, work)
    replay = promote(work, live)
    assert replay["changed"] is False
    assert audit_bundle(live / "tournaments.duckdb").to_dict() == before
    stage_bundle(second, work)
    promote(work, live)
    assert audit_bundle(live / "tournaments.duckdb").events == 1
    assert audit_bundle(live / "tournaments.duckdb").positive_cuts == 1
    rollback(work, live)
    assert audit_bundle(live / "tournaments.duckdb").to_dict() == before


def test_a_malformed_or_mismatched_stage_cannot_replace_the_live_bundle(tmp_path):
    live = tmp_path / "live"
    work = tmp_path / "work"
    source = tmp_path / "source"
    write_event(source, "cup", [_standing("a", 1, 2, 0, 0)], top_cut=0)
    write_event(live, "cup", [_standing("a", 1, 2, 0, 0)], top_cut=0)
    stage_bundle(source, work)
    manifest = json.loads((work / "staging" / "manifest.json").read_text())
    manifest["files"][0]["sha256"] = "0" * 64
    (work / "staging" / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(BundleImportError):
        promote(work, live)
    assert audit_bundle(live / "tournaments.duckdb").entries == 1
    (work / "staging" / "manifest.json").write_text("{")
    assert import_script.main(["promote", "--work", str(work), "--live", str(live)]) == 1
    assert audit_bundle(live / "tournaments.duckdb").entries == 1
