"""Playable sources and trim previews. Card data is local; nothing is saved."""
from cedh_brain.cards.resolve import ResolvedCard, ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.deckstats.playable import playable_sources
from cedh_brain.deckstats.trim import trim_preview
from tests.workspace_support import KINNAN_TEXT, Client, start


def card(name, **fields):
    base = dict(
        name=name, mana_cost="", cmc=0, type_line="Land", oracle_text="", color_identity=(),
        legalities={"commander": "legal"}, image_uri=None, produced_mana=(), layout="normal",
        front_type_line=fields.get("type_line", "Land"), front_mana_cost="",
    )
    base.update(fields)
    return CardData(**base)


def resolved(commanders, cards):
    deck = Deck(
        tuple(CardEntry(name, 1, "commander") for name, _ in commanders),
        tuple(CardEntry(name, qty, "main") for name, qty, _ in cards),
    )
    return ResolvedDeck(
        deck,
        tuple(ResolvedCard(entry, data) for entry, (_, data) in zip(deck.commanders, commanders)),
        tuple(ResolvedCard(entry, data) for entry, (_, _, data) in zip(deck.cards, cards)),
    )


def test_a_spell_land_back_counts_once_and_a_fetch_needs_a_target():
    kinnan = card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", front_type_line="Legendary Creature")
    mdfc = card(
        "Glasspool Mimic // Glasspool Shore",
        type_line="Creature — Shapeshifter // Land",
        front_type_line="Creature — Shapeshifter",
        layout="modal_dfc",
        produced_mana=("U",),
    )
    fetch = card("Flooded Strand", oracle_text="Search your library for a Plains or Island card.")
    heath = card("Windswept Heath", oracle_text="Search your library for a Forest or Plains card.")
    island = card("Island", type_line="Basic Land — Island", front_type_line="Basic Land — Island", produced_mana=("U",))
    forest = card("Forest", type_line="Basic Land — Forest", front_type_line="Basic Land — Forest", produced_mana=("G",))
    report = playable_sources(resolved(
        [("Kinnan, Bonder Prodigy", kinnan)],
        [("Glasspool Mimic // Glasspool Shore", 1, mdfc), ("Flooded Strand", 1, fetch), ("Island", 1, island)],
    ))
    kinds = {row["name"]: row["kind"] for row in report["rows"]}
    assert kinds["Glasspool Mimic // Glasspool Shore"] == "land_back_option"
    assert kinds["Flooded Strand"] == "fetch"
    heath_report = playable_sources(resolved(
        [("Kinnan, Bonder Prodigy", kinnan)],
        [("Windswept Heath", 1, heath), ("Forest", 1, forest)],
    ))
    assert {row["name"]: row["kind"] for row in heath_report["rows"]}["Windswept Heath"] == "fetch"
    depleted = playable_sources(resolved([("Kinnan, Bonder Prodigy", kinnan)], [("Flooded Strand", 1, fetch)]))
    assert {row["name"]: row["kind"] for row in depleted["rows"]}["Flooded Strand"] == "fetch_depleted"


def test_restricted_missing_and_partner_identity_are_disclosed():
    thrasios = card("Thrasios, Triton Hero", type_line="Legendary Creature", front_type_line="Legendary Creature", color_identity=("G", "U"))
    tymna = card("Tymna the Weaver", type_line="Legendary Creature", front_type_line="Legendary Creature", color_identity=("W", "B"))
    rock = card("Mana Vault", type_line="Artifact", front_type_line="Artifact", oracle_text="Spend this mana only to cast artifact spells.", produced_mana=("C",))
    report = playable_sources(resolved(
        [("Thrasios, Triton Hero", thrasios), ("Tymna the Weaver", tymna)],
        [("Mana Vault", 1, rock)],
    ))
    assert report["commander_identity"]["colors"] == ["G", "U", "W", "B"]
    missing = ResolvedDeck(
        Deck((CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),), (CardEntry("Unknown Card", 1, "main"),)),
        (ResolvedCard(CardEntry("Kinnan, Bonder Prodigy", 1, "commander"), None),),
        (ResolvedCard(CardEntry("Unknown Card", 1, "main"), None),),
    )
    assert "Unknown Card" in playable_sources(missing)["unresolved"]


def _pool(n):
    commander = CardEntry("Kinnan, Bonder Prodigy", 1, "commander")
    cards = tuple(CardEntry(f"Card {i}", 1, "main") for i in range(n - 1))
    data_c = card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", front_type_line="Legendary Creature")
    resolved_cards = tuple(
        ResolvedCard(entry, card(entry.name, type_line="Artifact", front_type_line="Artifact", cmc=float(i)))
        for i, entry in enumerate(cards)
    )
    deck = Deck((commander,), cards)
    return ResolvedDeck(deck, (ResolvedCard(commander, data_c),), resolved_cards)


def test_a_103_card_pool_trims_to_100_unless_locks_block_it():
    preview = trim_preview(_pool(103))
    assert preview["reason"] is None
    assert preview["deck"].card_count() == 100
    locked = tuple(f"Card {i}" for i in range(102))
    blocked = trim_preview(_pool(103), locked=locked)
    assert blocked["reason"] and blocked["deck"].card_count() > 100


def test_trim_preview_does_not_save_the_deck(tmp_path):
    running = start(tmp_path)
    try:
        client = Client(running.base)
        status, saved = client.post("/api/decks", {"source": KINNAN_TEXT, "name": "Trim me"})
        assert status == 201
        deck_id = saved["deck_id"]
        before = client.get(f"/api/decks/{deck_id}")[1]["version"]["number"]
        status, preview = client.post("/api/trim-preview", {"deck": client.get(f"/api/decks/{deck_id}")[1]["version"]["deck"], "locked": ["Sol Ring"]})
        assert status == 200 and preview["saved"] is False
        after = client.get(f"/api/decks/{deck_id}")[1]["version"]["number"]
        assert after == before
    finally:
        running.close()
