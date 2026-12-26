"""Field replay freezes inputs before the cutoff. No network."""
from pathlib import Path

from cedh_brain.field.replay import field_replay, save_evidence
from cedh_brain.snapshot import Snapshot
from tests.workspace_support import KINNAN, Client, start

SAMPLE = Path(__file__).parent / "fixtures" / "field" / "kinnan-sample.jsonl.gz"


def test_replay_does_not_use_later_events_to_build(tmp_path):
    snapshot = Snapshot(SAMPLE)
    span = snapshot.span()
    cutoff = span[0] + (span[1] - span[0]) // 2
    report = field_replay(snapshot, [KINNAN], cutoff=cutoff, pod=(KINNAN,), revision="test")
    assert report["abstain"] is False
    assert report["windows"]
    window = report["windows"][0]
    assert window["cutoff"] == cutoff
    assert window["cutoff_day"] and len(window["cutoff_day"]) == 10
    assert "not used" in window["leakage"]
    assert "matchup odds" in report["note"]
    assert report["pod_overlay"][0]["reading"].startswith("observed prevalence")
    assert "default recommendation" in report["recommendation"] or report["promote"] is True
    saved = save_evidence(tmp_path / "evidence", report)
    assert saved["saved"] is True
    text = (tmp_path / "evidence" / saved["path"]).read_text()
    assert "matchup odds" in text
    assert report["revision"] == "test"


def test_replay_api_saves_a_local_record(tmp_path):
    running = start(tmp_path)
    try:
        client = Client(running.base)
        status, report = client.get("/api/analysis/replay?commander=Kinnan%2C%20Bonder%20Prodigy&all_time=1")
        assert status == 200
        assert report["windows"]
        status, saved = client.post("/api/analysis/replay?all_time=1", {"commander": KINNAN, "save": True})
        assert status == 200
        assert saved["evidence"]["saved"] is True
        assert (running.data_dir / "evidence" / saved["evidence"]["path"]).is_file()
    finally:
        running.close()
