"""PR 3 card watch: reprints, previews, partial search, mocked Scryfall, no network."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone

import pytest

from cedh_brain.cards.store import _cache_path
from cedh_brain.pulse.cards_watch import CardsWatch, PartialSearch, catalog_card, ignore_price_art_churn
from cedh_brain.pulse.rules import Announcement, RulesWatch

NOW = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def oracle_card(
    name="Sol Ring",
    *,
    oracle_id="oid-sol-ring",
    reprint=False,
    released_at="1993-08-05",
    games=("paper",),
    keywords=("mana",),
    oracle_text="{T}: Add {C}{C}.",
    commander="legal",
    set_code="lea",
    prices=None,
    preview=None,
    faces=None,
    flavor_name=None,
    game_changer=False,
    layout="normal",
    scryfall_id=None,
):
    card = {
        "id": scryfall_id or f"id-{set_code}-{name}",
        "oracle_id": oracle_id,
        "name": name,
        "mana_cost": "{1}",
        "oracle_text": oracle_text,
        "keywords": list(keywords),
        "color_identity": ["C"] if name == "Sol Ring" else ["G"],
        "legalities": {"commander": commander, "legacy": "banned"},
        "released_at": released_at,
        "reprint": reprint,
        "games": list(games),
        "set": set_code,
        "layout": layout,
        "game_changer": game_changer,
        "prices": prices or {"usd": "1.00"},
        "image_uris": {"normal": f"https://example.test/{set_code}.jpg"},
    }
    if preview:
        card["preview"] = preview
    if faces:
        card["card_faces"] = faces
        card["oracle_id"] = None if layout == "reversible_card" else oracle_id
    if flavor_name:
        card["flavor_name"] = flavor_name
    return card


class ScriptedFetch:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, headers, body=None):
        self.calls.append((url, headers, body))
        if not self.answers:
            raise AssertionError(f"unexpected request {url}")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, (bytes, bytearray)):
            return bytes(answer)
        return json.dumps(answer).encode()


def watcher(tmp_path, fetch, rules=None) -> CardsWatch:
    return CardsWatch(tmp_path, fetch=fetch, clock=FakeClock(), wait=lambda seconds: None, rules=rules)


def list_page(cards, *, total=None, has_more=False, next_page=None, warnings=None):
    payload = {
        "object": "list",
        "total_cards": len(cards) if total is None else total,
        "has_more": has_more,
        "next_page": next_page,
        "data": cards,
    }
    if warnings:
        payload["warnings"] = warnings
    return payload


def test_a_reprint_creates_no_new_mechanic(tmp_path):
    cards = watcher(tmp_path, ScriptedFetch([]))
    first = cards.ingest_cards([oracle_card(keywords=("Treasure",))])
    assert first.new_mechanics == ("Treasure",)
    reprint = cards.ingest_cards(
        [
            oracle_card(
                reprint=True,
                set_code="cmm",
                released_at="2023-08-04",
                prices={"usd": "9.99"},
                keywords=("Treasure",),
            )
        ]
    )
    assert reprint.events[0].kind == "reprint"
    assert reprint.events[0].reprint is True
    assert reprint.new_mechanics == ()
    assert reprint.events[0].new_mechanics == ()


def test_price_and_art_churn_is_ignored(tmp_path):
    cards = watcher(tmp_path, ScriptedFetch([]))
    original = oracle_card()
    cards.ingest_cards([original])
    changed = oracle_card(prices={"usd": "4.20"}, set_code="cmm", reprint=True)
    stored = cards.lookup("Sol Ring")
    incoming = catalog_card(changed)
    assert ignore_price_art_churn(
        stored,
        {
            "oracle_text": incoming.oracle_text,
            "keywords": incoming.keywords,
            "mana_cost": incoming.mana_cost,
            "color_identity": incoming.color_identity,
            "legalities": incoming.legalities,
        },
    )
    delta = cards.ingest_cards([changed])
    assert delta.changed_oracle_ids == ()
    assert delta.new_mechanics == ()


def test_preview_first_paper_release_and_playability_are_distinct(tmp_path):
    cards = watcher(tmp_path, ScriptedFetch([]))
    preview = cards.ingest_cards(
        [
            oracle_card(
                name="Preview Beast",
                oracle_id="oid-preview",
                released_at="2026-12-20",
                games=(),
                preview={"previewed_at": "2026-12-10", "source": "Wizards"},
                keywords=("Explore",),
            )
        ]
    )
    assert preview.events[0].kind == "preview"
    assert preview.events[0].preview is True
    assert preview.events[0].confirmed_playable is False

    paper = cards.ingest_cards(
        [
            oracle_card(
                name="Preview Beast",
                oracle_id="oid-preview",
                released_at="2026-12-14",
                games=("paper",),
                keywords=("Explore",),
            )
        ]
    )
    assert paper.events[0].kind in {"first_paper_release", "confirmed_playable"}
    assert paper.events[0].first_paper_release or paper.events[0].confirmed_playable


def test_front_faces_aliases_oracle_ids_and_reversible_faces_are_indexed(tmp_path):
    cards = watcher(tmp_path, ScriptedFetch([]))
    reversible = oracle_card(
        name="Fire // Ice",
        oracle_id="",
        layout="reversible_card",
        faces=[
            {"name": "Fire", "oracle_id": "oid-fire", "oracle_text": "Fire deals 2 damage.", "mana_cost": "{1}{R}"},
            {"name": "Ice", "oracle_id": "oid-ice", "oracle_text": "Tap target permanent.", "mana_cost": "{1}{U}"},
        ],
        flavor_name="Fire Ice Godzilla",
    )
    cards.ingest_cards([reversible])
    assert cards.lookup("Fire // Ice")["oracle_id"] == "oid-fire"
    assert cards.lookup("Fire")["name"] == "Fire // Ice"
    assert cards.lookup("Ice")["name"] == "Fire // Ice"
    assert cards.lookup("Fire Ice Godzilla")["name"] == "Fire // Ice"
    assert cards.lookup("oid-fire")["name"] == "Fire // Ice"


def test_partial_search_results_are_rejected_without_corrupting_the_banned_snapshot(tmp_path):
    rules = RulesWatch(tmp_path, clock=FakeClock())
    first = ScriptedFetch([list_page([oracle_card(name="Mana Crypt", oracle_id="oid-crypt", commander="banned")])])
    cards = watcher(tmp_path, first, rules=rules)
    assert cards.refresh_banned() == ("Mana Crypt",)

    partial = ScriptedFetch(
        [
            list_page(
                [oracle_card(name="Mana Crypt", oracle_id="oid-crypt", commander="banned")],
                total=2,
                has_more=True,
                next_page="https://api.scryfall.com/cards/search?page=2",
            ),
            OSError("truncated page"),
        ]
    )
    cards.fetch = partial
    with pytest.raises(PartialSearch):
        cards.refresh_banned()
    assert cards.banned_names() == ("Mana Crypt",)

    missing_next = ScriptedFetch(
        [list_page([oracle_card(name="Jeweled Lotus", commander="banned")], total=2, has_more=True, next_page=None)]
    )
    cards.fetch = missing_next
    with pytest.raises(PartialSearch, match="next page"):
        cards.refresh_banned()
    assert cards.banned_names() == ("Mana Crypt",)

    short = ScriptedFetch([list_page([oracle_card(name="Jeweled Lotus", commander="banned")], total=3)])
    cards.fetch = short
    with pytest.raises(PartialSearch, match="collected"):
        cards.refresh_banned()
    assert cards.banned_names() == ("Mana Crypt",)


def test_disappearance_from_banned_search_is_not_treated_as_legal_without_the_card(tmp_path):
    rules = RulesWatch(tmp_path, clock=FakeClock())
    fetch = ScriptedFetch(
        [
            list_page([oracle_card(name="Griselbrand", oracle_id="oid-gris", commander="banned")]),
            list_page([]),
            oracle_card(name="Griselbrand", oracle_id="oid-gris", commander="banned"),
        ]
    )
    cards = watcher(tmp_path, fetch, rules=rules)
    assert cards.refresh_banned() == ("Griselbrand",)
    assert cards.refresh_banned() == ("Griselbrand",)
    assert rules.confirm_still_banned("Griselbrand", "banned") is True


def test_an_unban_confirmed_on_the_card_with_no_later_events_is_unavailable(tmp_path):
    rules = RulesWatch(tmp_path, clock=FakeClock())
    fetch = ScriptedFetch(
        [
            list_page([oracle_card(name="Griselbrand", oracle_id="oid-gris", commander="banned")]),
            list_page([]),
            oracle_card(name="Griselbrand", oracle_id="oid-gris", commander="legal"),
        ]
    )
    cards = watcher(tmp_path, fetch, rules=rules)
    cards.refresh_banned()
    rules.observe_announcement(
        Announcement(
            source_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
            text="Griselbrand is unbanned in Commander effective December 14, 2026.",
            published_at=NOW,
            cards=("Griselbrand",),
            kind="unban",
            official_url="https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
            effective_at=datetime(2026, 12, 14, tzinfo=timezone.utc),
        ),
        cards=("Griselbrand",),
    )
    assert cards.refresh_banned() == ()
    coverage = cards.coverage_for_unban("Griselbrand", [datetime(2026, 12, 13, tzinfo=timezone.utc)])
    assert coverage.status == "unavailable"


def test_search_and_collection_identify_the_client_and_hydrate_only_changed_ids(tmp_path):
    fetch = ScriptedFetch(
        [
            {
                "object": "list",
                "has_more": False,
                "data": [{"id": "print-1"}, {"id": "print-2"}],
            },
            {"object": "list", "not_found": [], "data": [oracle_card(scryfall_id="print-1")]},
        ]
    )
    cards = watcher(tmp_path, fetch)
    new_ids = cards.refresh_manifest(pages=1, overlap=0)
    assert new_ids == ("print-1", "print-2")
    hydrated = cards.hydrate(["print-1"])
    assert hydrated[0]["name"] == "Sol Ring"
    assert all(call[1]["User-Agent"].startswith("cedh-brain/") for call in fetch.calls)
    assert all(call[1]["Accept"] == "application/json" for call in fetch.calls)
    assert "cards/manifest" in fetch.calls[0][0]
    assert fetch.calls[1][0] == "https://api.scryfall.com/cards/collection"
    assert json.loads(fetch.calls[1][2]) == {"identifiers": [{"id": "print-1"}]}


def test_bulk_uses_jsonl_download_uri_when_metadata_changes(tmp_path):
    line = json.dumps(oracle_card()) + "\n"
    blob = gzip.compress(line.encode())
    meta = {
        "data": [
            {
                "type": "oracle_cards",
                "updated_at": "2026-12-14T10:00:00+00:00",
                "jsonl_download_uri": "https://data.scryfall.io/oracle-cards.jsonl.gz",
            },
            {
                "type": "rulings",
                "updated_at": "2026-12-14T10:00:00+00:00",
                "jsonl_download_uri": "https://data.scryfall.io/rulings.jsonl.gz",
            },
        ]
    }
    fetch = ScriptedFetch([meta, blob, meta])
    cards = watcher(tmp_path, fetch)
    delta = cards.refresh_bulk_if_changed()
    assert delta is not None
    assert cards.lookup("Sol Ring")["oracle_id"] == "oid-sol-ring"
    assert fetch.calls[1][0] == "https://data.scryfall.io/oracle-cards.jsonl.gz"
    assert cards.refresh_bulk_if_changed() is None


def test_changed_gameplay_invalidates_card_rulings_and_combo_caches(tmp_path):
    cache = tmp_path / "cards"
    combos = tmp_path / "combos"
    cache.mkdir()
    combos.mkdir()
    card_path = _cache_path(cache, "Sol Ring")
    rulings = cache / "rulings"
    rulings.mkdir()
    rulings_path = _cache_path(rulings, "Sol Ring")
    combo_path = combos / "find-my-combos-abc.json"
    card_path.write_text("{}", encoding="utf-8")
    rulings_path.write_text("{}", encoding="utf-8")
    combo_path.write_text("{}", encoding="utf-8")
    cards = watcher(tmp_path, ScriptedFetch([]))
    cards.ingest_cards([oracle_card()])
    cards.ingest_cards([oracle_card(oracle_text="{T}: Add {C}{C}{C}.")])
    removed = cards.invalidate_caches(["Sol Ring"], cache, combos)
    assert not card_path.exists()
    assert not rulings_path.exists()
    assert not combo_path.exists()
    assert removed


def test_game_changers_are_tracked_apart_from_commander_bans(tmp_path):
    rules = RulesWatch(tmp_path, clock=FakeClock())
    fetch = ScriptedFetch([list_page([oracle_card(name="Rhystic Study", oracle_id="oid-rhystic", game_changer=True)])])
    cards = watcher(tmp_path, fetch, rules=rules)
    assert cards.refresh_game_changers() == ("Rhystic Study",)
    notice = rules.legality("Rhystic Study")
    assert notice is not None
    assert notice.invalidated is False
