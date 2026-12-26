import http.client
import json
import urllib.error

import pytest

from cedh_brain.importers.spellbook import ImportFailed, import_deck_url


class SavedResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status
        self.calls = []

    def __call__(self, url, headers, body=None):
        self.calls.append((url, headers))
        if self.status != 200:
            raise urllib.error.HTTPError(url, self.status, "refused", None, None)
        return json.dumps(self.payload).encode()


def spellbook_deck():
    return {
        "main": [{"card": "Ancient Tomb", "quantity": 1}, {"card": "Forest", "quantity": 1}],
        "commanders": [{"card": "Kinnan, Bonder Prodigy", "quantity": 1}],
    }


def test_imports_cards_and_commander_from_a_saved_response():
    fetch = SavedResponse(spellbook_deck())
    deck = import_deck_url("https://moxfield.com/decks/abc", fetch)
    assert deck.quantities() == {"Kinnan, Bonder Prodigy": 1, "Ancient Tomb": 1, "Forest": 1}
    assert [card.name for card in deck.commanders] == ["Kinnan, Bonder Prodigy"]
    assert [card.board for card in deck.cards] == ["main", "main"]
    assert deck.importer == "spellbook"
    assert deck.source_url == "https://moxfield.com/decks/abc"
    assert deck.warnings and "mainboard" in deck.warnings[0]


def test_fields_the_route_does_not_supply_are_none():
    deck = import_deck_url("https://moxfield.com/decks/abc", SavedResponse(spellbook_deck()))
    assert all(card.set_code is None and card.printing is None and card.tags is None for card in deck.cards)


def test_the_request_names_the_tool_and_passes_the_link():
    fetch = SavedResponse(spellbook_deck())
    import_deck_url("https://archidekt.com/decks/28932326", fetch)
    url, headers = fetch.calls[0]
    assert url.startswith("https://backend.commanderspellbook.com/card-list-from-url?url=")
    assert url.endswith("archidekt.com%2Fdecks%2F28932326")
    assert headers["User-Agent"].startswith("cedh-brain/")


def test_a_refused_link_raises_an_error_naming_the_link():
    with pytest.raises(ImportFailed, match="moxfield.com/decks/private"):
        import_deck_url("https://moxfield.com/decks/private", SavedResponse({"detail": "Decklist not available"}, status=400))


def returning(payload):
    def fetch(url, headers, body=None):
        return payload

    return fetch


def test_a_body_that_is_not_json_raises():
    with pytest.raises(ImportFailed):
        import_deck_url("https://moxfield.com/decks/html", returning(b"<html>Not a deck</html>"))


def test_a_body_that_is_not_utf8_raises():
    with pytest.raises(ImportFailed, match="moxfield.com/decks/binary"):
        import_deck_url("https://moxfield.com/decks/binary", returning(b"\xff\xfe\x00\x00\xff"))


def test_a_body_missing_main_raises():
    with pytest.raises(ImportFailed):
        import_deck_url("https://moxfield.com/decks/partial", SavedResponse({"commanders": []}))


def test_an_offline_site_raises_an_error_naming_the_link():
    def offline(url, headers, body=None):
        raise urllib.error.URLError("temporary failure in name resolution")

    with pytest.raises(ImportFailed, match="moxfield.com/decks/offline"):
        import_deck_url("https://moxfield.com/decks/offline", offline)


def test_a_timeout_raises_an_error_naming_the_link():
    def timing_out(url, headers, body=None):
        raise TimeoutError("timed out")

    with pytest.raises(ImportFailed, match="moxfield.com/decks/slow"):
        import_deck_url("https://moxfield.com/decks/slow", timing_out)


def test_an_incomplete_read_raises_an_error_naming_the_link():
    def truncated(url, headers, body=None):
        raise http.client.IncompleteRead(b"", 1)

    with pytest.raises(ImportFailed, match="moxfield.com/decks/cut"):
        import_deck_url("https://moxfield.com/decks/cut", truncated)


def test_partners_keep_their_order():
    payload = {"main": [], "commanders": [{"card": "Tymna the Weaver", "quantity": 1}, {"card": "Kraum, Ludevic's Opus", "quantity": 1}]}
    deck = import_deck_url("https://moxfield.com/decks/p", SavedResponse(payload))
    assert [card.name for card in deck.commanders] == ["Tymna the Weaver", "Kraum, Ludevic's Opus"]
