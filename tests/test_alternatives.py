"""Exclusive package alternatives. No network."""
from cedh_brain.field.alternatives import package_alternatives
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from tests.workspace_support import KINNAN, Client, start

FILL = tuple((f"Card {index}", None, 1) for index in range(1, 90))


def _cards(package):
    extra = (("Sol Ring", None, 1), ("Forest", None, 9), (package, None, 1))
    return extra + FILL[:88]


def _standing(player, package, wins, losses=1):
    return Standing(player, player, wins, 0, losses, (KINNAN,), _cards(package))


def _fixture(path):
    tournaments = []
    # Repeated pilots: early events favour package A on entry weight; latest lists favour B.
    for event in range(12):
        standings = []
        for pilot in range(6):
            if event < 10:
                standings.append(_standing(f"a{pilot}", "Package A", 4, 0))
                standings.append(_standing(f"b{pilot}", "Package B", 0, 4))
            else:
                standings.append(_standing(f"a{pilot}", "Package A", 0, 4))
                standings.append(_standing(f"b{pilot}", "Package B", 4, 0))
        tournaments.append(Tournament(f"t{event}", f"Event {event}", 1_700_000_000 + event * 86400, 0, tuple(standings), frozenset(), False))
    snapshot = Snapshot(path, tournaments)
    snapshot._unsaved = 1
    snapshot.save()
    return Snapshot(path)


def test_exclusive_packages_report_cohorts_overlap_and_do_not_sum_card_deltas(tmp_path):
    snapshot = _fixture(tmp_path / "alt.jsonl.gz")
    report = package_alternatives(snapshot, [KINNAN], since_days=None, min_players=None)
    assert report["abstain"] is False
    assert report["proposals"]
    text = report["note"]
    assert "not added" in text
    supported = [item for item in report["proposals"] if item.get("supported")]
    assert supported
    assert any(item["latest_per_pilot"]["sign_reversal"] for item in supported)
    for proposal in report["proposals"]:
        assert "preview" in proposal or proposal["supported"] is False
        if proposal.get("supported"):
            assert proposal["revert"]
            assert proposal["unit"] == "one swap bundle"
            assert "summed" in proposal["win_difference"]["reading"]


def test_small_cohorts_are_suppressed(tmp_path):
    snapshot = Snapshot(tmp_path / "tiny.jsonl.gz", [
        Tournament("t", "Tiny", 1_700_000_000, 0, (_standing("a", "Package A", 1), _standing("b", "Package B", 0)), frozenset(), False)
    ])
    snapshot._unsaved = 1
    snapshot.save()
    report = package_alternatives(Snapshot(tmp_path / "tiny.jsonl.gz"), [KINNAN], since_days=None, min_players=None)
    assert report["abstain"] is False or report["reason"]
    if report["proposals"]:
        assert all(item.get("supported") is False or item.get("reason") for item in report["proposals"])


def test_alternatives_api(tmp_path):
    running = start(tmp_path)
    try:
        status, report = Client(running.base).get("/api/analysis/alternatives?commander=Kinnan%2C%20Bonder%20Prodigy&all_time=1")
        assert status == 200
        assert "proposals" in report
        assert report["provenance"]
    finally:
        running.close()
