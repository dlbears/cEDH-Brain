"""scripts/serve.py serves the workspace: where its data is, which window it starts with, and what it prints."""
import pytest

from scripts import serve


class StubServer:
    server_address = ("127.0.0.1", 4321)

    def __init__(self):
        self.closed = False

    def serve_forever(self):
        raise KeyboardInterrupt

    def server_close(self):
        self.closed = True


@pytest.fixture
def stub(monkeypatch, tmp_path):
    seen = {}
    server = StubServer()

    def create(snapshot, port, since_days=None, *, workspace=None):
        seen.update(snapshot=snapshot, port=port, since_days=since_days, workspace=workspace)
        return server

    monkeypatch.setattr(serve, "create_server", create)
    snapshot = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_bytes(b"")
    seen["snapshot_file"] = snapshot
    seen["server"] = server
    return seen


def test_the_data_folder_and_window_reach_the_workspace_and_the_url_and_credits_are_printed(stub, tmp_path, capsys):
    data = tmp_path / "data"
    assert serve.main(["--data", str(data), "--port", "0", "--window-days", "90"]) == 0
    workspace = stub["workspace"]
    assert (workspace.data_dir, workspace.snapshot_path, workspace.default_window_days) == (data, stub["snapshot_file"], 90)
    assert stub["server"].closed
    out = capsys.readouterr().out
    assert "http://127.0.0.1:4321" in out and str(data) in out
    for credit in ("Data provided by TopDeck.gg", "Card data from Scryfall", "Combos from Commander Spellbook"):
        assert credit in out


def test_the_window_defaults_to_180_days_and_can_be_all_time(stub, tmp_path):
    serve.main(["--data", str(tmp_path / "data")])
    assert stub["workspace"].default_window_days == 180 and stub["port"] == 8765
    serve.main(["--data", str(tmp_path / "data"), "--all-time"])
    assert stub["workspace"].default_window_days is None


def test_an_explicit_snapshot_overrides_the_one_in_the_data_folder(stub, tmp_path):
    other = tmp_path / "other.jsonl.gz"
    other.write_bytes(b"")
    serve.main(["--data", str(tmp_path / "data"), "--snapshot", str(other)])
    assert stub["snapshot"] == other and stub["workspace"].snapshot_path == other


def test_the_data_folder_defaults_to_the_projects(stub, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "data"))
    assert serve.main([]) == 0
    assert stub["workspace"].data_dir == tmp_path / "data"


def test_since_days_sets_the_same_starting_window_and_disagreement_is_refused(stub, tmp_path, capsys):
    serve.main(["--data", str(tmp_path / "data"), "--since-days", "90"])
    assert stub["workspace"].default_window_days == 90
    with pytest.raises(SystemExit):
        serve.main(["--data", str(tmp_path / "data"), "--window-days", "30", "--since-days", "90"])
    assert "same starting window" in capsys.readouterr().err


def test_a_window_and_all_time_exclude_each_other(stub, tmp_path, capsys):
    with pytest.raises(SystemExit):
        serve.main(["--data", str(tmp_path / "data"), "--window-days", "30", "--all-time"])
    assert "not allowed with" in capsys.readouterr().err


def test_a_missing_snapshot_is_refused_with_the_fetch_hint(tmp_path, capsys, monkeypatch):
    from cedh_brain import config

    monkeypatch.setattr(config, "tournament_db_path", lambda: tmp_path / "missing.duckdb")
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    assert serve.main(["--data", str(tmp_path), "--port", "0"]) == 1
    err = capsys.readouterr().err
    assert f"no snapshot at {tmp_path / 'topdeck' / 'snapshot.jsonl.gz'}" in err and "topdeck_fetch.py" in err
    assert "What is missing" in err and "TOPDECK_API_KEY" in err and "README.md" in err
