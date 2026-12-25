"""Seeded casting-lab trials. No network."""
from cedh_brain.cards.resolve import ResolvedCard, ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.deckstats.casting import run_trials
from cedh_brain.deckstats.hands import keepable_chance
from tests.workspace_support import KINNAN_TEXT, Client, start


def _card(name, land=False, tapped=False):
    return CardData(
        name=name, mana_cost="", cmc=0,
        type_line="Basic Land — Forest" if land else "Artifact",
        oracle_text="This land enters tapped." if tapped else "",
        color_identity=(), legalities={"commander": "legal"}, image_uri=None,
        produced_mana=("G",) if land else ("C",),
        front_type_line="Basic Land — Forest" if land else "Artifact",
    )


def _deck(lands, sources, blanks=0):
    commander = CardEntry("Kinnan, Bonder Prodigy", 1, "commander")
    cards = [CardEntry("Forest", lands, "main"), CardEntry("Sol Ring", sources, "main")]
    resolved_cards = [
        ResolvedCard(cards[0], _card("Forest", land=True)),
        ResolvedCard(cards[1], _card("Sol Ring")),
    ]
    if blanks:
        cards.append(CardEntry("Grizzly Bears", blanks, "main"))
        resolved_cards.append(ResolvedCard(cards[2], CardData(
            name="Grizzly Bears", mana_cost="{1}{G}", cmc=2, type_line="Creature — Bear",
            oracle_text="", color_identity=("G",), legalities={"commander": "legal"}, image_uri=None,
            front_type_line="Creature — Bear",
        )))
    deck = Deck((commander,), tuple(cards))
    return ResolvedDeck(deck, (ResolvedCard(commander, _card("Kinnan, Bonder Prodigy")),), tuple(resolved_cards))


def test_the_same_seed_reproduces_the_keep_rate():
    first = run_trials(_deck(36, 10, 53), seed=7, trials=400, mulligan=False)
    second = run_trials(_deck(36, 10, 53), seed=7, trials=400, mulligan=False)
    assert first == second
    assert first["keepable"] is not None


def test_no_mulligan_keep_rate_is_near_the_exact_keepable_chance():
    lands, others, rest = 36, 10, 53
    exact = keepable_chance(lands, others, 99)
    simulated = run_trials(_deck(lands, others, rest), seed=3, trials=4000, mulligan=False)
    se = simulated["standard_error"]
    assert abs(simulated["keepable"] - exact) <= 3 * se + 0.01


def test_restricted_sources_return_n_a():
    commander = CardEntry("Kinnan, Bonder Prodigy", 1, "commander")
    vault = CardEntry("Mana Vault", 1, "main")
    data = CardData(
        name="Mana Vault", mana_cost="{1}", cmc=1, type_line="Artifact",
        oracle_text="Spend this mana only to cast artifact spells.",
        color_identity=(), legalities={"commander": "legal"}, image_uri=None,
        produced_mana=("U",), front_type_line="Artifact",
    )
    resolved = ResolvedDeck(Deck((commander,), (vault,)), (ResolvedCard(commander, _card("Kinnan, Bonder Prodigy")),), (ResolvedCard(vault, data),))
    report = run_trials(resolved, seed=1, trials=10)
    assert report["keepable"] is None and "restricted" in report["reason"]


def test_on_curve_rates_are_estimates_with_sample_and_range():
    report = run_trials(_deck(36, 10, 53), seed=11, trials=500, mulligan=True)
    assert report["basis"] == "estimate"
    assert report["sample"] == "500 trials, seed 11"
    assert [row["turn"] for row in report["on_curve"]] == [1, 2, 3, 4]
    for row in report["on_curve"]:
        assert row["basis"] == "estimate"
        assert 0 <= row["low"] <= row["rate"] <= row["high"] <= 1


def test_a_short_library_returns_n_a():
    report = run_trials(_deck(2, 1, 0), seed=1, trials=10)
    assert report["keepable"] is None
    assert "fewer than 7" in report["reason"]


def test_casting_lab_api_does_not_save(tmp_path):
    running = start(tmp_path)
    try:
        client = Client(running.base)
        status, preview = client.post("/api/decks/preview", {"source": KINNAN_TEXT})
        assert status == 200
        status, report = client.post("/api/casting-lab", {"deck": preview["deck"], "seed": 1, "trials": 50, "mulligan": False})
        assert status == 200
        assert report["seed"] == 1
        assert report["keepable"] is None
        status, vault_preview = client.post("/api/decks/preview", {"source": "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Mana Vault\n50 Forest\n48 Island\n"})
        assert status == 200
        status, vault = client.post("/api/casting-lab", {"deck": vault_preview["deck"], "seed": 1, "trials": 20})
        assert status == 200
        assert vault["keepable"] is None and "restricted" in vault["reason"]
        status, open_preview = client.post("/api/decks/preview", {"source": "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Sol Ring\n50 Forest\n48 Island\n"})
        assert status == 200
        status, supported = client.post("/api/casting-lab", {"deck": open_preview["deck"], "seed": 1, "trials": 50, "mulligan": False})
        assert status == 200
        assert supported["keepable"] is not None
        assert supported["basis"] == "estimate"
        assert supported["on_curve"]
    finally:
        running.close()
