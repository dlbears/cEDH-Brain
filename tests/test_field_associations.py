import dataclasses
import json
import math
import random
import time
from pathlib import Path

import pytest

from cedh_brain.combos import Combo, ComboReport, parse_combos
from cedh_brain.field.associations import (
    Build,
    ComboAssociation,
    builds,
    card_pairs,
    combo_associations,
    lift,
    log_odds,
    log_odds_se,
    staple_cards,
)
from cedh_brain.field.estimates import Ratio
from cedh_brain.field.field import CommanderField, build_field
from cedh_brain.field.safeguards import split_by_tournament
from cedh_brain.snapshot import Snapshot
from tests.helpers_field import KINNAN, entry, field_of

SAMPLE = Path(__file__).parent / "fixtures" / "field" / "kinnan-sample.jsonl.gz"
COMBOS = Path(__file__).parent / "fixtures" / "spellbook" / "find-my-combos-kinnan-pool.json"


def pair_entries(seed=1, decks=400, games=5):
    """X in half the decks, Y in half, both together in 40% (80% of X's decks hold Y): lift 1.6.

    Six noise cards are independent coin flips. Ten decks share a tournament id, so the hash split puts whole
    tournaments (and about half of every card's decks) on each side.
    """
    rng = random.Random(seed)
    entries = []
    for i in range(decks):
        cards = {"Staple"}
        if i % 2 == 0:
            cards.add("X")
            if rng.random() < 0.8:
                cards.add("Y")
        elif rng.random() < 0.2:
            cards.add("Y")
        cards.update(f"N{k}" for k in range(6) if rng.random() < 0.5)
        wins = sum(rng.random() < 0.3 for _ in range(games))
        entries.append(entry(i, cards, wins, games, cut=wins >= 3, player=f"p{i}", tid=f"t{i // 10}"))
    return field_of(entries)


def test_a_planted_pair_is_confirmed_and_noise_pairs_rarely_are():
    result = card_pairs(pair_entries())
    labels = [finding.label for finding in result.findings]
    assert "X + Y" in labels
    x_y = next(finding for finding in result.findings if finding.label == "X + Y")
    assert x_y.estimate > 0 and x_y.confirmed
    assert "appear together more often than chance" in x_y.reason
    assert len([label for label in labels if label != "X + Y"]) <= 1
    # nine candidate cards (X, Y, Staple, N0..N5), every pair seen in at least 20 decks of the discovery half:
    # 9 choose 2 = 36
    assert result.tests_run == 36
    assert result.passed_discovery >= 1 and result.confirmed == len(result.findings)


def test_a_pair_that_only_exists_in_one_half_is_not_confirmed():
    # 60 decks by one player hold X and Y in tournaments that hash to the confirmation half; 340 decks in the
    # other half hold neither, so the discovery half has no X-Y decks and the pair is not even a candidate there.
    ids = [f"c{k}" for k in range(200)]
    discovery, confirmation = split_by_tournament(ids)
    confirmation_tids = sorted(confirmation)[:6]
    discovery_tids = sorted(discovery)[:34]
    assert set(confirmation_tids) <= confirmation and set(discovery_tids) <= discovery
    entries = [
        entry(index * 10 + j, {"X", "Y"}, 2, 5, tid=tid, player="star")
        for index, tid in enumerate(confirmation_tids)
        for j in range(10)
    ]
    entries += [
        entry(100 + index * 10 + j, set(), 2, 5, tid=tid, player=f"q{index}")
        for index, tid in enumerate(discovery_tids)
        for j in range(10)
    ]
    result = card_pairs(field_of(entries))
    assert "X + Y" not in [finding.label for finding in result.findings]
    assert result.tests_run == 0


def test_cards_are_chosen_within_each_half_so_a_card_rare_in_confirmation_cannot_confirm():
    # X is in 20% of the discovery half but only 6% of the confirmation half (below the 10% play rate there):
    # choosing candidate cards from the whole field would let the confirmation half test a pair it has no
    # standing to test, and X-Y would confirm. Chosen per half, the pair has no confirmation candidate.
    ids = [f"h{k}" for k in range(200)]
    discovery_tids, confirmation_tids = split_by_tournament(ids)
    discovery_tids, confirmation_tids = sorted(discovery_tids), sorted(confirmation_tids)
    entries = []
    for index, tid in enumerate(discovery_tids):
        for j in range(10):
            position = index * 10 + j
            entries.append(entry(position, {"X", "Y"} if position % 5 == 0 else set(), 2, 5, player=f"d{position}", tid=tid))
    for index, tid in enumerate(confirmation_tids):
        for j in range(10):
            position = index * 10 + j
            entries.append(entry(1000 + position, {"X", "Y"} if position % 17 == 0 else set(), 2, 5, player=f"c{position}", tid=tid))
    result = card_pairs(field_of(entries))
    labels = [finding.label for finding in result.findings]
    assert "X + Y" not in labels
    rejected = [finding for finding in result.unconfirmed if finding.label == "X + Y"]
    assert rejected and "no confirmation" in rejected[0].reason


def test_a_pair_below_the_play_rate_in_discovery_is_not_tested_even_when_the_field_average_clears_it():
    # 2,000 decks; X and Y together in exactly 200: 20 decks in two discovery tournaments and 180 in eighteen
    # confirmation ones. The field play rate is exactly 10%, so a whole-field selection would run the pair;
    # chosen per half, discovery sees only 2% and runs no test at all.
    ids = [f"h{k}" for k in range(200)]
    discovery_tids = sorted(split_by_tournament(ids)[0])
    confirmation_tids = sorted(split_by_tournament(ids)[1])
    entries = []
    for index, tid in enumerate(discovery_tids):
        for j in range(10):
            position = index * 10 + j
            pair = index < 2
            entries.append(entry(position, {"X", "Y"} if pair else set(), 2, 5, player=f"d{position}", tid=tid))
    for index, tid in enumerate(confirmation_tids):
        for j in range(10):
            position = index * 10 + j
            pair = index < 18
            entries.append(entry(1000 + position, {"X", "Y"} if pair else set(), 2, 5, player=f"c{position}", tid=tid))
    field = field_of(entries)
    holding = sum(1 for item in field.entries if {"X", "Y"} <= item.cards)
    assert holding == 200  # exactly 10% of the field
    result = card_pairs(field)
    assert result.tests_run == 0
    assert "X + Y" not in [finding.label for finding in result.findings]


def test_a_strongly_negative_pair_is_reported_as_less_often_with_its_sign():
    # 2,000 decks: X in 40%, Y in 40%, together in 4% -> lift = 80 * 2000 / (800 * 800) = 0.25, log-odds negative
    entries = []
    for i in range(2000):
        if i < 80:
            cards = {"X", "Y"}
        elif i < 800:
            cards = {"X"}
        elif i < 1520:
            cards = {"Y"}
        else:
            cards = set()
        entries.append(entry(i, cards, 2, 5, player=f"p{i}", tid=f"t{i // 10}"))
    result = card_pairs(field_of(entries))
    (finding,) = [item for item in result.findings if item.label == "X + Y"]
    assert finding.estimate < 0 and finding.interval[1] < 1
    assert "appear together less often than chance" in finding.reason
    # the likely range is exp(L +- 1.96 se) on the lift scale, not the log-odds scale
    row = next(item for item in result.details if (item.a, item.b) == ("X", "Y") and item.half == "confirmation")
    low = math.exp(row.log_odds - 1.96 * row.se)
    high = math.exp(row.log_odds + 1.96 * row.se)
    assert finding.interval == (pytest.approx(low), pytest.approx(high))
    assert finding.interval[0] > 0 and low > 0


def combo_entries(seed=2, decks=2000, games=40):
    """Combo Z in one deck in twenty wins 12 points more; combo W in as many is noise; cuts are independent.

    2,000 decks keep Z's 12 points from being dragged into the "without W" group: W's comparison group holds
    100 Z decks out of 1,900, a bias of about -0.006, well inside the noise.
    """
    rng = random.Random(seed)
    entries = []
    for i in range(decks):
        cards = {"Za", "Zb"} if i % 20 == 0 else ({"Wa", "Wb"} if i % 20 == 1 else {"Filler"})
        chance = 0.30 + (0.12 if i % 20 == 0 else 0.0)
        wins = sum(rng.random() < chance for _ in range(games))
        cut_chance = 0.5 if i % 20 == 0 else 0.2  # Z decks also cut far more often, so both statistics confirm
        entries.append(entry(i, cards, wins, games, cut=rng.random() < cut_chance, player=f"p{i}", tid=f"t{i // 10}"))
    return field_of(entries)


def combos_report():
    return ComboReport(
        included=(Combo("z", ("Za", "Zb")), Combo("w", ("Wa", "Wb")), Combo("gone", ("Za", "No Such Card"))),
        almost_included=(),
        retrieved_at="2026-12-10T00:00:00Z",
    )


def test_a_planted_combo_is_confirmed_and_its_deck_count_is_hand_counted():
    result = combo_associations(combo_entries(), combos_report())
    labels = [finding.label for finding in result.findings]
    assert "win: z: Za + Zb" in labels
    assert not any("Wb" in label for label in labels)
    z = next(detail for detail in result.details if detail.combo_id == "z")
    assert isinstance(z, ComboAssociation) and z.decks_running == 100 and z.share == pytest.approx(0.05)
    assert z.win_confirmed is True and z.cut_confirmed is True
    win, interval = z.win_difference
    assert win > 0 and interval[0] > 0
    cut, cut_interval = z.cut_difference
    assert cut > 0 and cut_interval[0] > 0
    # two combos x two statistics (win rate and top cut): four tests, the planted one confirmed on both
    assert result.tests_run == 4 and result.passed_discovery == 2 and result.confirmed == 2


def test_a_combo_with_too_few_decks_not_running_it_is_skipped_with_a_reason():
    # 30 decks: 20 run the combo, 10 do not; running is enough, the comparison group is not
    entries = []
    for i in range(30):
        entries.append(entry(i, {"Za", "Zb"} if i < 20 else {"Filler"}, i % 6, 5, cut=i % 2 == 0,
                              player=f"p{i}", tid=f"t{i}"))
    report = ComboReport(included=(Combo("z", ("Za", "Zb")),), almost_included=(), retrieved_at="x")
    result = combo_associations(field_of(entries), report)
    assert result.tests_run == 0 and result.passed_discovery == 0
    (label,) = result.skipped
    assert "only 20 of 30 decks run it" in label


def test_a_combo_with_a_piece_no_deck_holds_is_skipped_with_a_reason():
    result = combo_associations(combo_entries(), combos_report())
    assert any("No Such Card" in label for label in result.skipped)
    gone = next(detail for detail in result.details if detail.combo_id == "gone")
    assert gone.decks_running == 0 and gone.note is not None and "no deck" in gone.note


def test_a_combo_piece_matches_a_deck_card_on_its_front_face_and_the_commander_counts():
    entries = []
    for i in range(200):
        cards = {"Esika, God of the Tree // The Prismatic Bridge", "A", "B"} if i < 100 else {"C"}
        entries.append(entry(i, cards, i % 6, 5, cut=i % 3 == 0, player=f"p{i}", tid=f"t{i}"))
    report = ComboReport(
        included=(Combo("e", ("Esika, God of the Tree", KINNAN)), Combo("c", ("A", "B", KINNAN))),
        almost_included=(),
        retrieved_at="2026-12-10T00:00:00Z",
    )
    result = combo_associations(field_of(entries), report)
    esika = next(detail for detail in result.details if detail.combo_id == "e")
    assert esika.decks_running == 100  # the double-faced name in the deck counts as its front face
    every = next(detail for detail in result.details if detail.combo_id == "c")
    assert every.decks_running == 100  # A and B in the same 100 decks, Kinnan as the commander
    assert result.tests_run == 4


def build_entries(seed=3):
    """50 decks share A1..A5, 50 share B1..B5; 5 noise decks hold C1..C3; the staple is in 95% of all decks."""
    rng = random.Random(seed)
    entries = []
    for i in range(105):
        if i < 50:
            cards = {f"A{k}" for k in range(1, 6)}
            if i < 30:
                cards.add("D")  # in 30 of the 50 A decks and nowhere else: inside 0.6, in the field 30/105 = 0.286
        elif i < 100:
            cards = {f"B{k}" for k in range(1, 6)}
        else:
            cards = {"C1", "C2", "C3"}
        if rng.random() < 0.95:
            cards.add("Staple")
        entries.append(entry(i, cards, i % 4, 5, cut=i % 2 == 0, player=f"p{i}", tid=f"t{i // 10}"))
    return field_of(entries)


def test_two_card_sets_form_two_builds_and_the_noise_goes_to_other():
    result = builds(build_entries())
    assert [build.label for build in result] == ["Build 1", "Build 2", "other"]
    first, second, other = result
    assert (first.decks, second.decks, other.decks) == (50, 50, 5)
    # A1's field rate is 50/105 = 0.476, inside the build 1.0: a difference of 0.524 >= 0.5
    assert first.defining_cards == ("A1", "A2", "A3", "A4", "A5")
    assert second.defining_cards == ("B1", "B2", "B3", "B4", "B5")
    assert other.defining_cards == ("C1", "C2", "C3")
    assert first.share_of_field == pytest.approx(50 / 105)
    assert first.win_rate.value is not None and first.win_interval is not None
    assert first.conversion_rate.value is not None and first.conversion_interval is not None
    assert first.games == 50 * 5 and first.entries_with_cut_outcome == 50
    # the leader is the build's first deck in (tid, player_id) order: the first A deck holds D too
    assert first.leader_cards == ("A1", "A2", "A3", "A4", "A5", "D")
    assert isinstance(first, Build) and first.basis == "estimate" and "not a named archetype" in first.note


def test_builds_are_deterministic_across_runs_and_input_order():
    field = build_entries()
    reversed_field = CommanderField(field.commanders, tuple(reversed(field.entries)), 180, field.snapshot_span)
    assert builds(field) == builds(field)
    assert builds(reversed_field) == builds(field)


def test_identical_decks_form_one_build():
    entries = [entry(i, {"A1", "A2", "A3", "A4", "A5", "Staple"}, 2, 5, player=f"p{i}") for i in range(30)]
    result = builds(field_of(entries))
    assert len(result) == 1 and result[0].decks == 30


def test_empty_non_staple_sets_have_jaccard_zero_and_do_not_merge():
    entries = [entry(0, {"Staple"}, 2, 5, player="a"), entry(1, {"Staple"}, 2, 5, player="b")]
    result = builds(field_of(entries), min_size=1, similarity=0.5)
    assert len(result) == 2  # Jaccard of two empty sets is 0, below any positive similarity


def test_a_staple_is_not_a_defining_card():
    # A1 is in half the field and in every deck of its build: a 0.5 difference, just enough; Staple is everywhere
    entries = [entry(i, {"A1", "Staple"}, 2, 5, player=f"p{i}") for i in range(30)]
    entries += [entry(30 + i, {"B1", "Staple"}, 2, 5, player=f"q{i}") for i in range(30)]
    first, _ = builds(field_of(entries))
    assert first.defining_cards == ("A1",)


@pytest.fixture(scope="module")
def sample_field():
    return build_field(Snapshot(SAMPLE), {KINNAN})


def test_card_pairs_on_the_real_sample_is_fast(sample_field):
    started = time.perf_counter()
    result = card_pairs(sample_field)
    assert time.perf_counter() - started < 20.0
    assert result.tests_run > 0 and result.family == "card pairs"


def test_real_sample_plumbing(sample_field):
    report = parse_combos(json.loads(COMBOS.read_text()), "2026-12-10T00:00:00Z")
    commander = sample_field.commanders[0]
    deck_cards = [frozenset(entry_.cards) | {commander} for entry_ in sample_field.entries]
    discovery_tids, _ = split_by_tournament({entry_.tid for entry_ in sample_field.entries})
    discovery_positions = [i for i, entry_ in enumerate(sample_field.entries) if entry_.tid in discovery_tids]
    pieces = [[piece.split(" // ")[0] for piece in combo.cards] for combo in report.included]
    running = [{i for i, cards in enumerate(deck_cards) if all(piece in cards for piece in group)} for group in pieces]
    # a combo is tested when it has at least 20 decks running and 20 not in the field, and the discovery half
    # has at least 20 decks on each side (the confirmation half is held to the same minimum by guard)
    expected = 0
    for members in running:
        in_half = len(members & set(discovery_positions))
        support = min(in_half, len(discovery_positions) - in_half)
        if len(members) >= 20 and len(deck_cards) - len(members) >= 20 and support >= 20:
            expected += 1
    started = time.perf_counter()
    card_pairs(sample_field)
    found = combo_associations(sample_field, report)
    groups = builds(sample_field)
    assert time.perf_counter() - started < 60.0  # all three together, on the real 289-deck sample
    assert found.tests_run == 2 * expected  # win rate and top cut per combo
    assert groups


# ---- Task 6 review pins


def test_the_pair_statistic_is_hand_checked_on_one_2x2_table():
    # both 100, only_a 250, only_b 300, neither 350 over N = 1000
    # (100.5 * 350.5) / (250.5 * 300.5) = 35225.25 / 75275.25 = 0.4679527...; ln = -0.7593882405264065
    # se = sqrt(1/100.5 + 1/250.5 + 1/300.5 + 1/350.5) = 0.141855979052661
    # lift = 100 * 1000 / ((100 + 250)(100 + 300)) = 100000 / 140000 = 0.7142857142857143
    assert log_odds(100, 250, 300, 350) == pytest.approx(-0.7593882405264065, abs=1e-12)
    assert log_odds_se(100, 250, 300, 350) == pytest.approx(0.141855979052661, abs=1e-12)
    assert lift(100, 250, 300, 1000) == pytest.approx(0.7142857142857143, abs=1e-12)
    assert log_odds(100, 250, 300, 350) < 0 and lift(100, 250, 300, 1000) < 1


def test_a_combo_piece_spelled_with_its_back_face_matches_a_deck_card_without_it():
    entries = []
    for i in range(200):
        cards = {"Esika, God of the Tree"} if i < 100 else {"C"}
        entries.append(entry(i, cards, i % 6, 5, cut=i % 2 == 0, player=f"p{i}", tid=f"t{i}"))
    report = ComboReport(
        included=(Combo("dfc", ("Esika, God of the Tree // The Prismatic Bridge", KINNAN)),),
        almost_included=(),
        retrieved_at="x",
    )
    result = combo_associations(field_of(entries), report)
    (detail,) = result.details
    assert detail.decks_running == 100 and detail.combo_id == "dfc"


def test_a_combo_family_on_an_empty_field_is_empty_with_a_note():
    result = combo_associations(field_of([]), combos_report())
    assert (result.tests_run, result.passed_discovery, result.confirmed) == (0, 0, 0)
    assert result.findings == () and result.skipped == ()
    assert result.note is not None and "no field data" in result.note


def test_the_combo_minimums_come_from_the_parameters():
    result = combo_associations(combo_entries(), combos_report())
    assert result.tests_run == 4  # default 20 running / 20 not
    strict = combo_associations(combo_entries(), combos_report(), min_with=150)
    assert strict.tests_run == 0
    assert any("need 150 running" in label for label in strict.skipped)


def test_the_not_running_minimum_comes_from_the_parameters():
    # 2,000 decks with 100 running: 1,900 do not, so a minimum of 1,901 cannot be met
    result = combo_associations(combo_entries(), combos_report(), min_without=1901)
    assert result.tests_run == 0
    assert any("need 20 running and 1901 not" in label for label in result.skipped)


def test_two_combos_with_the_same_pieces_are_told_apart_by_their_ids():
    report = ComboReport(
        included=(Combo("twin-a", ("Za", "Zb")), Combo("twin-b", ("Za", "Zb"))),
        almost_included=(),
        retrieved_at="x",
    )
    result = combo_associations(combo_entries(), report)
    labels = {finding.label for finding in result.findings}
    assert "win: twin-a: Za + Zb" in labels and "win: twin-b: Za + Zb" in labels
    assert result.tests_run == 4  # two combos counted separately, win rate and top cut


def test_a_card_at_exactly_the_staple_rate_is_a_staple():
    entries = [entry(i, {"S", "X"}, 2, 5, player=f"p{i}") for i in range(60)]
    entries += [entry(60 + i, {"X"}, 2, 5, player=f"q{i}") for i in range(40)]
    field = field_of(entries)
    assert "S" in staple_cards(field, 0.60)  # 60 of 100, inclusive
    assert "S" not in staple_cards(field, 0.61)
    assert "X" in staple_cards(field, 0.60)  # X is in every deck


def test_defining_cards_are_the_eight_strongest_by_difference_sorted_by_name_on_ties():
    # 30 decks hold C0..C9 and 30 hold none: each card is in 1.0 of its build and 0.5 of the field, a 0.5 difference
    entries = [entry(i, {f"C{k}" for k in range(10)}, 2, 5, player=f"p{i}") for i in range(30)]
    entries += [entry(30 + i, set(), 2, 5, player=f"q{i}") for i in range(30)]
    first, _other = builds(field_of(entries))
    assert first.defining_cards == ("C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7")  # ties by name, top eight


def test_build_order_for_equal_keys_follows_the_field_order():
    # all three decks share (tid, player_id): the stable sort keeps the field order, so the leaders are in field order
    entries = [
        entry(0, {"A1"}, 2, 5, player="same", tid="same"),
        entry(1, {"B1"}, 2, 5, player="same", tid="same"),
        entry(2, {"C1"}, 2, 5, player="same", tid="same"),
    ]
    labels = [(build.label, build.defining_cards) for build in builds(field_of(entries), min_size=1)]
    assert labels == [("Build 1", ("A1",)), ("Build 2", ("B1",)), ("Build 3", ("C1",))]


def test_a_confirmed_pairs_reason_quotes_the_confirmation_half_it_reports():
    result = card_pairs(pair_entries())
    x_y = next(finding for finding in result.findings if finding.label == "X + Y")
    row = next(item for item in result.details if (item.a, item.b) == ("X", "Y") and item.half == "confirmation")
    assert f"lift {row.lift:.2f}" in x_y.reason  # 1.55 in confirmation, 1.77 in discovery
    assert f"lift {row.lift:.2f}" != "lift 1.77"


# ---- pins for the mutation gate (unit level)


def _pair(label_a="A", label_b="B", *, half="confirmation", lift=1.0, both=10, only_a=5, only_b=5, neither=80):
    from cedh_brain.field.associations import PairAssociation

    return PairAssociation(label_a, label_b, both, only_a, only_b, neither, 0.0, 0.1, lift, half=half)


def test_pair_min_both_is_inclusive_at_the_table_level():
    from cedh_brain.field.associations import _pair_row

    bits = {"a": 0b111, "b": 0b111}  # both = 3
    assert _pair_row("a", "b", bits, 10, min_both=3) is not None
    assert _pair_row("a", "b", bits, 10, min_both=4) is None


def test_lift_exactly_one_is_worded_as_more_often():
    from cedh_brain.field.associations import _pair_reason

    assert "appear together more often" in _pair_reason(_pair(lift=1.0))
    assert "appear together less often" in _pair_reason(_pair(lift=0.999))


def test_eligible_cards_use_their_own_half_counts_and_an_inclusive_rate():
    from cedh_brain.field.associations import _eligible

    entries = [entry(0, {"Only"}, 2, 5)] + [entry(i, set(), 2, 5) for i in range(1, 20)]
    # one deck in twenty is 0.05: below 0.10 and out
    assert _eligible(entries, list(range(20)), 0.10) == []
    # one deck in ten is exactly 0.10: included (inclusive comparison)
    assert _eligible(entries[:10], list(range(10)), 0.10) == ["Only"]


def test_combo_items_add_draws_and_losses_and_skip_unknown_or_empty_records():
    from cedh_brain.field.associations import _combo_items

    field = field_of([
        entry(0, {"A"}, 1, 5, player="p0"),
        entry(1, {"A"}, 0, 0, player="p1"),
        entry(2, {"A"}, 0, 0, record=False, player="p2"),
    ])  # fmt: skip
    field = dataclasses.replace(
        field, entries=(dataclasses.replace(field.entries[0], draws=2, losses=2), field.entries[1], field.entries[2])
    )
    with_items, without_items = _combo_items(field, list(range(3)), ["k0", "k1", "k2"], {0, 1, 2}, cut=False)
    assert with_items == [("k0", 1, 5)]  # 1 + 2 + 2 games; the 0-game and unknown records add nothing
    assert without_items == []


def test_a_single_game_record_is_a_combo_item():
    from cedh_brain.field.associations import _combo_items

    field = field_of([entry(0, {"A"}, 1, 1, player="p0")])
    with_items, _ = _combo_items(field, [0], ["k"], {0}, cut=False)
    assert with_items == [("k", 1, 1)]


def test_combo_side_is_none_without_a_difference_or_without_spread():
    from cedh_brain.field.associations import _combo_side

    one_cluster = field_of([entry(0, {"A"}, 1, 5, player="same"), entry(1, {"A"}, 2, 5, player="same")])
    assert _combo_side(one_cluster, ["k", "k"], [0, 1], {0, 1}, False, 5) is None
    flat = field_of([entry(0, {"A"}, 2, 5, player="p0"), entry(1, set(), 2, 5, player="p1")])
    assert _combo_side(flat, ["k0", "k1"], [0, 1], {0}, False, 5) is None  # each side one cluster
    # two clusters on each side, every deck 2 of 5: the difference is exactly 0 with zero variance
    spread = field_of([entry(i, {"A"} if i % 2 == 0 else set(), 2, 5, player=f"p{i}") for i in range(4)])
    assert _combo_side(spread, [f"k{i}" for i in range(4)], [0, 1, 2, 3], {0, 2}, False, 2) is None


def test_combo_skip_note_needs_exactly_the_minimums_on_both_sides():
    from cedh_brain.field.associations import _combo_skip_note

    assert _combo_skip_note(set(range(20)), 40, ("A",), {"A"}, 20, 20) is None
    assert "only 19 of 40" in _combo_skip_note(set(range(19)), 40, ("A",), {"A"}, 20, 20)
    # 20 running but only 19 not: the not-side minimum is inclusive too
    assert "only 21 of 40" in _combo_skip_note(set(range(21)), 40, ("A",), {"A"}, 20, 20)


def test_combo_half_support_is_the_smaller_side_of_that_half():
    from cedh_brain.field.associations import _combo_half

    field = field_of([entry(i, {"A"}, i % 4, 5, player=f"p{i}") for i in range(100)])
    keys = [f"k{i}" for i in range(100)]
    bucket = []
    running = set(range(60))  # 60 of 100: support is 40, not 160
    span = _combo_half(field, keys, list(range(100)), running, False, "win", "z", "A", bucket)
    assert span is not None and bucket[0].n_decks == 40


def test_combo_skipped_detail_share_divides_by_the_field_size():
    result = combo_associations(
        field_of([entry(i, {"Za", "Zb"} if i < 20 else {"Filler"}, 2, 5, player=f"p{i}") for i in range(30)]),
        ComboReport(included=(Combo("z", ("Za", "Zb")),), almost_included=(), retrieved_at="x"),
    )
    (detail,) = result.details
    assert detail.decks_running == 20 and detail.share == pytest.approx(20 / 30)


def test_the_cut_difference_uses_cut_outcomes_not_win_records():
    result = combo_associations(combo_entries(), combos_report())
    z = next(detail for detail in result.details if detail.combo_id == "z")
    assert 0.25 < z.cut_difference[0] < 0.35  # planted cut rate 0.5 against 0.2
    assert 0.10 < z.win_difference[0] < 0.18  # planted win rate +12 points


def test_the_cut_family_gets_the_confirmation_bucket(monkeypatch):
    import cedh_brain.field.associations as module
    from cedh_brain.field.safeguards import FamilyResult

    fields = unequal_halves_field()
    calls = {}

    def fake_guard(family, discovery, confirmation, **kwargs):
        calls[family] = ([c.n_decks for c in confirmation], [c.n_decks for c in discovery])
        return FamilyResult(family, len(discovery), 0, 0, (), (), ())

    monkeypatch.setattr(module, "guard", fake_guard)
    combo_associations(fields, ComboReport(included=(Combo("z", ("Za", "Zb")),), almost_included=(), retrieved_at="x"))
    for family in ("combo win rate", "combo top cut"):
        confirmation, discovery = calls[family]
        assert confirmation and min(confirmation) >= 20  # the confirmation half's support is 60
        assert discovery == []  # the discovery half has no non-running decks, so it produces no candidate


def test_combo_row_records_the_last_halfs_span_and_uses_cut_items_for_the_cut_tag(monkeypatch):
    import cedh_brain.field.associations as module

    field = field_of([entry(i, {"A"}, i % 4, 5, cut=i % 2 == 0, player=f"p{i}") for i in range(40)])
    keys = [f"k{i}" for i in range(40)]
    values = [(0.1, (0.0, 0.2)), (0.3, (0.2, 0.4)), None, None]
    monkeypatch.setattr(module, "_combo_half", lambda *args, **kwargs: values.pop(0))
    buckets = {"win": ([], []), "cut": ([], [])}
    row = module._combo_row(field, keys, ([list(range(20))], [list(range(20, 40))]), set(range(40)),
                            Combo("z", ("A",)), "A", buckets)  # fmt: skip
    assert row.win_difference == (0.3, (0.2, 0.4))  # the confirmation half, the last span found
    assert row.cut_difference is None


def test_mark_confirmed_reads_the_id_after_the_tag_for_both_statistics():
    from cedh_brain.field.associations import _mark_confirmed

    detail = ComboAssociation("z", ("A", "B"), 30, 0.3)
    marked = _mark_confirmed([detail], {"cut: z: B + A"})
    assert marked[0].cut_confirmed is True and marked[0].win_confirmed is False


def unequal_halves_field():
    """Two discovery tournaments of five decks and thirty confirmation ones of five; the combo is everywhere in
    discovery (support 0) and in 60 of the 150 confirmation decks (support 60)."""
    ids = [f"h{k}" for k in range(100)]
    discovery, confirmation = split_by_tournament(ids)
    discovery_tids = sorted(discovery)[:2]
    confirmation_tids = sorted(confirmation)[:30]
    entries = []
    for index, tid in enumerate(discovery_tids):
        for j in range(5):
            entries.append(entry(index * 5 + j, {"Za", "Zb"}, 2, 5, cut=j % 2 == 0, player=f"d{index}{j}", tid=tid))
    for index, tid in enumerate(confirmation_tids):
        for j in range(5):
            position = 1000 + index * 5 + j
            cards = {"Za", "Zb"} if position % 5 < 2 else {"Filler"}
            entries.append(entry(position, cards, position % 6, 5, cut=position % 3 == 0, player=f"c{position}", tid=tid))
    return field_of(entries)


def test_a_combo_with_unequal_halves_tests_only_its_discovery_half():
    # discovery: two tournaments of five decks, all running the combo (support 0). confirmation: 30 tournaments of
    # five decks, 60 running (support 60). The discovery candidate cannot run, so tests_run is 0; using the
    # confirmation bucket as discovery would report 2.
    ids = [f"h{k}" for k in range(100)]
    discovery, confirmation = split_by_tournament(ids)
    discovery_tids = sorted(discovery)[:2]
    confirmation_tids = sorted(confirmation)[:30]
    entries = []
    for index, tid in enumerate(discovery_tids):
        for j in range(5):
            entries.append(entry(index * 5 + j, {"Za", "Zb"}, 2, 5, cut=j % 2 == 0, player=f"d{index}{j}", tid=tid))
    for index, tid in enumerate(confirmation_tids):
        for j in range(5):
            position = 1000 + index * 5 + j
            cards = {"Za", "Zb"} if position % 5 < 2 else {"Filler"}
            entries.append(entry(position, cards, position % 6, 5, cut=position % 3 == 0, player=f"c{position}", tid=tid))
    result = combo_associations(
        field_of(entries), ComboReport(included=(Combo("z", ("Za", "Zb")),), almost_included=(), retrieved_at="x")
    )
    assert result.tests_run == 0 and result.confirmed == 0


def test_jaccard_and_interval_helpers():
    from cedh_brain.field.associations import _interval, _jaccard

    assert _jaccard(frozenset({"a", "b"}), frozenset({"b", "c"})) == pytest.approx(1 / 3)
    assert _jaccard(frozenset(), frozenset()) == 0.0
    assert _interval(Ratio(None, 0.01, 0, 1, 2)) is None
    assert _interval(Ratio(0.5, None, 1, 1, 2)) is None
    assert _interval(Ratio(0.5, 0.01, 1, 1, 2)) == pytest.approx((0.304, 0.696), abs=1e-3)


def test_build_games_add_draws_and_losses():
    from cedh_brain.field.associations import _build_ratios

    field = field_of([
        entry(0, {"A"}, 1, 5, cut=True, player="p0"),
        entry(1, {"A"}, 2, 5, cut=True, player="p1"),
    ])  # fmt: skip
    field = dataclasses.replace(
        field,
        entries=(
            dataclasses.replace(field.entries[0], draws=2, losses=2),
            dataclasses.replace(field.entries[1], draws=0, losses=3),
        ),
    )
    win_rate, cut_rate, games, cuts = _build_ratios(field, [0, 1], ["k0", "k1"])
    assert win_rate.value == pytest.approx(3 / 10) and games == 10  # draws and losses are games, not wins
    assert cut_rate.value == pytest.approx(1.0) and cuts == 2


def test_defining_cards_excludes_a_card_below_the_half_difference_and_orders_by_strength():
    from cedh_brain.field.associations import _defining_cards

    # 10-deck build: card C in 5 of them, 2 elsewhere of 20 decks: 0.5 - 0.1 = 0.4, just under the rule
    entries = [entry(i, {f"S{k}" for k in range(10)} | ({"C"} if i < 5 else set()), 2, 5, player=f"p{i}")
               for i in range(10)]
    entries += [entry(10 + i, {"C"} if i < 2 else set(), 2, 5, player=f"q{i}") for i in range(10)]
    field = field_of(entries)
    staples = frozenset()
    counted = _defining_cards(field, list(range(10)), staples)
    assert "C" not in counted  # 0.4 is not at least 0.5
    # all ten S cards are at 1.0 inside and 0.0 in the field, so the difference is 1.0 for each; the top eight
    # come back strongest first, ties by name
    assert counted == ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7")


def test_defining_cards_excludes_a_card_whose_inside_rate_would_only_clear_half_with_a_plus_one():
    from cedh_brain.field.associations import _defining_cards

    # build of 10 decks; C in 5 of them and in none of 90 outsiders: inside 0.5, field 0.05 -> 0.45, under the rule
    entries = [entry(i, {"C"} if i < 5 else set(), 2, 5, player=f"p{i}") for i in range(10)]
    entries += [entry(10 + i, set(), 2, 5, player=f"q{i}") for i in range(90)]
    assert "C" not in _defining_cards(field_of(entries), list(range(10)), frozenset())


def test_defining_cards_returns_the_strongest_first():
    from cedh_brain.field.associations import _defining_cards

    # 30 build decks; Ck is in the first 19+k of them and in no outsider (120 of them). Inside 0.633..0.933,
    # field 0.127..0.187, differences 0.507..0.747: all above 0.5, so the strongest eight are C9..C2 in that order.
    entries = [entry(i, {f"C{k}" for k in range(10) if i < 19 + k}, 2, 5, player=f"p{i}") for i in range(30)]
    entries += [entry(30 + i, set(), 2, 5, player=f"q{i}") for i in range(120)]
    cards = _defining_cards(field_of(entries), list(range(30)), frozenset())
    assert cards == ("C9", "C8", "C7", "C6", "C5", "C4", "C3", "C2")


def test_groups_merge_at_exactly_the_similarity_and_not_below():
    from cedh_brain.field.associations import _groups

    entries = [entry(0, {"a", "b"}, 2, 5, player="p0"), entry(1, {"a", "b", "c", "d"}, 2, 5, player="p1")]
    groups = _groups(field_of(entries), frozenset(), 0.5)  # |{a,b} & {a,b,c,d}| / 4 = 0.5
    assert len(groups) == 1
    assert len(_groups(field_of(entries), frozenset(), 0.51)) == 2


def test_every_commander_of_a_pair_field_counts_as_a_deck_card_for_a_combo():
    partner = "Tymna the Weaver"
    entries = []
    for i in range(200):
        cards = {"A", "B"} if i < 100 else {"C"}
        entries.append(entry(i, cards, i % 6, 5, cut=i % 3 == 0, player=f"p{i}", tid=f"t{i}"))
    field = dataclasses.replace(field_of(entries), commanders=tuple(sorted((KINNAN, partner))))
    report = ComboReport(
        included=(Combo("p", ("A", KINNAN, partner)),), almost_included=(), retrieved_at="2026-12-10T00:00:00Z"
    )
    (detail,) = combo_associations(field, report).details
    assert detail.decks_running == 100  # both commanders are in every deck of the pair's field
