import dataclasses
import random
import re
import time
from pathlib import Path

import pytest

from cedh_brain.field.estimates import difference
from cedh_brain.field.field import BASIC_LANDS, FieldEntry, build_field, cluster_key
from cedh_brain.field.ratings import CardStat, RatingRules, card_stats, classify, rate_deck, rules_text
from cedh_brain.field.shrinkage import Shrunk
from cedh_brain.snapshot import Snapshot
from tests.helpers_field import KINNAN, NOISE, entry, field_of, planted_entries, three_twin_cards

SAMPLE = Path(__file__).parent / "fixtures" / "field" / "kinnan-sample.jsonl.gz"


@pytest.fixture(scope="module")
def planted():
    return card_stats(field_of(planted_entries()))


def test_a_planted_gain_is_strong_and_noise_is_average(planted):
    a = planted["A"]
    assert a.rating == "Strong"
    assert a.win_delta.raw == pytest.approx(0.10, abs=0.04)  # planted +10 points
    assert a.win_delta.low > 0 and a.win_delta.shrunk >= 0.01
    assert a.win_delta.shrunk < a.win_delta.raw  # shrunk toward the average
    for name in ("B", "C"):
        assert planted[name].rating == "Average", name
        assert abs(planted[name].win_delta.raw) < 0.05


def test_over_ten_seeds_planted_effects_are_found_and_noise_and_luck_rarely_called():
    found_loss = wrongly_called = lucky_strong = 0
    for seed in range(10):
        stats = card_stats(field_of(planted_entries(seed=seed)))
        assert stats["A"].rating == "Strong", seed  # +10 points on about 200 decks: found every time
        found_loss += stats["D"].rating == "Sub-optimal"
        wrongly_called += sum(stats[name].rating in ("Strong", "Sub-optimal") for name in NOISE)
        lucky_strong += stats["Unlucky"].rating == "Strong"
    assert found_loss >= 8  # -8 points on 40% of decks: found in 9 of 10 seeds here (seed 4 drew only -2.6 points)
    assert wrongly_called <= 2  # 40 noise cards: one call (seed 7), a 2-sigma result even after shrinkage
    assert lucky_strong == 0  # 35 games at +12 points never pass


def test_a_planted_loss_is_sub_optimal(planted):
    d = planted["D"]
    assert d.rating == "Sub-optimal"
    assert d.win_delta.raw == pytest.approx(-0.08, abs=0.04)
    assert d.win_delta.high < 0 and d.win_delta.shrunk <= -0.01


def test_a_planted_gain_shows_in_the_top_cut_difference_too(planted):
    assert planted["A"].cut_delta is not None and planted["A"].cut_delta.raw > 0
    assert planted["D"].cut_delta.raw < 0


def test_a_lucky_small_sample_is_pulled_to_the_mean_and_is_not_strong(planted):
    u = planted["Unlucky"]
    assert u.decks_with == 35
    assert 0.09 < u.win_delta.raw < 0.15  # raw about +12 points
    assert u.win_delta.se > 0.07  # 35 games: a large standard error
    assert u.win_delta.shrunk < u.win_delta.raw / 2  # much closer to the mean than its raw value
    assert u.rating != "Strong"
    assert u.win_delta.low < 0


def test_a_card_below_the_minimum_is_not_enough_data_with_its_reason(planted):
    rare = planted["Rare"]
    assert rare.decks_with == 12
    assert rare.win_delta is None and rare.cut_delta is None
    assert rare.rating == "Not enough data"
    assert rare.reasons == ("fewer than 30 decks with the card",)
    assert rare.play_rate == pytest.approx(12 / 435)
    # games: 400 decks x 5 + 35 decks x 1 = 2035 in all; 12 decks x 5 = 60 of them hold Rare
    assert (rare.games_with, rare.games_without) == (60, 1975)


def test_a_card_in_every_deck_has_nothing_to_compare_with(planted):
    staple = planted["Staple"]
    assert (staple.decks_with, staple.decks_without, staple.play_rate) == (435, 0, 1.0)
    assert staple.rating == "Not enough data"
    assert staple.reasons == ("fewer than 30 decks without the card",)
    assert staple.win_delta is None


def test_every_stat_is_labelled_and_comes_in_name_order(planted):
    assert list(planted) == sorted(planted)
    assert {stat.basis for stat in planted.values()} == {"estimate"}
    assert all(isinstance(stat, CardStat) and 0 < stat.play_rate <= 1 for stat in planted.values())


def test_a_rated_card_states_the_numbers_that_decided_it(planted):
    (reason, *rest) = planted["A"].reasons
    assert re.fullmatch(
        r"shrunk win-rate difference \+\d+\.\d\d points \(likely range \+\d+\.\d\d to \+\d+\.\d\d\), \d+ decks with the card",
        reason,
    )
    assert str(planted["A"].decks_with) in reason
    assert not rest


def test_the_rules_are_printed_with_their_thresholds():
    text = rules_text(RatingRules())
    for expected in ("+1.00 points", "-1.00 points", "30 decks with", "30 without", "5 players"):
        assert expected in text


def test_stats_are_deterministic():
    entries = planted_entries()
    assert card_stats(field_of(entries)) == card_stats(field_of(entries))


def test_rate_deck_returns_the_decks_cards_best_first_and_unrated_last(planted):
    field = field_of(planted_entries())
    deck = ["D", "Rare", "A", "Not In Any Deck", "B", "Forest", "F", "E", "C"]
    rated = rate_deck(field, deck)
    names = [stat.name for stat in rated]
    assert sorted(names) == sorted(["D", "Rare", "A", "Not In Any Deck", "B", "F", "E", "C"])  # the deck's cards, no basic
    shrunk = [stat.win_delta.shrunk for stat in rated[:6]]
    assert shrunk == sorted(shrunk, reverse=True)
    assert names[:6] != sorted(names[:6])  # best first, not by name (E beats B in this field)
    assert names[:2] == ["A", "E"] and names[5] == "D"
    assert names[6:] == ["Not In Any Deck", "Rare"]  # no win_delta: last, by name
    missing = rated[6]
    assert (missing.decks_with, missing.rating, missing.win_delta) == (0, "Not enough data", None)
    assert missing.reasons == ("fewer than 30 decks with the card",)
    assert planted["A"] == rated[0]  # the same numbers as the field-wide statistics


def test_a_requested_name_is_reduced_to_its_front_face_and_basics_get_no_stat():
    field = field_of(planted_entries())
    stats = card_stats(field, ["A // The Other Side", "Forest", "Snow-Covered Island", KINNAN])
    assert list(stats) == ["A"]
    assert BASIC_LANDS.isdisjoint(card_stats(field))


def test_a_player_with_many_winning_decks_widens_the_uncertainty():
    def build(star_cluster):
        rng = random.Random(3)
        entries = []
        for i in range(120):  # filler decks with noise cards
            cards = {name for name in ("N1", "N2", "N3") if rng.random() < 0.5}
            entries.append(entry(i, cards, sum(rng.random() < 0.3 for _ in range(5)), 5))
        for j in range(30):  # 30 decks with X; the first 10 go 5-0 (all above the group's rate), the rest 4-1
            player = "star" if star_cluster and j < 10 else f"x{j}"
            entries.append(entry(1000 + j, {"X"}, 5 if j < 10 else 4, 5, player=player))
        return card_stats(field_of(entries))["X"]

    distinct, clustered = build(False), build(True)
    assert distinct.win_delta.raw == pytest.approx(clustered.win_delta.raw)  # same data, only the ids differ
    assert clustered.win_delta.se > distinct.win_delta.se
    assert clustered.win_delta.high - clustered.win_delta.low > distinct.win_delta.high - distinct.win_delta.low


def test_a_card_in_too_few_players_decks_is_not_enough_data():
    # 40 decks with X from only 3 players: 30 decks with is met, 5 players is not
    entries = [entry(i, {"X"}, i % 4, 5, player=f"x{i % 3}") for i in range(40)]
    entries += [entry(100 + i, set(), 1 + i % 3, 5) for i in range(60)]
    x = card_stats(field_of(entries))["X"]
    assert x.rating == "Not enough data" and x.win_delta is None
    assert x.reasons[0] == "fewer than 5 players with the card"
    assert x.decks_with == 40 and x.win_rate_with is not None  # the rate itself is still shown


def test_a_card_in_too_few_players_without_it_is_not_enough_data():
    entries = [entry(i, {"X"}, i % 4, 5) for i in range(40)]
    entries += [entry(100 + i, set(), 1 + i % 3, 5, player=f"y{i % 4}") for i in range(60)]
    assert card_stats(field_of(entries))["X"].reasons[0] == "fewer than 5 players without the card"


def test_no_measurable_spread_is_not_enough_data_not_a_crash():
    # every deck with X went 5-0, every deck without it 0-5: both groups have zero variance, se = 0
    entries = [entry(i, {"X"}, 5, 5) for i in range(30)] + [entry(100 + i, set(), 0, 5) for i in range(30)]
    x = card_stats(field_of(entries))["X"]
    assert x.rating == "Not enough data" and x.win_delta is None
    assert x.reasons[0] == "no measurable spread (every deck with it, or every deck without it, has the same rate)"
    assert x.win_rate_with == 1.0 and x.win_rate_without == 0.0


def test_when_no_card_differs_from_the_others_a_big_common_gap_is_not_called_strong():
    # three identical cards: no spread between cards, so tau2 = 0 and every card is shrunk to the common +60 points
    # with a zero-width interval; the rule must not call all three Strong on that
    stats = card_stats(three_twin_cards(3))
    for stat in stats.values():
        assert stat.win_delta.raw == pytest.approx(0.6)
        assert stat.win_delta.factor == 0.0 and stat.win_delta.reason is not None
        assert stat.rating == "Average"
        assert "no spread beyond sampling noise" in stat.reasons[0]


def test_with_fewer_than_three_comparable_cards_the_spread_cannot_be_estimated():
    stats = card_stats(three_twin_cards(2))
    for stat in stats.values():
        assert stat.rating == "Not enough data"
        assert stat.win_delta is not None  # the numbers are kept
        assert "fewer than 3" in stat.reasons[0]


def random_field(seed=11, n=80):
    rng = random.Random(seed)
    pool = [f"K{k}" for k in range(8)]
    entries = []
    for i in range(n):
        player = f"q{rng.randrange(12)}" if i % 10 else ""  # eight entries with no id
        cards = {name for name in pool if rng.random() < 0.4}
        games = rng.choice([0, 3, 5])
        wins = rng.randint(0, games)
        cut = rng.choice([None, True, False])
        record = i % 9 != 0  # some with an unknown record
        entries.append(entry(i, cards, wins, games, cut=cut, player=player, record=record))
    return field_of(entries)


def straightforward(field, card):
    """The plain way: explicit item lists for each group, then `difference`."""
    win_with, win_without, cut_with, cut_without = [], [], [], []
    games_with = games_without = 0
    for index, e in enumerate(field.entries):
        key = cluster_key(index, e)
        known = None not in (e.wins, e.draws, e.losses)
        games = e.wins + e.draws + e.losses if known else 0
        has = card in e.cards
        if known and games > 0:
            (win_with if has else win_without).append((key, e.wins, games))
            if has:
                games_with += games
            else:
                games_without += games
        if e.cut is not None:
            (cut_with if has else cut_without).append((key, 1 if e.cut else 0, 1))
    return difference(win_with, win_without), difference(cut_with, cut_without), games_with, games_without


def test_the_fast_path_equals_the_plain_computation_for_every_card():
    field = random_field()
    rules = RatingRules(min_decks_with=3, min_decks_without=3, min_players=2)
    stats = card_stats(field, rules=rules)
    assert len(stats) == 8
    checked = 0
    for name, stat in stats.items():
        win, cut, games_with, games_without = straightforward(field, name)
        assert (stat.games_with, stat.games_without) == (games_with, games_without)
        assert stat.decks_with == sum(name in e.cards for e in field.entries)
        assert stat.decks_without == len(field) - stat.decks_with
        assert stat.win_rate_with == pytest.approx(win.with_.value)
        assert stat.win_rate_without == pytest.approx(win.without.value)
        assert stat.cut_with == pytest.approx(cut.with_.value)
        assert stat.cut_without == pytest.approx(cut.without.value)
        if stat.win_delta is not None:
            assert stat.win_delta.raw == pytest.approx(win.delta)
            assert stat.win_delta.se == pytest.approx(win.se)
            checked += 1
        if stat.cut_delta is not None:
            assert stat.cut_delta.raw == pytest.approx(cut.delta)
            assert stat.cut_delta.se == pytest.approx(cut.se)
            checked += 1
    assert checked >= 12  # the comparison really ran on most cards


def test_entries_with_unknown_games_still_count_as_decks_but_add_no_games():
    entries = [entry(i, {"X"}, 2, 5) for i in range(30)] + [entry(100 + i, set(), 2, 5) for i in range(30)]
    entries += [entry(200 + i, {"X"}, 0, 0, record=False) for i in range(3)]
    x = card_stats(field_of(entries))["X"]
    assert x.decks_with == 33 and x.games_with == 150 and x.games_without == 150


def test_an_empty_field_gives_no_stats_and_requested_cards_have_none():
    empty = field_of([])
    assert card_stats(empty) == {}
    stats = card_stats(empty, ["A"])
    assert stats["A"].decks_with == 0 and stats["A"].play_rate is None and stats["A"].rating == "Not enough data"


@pytest.fixture(scope="module")
def sample_field():
    return build_field(Snapshot(SAMPLE), {KINNAN})


def test_sample_runs_fast_with_plausible_numbers(sample_field):
    started = time.perf_counter()
    stats = card_stats(sample_field)
    assert time.perf_counter() - started < 2.0
    assert stats["Sol Ring"].play_rate > 0.8
    assert all(0 < stat.play_rate <= 1 for stat in stats.values())
    assert BASIC_LANDS.isdisjoint(stats)
    assert KINNAN not in stats
    assert any(stat.win_delta is not None for stat in stats.values())  # 289 decks do rate some cards


# ---- exact edges of the minimums and of the rating thresholds


def two_groups(n_with, n_without, *, with_players=None, without_players=None):
    """X in the first n_with decks. Wins vary so that every group has spread; players cycle when a count is given."""
    entries = []
    for i in range(n_with):
        player = f"w{i % with_players}" if with_players else None
        entries.append(entry(i, {"X"}, i % 4, 5, player=player))
    for i in range(n_without):
        player = f"o{i % without_players}" if without_players else None
        entries.append(entry(1000 + i, set(), i % 3, 5, player=player))
    return card_stats(field_of(entries))["X"]


def test_exactly_the_minimum_number_of_decks_with_and_without_is_accepted():
    stat = two_groups(30, 30)
    assert (stat.decks_with, stat.decks_without) == (30, 30)
    assert stat.win_delta is not None  # measured (one comparable card only: its spread is not estimable, but it is kept)


def test_one_deck_short_with_the_card_is_rejected():
    stat = two_groups(29, 30)
    assert stat.win_delta is None and stat.reasons == ("fewer than 30 decks with the card",)


def test_one_deck_short_without_the_card_is_rejected():
    stat = two_groups(30, 29)
    assert stat.win_delta is None and stat.reasons == ("fewer than 30 decks without the card",)


def test_exactly_five_players_on_each_side_is_accepted():
    stat = two_groups(30, 30, with_players=5, without_players=5)
    assert stat.win_delta is not None


def test_four_players_with_the_card_is_rejected_and_names_that_side():
    stat = two_groups(30, 30, with_players=4)
    assert stat.win_delta is None and stat.reasons[0] == "fewer than 5 players with the card"


def test_four_players_without_the_card_is_rejected_and_names_that_side():
    stat = two_groups(30, 30, without_players=4)
    assert stat.win_delta is None and stat.reasons[0] == "fewer than 5 players without the card"


def shrunk(value, *, low=None, high=None):
    """A shrunk difference whose spread was estimated (factor > 0), with a range around `value`."""
    return Shrunk(
        raw=value,
        se=0.02,
        shrunk=value,
        low=value - 0.03 if low is None else low,
        high=value + 0.03 if high is None else high,
        tau2=0.001,
        factor=0.5,
    )


def test_strong_needs_the_difference_at_the_threshold_and_a_range_strictly_above_zero():
    rules = RatingRules()
    assert classify(shrunk(0.01, low=0.0), 50, rules)[0] == "Average"  # range reaches 0: not above it
    assert classify(shrunk(0.01, low=1e-9), 50, rules)[0] == "Strong"  # exactly at the threshold counts
    assert classify(shrunk(0.0099999, low=0.002), 50, rules)[0] == "Average"  # a hair under the threshold


def test_sub_optimal_needs_the_difference_at_the_threshold_and_a_range_strictly_below_zero():
    rules = RatingRules()
    assert classify(shrunk(-0.01, high=0.0), 50, rules)[0] == "Average"
    assert classify(shrunk(-0.01, high=-1e-9), 50, rules)[0] == "Sub-optimal"
    assert classify(shrunk(-0.0099999, high=-0.002), 50, rules)[0] == "Average"


def test_thresholds_come_from_the_rules():
    rules = RatingRules(strong_delta=0.03, suboptimal_delta=-0.02)
    assert classify(shrunk(0.025, low=0.01), 50, rules)[0] == "Average"
    assert classify(shrunk(0.03, low=0.01), 50, rules)[0] == "Strong"
    assert classify(shrunk(-0.02, high=-0.01), 50, rules)[0] == "Sub-optimal"


def test_an_average_card_says_which_condition_failed():
    rules = RatingRules()
    below = classify(shrunk(0.0099999, low=0.002), 50, rules)[1]
    assert "below +1.00 points" in below
    assert "+0.99 points" in below  # a value just under the threshold never prints as the threshold
    above = classify(shrunk(-0.0099999, high=-0.002), 50, rules)[1]
    assert "above -1.00 points" in above and "-0.99 points" in above
    assert "likely range includes 0" in classify(shrunk(0.02, low=-0.005), 50, rules)[1]
    assert "likely range includes 0" in classify(shrunk(-0.02, high=0.005), 50, rules)[1]
    assert "below +1.00 points" in classify(shrunk(0.0, low=-0.03), 50, rules)[1]
    assert "above -1.00 points" in classify(shrunk(-0.004, high=0.02), 50, rules)[1]


def test_strong_and_sub_optimal_reasons_carry_no_failure_note():
    rules = RatingRules()
    rating, reason = classify(shrunk(0.0123, low=0.004), 118, rules)
    assert rating == "Strong"
    assert reason == "shrunk win-rate difference +1.23 points (likely range +0.40 to +4.23), 118 decks with the card"


def test_displayed_points_are_cut_toward_zero_not_rounded_up():
    reason = classify(shrunk(0.00996, low=-0.02), 50, RatingRules())[1]
    assert "+0.99 points" in reason and "+1.00" not in reason.split("(")[0]


def test_rate_deck_puts_every_not_enough_data_card_last_by_name_even_when_it_keeps_a_win_delta():
    # two comparable cards only: their win_delta is kept (numbers shown) but the rating is Not enough data;
    # `Rare` has no win_delta at all. All three are unrated, so they follow in name order.
    base = three_twin_cards(2)
    entries = tuple(
        dataclasses.replace(e, cards=e.cards | {"Rare"}) if i < 5 else e for i, e in enumerate(base.entries)
    )
    rated = rate_deck(dataclasses.replace(base, entries=entries), ["T1", "T0", "Rare"])
    assert [stat.rating for stat in rated] == ["Not enough data"] * 3
    assert [stat.name for stat in rated] == ["Rare", "T0", "T1"]
    assert rated[1].win_delta is not None and rated[0].win_delta is None


def test_win_items_count_draws_and_losses_as_games():
    from cedh_brain.field.ratings import win_item

    played = FieldEntry("t", "p", frozenset(), 1, 2, 3, None, None, 1)
    assert win_item(played) == (1, 6)
    unknown = FieldEntry("t", "p", frozenset(), 1, None, 3, None, None, 1)
    assert win_item(unknown) is None
    empty = FieldEntry("t", "p", frozenset(), 0, 0, 0, None, None, 1)
    assert win_item(empty) is None


def test_the_average_cause_reads_a_value_exactly_on_a_threshold_as_inside_it():
    from cedh_brain.field.ratings import _average_cause

    rules = RatingRules()
    assert _average_cause(shrunk(0.01, low=-0.005), rules) == "likely range includes 0"
    assert _average_cause(shrunk(-0.01, high=0.005), rules) == "likely range includes 0"
    assert _average_cause(shrunk(0.009, low=-0.005), rules) == "below +1.00 points"


def test_a_measured_top_cut_difference_adds_no_unavailable_note():
    from cedh_brain.field.ratings import _Measure, _stat

    measure = _Measure(50, 250, 250, None, None)
    win, cut = shrunk(0.02, low=0.01), shrunk(-0.02, high=-0.01)
    rated = _stat("X", measure, 100, (win, cut), (None, None), RatingRules())
    assert not any("top-cut difference not available" in reason for reason in rated.reasons)
    # a cut difference that exists is never called unavailable, even when the cut side also has a shortfall note
    short = _stat("X", measure, 100, (win, cut), (None, "a shortfall"), RatingRules())
    assert not any("top-cut difference not available" in reason for reason in short.reasons)
    missing = _stat("X", measure, 100, (win, None), (None, "fewer than 5 players with the card"), RatingRules())
    assert missing.reasons[1] == "top-cut difference not available: fewer than 5 players with the card"


def test_an_absent_card_has_zero_decks_and_zero_games():
    field = field_of([entry(0, {"A"}, 2, 5, player="p0"), entry(1, {"A"}, 3, 5, player="p1")])
    missing = card_stats(field, ["Nowhere"])["Nowhere"]
    assert (missing.decks_with, missing.games_with, missing.games_without) == (0, 0, 10)


def test_asking_for_cards_drops_every_commander_of_a_pair_field():
    field = dataclasses.replace(field_of([entry(0, {"A"}, 2, 5, player="p0")]), commanders=(KINNAN, "Tymna the Weaver"))
    assert set(card_stats(field, [KINNAN, "Tymna the Weaver", "A"])) == {"A"}
