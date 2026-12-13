import io
from contextlib import redirect_stdout

import pytest

from cedh_brain.sources.topdeck import SECONDS_BETWEEN_REQUESTS, TopDeckClient
from cedh_brain.config import MissingSecret
from scripts import topdeck_fetch
from scripts.topdeck_fetch import fetch_snapshot, parse_args, print_summary


class RecordingClient:
    def __init__(self):
        self.events = []
        self.waits = []

    def tournaments_between(self, start, end, *, with_rounds=False):
        self.events.append("query")
        return []

    def wait(self, seconds):
        self.events.append("wait")
        self.waits.append(seconds)


def test_fetch_waits_before_every_request_except_the_first(tmp_path):
    client = RecordingClient()
    fetch_snapshot(client, tmp_path / "snap.jsonl.gz", days=2, window_days=1, now=1_700_200_000)
    assert client.waits == [SECONDS_BETWEEN_REQUESTS] * 3
    assert client.events == ["query"] + ["wait", "query"] * 3


def test_fetch_rejects_zero_days_without_contacting_the_api(tmp_path):
    def unreachable(url, headers, body=None):
        raise AssertionError("no request should be made")

    client = TopDeckClient("abc123", unreachable)
    with pytest.raises(ValueError):
        fetch_snapshot(client, tmp_path / "snap.jsonl.gz", days=0, window_days=30)


def test_fetch_summary_labels_its_numbers():
    summary = {
        "requests": 2,
        "tournaments received": 4,
        "seconds": 1,
        "bytes on disk": 10,
        "tournaments": 1,
        "entries": 2,
        "entries with a complete deck": 1,
        "coverage share": 0.5,
        "skipped malformed records": 0,
    }
    out = io.StringIO()
    with redirect_stdout(out):
        print_summary(summary)
    text = out.getvalue()
    assert "requests: 2 (2 requests, exact)" in text
    assert "coverage share: 50.0% (1 of 2 entries, exact)" in text
    assert "skipped" not in text
    assert "Data provided by TopDeck.gg" in text


def test_fetch_summary_reports_skipped_records_only_when_any():
    summary = {
        "requests": 1,
        "tournaments received": 1,
        "seconds": 1,
        "bytes on disk": 10,
        "tournaments": 0,
        "entries": 0,
        "entries with a complete deck": 0,
        "coverage share": 0.0,
        "skipped malformed records": 3,
    }
    out = io.StringIO()
    with redirect_stdout(out):
        print_summary(summary)
    assert "skipped malformed records: 3 (3 records, exact)" in out.getvalue()


def test_fetch_counts_malformed_records_it_skips(tmp_path):
    class Malformed(RecordingClient):
        def tournaments_between(self, start, end, *, with_rounds=False):
            self.events.append("query")
            return [{"standings": []}]

    summary = fetch_snapshot(Malformed(), tmp_path / "snap.jsonl.gz", days=1, window_days=1, now=1_700_200_000)
    assert summary["skipped malformed records"] == 1


def test_the_default_window_is_fourteen_days():
    assert parse_args([]).window_days == 14


def test_a_missing_key_exits_one_with_the_reason_and_asks_nothing(tmp_path, capsys):
    built = []

    def no_secret(name):
        raise MissingSecret(f"{name} is not set: how to set it")

    code = topdeck_fetch.main(["--days", "1", "--out", str(tmp_path / "snap.jsonl.gz")], secret=no_secret, client_for=built.append)
    assert code == 1
    assert built == []
    assert not (tmp_path / "snap.jsonl.gz").exists()
    captured = capsys.readouterr()
    assert captured.err == "cannot download tournament data: TOPDECK_API_KEY is not set: how to set it\n"
    assert captured.out == ""


def test_the_key_goes_to_the_client_and_is_never_printed(tmp_path, capsys):
    clients = []

    def client_for(key):
        clients.append(key)
        return RecordingClient()

    out = tmp_path / "snap.jsonl.gz"
    code = topdeck_fetch.main(["--days", "1", "--window-days", "1", "--out", str(out)], secret=lambda name: f"key-for-{name}", client_for=client_for)
    assert code == 0
    assert clients == ["key-for-TOPDECK_API_KEY"]
    captured = capsys.readouterr()
    assert "Data provided by TopDeck.gg" in captured.out
    assert "key-for" not in captured.out + captured.err
