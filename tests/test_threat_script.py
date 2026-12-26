"""scripts/threat_analysis.py: the pod threat report from a snapshot in a data directory, text or JSON."""
import json
import shutil

import pytest

from scripts import threat_analysis as script
from tests.test_threat import (
    ANSWERS,
    KT,
    KT_LABEL,
    NOBODY_LABEL,
    PAIRS,
    TAYAM_LABEL,
    TT_LABEL,
    TY_LABEL,
    pod_fetch,
)

HEADERS = [
    "== Filter [exact] ==",
    f"== Commander 1: {TT_LABEL} [counted] ==",
    f"== Commander 2: {KT_LABEL} [counted] ==",
    "== Shared combos [counted] ==",
]


@pytest.fixture(autouse=True)
def fake_spellbook(monkeypatch):
    monkeypatch.setattr(script, "FETCH", pod_fetch(ANSWERS))


def data_dir(tmp_path):
    path = tmp_path / "topdeck" / "snapshot.jsonl.gz"
    path.parent.mkdir(parents=True)
    shutil.copyfile(PAIRS, path)
    return tmp_path


def headers(out):
    return [line for line in out.splitlines() if line.startswith("== ")]


def test_a_missing_snapshot_exits_one_with_the_exact_message(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    assert script.main(["--commander", TT_LABEL, "--data", str(tmp_path)]) == 1
    path = tmp_path / "topdeck" / "snapshot.jsonl.gz"
    assert f"no snapshot at {path}; run scripts/topdeck_fetch.py first" in capsys.readouterr().err


def test_a_text_run_prints_the_filter_each_commander_and_the_shared_combos(tmp_path, capsys):
    data = data_dir(tmp_path)
    args = ["--commander", TT_LABEL, "--commander", KT_LABEL, "--all-time", "--data", str(data)]
    assert script.main(args) == 0
    out = capsys.readouterr().out
    assert headers(out) == HEADERS
    assert "Data provided by TopDeck.gg" in out and "Combos from Commander Spellbook" in out
    assert "combos shared by two or more commanders of the pod: 1 (counted)" in out


def test_a_json_run_prints_the_report_as_plain_data(tmp_path, capsys):
    data = data_dir(tmp_path)
    assert script.main(["--commander", TT_LABEL, "--commander", KT_LABEL, "--json", "--data", str(data)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [threat["field_decks"] for threat in report["threats"]] == [22, 68]
    assert [item["combo_id"] for item in report["shared"]] == ["100"]


def test_five_commanders_exit_one_with_the_reason(tmp_path, capsys):
    data = data_dir(tmp_path)
    args = ["--data", str(data)]
    for label in [TT_LABEL, KT_LABEL, TY_LABEL, TAYAM_LABEL, NOBODY_LABEL]:
        args += ["--commander", label]
    assert script.main(args) == 1
    assert "cannot analyse the threats: at most 4 commanders in a pod, not 5" in capsys.readouterr().err


def test_a_failing_commander_prints_its_reason_and_the_other_its_rows(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(script, "FETCH", pod_fetch(ANSWERS, failing={KT}))
    data = data_dir(tmp_path)
    assert script.main(["--commander", TT_LABEL, "--commander", KT_LABEL, "--all-time", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "no combo rows: Commander Spellbook could not load combos: network is unreachable." in out
    assert "[100]" in out


def test_a_run_without_a_commander_is_refused_by_the_argument_parser(tmp_path, capsys):
    with pytest.raises(SystemExit) as refused:
        script.main(["--data", str(data_dir(tmp_path))])
    assert refused.value.code == 2
    assert "--commander" in capsys.readouterr().err


def test_the_commanders_are_checked_before_the_snapshot_as_in_package_analysis(tmp_path, capsys):
    args = ["--data", str(tmp_path)]
    for label in [TT_LABEL, KT_LABEL, TY_LABEL, TAYAM_LABEL, NOBODY_LABEL]:
        args += ["--commander", label]
    assert script.main(args) == 1
    err = capsys.readouterr().err
    assert "cannot analyse the threats: at most 4 commanders in a pod, not 5" in err
    assert "no snapshot" not in err
