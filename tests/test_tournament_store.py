"""The tournament database: archived pages, parsed standings, and the snapshot the reports read."""

import json

import pytest

from cedh_brain import config
from cedh_brain.snapshot import Snapshot, is_complete
from cedh_brain.tournaments.archive import ArchiveIndex, Database
from cedh_brain.tournaments.parse import index_page_url, parse_index_page, parse_tournament_page, tournament_page_url
from cedh_brain.tournaments.coverage import load_edh_coverage
from cedh_brain.tournaments.scrape import (
    Blocked,
    FetchFailed,
    HostPace,
    challenge_note,
    proxy_from_env,
    scrape,
    scrape_assigned_days,
    scrape_days,
    spread_days,
    topdeck_urls_to_fetch,
)

INDEX = """
<html><script>{"tournaments":{"edges":[{"node":{"TID":"cup","name":"Cup","size":2,
"tournamentDate":"2026-06-01T12:00:00.000Z","entries":[{"player":{"name":"Ada"}}]},"cursor":"1"}],
"pageInfo":{"endCursor":null,"hasNextPage":false}}}</script></html>
"""

TOURNAMENT = """
<html><script>{"tournament":{"id":"relay","entries":[
{"id":"e1","standing":1,"wins":3,"losses":0,"draws":1,"decklistUrl":"/tournament/cup/decklist/ada",
"player":{"name":"Ada","id":"p1"},"commander":{"name":"Kraum, Ludevic's Opus / Tymna the Weaver"}},
{"id":"e2","standing":2,"wins":1,"losses":2,"draws":0,"decklistUrl":"/tournament/cup/decklist/bea",
"player":{"name":"Bea","id":"p1"},"commander":{"name":"Kinnan, Bonder Prodigy"}}
]}}</script></html>
"""


def decklist() -> str:
    items = [{"count": 99, "card": {"name": "Sol Ring"}}]
    commander = {"name": "Kinnan, Bonder Prodigy", "cards": [{"name": "Kinnan, Bonder Prodigy"}]}
    return '"decklistItems": ' + json.dumps(items) + ', "commander": ' + json.dumps(commander)


class FakeClient:
    def __init__(self, pages: dict[str, tuple[int, bytes]]):
        self.pages = pages
        self.calls: list[str] = []

    def fetch(self, logical_url: str, post: dict | None = None) -> tuple[int, bytes, str]:
        self.calls.append(logical_url)
        status, body = self.pages[logical_url]
        return status, body, "text/html"


def test_a_challenge_page_is_recognised_and_a_normal_cloudflare_beacon_is_not():
    assert challenge_note(403, b"no") == "HTTP 403"
    assert challenge_note(200, b"<title>Attention Required! | Cloudflare</title>") == "cloudflare challenge"
    assert challenge_note(200, b"<script src='https://static.cloudflareinsights.com/beacon.min.js'></script>") is None


def test_the_list_and_a_tournament_page_parse():
    page = parse_index_page(INDEX)
    assert page.has_next is False
    assert page.rows[0].tid == "cup" and page.rows[0].winner == "Ada" and page.rows[0].started_at is not None
    entries = parse_tournament_page(TOURNAMENT)
    assert entries[0].commanders == ("Kraum, Ludevic's Opus", "Tymna the Weaver")
    assert entries[0].decklist_url == "https://edhtop16.com/tournament/cup/decklist/ada"
    assert entries[1].player_id != "p1"


def test_a_page_in_the_archive_is_not_fetched_again(tmp_path):
    ada = "https://edhtop16.com/tournament/cup/decklist/ada"
    bea = "https://edhtop16.com/tournament/cup/decklist/bea"
    pages = {
        index_page_url(None): (200, INDEX.encode()),
        tournament_page_url("cup"): (200, TOURNAMENT.encode()),
        ada: (200, decklist().encode()),
        bea: (200, decklist().encode()),
    }
    client = FakeClient(pages)
    database = Database(tmp_path / "tournaments.duckdb")
    first = scrape(database, client, lambda: None, max_bytes=None)
    assert first.fetched == 4 and first.from_archive == 0
    again = scrape(database, client, lambda: None, max_bytes=None)
    assert again.fetched == 0 and again.from_archive == 2 and client.calls == list(pages)
    assert database.get_page(ada) is not None and database.has_cards("cup", "p1")
    database.close()
    snapshot = Snapshot(database.path)
    assert snapshot.credit == "Data provided by EDHTop16"
    tournament = snapshot.tournaments()[0]
    assert tournament.name == "Cup" and tournament.cut_known is False
    assert len(tournament.standings) == 2
    complete = [standing for standing in tournament.standings if is_complete(standing)]
    assert [standing.player for standing in complete] == ["Bea"]


def test_a_decklist_that_does_not_load_is_skipped(tmp_path):
    ada = "https://edhtop16.com/tournament/cup/decklist/ada"
    bea = "https://edhtop16.com/tournament/cup/decklist/bea"

    class Flaky(FakeClient):
        def fetch(self, logical_url: str, post: dict | None = None) -> tuple[int, bytes, str]:
            if logical_url == ada:
                raise FetchFailed(logical_url, "timeout")
            return super().fetch(logical_url, post)

    pages = {
        index_page_url(None): (200, INDEX.encode()),
        tournament_page_url("cup"): (200, TOURNAMENT.encode()),
        bea: (200, decklist().encode()),
    }
    client = Flaky(pages)
    database = Database(tmp_path / "tournaments.duckdb")
    stats = scrape(database, client, lambda: None, max_bytes=None)
    assert stats.stopped_for_failures is False
    assert stats.failures == [f"timeout {ada}"]
    assert database.has_cards("cup", "p1") is False
    assert bea in client.calls
    database.close()


def test_a_block_stops_the_crawl_before_the_next_page(tmp_path):
    pages = {
        index_page_url(None): (200, INDEX.encode()),
        tournament_page_url("cup"): (403, b"<title>Attention Required</title>"),
    }
    client = FakeClient(pages)
    database = Database(tmp_path / "tournaments.duckdb")
    stats = scrape(database, client, lambda: None, max_bytes=None)
    assert isinstance(stats.blocked, Blocked)
    assert stats.blocked.status == 403 and stats.blocked.url == tournament_page_url("cup")
    assert client.calls == [index_page_url(None), tournament_page_url("cup")]
    assert database.blocks()[0][0] == tournament_page_url("cup")
    database.close()


def test_the_size_cap_stops_before_another_fetch(tmp_path):
    database = Database(tmp_path / "tournaments.duckdb")
    database.put_page(index_page_url(None), source="edhtop16", status=200, body=INDEX.encode())
    client = FakeClient({tournament_page_url("cup"): (200, TOURNAMENT.encode())})
    stats = scrape(database, client, lambda: None, max_bytes=1)
    assert stats.stopped_for_size and stats.fetched == 0 and client.calls == []
    assert database.has_tournament("cup") is False
    database.close()


def test_the_default_data_folder_reads_the_database_and_an_override_does_not(tmp_path, monkeypatch):
    monkeypatch.delenv("CEDH_BRAIN_DATA", raising=False)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    database = tmp_path / "tournaments.duckdb"
    database.write_bytes(b"x")
    assert config.resolve_snapshot() == database
    snap = tmp_path / "data" / "topdeck" / "snapshot.jsonl.gz"
    snap.parent.mkdir(parents=True)
    snap.write_bytes(b"x")
    assert config.resolve_snapshot() == snap
    other = tmp_path / "other"
    monkeypatch.delenv("CEDH_BRAIN_DATA", raising=False)
    snap.unlink()
    assert config.resolve_snapshot(None, other) == database
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "elsewhere"))
    assert config.resolve_snapshot() == database
    missing = tmp_path / "no-db"
    monkeypatch.setattr(config, "PROJECT_ROOT", missing)
    assert config.resolve_snapshot() == tmp_path / "elsewhere" / "topdeck" / "snapshot.jsonl.gz"


def _standing(player_id: str, player: str) -> dict:
    return {
        "player_id": player_id,
        "player": player,
        "standing": 1,
        "wins": 1,
        "draws": 0,
        "losses": 0,
        "commanders": ("Kinnan, Bonder Prodigy",),
        "decklist_url": None,
    }


def test_day_files_are_read_with_the_main_database(tmp_path):
    main = Database(tmp_path / "tournaments.duckdb")
    main.save_tournament("cup", source="edhtop16", name="Cup", started_at=1, standings=[_standing("p", "Ada")])
    main.close()
    day = Database(tmp_path / "tournament-days" / "2026-06-02.duckdb")
    day.save_tournament("other", source="edhtop16", name="Other", started_at=2, standings=[_standing("q", "Bea")])
    day.close()
    snapshot = Snapshot(tmp_path / "tournaments.duckdb")
    assert {tournament.tid for tournament in snapshot.tournaments()} == {"cup", "other"}
    assert snapshot.credit == "Data provided by EDHTop16"


def test_a_page_already_in_the_main_file_is_not_fetched_for_a_later_day(tmp_path):
    main = Database(tmp_path / "tournaments.duckdb")
    main.upsert_catalog(
        [
            ("old", "Old", 1_700_000_000, 2, "Ada"),
            ("done", "Done", 1_700_000_000, 1, "Bea"),
        ]
    )
    main.save_tournament("done", source="edhtop16", name="Done", started_at=1_700_000_000, standings=[_standing("p", "Bea")])
    main.put_page(tournament_page_url("old"), source="edhtop16", status=200, body=TOURNAMENT.encode())
    main.close()
    ada = "https://edhtop16.com/tournament/cup/decklist/ada"
    bea = "https://edhtop16.com/tournament/cup/decklist/bea"
    client = FakeClient({ada: (200, decklist().encode()), bea: (200, decklist().encode())})
    archive = ArchiveIndex()
    archive.add_file(tmp_path / "tournaments.duckdb")
    stats = scrape_days(tmp_path / "tournaments.duckdb", tmp_path / "tournament-days", client, lambda: None, archive)
    assert tournament_page_url("old") not in client.calls
    assert tournament_page_url("done") not in client.calls
    assert stats.fetched == 2 and stats.from_archive >= 1
    files = list((tmp_path / "tournament-days").glob("*.duckdb"))
    assert len(files) == 1
    assert Snapshot(files[0]).tournaments()[0].name == "Old"
    again = Snapshot(tmp_path / "tournaments.duckdb")
    assert {tournament.name for tournament in again.tournaments()} == {"Done", "Old"}


def test_a_stored_page_stays_and_an_error_response_can_be_replaced(tmp_path):
    database = Database(tmp_path / "tournaments.duckdb")
    database.put_page("https://edhtop16.com/tournament/cup", source="edhtop16", status=200, body=b"one")
    database.put_page("https://edhtop16.com/tournament/cup", source="edhtop16", status=200, body=b"two")
    database.put_page("https://edhtop16.com/tournament/cup", source="edhtop16", status=504, body=b"no")
    assert database.get_page("https://edhtop16.com/tournament/cup") == (200, b"one")
    database.put_page("https://edhtop16.com/tournament/late", source="edhtop16", status=504, body=b"gateway")
    database.put_page("https://edhtop16.com/tournament/late", source="edhtop16", status=200, body=b"standings")
    assert database.get_page("https://edhtop16.com/tournament/late") == (200, b"standings")
    database.close()


def test_the_archive_uses_a_stored_page_instead_of_an_error_response(tmp_path):
    main = Database(tmp_path / "tournaments.duckdb")
    main.put_page(tournament_page_url("cup"), source="edhtop16", status=504, body=b"gateway")
    main.close()
    day = Database(tmp_path / "tournament-days" / "2026-06-13.duckdb")
    day.put_page(tournament_page_url("cup"), source="edhtop16", status=200, body=b"standings")
    day.close()
    index = ArchiveIndex()
    index.add_file(tmp_path / "tournaments.duckdb")
    index.add_file(tmp_path / "tournament-days" / "2026-06-13.duckdb")
    assert index.get(tournament_page_url("cup")) == (200, b"standings")


def test_a_stored_504_is_fetched_and_the_next_tournament_is_not_skipped(tmp_path):
    from datetime import datetime, timezone

    started = int(datetime(2026, 6, 13, 18, tzinfo=timezone.utc).timestamp())
    main = Database(tmp_path / "tournaments.duckdb")
    main.upsert_catalog(
        [
            ("bad", "Bad", started, 1, None),
            ("next", "Next", started - 60, 1, None),
        ]
    )
    main.put_page(tournament_page_url("bad"), source="edhtop16", status=504, body=b"gateway timeout")
    main.close()
    ada = "https://edhtop16.com/tournament/cup/decklist/ada"
    bea = "https://edhtop16.com/tournament/cup/decklist/bea"
    client = FakeClient(
        {
            tournament_page_url("bad"): (200, TOURNAMENT.encode()),
            tournament_page_url("next"): (200, TOURNAMENT.encode()),
            ada: (200, decklist().encode()),
            bea: (200, decklist().encode()),
        }
    )
    archive = ArchiveIndex()
    archive.add_file(tmp_path / "tournaments.duckdb")
    stats = scrape_days(tmp_path / "tournaments.duckdb", tmp_path / "tournament-days", client, lambda: None, archive)
    assert stats.stopped_for_failures is False
    assert tournament_page_url("bad") in client.calls
    assert client.calls.index(tournament_page_url("next")) > client.calls.index(tournament_page_url("bad"))
    day = Database(next(iter((tmp_path / "tournament-days").glob("*.duckdb"))))
    assert day.has_tournament("bad") and day.has_tournament("next")
    assert day.get_page(tournament_page_url("bad"))[0] == 200
    day.close()


def test_a_live_504_skips_that_tournament_and_fetches_the_next(tmp_path):
    from datetime import datetime, timezone

    started = int(datetime(2026, 6, 20, 18, tzinfo=timezone.utc).timestamp())
    main = Database(tmp_path / "tournaments.duckdb")
    main.upsert_catalog(
        [
            ("bad", "Bad", started, 1, None),
            ("next", "Next", started - 60, 1, None),
        ]
    )
    main.close()
    ada = "https://edhtop16.com/tournament/cup/decklist/ada"
    bea = "https://edhtop16.com/tournament/cup/decklist/bea"
    client = FakeClient(
        {
            tournament_page_url("bad"): (504, b"gateway timeout"),
            tournament_page_url("next"): (200, TOURNAMENT.encode()),
            ada: (200, decklist().encode()),
            bea: (200, decklist().encode()),
        }
    )
    stats = scrape_days(
        tmp_path / "tournaments.duckdb",
        tmp_path / "tournament-days",
        client,
        lambda: None,
        ArchiveIndex(),
    )
    assert stats.stopped_for_failures is False
    assert any(failure.startswith("HTTP 504 ") for failure in stats.failures or [])
    assert tournament_page_url("next") in client.calls
    day = Database(next(iter((tmp_path / "tournament-days").glob("*.duckdb"))))
    assert day.has_tournament("bad") is False
    assert day.has_tournament("next") is True
    assert day.get_page(tournament_page_url("bad")) is None
    day.close()


def test_a_stored_block_is_not_requested_again(tmp_path):
    from datetime import datetime, timezone

    started = int(datetime(2026, 6, 20, 18, tzinfo=timezone.utc).timestamp())
    main = Database(tmp_path / "tournaments.duckdb")
    main.upsert_catalog([("bad", "Bad", started, 1, None)])
    main.put_page(tournament_page_url("bad"), source="edhtop16", status=403, body=b"Attention Required")
    main.close()
    client = FakeClient({tournament_page_url("bad"): (200, TOURNAMENT.encode())})
    archive = ArchiveIndex()
    archive.add_file(tmp_path / "tournaments.duckdb")
    stats = scrape_days(tmp_path / "tournaments.duckdb", tmp_path / "tournament-days", client, lambda: None, archive)
    assert client.calls == []
    assert isinstance(stats.blocked, Blocked)
    assert stats.blocked.status == 403


def test_a_day_before_since_is_not_fetched(tmp_path):
    from datetime import datetime, timezone

    new_at = int(datetime(2025, 12, 13, 12, tzinfo=timezone.utc).timestamp())
    old_at = int(datetime(2025, 12, 12, 12, tzinfo=timezone.utc).timestamp())
    main = Database(tmp_path / "tournaments.duckdb")
    main.upsert_catalog([("new", "New", new_at, 1, None), ("old", "Old", old_at, 1, None)])
    main.close()
    page = '<html><script>{"tournament":{"entries":[]}}</script></html>'
    client = FakeClient({tournament_page_url("new"): (200, page.encode())})
    archive = ArchiveIndex()
    stats = scrape_days(
        tmp_path / "tournaments.duckdb",
        tmp_path / "tournament-days",
        client,
        lambda: None,
        archive,
        since="2025-12-13",
    )
    assert client.calls == [tournament_page_url("new")]
    assert stats.fetched == 1
    names = sorted(path.name for path in (tmp_path / "tournament-days").glob("*.duckdb"))
    assert names == ["2025-12-13.duckdb"]


def _event(database: Database, tid: str, name: str, started_at: int, player_id: str, decklist: str | None) -> None:
    database.save_tournament(
        tid,
        source="edhtop16",
        name=name,
        started_at=started_at,
        standings=[
            {
                "player_id": player_id,
                "player": "Ada",
                "standing": 1,
                "wins": 1,
                "draws": 0,
                "losses": 0,
                "commanders": ("Kinnan, Bonder Prodigy",),
                "decklist_url": decklist,
            }
        ],
    )


def test_a_topdeck_url_already_stored_by_edhtop16_is_not_fetched(tmp_path):
    from datetime import datetime, timezone

    started = int(datetime(2026, 12, 6, 1, tzinfo=timezone.utc).timestamp())
    other = int(datetime(2026, 12, 12, 18, tzinfo=timezone.utc).timestamp())
    database = Database(tmp_path / "tournaments.duckdb")
    deck = "https://edhtop16.com/tournament/cheba-hut-cedh-league-week-6/decklist/wo2QYvrDXuPlx0C2NnA74VXhW3v2"
    bare = "https://edhtop16.com/tournament/cheba-hut-cedh-league-week-6/decklist/not-stored"
    database.save_tournament(
        "cheba-hut-cedh-league-week-6",
        source="edhtop16",
        name="Cheba Hut cEDH League Week 6",
        started_at=started,
        standings=[
            {
                "player_id": "p1",
                "player": "Ada",
                "standing": 1,
                "wins": 1,
                "draws": 0,
                "losses": 0,
                "commanders": ("Kinnan, Bonder Prodigy",),
                "decklist_url": deck,
            },
            {
                "player_id": "p2",
                "player": "Bea",
                "standing": 2,
                "wins": 0,
                "draws": 0,
                "losses": 1,
                "commanders": (),
                "decklist_url": bare,
            },
        ],
    )
    database.save_cards("cheba-hut-cedh-league-week-6", "p1", [("Sol Ring", None, 99)])
    _event(database, "alpha", "Friday Night", started, "p3", None)
    _event(database, "beta", "Friday Night", other, "p4", None)
    database.put_page(deck, source="edhtop16", status=200, body=b"<html></html>")
    database.close()

    bracket = "https://topdeck.gg/bracket/cheba-hut-cedh-league-week-6"
    deck_url = "https://topdeck.gg/deck/cheba-hut-cedh-league-week-6/wo2QYvrDXuPlx0C2NnA74VXhW3v2"
    missing = "https://topdeck.gg/deck/cheba-hut-cedh-league-week-6/not-stored"
    named = "https://topdeck.gg/bracket/friday-night"
    fresh = "https://topdeck.gg/bracket/someone-elses-event"
    urls = [bracket, deck_url, missing, named, fresh, "https://topdeck.gg/results/magic-the-gathering"]
    kept, skipped = topdeck_urls_to_fetch(
        urls,
        [tmp_path / "tournaments.duckdb"],
        days={bracket: "2026-12-05", named: "2026-12-05"},
    )
    assert kept == [missing, fresh, "https://topdeck.gg/results/magic-the-gathering"]
    assert skipped == 3
    disagree, skipped_disagree = topdeck_urls_to_fetch(
        [bracket, deck_url],
        [tmp_path / "tournaments.duckdb"],
        days={bracket: "2026-12-01", deck_url: "2026-12-01"},
    )
    assert disagree == [bracket, deck_url] and skipped_disagree == 0
    coverage = load_edh_coverage([tmp_path / "tournaments.duckdb"])
    assert ("cheba-hut-cedh-league-week-6", "wo2QYvrDXuPlx0C2NnA74VXhW3v2") in coverage.decks
    assert ("cheba-hut-cedh-league-week-6", "not-stored") not in coverage.decks


def test_day_workers_keep_separate_files_and_space_requests(tmp_path):
    import threading
    import time

    page = '<html><script>{"tournament":{"entries":[]}}</script></html>'
    client = FakeClient(
        {
            tournament_page_url("one"): (200, page.encode()),
            tournament_page_url("two"): (200, page.encode()),
        }
    )
    started: list[float] = []
    gate = threading.Lock()
    original = client.fetch

    def fetch(logical_url: str, post: dict | None = None):
        with gate:
            started.append(time.monotonic())
        return original(logical_url, post)

    client.fetch = fetch
    pace = HostPace(0.05)
    by_day = {
        "2026-12-05": [("one", "One", 1)],
        "2026-12-04": [("two", "Two", 2)],
    }
    buckets = spread_days(["2026-12-05", "2026-12-04"], 4)
    assert buckets == [["2026-12-05"], ["2026-12-04"]]
    errors: list[BaseException] = []

    def run(bucket: list[str]) -> None:
        try:
            scrape_assigned_days(bucket, by_day, tmp_path / "tournament-days", client, pace.wait, ArchiveIndex())
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=run, args=(bucket,)) for bucket in buckets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    names = sorted(path.name for path in (tmp_path / "tournament-days").glob("*.duckdb"))
    assert names == ["2026-12-04.duckdb", "2026-12-05.duckdb"]
    assert len(started) == 2 and abs(started[1] - started[0]) >= 0.04

    clock = {"now": 0.0}
    slept: list[float] = []

    def fake_clock() -> float:
        return clock["now"]

    def fake_sleep(delay: float) -> None:
        slept.append(delay)
        clock["now"] += delay

    paced = HostPace(1.0, clock=fake_clock, sleep=fake_sleep)
    paced.wait()
    paced.wait()
    assert slept == [1.0]


def test_proxy_settings_come_from_the_environment_and_omit_secrets_from_errors():
    assert proxy_from_env({}) is None
    with pytest.raises(ValueError, match="incomplete") as raised:
        proxy_from_env({"CEDH_PROXY_SERVER": "geo.example:1", "CEDH_PROXY_USERNAME": "user"})
    assert "user" not in str(raised.value)
    settings = proxy_from_env(
        {
            "CEDH_PROXY_SERVER": "geo.example:1",
            "CEDH_PROXY_USERNAME": "user",
            "CEDH_PROXY_PASSWORD": "secret-value",
        }
    )
    assert settings == {"server": "http://geo.example:1", "username": "user", "password": "secret-value"}


def test_a_missing_list_is_refused():
    with pytest.raises(ValueError, match="no tournaments"):
        parse_index_page("<html>nothing</html>")
