"""PR 4 discovery: mechanics, Spellbook lines, packages, adoption. Mocked clocks, no network."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

from cedh_brain.pulse.clock import FakeClock
from cedh_brain.pulse.discovery import (
    SPELLBOOK_EXPORT,
    Board,
    DiscoveryWatch,
    FetchResult,
    adoption_from_registrations,
    match_board,
    match_line,
    match_mechanics,
    match_packages_to_variants,
    parse_export,
    tag_card,
)
from cedh_brain.pulse.lists import Registration

FIXTURES = Path(__file__).parent / "fixtures" / "pulse" / "pr4"
V1 = json.loads((FIXTURES / "spellbook-v1.json").read_text(encoding="utf-8"))
V2 = json.loads((FIXTURES / "spellbook-v2-upgrade.json").read_text(encoding="utf-8"))
V3 = json.loads((FIXTURES / "spellbook-v3-alias-merge.json").read_text(encoding="utf-8"))
BLOCKERS = json.loads((FIXTURES / "spellbook-blockers.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)
KINNAN = {
    "commander_key": "Kinnan, Bonder Prodigy",
    "color_identity": ["G", "U"],
    "cards": ["Kinnan, Bonder Prodigy"],
    "wants": ["nonland_mana", "untap"],
    "relevant": ["Kinnan, Bonder Prodigy"],
}
ROGSI = {
    "commander_key": "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept",
    "color_identity": ["U", "B", "R"],
    "cards": ["Polymorph", "Transmogrify"],
    "wants": ["cheap_token", "cheap_effect", "transform"],
    "relevant": ["Polymorph", "Transmogrify"],
}


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def tideglass(**overrides):
    card = {
        "name": "Tideglass Engine",
        "oracle_id": "oid-tideglass",
        "oracle_text": "{T}: Add {C}{C}. Untap Tideglass Engine only once each turn.",
        "type_line": "Artifact",
        "mana_cost": "{2}",
        "cmc": 2,
        "color_identity": [],
        "keywords": [],
        "legalities": {"commander": "legal"},
        "scryfall_uri": "https://scryfall.com/card/tst/1/tideglass-engine",
    }
    card.update(overrides)
    return card


def watch(tmp_path, fetch=None) -> DiscoveryWatch:
    cache = tmp_path / "combos"
    cache.mkdir()
    (cache / "find-my-combos-deadbeef.json").write_text("{}", encoding="utf-8")
    return DiscoveryWatch(tmp_path, clock=Clock(), fetch=fetch, combo_cache=cache)


def board(**overrides) -> Board:
    payload = dict(
        commander_key="Kinnan, Bonder Prodigy",
        commanders=("Kinnan, Bonder Prodigy",),
        cards=frozenset({"Kinnan, Bonder Prodigy", "Tideglass Engine", "Basalt Monolith", "Freed from the Real", "Island", "Forest"}),
        quantities={"Kinnan, Bonder Prodigy": 1, "Tideglass Engine": 1, "Basalt Monolith": 1, "Freed from the Real": 1},
        color_identity=frozenset({"G", "U"}),
        commander_zone=frozenset({"Kinnan, Bonder Prodigy"}),
        templates={},
        mana_available={"G": 3, "U": 3, "C": 4},
        prerequisites_fulfilled=True,
        legalities={},
        variant_key="v1",
        label="kinnan-ready",
    )
    payload.update(overrides)
    return Board(**payload)


def registration(tid, player, cards, *, commanders=("Kinnan, Bonder Prodigy",), started=1_767_000_000) -> Registration:
    names = frozenset(cards)
    return Registration(
        tid=tid,
        event_name=tid,
        started_at=started,
        player_id=player,
        commanders=commanders,
        cards=names,
        quantities=tuple((name, 1) for name in sorted(names)),
        complete=True,
        size=40,
        wins=3,
        draws=0,
        losses=1,
        cut=False,
    )


def window(card_name: str, hits: int, total: int = 30, events: int = 5) -> list[Registration]:
    rows = []
    for index in range(total):
        extra = [card_name] if index < hits else []
        spice = [f"Spice {index}"]
        rows.append(registration(f"event-{index % events}", f"p{index}", ["Island", "Forest", *extra, *spice]))
    return rows


def test_card_tags_cover_action_trigger_zone_type_mana_and_once_per_turn():
    tags = tag_card(tideglass())
    assert "mana" in tags.actions
    assert "untap" in tags.actions
    assert tags.nonland_mana is True
    assert tags.once_per_turn is True
    assert "Artifact" in tags.permanent_types
    assert tags.preview_url.endswith("tideglass-engine")


def test_new_mechanic_creates_a_tentative_link_to_kinnan(tmp_path):
    discovery = watch(tmp_path)
    links = discovery.observe_mechanic(tideglass(), [KINNAN], variants={"Kinnan, Bonder Prodigy": [{"key": "basalt", "defining_cards": ["Basalt Monolith"]}]})
    assert len(links) == 1
    link = links[0]
    assert link.kind == "tentative"
    assert link.certainty == "hypothesis"
    assert link.certain_win is False
    assert link.role == "own_engine"
    assert "hypothesis" in link.reason
    stored = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    assert stored is not None and stored.kind == "tentative"


def test_spellbook_revision_upgrades_the_tentative_link(tmp_path):
    discovery = watch(tmp_path)
    discovery.observe_mechanic(tideglass(), [KINNAN])
    discovery.apply_export(V1)
    before = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    assert before is not None and before.kind == "tentative"
    delta = discovery.apply_export(V2)
    upgraded = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    assert upgraded is not None
    assert upgraded.kind == "reviewed"
    assert upgraded.certainty == "reviewed_line"
    assert upgraded.spellbook_id == "129-9001"
    assert upgraded.spellbook_url == "https://commanderspellbook.com/combo/129-9001"
    assert upgraded.certain_win is False
    assert any(item.kind == "upgrade" for item in delta.emissions)
    assert not (tmp_path / "combos" / "find-my-combos-deadbeef.json").exists()


def test_qualifying_registrations_change_adoption_independently(tmp_path):
    discovery = watch(tmp_path)
    discovery.observe_mechanic(tideglass(), [KINNAN])
    discovery.apply_export(V2)
    unseen = discovery.observe_registrations(window("Tideglass Engine", 0), window("Tideglass Engine", 0), "Tideglass Engine", "Kinnan, Bonder Prodigy")
    assert unseen.state == "unseen with coverage"
    link_before = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    rising = discovery.observe_registrations(
        window("Tideglass Engine", 4),
        window("Tideglass Engine", 12),
        "Tideglass Engine",
        "Kinnan, Bonder Prodigy",
    )
    assert rising.qualifying is True
    assert rising.state == "rising"
    assert rising.delta_pp is not None and rising.delta_pp >= 5
    link_after = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    assert link_before is not None and link_after is not None
    assert link_after.kind == "reviewed"
    assert link_after.certainty == link_before.certainty
    still = adoption_from_registrations(window("Tideglass Engine", 4), window("Tideglass Engine", 4), "Tideglass Engine", "Kinnan, Bonder Prodigy")
    assert still.state == "sighted"
    assert still.qualifying is False


def test_alias_merge_emits_once(tmp_path):
    discovery = watch(tmp_path)
    first = discovery.apply_export(
        {
            "timestamp": "2026-12-19T00:00:00Z",
            "version": "5.4.0",
            "variants": [
                {**V1["variants"][0], "id": "129-4131-old"},
                {**V1["variants"][0], "id": "basalt-kinnan-legacy"},
            ],
            "aliases": [],
        }
    )
    assert {item.canonical_id for item in first.emissions if item.kind == "spellbook"} == {"129-4131-old", "basalt-kinnan-legacy"}
    merged = discovery.apply_export(V3)
    alias_emissions = [item for item in merged.emissions if item.kind == "alias_merge"]
    assert len(alias_emissions) == 1
    assert alias_emissions[0].canonical_id == "129-4131"
    again = discovery.apply_export(V3)
    assert [item for item in again.emissions if item.kind == "alias_merge"] == []
    assert discovery.emitted().count("alias-merge:129-4131") == 1


def test_templates_wrong_color_costs_and_prerequisites_cannot_produce_a_certain_win():
    export = parse_export(BLOCKERS)
    by_id = {line.id: line for line in export.lines}
    ready = match_line(by_id["ready-line"], board())
    assert ready.status == "included"
    assert ready.certain_win is True

    templated = match_line(by_id["template-line"], board(templates={}))
    assert templated.certain_win is False
    assert templated.status == "unresolved"
    assert any("template" in reason for reason in templated.reasons)

    colorful = match_line(
        by_id["white-line"],
        board(
            cards=frozenset({"Kinnan, Bonder Prodigy", "Heliod, Sun-Crowned", "Walking Ballista"}),
            quantities={"Heliod, Sun-Crowned": 1, "Walking Ballista": 1},
            mana_available={"W": 2, "C": 2},
        ),
    )
    assert colorful.certain_win is False
    assert colorful.status == "invalidated"
    assert any("wrong color" in reason for reason in colorful.reasons)

    costly = match_line(by_id["cost-line"], board(cards=frozenset({"Kinnan, Bonder Prodigy", "Thrasios, Triton Hero"}), quantities={"Thrasios, Triton Hero": 1}, mana_available={"G": 1, "U": 1}))
    assert costly.certain_win is False
    assert any("unfulfilled cost" in reason for reason in costly.reasons)

    blocked = match_line(by_id["prereq-line"], board(prerequisites_fulfilled=False))
    assert blocked.certain_win is False
    assert blocked.status == "unresolved"
    assert "missing prerequisites" in blocked.reasons


def test_unknown_keyword_keeps_the_preview_and_revisits_on_spellbook(tmp_path):
    discovery = watch(tmp_path)
    links = discovery.observe_mechanic(tideglass(keywords=["Tidebond"]), [KINNAN], known_keywords=["Flying"])
    unknown = [link for link in links if link.kind == "unknown_keyword"]
    assert unknown
    assert unknown[0].preview_url.endswith("tideglass-engine")
    assert unknown[0].revisit is True
    discovery.apply_export(V2)
    revisited = discovery.revisit_unknown("spellbook")
    assert revisited
    assert any(link.kind == "reviewed" for link in revisited)
    assert discovery._state["unknown"] == []


def test_wrong_color_own_engine_is_not_linked_and_opposing_threat_is_distinct():
    threat = {
        "name": "Obsidian Lock",
        "oracle_id": "oid-lock",
        "oracle_text": "Artifacts don't untap during their controllers' untap steps.",
        "type_line": "Enchantment",
        "mana_cost": "{2}{B}",
        "cmc": 3,
        "color_identity": ["B"],
        "keywords": [],
        "legalities": {"commander": "legal"},
    }
    links = match_mechanics(threat, [KINNAN])
    assert links
    assert all(link.role == "opposing_threat" for link in links)
    assert all(link.certain_win is False for link in links)
    heliod = {
        "name": "Heliod, Sun-Crowned",
        "oracle_text": "{1}{W}: Put a +1/+1 counter on target creature or enchantment you control.",
        "type_line": "Legendary Enchantment Creature — God",
        "color_identity": ["W"],
        "keywords": [],
        "cmc": 3,
        "legalities": {"commander": "legal"},
    }
    assert match_mechanics(heliod, [KINNAN]) == ()


def test_exact_template_match_ranks_above_shared_keywords():
    keyword_card = tideglass(name="Keyword Rock", oracle_id="oid-key", keywords=["Untap"], oracle_text="{T}: Add {G}.")
    template_card = tideglass(name="Template Rock", oracle_id="oid-tmp")
    links = match_mechanics(
        template_card,
        [KINNAN],
        template_hits={"nonland_mana": ["Template Rock"]},
    ) + match_mechanics(keyword_card, [KINNAN])
    ranked = sorted(links, key=lambda item: item.rank)
    assert ranked[0].card == "Template Rock"
    assert ranked[0].rank < next(item.rank for item in ranked if item.card == "Keyword Rock")


def test_cheap_token_matches_a_transformation_shell():
    token = {
        "name": "Spark Familiar",
        "oracle_text": "When Spark Familiar enters, create a 1/1 red Goblin creature token.",
        "type_line": "Creature — Goblin",
        "mana_cost": "{R}",
        "cmc": 1,
        "color_identity": ["R"],
        "keywords": [],
        "legalities": {"commander": "legal"},
    }
    links = match_mechanics(token, [ROGSI])
    assert links
    assert links[0].role == "own_engine"
    assert links[0].kind == "tentative"


def test_included_one_away_invalidated_and_unresolved_are_separate():
    export = parse_export(V2)
    included = match_board(export, board())
    assert any(item.canonical_id == "129-9001" for item in included.included)
    away = match_board(
        export,
        board(cards=frozenset({"Kinnan, Bonder Prodigy", "Basalt Monolith"}), quantities={"Basalt Monolith": 1}),
    )
    assert any(item.canonical_id == "129-9001" for item in away.one_piece_away)
    banned = match_board(export, board(legalities={"Tideglass Engine": "banned"}))
    assert any(item.status == "invalidated" for item in banned.invalidated)
    unresolved = match_board(parse_export(BLOCKERS), board(templates={}, prerequisites_fulfilled=False))
    assert unresolved.unresolved


def test_conditional_spellbook_check_streams_gzip_and_skips_unchanged(tmp_path):
    body = gzip.compress(json.dumps(V1).encode())
    calls = []

    def fetch(url, headers, payload=None):
        calls.append((url, headers, payload))
        if headers.get("If-None-Match") == '"v1"':
            return FetchResult(304, b"", {"ETag": '"v1"'})
        return FetchResult(200, body, {"ETag": '"v1"'})

    discovery = watch(tmp_path, fetch=fetch)
    first = discovery.refresh_spellbook()
    assert first.unchanged is False
    assert first.timestamp == V1["timestamp"]
    second = discovery.refresh_spellbook()
    assert second.unchanged is True
    assert calls[0][0] == SPELLBOOK_EXPORT
    assert calls[0][2] is None
    assert calls[1][1]["If-None-Match"] == '"v1"'
    assert calls[0][1]["User-Agent"].startswith("cedh-brain/")


def test_truncated_export_is_rejected_and_previous_revision_stays(tmp_path):
    discovery = watch(tmp_path)
    discovery.apply_export(V1)
    try:
        discovery.apply_export({"timestamp": "x", "version": "1"})
        raise AssertionError("truncated export should fail")
    except Exception as error:
        assert "variants" in str(error) or "timestamp" in str(error)
    current = discovery.current_export()
    assert current is not None
    assert current.timestamp == V1["timestamp"]


def test_emerging_packages_attach_to_commander_variants():
    rows = []
    for index in range(12):
        cards = ["Island", "Forest", "Tideglass Engine", "Basalt Monolith", "Rok-Tahk, Budding Scientist", f"Flex {index}"]
        rows.append(registration(f"pkg-{index % 3}", f"pkg{index}", cards))
    for index in range(12):
        rows.append(registration(f"other-{index % 3}", f"o{index}", ["Island", "Forest", f"Other {index}"]))
    packages = match_packages_to_variants(rows, "Kinnan, Bonder Prodigy")
    assert packages
    assert all(item.commander_key == "Kinnan, Bonder Prodigy" for item in packages)
    assert all(item.variant_key for item in packages)


def test_proposed_change_compares_lines_lost_without_sending_the_list(tmp_path):
    discovery = watch(tmp_path)
    discovery.apply_export(V2)
    before = board()
    after = board(cards=frozenset({"Kinnan, Bonder Prodigy", "Basalt Monolith"}), quantities={"Basalt Monolith": 1})
    delta = discovery.compare_change(before, after)
    assert "129-9001" in delta.lost
    reports = discovery.match_lists([before])
    assert reports[0].included


def test_saved_version_and_field_list_replay_use_the_card_index(tmp_path):
    discovery = watch(tmp_path)
    field = board(label="field")
    saved = board(label="saved-v7")
    delta = discovery.apply_export(V2, boards=[field], versions=[saved])
    assert "129-9001" in delta.changed
    reports = discovery.match_lists([field, saved])
    assert len(reports) == 2
    assert all(any(item.url.startswith("https://commanderspellbook.com/combo/") for item in report.included) for report in reports)


def test_mocked_pulse_clock_can_drive_discovery(tmp_path):
    clock = FakeClock(1_767_000_000)
    discovery = DiscoveryWatch(tmp_path, clock=lambda: datetime.fromtimestamp(clock.now(), timezone.utc))
    discovery.observe_mechanic(tideglass(), [KINNAN])
    clock.advance(172_800)
    discovery.apply_export(V2)
    link = discovery.link_for("Kinnan, Bonder Prodigy", "Tideglass Engine")
    assert link is not None and link.kind == "reviewed"
