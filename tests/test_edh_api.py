"""The EDHTop16 API client. No test here talks to the network."""

import pytest

from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.edh_api import (
    TOKEN_ENV,
    EdhApi,
    cards_from_deck,
    entries_from_standings,
    store_tournament,
    token_from_env,
)
from cedh_brain.tournaments.scrape import Blocked


def test_a_missing_token_is_refused_without_a_value(monkeypatch):
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    with pytest.raises(ValueError, match="is not set") as raised:
        token_from_env()
    assert "secret" not in str(raised.value)


def test_standings_keep_an_edhtop16_deck_and_drop_a_topdeck_link():
    payload = {
        "data": {
            "tournament": {
                "entries": [
                    {
                        "id": "e1",
                        "standing": 1,
                        "wins": 3,
                        "losses": 0,
                        "draws": 0,
                        "decklistUrl": "/tournament/cup/decklist/ada",
                        "player": {"id": "p1", "name": "Ada"},
                        "commander": {"name": "Kraum, Ludevic's Opus / Tymna the Weaver"},
                    },
                    {
                        "id": "e2",
                        "standing": 2,
                        "wins": 1,
                        "losses": 2,
                        "draws": 0,
                        "decklist": "https://topdeck.gg/deck/cup/abc",
                        "decklistUrl": None,
                        "player": {"name": "Bea"},
                        "commander": {"name": "Kinnan, Bonder Prodigy"},
                    },
                ]
            }
        }
    }
    rows = entries_from_standings(payload)
    assert rows[0]["decklist_url"] == "https://edhtop16.com/tournament/cup/decklist/ada"
    assert rows[0]["commanders"] == ("Kraum, Ludevic's Opus", "Tymna the Weaver")
    assert rows[1]["decklist_url"] is None


def test_deck_cards_come_from_the_api_payload():
    payload = {"data": {"tournamentEntry": {"decklistItems": [{"count": 2, "card": {"name": "Sol Ring", "id": "card-1"}}]}}}
    assert cards_from_deck(payload) == [("Sol Ring", "card-1", 2)]


def test_a_block_stops_and_the_token_stays_out_of_the_error():
    token = "secret-token-value"

    def opener(url, payload, headers):
        assert headers["authorization"] == f"Bearer {token}"
        assert token not in url
        return 403, b"Attention Required"

    api = EdhApi(token, opener)
    with pytest.raises(Blocked) as raised:
        api.standings("cup")
    assert token not in str(raised.value)


def test_a_stored_page_is_not_requested_again(tmp_path):
    calls = {"standings": 0, "decks": 0}

    class Api:
        def standings(self, tid):
            calls["standings"] += 1
            return {
                "data": {
                    "tournament": {
                        "entries": [
                            {
                                "id": "e1",
                                "standing": 1,
                                "wins": 1,
                                "losses": 0,
                                "draws": 0,
                                "decklistUrl": "/tournament/cup/decklist/ada",
                                "player": {"id": "p1", "name": "Ada"},
                                "commander": {"name": "Kinnan, Bonder Prodigy"},
                            }
                        ]
                    }
                }
            }

        def deck(self, tid, profile):
            calls["decks"] += 1
            return {"data": {"tournamentEntry": {"decklistItems": [{"count": 1, "card": {"name": "Sol Ring"}}]}}}

    database = Database(tmp_path / "2026-06-13.duckdb")
    store_tournament(database, Api(), "cup", "Cup", 1, database.get_page)
    store_tournament(database, Api(), "cup", "Cup", 1, database.get_page)
    assert calls == {"standings": 1, "decks": 1}
    assert database.has_cards("cup", "p1")
    database.close()
