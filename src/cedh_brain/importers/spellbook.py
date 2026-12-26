"""Load a Moxfield or Archidekt deck through Commander Spellbook's documented API."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.fetch import USER_AGENT
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.cards.store import Fetcher

SPELLBOOK_CARD_LIST = "https://backend.commanderspellbook.com/card-list-from-url"
URL_BOARDS_NOTE = (
    "Only commanders and the mainboard are imported from a Moxfield or Archidekt link; "
    "sideboard and maybeboard cards are left out."
)


class ImportFailed(Exception):
    """The deck could not be loaded from its link."""


def import_deck_url(url: str, fetch: Fetcher = default_fetch) -> Deck:
    request_url = SPELLBOOK_CARD_LIST + "?url=" + urllib.parse.quote(url, safe="")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        body = fetch(request_url, headers)
    except urllib.error.HTTPError as error:
        raise ImportFailed(f"Commander Spellbook could not load {url}: the site answered {error.code}.") from error
    except urllib.error.URLError as error:
        raise ImportFailed(f"Commander Spellbook could not load {url}: {error.reason}.") from error
    except (OSError, http.client.HTTPException) as error:
        raise ImportFailed(f"Commander Spellbook could not load {url}: {error}") from error
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ImportFailed(f"Commander Spellbook did not return JSON for {url}.") from error
    if not isinstance(payload, dict) or "commanders" not in payload or "main" not in payload:
        raise ImportFailed(f"Commander Spellbook returned an unexpected deck for {url}.")
    extra = [board for board in ("side", "sideboard", "maybe", "maybeboard") if payload.get(board)]
    note = URL_BOARDS_NOTE if not extra else f"{URL_BOARDS_NOTE} Dropped boards in this list: {', '.join(extra)}."
    return Deck(
        commanders=tuple(CardEntry(item["card"], item["quantity"], "commander", tags=None) for item in payload["commanders"]),
        cards=tuple(CardEntry(item["card"], item["quantity"], "main", tags=None) for item in payload["main"]),
        source_url=url,
        importer="spellbook",
        warnings=(note,),
    )
