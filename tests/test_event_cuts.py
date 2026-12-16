"""Per-entry cuts from an archived stats.cedh.events response. These tests do not touch the network."""

import json

import pytest

from cedh_brain.fieldstats import conversion_rate, entry_stats, window_coverage
from cedh_brain.snapshot import Snapshot
from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.cedh_events import (
    StoredEntry,
    event_url,
    list_url,
    load_stored,
    match_cut,
    pull_cuts,
    urlopen_get,
)
from cedh_brain.tournaments.load import read_tournaments_many
from cedh_brain.tournaments.scrape import complete_tids

ADA = StoredEntry("our-ada", 1, 4, 0, 0)
BEA = StoredEntry("our-bea", 2, 2, 0, 2)


def _event(top_cut, rows):
    return {
        "tournament": {"tid": "cup", "top_cut": top_cut, "source": "topdeck"},
        "standings": rows,
    }


def _row(standing, wins, draws, losses, made):
    return {
        "standing": standing,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "made_top_cut": made,
        "player_id": f"api-{standing}",
    }


def test_a_matching_record_writes_our_player_id_and_not_the_api_id():
    matched = match_cut([ADA, BEA], [_row(1, 4, 0, 0, 1), _row(2, 2, 0, 2, 0)], 4)
    assert matched.known
    assert matched.player_ids == ("our-ada",)
    assert matched.top_cut == 4


def test_standing_alone_is_not_a_cut_when_the_flag_is_off():
    matched = match_cut([ADA], [_row(1, 4, 0, 0, 0)], 4)
    assert matched.known
    assert matched.player_ids == ()


def test_a_different_record_at_the_same_standing_is_not_a_match():
    matched = match_cut([ADA], [_row(1, 3, 0, 1, 1)], 4)
    assert not matched.known
    assert matched.player_ids == ()


def test_a_known_empty_cut_stays_out_of_the_conversion_denominator(tmp_path):
    matched = match_cut([StoredEntry("our-ada", 1, 2, 0, 0)], [_row(1, 2, 0, 0, 0)], 0)
    assert matched.known and matched.player_ids == ()
    day = Database(tmp_path / "day.duckdb")
    day.save_tournament(
        "cup",
        source="edhtop16",
        name="Cup",
        started_at=1,
        standings=[
            {
                "player_id": "our-ada",
                "player": "Ada",
                "standing": 1,
                "wins": 2,
                "draws": 0,
                "losses": 0,
                "decklist_url": None,
                "commanders": ("Kinnan, Bonder Prodigy",),
            }
        ],
    )
    cuts = Database(tmp_path / "tournament-cuts.duckdb")
    from cedh_brain.tournaments.cedh_events import write_known_cut

    write_known_cut(cuts, "cup", 0, ())
    day.close()
    cuts.close()
    tournaments, _credit = read_tournaments_many([day.path, cuts.path])
    snapshot = Snapshot(tmp_path / "unused.jsonl.gz", tournaments)
    covered = window_coverage(snapshot, ["Kinnan, Bonder Prodigy"])
    stats = entry_stats([(tournaments[0], tournaments[0].standings[0])])
    assert covered.known_cut_tournaments == 0
    assert tournaments[0].cut_known
    assert tournaments[0].top_cut == 0
    assert tournaments[0].cut_player_ids == frozenset()
    assert conversion_rate(stats) is None


def test_a_matched_cut_is_merged_onto_the_stored_player_id(tmp_path):
    day = Database(tmp_path / "day.duckdb")
    day.save_tournament(
        "cup",
        source="edhtop16",
        name="Cup",
        started_at=1,
        standings=[
            {
                "player_id": "our-ada",
                "player": "Ada",
                "standing": 1,
                "wins": 4,
                "draws": 0,
                "losses": 0,
                "decklist_url": None,
                "commanders": ("Kinnan, Bonder Prodigy",),
            },
            {
                "player_id": "our-bea",
                "player": "Bea",
                "standing": 2,
                "wins": 2,
                "draws": 0,
                "losses": 2,
                "decklist_url": None,
                "commanders": ("Kinnan, Bonder Prodigy",),
            },
        ],
    )
    cuts = Database(tmp_path / "tournament-cuts.duckdb")
    from cedh_brain.tournaments.cedh_events import write_known_cut

    write_known_cut(cuts, "cup", 4, ["our-ada"])
    day.close()
    cuts.close()
    tournaments, credit = read_tournaments_many([day.path, cuts.path])
    assert credit == "Data provided by EDHTop16 and stats.cedh.events"
    tournament = tournaments[0]
    assert tournament.top_cut == 4
    assert tournament.cut_known
    assert tournament.cut_player_ids == frozenset({"our-ada"})
    assert len(tournament.standings) == 2
    snapshot = Snapshot(tmp_path / "unused.jsonl.gz", tournaments)
    assert window_coverage(snapshot, ["Kinnan, Bonder Prodigy"]).known_cut_tournaments == 1


def test_a_cut_only_row_is_not_a_finished_tournament(tmp_path):
    database = Database(tmp_path / "tournament-cuts.duckdb")
    from cedh_brain.tournaments.cedh_events import write_known_cut

    write_known_cut(database, "cup", 4, ["our-ada"])
    database.close()
    assert complete_tids([tmp_path / "tournament-cuts.duckdb"]) == set()


def test_pull_archives_the_response_and_does_not_request_it_again(tmp_path):
    calls = []

    def opener(url):
        calls.append(url)
        if url == list_url(0):
            body = {"data": [{"tid": "cup", "top_cut": 4}], "total": 1, "limit": 100, "offset": 0}
        else:
            body = _event(4, [_row(1, 4, 0, 0, 1)])
        return 200, json.dumps(body).encode()

    database = Database(tmp_path / "tournament-cuts.duckdb")
    stored = {"cup": [ADA]}
    first = pull_cuts(database, stored, opener)
    second = pull_cuts(database, stored, opener)
    assert first.known_top_cuts == 1
    assert first.cut_entries == 1
    assert second.archived == 0
    assert calls == [list_url(0), event_url("cup")]
    saved = database.get_page(event_url("cup"))
    assert saved is not None and saved[0] == 200
    database.close()


def test_load_stored_reads_the_standings_table(tmp_path):
    day = Database(tmp_path / "day.duckdb")
    day.save_tournament(
        "cup",
        source="edhtop16",
        name="Cup",
        started_at=1,
        standings=[
            {
                "player_id": "our-ada",
                "player": "Ada",
                "standing": 1,
                "wins": 4,
                "draws": 0,
                "losses": 0,
                "decklist_url": None,
                "commanders": (),
            }
        ],
    )
    day.close()
    found = load_stored([day.path, tmp_path / "tournament-cuts.duckdb"])
    assert found["cup"] == [StoredEntry("our-ada", 1, 4, 0, 0)]


def test_the_fetcher_refuses_a_topdeck_host():
    with pytest.raises(ValueError):
        urlopen_get("https://topdeck.gg/api/v2/tournaments")
