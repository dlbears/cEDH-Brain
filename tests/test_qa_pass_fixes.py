"""QA pass: library size, color identity, fetches, coverage, builds, import notes, snapshot fallback."""
from pathlib import Path

from cedh_brain.deckstats.hands import hand_odds
from cedh_brain.deckstats.mana import mana_analysis
from cedh_brain.deckstats.playable import playable_sources
from cedh_brain.deckstats.production import fetch_targets
from cedh_brain.field.associations import field_builds
from cedh_brain.field.draft import build_draft
from cedh_brain.field.field import build_field
from cedh_brain.field.meta import commander_detail, commander_index
from cedh_brain.field.replay import field_replay
from cedh_brain.fieldstats import window_coverage
from cedh_brain.importers.spellbook import URL_BOARDS_NOTE, import_deck_url
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from cedh_brain.field.threat import threat_analysis
from tests.helpers import card, resolved_card, resolved_deck
from tests.test_import_spellbook import SavedResponse
from tests.workspace_support import KINNAN, KINNAN_SNAPSHOT, PAIR

PAIRS = Path(__file__).parent / "fixtures" / "field" / "pairs-sample.jsonl.gz"


def grixis_card(name, **fields):
    return card(name, color_identity=("U", "B", "R"), **fields)


def test_partner_opening_hands_use_the_98_card_library():
    commanders = (
        resolved_card("Rograkh, Son of Rohgahh", data=grixis_card("Rograkh, Son of Rohgahh", type_line="Legendary Creature")),
        resolved_card("Silas Renn, Seeker Adept", data=grixis_card("Silas Renn, Seeker Adept", type_line="Legendary Creature")),
    )
    cards = tuple(
        resolved_card(f"Island {i}", data=card("Island", type_line="Basic Land — Island", produced_mana=("U",)))
        for i in range(23)
    ) + tuple(
        resolved_card(f"Spell {i}", data=card(f"Spell {i}", mana_cost="{U}", type_line="Instant"))
        for i in range(75)
    )
    odds = hand_odds(resolved_deck(commanders, cards))
    assert odds.library == 98
    assert odds.lands == 23


def test_single_commander_opening_hands_use_the_99_card_library():
    commander = resolved_card("Kinnan, Bonder Prodigy", data=card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", color_identity=("G", "U")))
    cards = tuple(resolved_card("Forest", data=card("Forest", type_line="Basic Land — Forest", produced_mana=("G",))) for _ in range(99))
    assert hand_odds(resolved_deck((commander,), cards)).library == 99


def test_command_tower_and_arcane_signet_stay_inside_grixis_identity():
    commanders = (
        resolved_card("Rograkh, Son of Rohgahh", data=grixis_card("Rograkh, Son of Rohgahh", type_line="Legendary Creature")),
        resolved_card("Silas Renn, Seeker Adept", data=grixis_card("Silas Renn, Seeker Adept", type_line="Legendary Creature")),
    )
    tower = card(
        "Command Tower",
        type_line="Land",
        produced_mana=("W", "U", "B", "R", "G"),
        oracle_text="{T}: Add one mana of any color in your commander's color identity.",
    )
    signet = card(
        "Arcane Signet",
        type_line="Artifact",
        produced_mana=("W", "U", "B", "R", "G"),
        oracle_text="{T}: Add one mana of any color in your commander's color identity.",
    )
    tomb = card("Ancient Tomb", type_line="Land", produced_mana=("C",), oracle_text="{T}: Add {C}{C}. Ancient Tomb deals 2 damage to you.")
    deck = resolved_deck(
        commanders,
        (
            resolved_card("Command Tower", data=tower),
            resolved_card("Arcane Signet", data=signet),
            resolved_card("Ancient Tomb", data=tomb),
            resolved_card("Counterspell", data=card("Counterspell", mana_cost="{U}{U}", type_line="Instant")),
        ),
    )
    mana = mana_analysis(deck)
    assert set(mana.identity) == {"U", "B", "R"}
    assert mana.land_sources["W"] == 0 and mana.land_sources["G"] == 0
    assert mana.all_sources["W"] == 0 and mana.all_sources["G"] == 0
    assert mana.land_sources["U"] == 1
    assert "Command Tower" not in mana.lands_without_production
    assert "Ancient Tomb" not in mana.lands_without_production
    play = playable_sources(deck)
    colors = {row["name"]: row["colors"] for row in play["rows"]}
    assert set(colors["Command Tower"]) <= {"U", "B", "R"}
    assert set(colors["Arcane Signet"]) <= {"U", "B", "R"}
    assert "W" not in play["five_color"] and "G" not in play["five_color"]


def test_identity_lands_are_known_from_oracle_text_when_produced_mana_is_missing():
    commanders = (
        resolved_card("Rograkh, Son of Rohgahh", data=grixis_card("Rograkh, Son of Rohgahh", type_line="Legendary Creature")),
    )
    tower = card(
        "Command Tower",
        type_line="Land",
        oracle_text="{T}: Add one mana of any color in your commander's color identity.",
    )
    tomb = card("Ancient Tomb", type_line="Land", oracle_text="{T}: Add {C}{C}. Ancient Tomb deals 2 damage to you.")
    mana = mana_analysis(resolved_deck(commanders, (resolved_card("Command Tower", data=tower), resolved_card("Ancient Tomb", data=tomb))))
    assert mana.lands_without_production == ()
    assert mana.land_sources["U"] == 1


def test_fetchlands_only_find_lands_with_matching_basic_types():
    commanders = (resolved_card("Kinnan, Bonder Prodigy", data=card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", color_identity=("G", "U"))),)
    delta = card("Polluted Delta", type_line="Land", oracle_text="{T}, Pay 1 life, Sacrifice Polluted Delta: Search your library for an Island or Swamp card, put it onto the battlefield, then shuffle.")
    island = card("Island", type_line="Basic Land — Island", produced_mana=("U",))
    underground = card("Underground Sea", type_line="Land — Island Swamp", produced_mana=("U", "B"))
    tomb = card("Ancient Tomb", type_line="Land", produced_mana=("C",), oracle_text="{T}: Add {C}{C}.")
    tower = card("Command Tower", type_line="Land", produced_mana=("W", "U", "B", "R", "G"), oracle_text="{T}: Add one mana of any color in your commander's color identity.")
    strand = card("Flooded Strand", type_line="Land", oracle_text="{T}, Pay 1 life, Sacrifice Flooded Strand: Search your library for a Plains or Island card, put it onto the battlefield, then shuffle.")
    city = card("City of Traitors", type_line="Land", oracle_text="{T}: Add {C}{C}.")
    caverns = card("Gemstone Caverns", type_line="Land", oracle_text="If this card is in your opening hand and you're not the starting player, you may begin the game with Gemstone Caverns on the battlefield with a luck counter on it. If you do, exile a card from your hand.")
    phyrexian = card("Phyrexian Tower", type_line="Land", produced_mana=("C",))
    otawara = card("Otawara, Soaring City", type_line="Legendary Land", produced_mana=("U",))
    deck = resolved_deck(
        commanders,
        tuple(resolved_card(data.name, data=data) for data in (delta, island, underground, tomb, tower, strand, city, caverns, phyrexian, otawara)),
    )
    rows = {row["name"]: row for row in playable_sources(deck)["rows"]}
    targets = rows["Polluted Delta"]["note"]
    assert "Island" in targets and "Underground Sea" in targets
    for banned in ("Ancient Tomb", "Command Tower", "Flooded Strand", "City of Traitors", "Gemstone Caverns", "Phyrexian Tower", "Otawara, Soaring City", "Polluted Delta"):
        assert banned not in targets
    mana = mana_analysis(deck)
    assert "Command Tower" not in mana.lands_without_production
    assert "Ancient Tomb" not in mana.lands_without_production


FETCHLANDS = {
    "Flooded Strand": "Search your library for a Plains or Island card, put it onto the battlefield, then shuffle.",
    "Polluted Delta": "Search your library for an Island or Swamp card, put it onto the battlefield, then shuffle.",
    "Scalding Tarn": "Search your library for an Island or Mountain card, put it onto the battlefield, then shuffle.",
    "Misty Rainforest": "Search your library for a Forest or Island card, put it onto the battlefield, then shuffle.",
    "Windswept Heath": "Search your library for a Forest or Plains card, put it onto the battlefield, then shuffle.",
    "Wooded Foothills": "Search your library for a Mountain or Forest card, put it onto the battlefield, then shuffle.",
    "Bloodstained Mire": "Search your library for a Swamp or Mountain card, put it onto the battlefield, then shuffle.",
    "Arid Mesa": "Search your library for a Mountain or Plains card, put it onto the battlefield, then shuffle.",
    "Marsh Flats": "Search your library for a Plains or Swamp card, put it onto the battlefield, then shuffle.",
    "Verdant Catacombs": "Search your library for a Swamp or Forest card, put it onto the battlefield, then shuffle.",
}


def test_every_fetchland_is_a_fetch_when_a_matching_basic_is_in_the_list():
    commanders = (resolved_card("Kinnan, Bonder Prodigy", data=card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", color_identity=("G", "U"))),)
    basics = (
        card("Plains", type_line="Basic Land — Plains", produced_mana=("W",)),
        card("Island", type_line="Basic Land — Island", produced_mana=("U",)),
        card("Swamp", type_line="Basic Land — Swamp", produced_mana=("B",)),
        card("Mountain", type_line="Basic Land — Mountain", produced_mana=("R",)),
        card("Forest", type_line="Basic Land — Forest", produced_mana=("G",)),
    )
    for name, text in FETCHLANDS.items():
        fetch = card(name, type_line="Land", oracle_text=f"{{T}}, Pay 1 life, Sacrifice {name}: {text}")
        deck = resolved_deck(commanders, tuple(resolved_card(data.name, data=data) for data in (fetch, *basics)))
        row = {item["name"]: item for item in playable_sources(deck)["rows"]}[name]
        assert row["kind"] == "fetch", name
        assert row["colors"], name


def test_mana_lands_that_search_stay_mana_sources():
    commanders = (resolved_card("Kinnan, Bonder Prodigy", data=card("Kinnan, Bonder Prodigy", type_line="Legendary Creature", color_identity=("G", "U"))),)
    forest = card("Forest", type_line="Basic Land — Forest", produced_mana=("G",))
    ash = card(
        "Ash Barrens",
        type_line="Land",
        produced_mana=("C",),
        oracle_text="{T}: Add {C}.\nBasic landcycling {1} ({1}, Discard this card: Search your library for a basic land card, reveal it, put it into your hand, then shuffle.)",
    )
    cave = card(
        "Urza's Cave",
        type_line="Land",
        produced_mana=("C",),
        oracle_text="{T}: Add {C}.\n{3}, {T}, Sacrifice Urza's Cave: Search your library for a land card, put it onto the battlefield, then shuffle.",
    )
    deck = resolved_deck(commanders, tuple(resolved_card(data.name, data=data) for data in (ash, cave, forest)))
    rows = {row["name"]: row for row in playable_sources(deck)["rows"]}
    assert rows["Ash Barrens"]["kind"] != "fetch" and rows["Ash Barrens"]["kind"] != "fetch_depleted"
    assert rows["Urza's Cave"]["kind"] != "fetch" and rows["Urza's Cave"]["kind"] != "fetch_depleted"
    assert fetch_targets(cave, [cave, forest]) == ("Forest",)


def test_window_coverage_counts_this_commanders_complete_lists(tmp_path):
    kinnan = Standing("a", "a", 1, 0, 0, (KINNAN,), (("Forest", "0c", 99),))
    other = Standing("b", "b", 1, 0, 0, ("Other",), (("Forest", "0c", 99),))
    snapshot = Snapshot(tmp_path / "s.jsonl.gz", [Tournament("t", "Cup", 1_700_000_000, 2, (kinnan, other), frozenset())])
    covered = window_coverage(snapshot, [KINNAN])
    assert covered.commander_entries == 1
    assert covered.complete_decks == 1


def test_meta_index_list_coverage_uses_the_commanders_own_lists():
    rows = commander_index(Snapshot(KINNAN_SNAPSHOT), since_days=180, min_players=None)
    row = next(item for item in rows if item["commander"] == KINNAN)
    assert row["coverage"]["complete_decks"] == row["decks"]
    assert row["coverage"]["complete_decks"] <= row["coverage"]["commander_entries"]


def test_meta_and_draft_share_build_labels_for_a_small_field():
    snapshot = Snapshot(PAIRS)
    field = build_field(snapshot, PAIR, since_days=None, min_players=None)
    labels = [build.label for build in field_builds(field)]
    detail = commander_detail(snapshot, PAIR, since_days=None, min_players=None)
    draft = build_draft(snapshot, PAIR, since_days=None, min_players=None)
    assert [build["label"] for build in detail["builds"]] == labels
    if not draft["abstain"]:
        assert [build["label"] for build in draft["builds"]] == labels
        if "other" in labels:
            chosen = build_draft(snapshot, PAIR, since_days=None, min_players=None, build_label="other")
            assert chosen["reason"] != "n/a (build other is not in this window)"


def test_threat_payload_keeps_window_list_count_on_decks_with_list(tmp_path):
    report = threat_analysis(Snapshot(PAIRS), ["Thrasios, Triton Hero / Tymna the Weaver"], cache_dir=tmp_path, fetch=lambda *a, **k: b'{"results":{"included":[]}}', since_days=None)
    threat = report.threats[0]
    payload = report.to_dict()["threats"][0]
    assert payload["field_decks"] == threat.field_decks
    assert payload["decks_with_list"] == threat.decks_with_list
    assert payload["complete_lists_in_window"] == threat.decks_with_list
    assert payload["decks_with_list"] >= payload["field_decks"]
    printed = "\n".join(line for _, _, lines in report.sections() for line in lines)
    assert f"{threat.field_decks} of {threat.decks_with_list} complete lists in the window" in printed


def test_spellbook_import_warns_that_sideboards_are_left_out():
    payload = {
        "main": [{"card": "Sol Ring", "quantity": 1}],
        "commanders": [{"card": "Kinnan, Bonder Prodigy", "quantity": 1}],
        "sideboard": [{"card": "Pithing Needle", "quantity": 1}],
        "maybeboard": [{"card": "Island", "quantity": 1}],
    }
    deck = import_deck_url("https://moxfield.com/decks/abc", SavedResponse(payload))
    assert URL_BOARDS_NOTE in deck.warnings[0]
    assert "sideboard" in deck.warnings[0]


def test_an_empty_data_folder_falls_back_to_the_bundled_database(tmp_path, monkeypatch):
    from cedh_brain import config

    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path / "empty-data"))
    (tmp_path / "empty-data").mkdir()
    assert config.resolve_snapshot() == config.tournament_db_path()
    explicit = tmp_path / "named.jsonl.gz"
    assert config.resolve_snapshot(explicit) == explicit


def test_replay_cutoffs_carry_a_calendar_day():
    snapshot = Snapshot(KINNAN_SNAPSHOT)
    report = field_replay(snapshot, [KINNAN], pod=(KINNAN,))
    assert report["windows"]
    for window in report["windows"]:
        assert window["cutoff_day"]
        assert len(window["cutoff_day"]) == 10
        assert window["cutoff_day"][4] == "-"
