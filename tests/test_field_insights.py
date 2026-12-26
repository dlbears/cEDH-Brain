import pytest

from cedh_brain.field.insights import Insight, InsightRules, Insights, insights, insights_from_stats
from cedh_brain.field.shrinkage import Shrunk
from cedh_brain.field.ratings import CardStat, RatingRules, card_stats, rate_deck
from tests.helpers_field import KINNAN, field_of, insight_entries, three_twin_cards

SIZE = 1000  # field size of the hand-made statistics below


def stat(name, play_rate=0.10, shrunk=None, *, low=None, high=None, decks_with=None, factor=0.5):
    """A CardStat with the given play rate and, when `shrunk` is given, a measured shrunk difference."""
    delta = None
    if shrunk is not None:
        delta = Shrunk(
            raw=shrunk,
            se=0.02,
            shrunk=shrunk,
            low=shrunk - 0.03 if low is None else low,
            high=shrunk + 0.03 if high is None else high,
            tau2=0.001,
            factor=factor,
        )
    with_ = round(play_rate * SIZE) if decks_with is None else decks_with
    return CardStat(
        name, with_, SIZE - with_, play_rate, 0, 0, None, None, delta, None, None, None,
        "Average" if delta else "Not enough data", (),
    )  # fmt: skip


def run(stats, deck, rules=InsightRules(), *, commanders=frozenset({KINNAN})):
    return insights_from_stats({s.name: s for s in stats}, frozenset(deck), commanders, rules, RatingRules())


def names(group):
    return [item.name for item in group]


# ---- thresholds, each at its exact edge


def test_a_card_exactly_at_the_popular_play_rate_is_popular_and_one_below_is_not():
    stats = [
        stat("Pop", 0.25, 0.02, low=0.01),
        stat("Rare", 0.2499, 0.02, low=0.01),
        stat("PopBad", 0.25, -0.02),
        stat("RareBad", 0.2499, -0.02),
    ]
    result = run(stats, {"Pop", "Rare", "PopBad", "RareBad"})
    assert names(result.high_performers) == ["Pop"]
    assert names(result.hidden_gems) == ["Rare"]
    assert names(result.consider_cutting) == ["RareBad"]


def test_high_performer_needs_the_shrunk_difference_at_its_threshold():
    stats = [stat("At", 0.5, 0.005), stat("Under", 0.5, 0.0049999), stat("Over", 0.5, 0.006)]
    assert names(run(stats, {"At", "Under", "Over"}).high_performers) == ["Over", "At"]


def test_hidden_gem_needs_its_threshold_a_range_above_zero_and_enough_decks():
    stats = [
        stat("At", 0.10, 0.01, low=1e-9),
        stat("RangeTouchesZero", 0.10, 0.02, low=0.0),
        stat("Under", 0.10, 0.0099999, low=0.002),
        stat("FewDecks", 0.029, 0.03, low=0.01, decks_with=29),
        stat("EnoughDecks", 0.03, 0.03, low=0.01, decks_with=30),
    ]
    result = run(stats, {s.name for s in stats})
    assert names(result.hidden_gems) == ["EnoughDecks", "At"]


def test_consider_cutting_needs_the_shrunk_difference_at_its_threshold():
    stats = [stat("At", 0.10, -0.005), stat("Over", 0.10, -0.0049999), stat("Under", 0.10, -0.006)]
    assert names(run(stats, {"At", "Over", "Under"}).consider_cutting) == ["Under", "At"]


def test_a_missing_card_needs_the_missing_play_rate():
    stats = [stat("At", 0.50), stat("Under", 0.4999), stat("Over", 0.60)]
    assert names(run(stats, set()).popular_missing) == ["Over", "At"]


def test_thresholds_come_from_the_rules():
    rules = InsightRules(popular_play_rate=0.4, high_performer_delta=0.02, missing_play_rate=0.8)
    stats = [stat("Pop", 0.4, 0.02), stat("Short", 0.4, 0.019), stat("Miss", 0.8), stat("NotYet", 0.79)]
    result = run(stats, {"Pop", "Short"}, rules)
    assert names(result.high_performers) == ["Pop"]
    assert names(result.popular_missing) == ["Miss"]


# ---- ordering, limit, totals


def test_groups_are_sorted_best_first_with_ties_by_name_and_cut_to_the_limit():
    stats = [stat(f"P{k}", 0.5, 0.01 + 0.001 * k) for k in range(5)]
    stats += [stat("Tie_B", 0.5, 0.02), stat("Tie_A", 0.5, 0.02)]
    result = run(stats, {s.name for s in stats})
    # shrunk: P4 0.014 < Tie 0.02 > ...; best first, then the tie by name
    assert names(result.high_performers) == ["Tie_A", "Tie_B", "P4", "P3", "P2"]
    assert result.totals["high_performers"] == 7  # seven qualified, five shown


def test_consider_cutting_is_worst_first_and_missing_is_most_played_first_with_ties_by_name():
    stats = [stat("c1", 0.1, -0.02), stat("c2", 0.1, -0.04), stat("c3", 0.1, -0.04)]
    stats += [stat("m1", 0.6), stat("m2", 0.9), stat("m3", 0.6)]
    result = run(stats, {"c1", "c2", "c3"})
    assert names(result.consider_cutting) == ["c2", "c3", "c1"]
    assert names(result.popular_missing) == ["m2", "m1", "m3"]


def test_equal_differences_and_equal_play_rates_come_back_in_name_order_whatever_the_input_order():
    scrambled = ["f", "c", "a", "e", "b", "d"]
    rules = InsightRules(limit=10)
    stats = [stat(n, 0.5, 0.02) for n in scrambled] + [stat(f"x{n}", 0.1, -0.02) for n in scrambled]
    stats += [stat(f"m{n}", 0.7) for n in scrambled]
    deck = {s.name for s in stats if not s.name.startswith("m")}
    result = run(stats, deck, rules)
    assert names(result.high_performers) == sorted(scrambled)
    assert names(result.consider_cutting) == [f"x{n}" for n in sorted(scrambled)]
    assert names(result.popular_missing) == [f"m{n}" for n in sorted(scrambled)]


def test_the_limit_applies_to_each_group_and_totals_count_before_it():
    rules = InsightRules(limit=2)
    stats = [stat(f"g{k}", 0.1, 0.03 + 0.001 * k, low=0.01) for k in range(4)]
    stats += [stat(f"m{k}", 0.6 + 0.01 * k) for k in range(5)]
    result = run(stats, {s.name for s in stats if s.name.startswith("g")}, rules)
    assert len(result.hidden_gems) == 2 and result.totals["hidden_gems"] == 4
    assert len(result.popular_missing) == 2 and result.totals["popular_missing"] == 5
    assert result.totals["high_performers"] == 0 and result.totals["consider_cutting"] == 0


# ---- unrated cards, the commander, basics, lands


def test_cards_without_a_usable_difference_are_in_no_group_and_are_counted():
    stats = [
        stat("NoDelta", 0.5),  # no win_delta (below a minimum)
        stat("NoSpread", 0.5, 0.05, factor=0.0),  # every card shrunk to the common average: no card stands out
        stat("Gem", 0.1, 0.05, low=0.02),
    ]
    result = run(stats, {"NoDelta", "NoSpread", "Gem", "Never Seen"})
    assert result.unrated_in_deck == 2  # NoDelta (no difference) and a card the field never saw
    assert result.no_usable_difference == 1  # NoSpread is rated Average, but only at the common average
    assert names(result.high_performers) == [] and names(result.consider_cutting) == []
    assert names(result.hidden_gems) == ["Gem"]


def test_missing_cards_include_lands_but_never_the_commander_or_the_deck():
    stats = [stat("Verdant Catacombs", 0.73), stat(KINNAN, 0.99), stat("In Deck", 0.9, 0.02)]
    result = run(stats, {"In Deck"})
    assert names(result.popular_missing) == ["Verdant Catacombs"]


def test_missing_cards_never_include_either_commander_of_a_pair():
    stats = [stat("Verdant Catacombs", 0.73), stat(KINNAN, 0.99), stat("Tymna the Weaver", 0.98)]
    result = run(stats, set(), commanders=frozenset({KINNAN, "Tymna the Weaver"}))
    assert names(result.popular_missing) == ["Verdant Catacombs"]


def test_a_missing_card_with_an_unknown_difference_is_shown_with_none():
    (item,) = run([stat("Nameless", 0.7)], set()).popular_missing
    assert item.win_delta is None and item.play_rate == 0.7 and item.decks_with == 700
    assert "not available" in item.reason


def test_a_missing_card_shows_its_difference_when_known():
    (item,) = run([stat("Known", 0.7, 0.02)], set()).popular_missing
    assert item.win_delta is not None and "+2.00 points" in item.reason


def test_a_stat_with_no_play_rate_is_never_a_missing_card_and_does_not_break_the_group():
    unknown = card_stats(field_of([]), ["Ghost"])["Ghost"]
    assert unknown.play_rate is None
    assert names(run([unknown, stat("Known", 0.7, 0.02)], set()).popular_missing) == ["Known"]


# ---- reasons and rule texts


def test_each_insight_names_its_numbers_and_sample():
    result = run([stat("Gem", 0.0356, 0.0456, low=0.0123, high=0.0789, decks_with=36)], {"Gem"})
    (item,) = result.hidden_gems
    assert isinstance(item, Insight)
    assert item.decks_with == 36
    assert item.reason == (
        "in 36 of 1000 decks (3.5%); "  # 3.56% is cut, not rounded to 3.6
        "shrunk win-rate difference +4.56 points (likely range +1.23 to +7.89)"
    )


def test_the_four_rule_texts_state_the_thresholds():
    rules = InsightRules(popular_play_rate=0.3, high_performer_delta=0.007, gem_delta=0.02, cut_delta=-0.003, missing_play_rate=0.6, limit=4)
    texts = run([], set(), rules).rules
    assert list(texts) == ["High Performers", "Hidden Gems", "Consider Cutting", "Popular Cards Missing"]
    assert "30.0%" in texts["High Performers"] and "+0.70 points" in texts["High Performers"]
    assert "under 30.0%" in texts["Hidden Gems"] and "+2.00 points" in texts["Hidden Gems"]
    assert "-0.30 points" in texts["Consider Cutting"]
    assert "60.0%" in texts["Popular Cards Missing"]
    assert all("at most 4" in text for text in texts.values())
    assert "unrated cards in this deck" in texts["Consider Cutting"]
    assert "no usable difference" in texts["Consider Cutting"]
    assert "unrated_in_deck" not in texts["Consider Cutting"]
    assert "no_usable_difference" not in texts["Consider Cutting"]


def test_the_result_is_labelled_an_estimate():
    result = run([], set())
    assert isinstance(result, Insights) and result.basis == "estimate"


# ---- on planted data (seed 5; per-game win chance 0.30, HP +3 points in half the decks, GEM +6 points in 40 decks,
# CUT -4 points in 40 decks, FEW in 10 decks, Miss 70%, Verdant Catacombs 73%, Common 90%, all others no effect)


@pytest.fixture(scope="module")
def planted():
    field = field_of(insight_entries())
    deck = ["HP", "GEM", "CUT", "FEW", "Common", "Not In Field", KINNAN, "Forest", "Snow-Covered Island"]
    return field, insights(field, deck)


def test_planted_effects_land_in_their_groups(planted):
    _, result = planted
    assert "HP" in names(result.high_performers)  # popular, +3 points
    assert names(result.hidden_gems) == ["GEM"]  # 40 decks, +6 points
    assert names(result.consider_cutting) == ["CUT"]  # 40 decks, -4 points
    assert "HP" not in names(result.hidden_gems + result.consider_cutting)


def test_planted_card_with_ten_decks_is_in_no_group_and_unrated_cards_are_counted(planted):
    _, result = planted
    everything = result.high_performers + result.hidden_gems + result.consider_cutting
    assert "FEW" not in names(everything)
    assert "Not In Field" not in names(everything)
    assert result.unrated_in_deck == 2  # FEW (10 field decks) and the card no field deck holds
    # the commander and basic lands in the deck list are neither groups nor unrated cards


def test_planted_popular_missing_cards(planted):
    field, result = planted
    missing = names(result.popular_missing)
    assert "Miss" in missing and "Verdant Catacombs" in missing  # 70% and 73%: a land is a card too
    assert not {"Common", "HP", "GEM", KINNAN, "Forest"} & set(missing)  # deck cards, commander, basics
    rates = [item.play_rate for item in result.popular_missing]
    assert rates == sorted(rates, reverse=True) and all(rate >= 0.5 for rate in rates)
    catacombs = next(item for item in result.popular_missing if item.name == "Verdant Catacombs")
    assert catacombs.play_rate == pytest.approx(0.73, abs=0.05)
    assert catacombs.decks_with == round(catacombs.play_rate * len(field))
    assert catacombs.win_delta is not None


def test_a_card_that_is_in_the_deck_and_very_popular_is_never_missing(planted):
    _, result = planted
    assert "Common" not in names(result.popular_missing)


def test_the_result_does_not_depend_on_the_deck_order_or_spelling():
    field = field_of(insight_entries())
    deck = ["HP", "GEM // Other Face", "CUT"]
    assert insights(field, deck) == insights(field, list(reversed(deck)))
    assert names(insights(field, deck).hidden_gems) == ["GEM"]


def test_an_empty_field_gives_four_empty_groups_and_a_note():
    result = insights(field_of([]), ["A", "B", "Forest"])
    assert (result.high_performers, result.hidden_gems, result.consider_cutting, result.popular_missing) == ((), (), (), ())
    assert "no decks" in result.note
    assert result.unrated_in_deck == 2 and set(result.totals.values()) == {0}
    assert len(result.rules) == 4


def test_cards_all_shrunk_to_one_common_average_are_not_grouped():
    # three identical cards: a +60 point gap but no spread between cards, so none may be called a high performer
    field = three_twin_cards(3)
    result = insights(field, ["T0", "T1", "T2"])
    assert names(result.high_performers) == [] and result.unrated_in_deck == 0
    assert result.no_usable_difference == 3
    # rate_deck keeps them as rated Average cards: their number is the commander average, which is real
    assert [stat.rating for stat in rate_deck(field, ["T0", "T1", "T2"])] == ["Average"] * 3


def test_the_rating_rules_decide_the_minimums():
    field = field_of(insight_entries())
    strict = insights(field, ["GEM"], rating_rules=RatingRules(min_decks_with=41))
    assert names(strict.hidden_gems) == [] and strict.unrated_in_deck == 1


def test_each_threshold_flips_its_own_outcome_when_the_rules_change():
    stats = [
        stat("At25", 0.25, 0.02, low=0.01),  # popular at 0.25; a gem if the popular share were 0.30
        stat("GemAt25", 0.25, 0.03, low=0.01),  # not a gem at 0.25; a gem if the popular share were 0.30
        stat("CutAt25", 0.25, -0.02),  # not cut at 0.25; cut if the popular share were 0.30
        stat("Tiny", 0.5, 0.006),  # a high performer at 0.005; not at 0.01
        stat("HairCut", 0.1, -0.001),  # not cut at -0.005; cut at -0.0005
        stat("Mid", 0.55),  # missing at 0.50; not at 0.60
    ]
    deck = {s.name for s in stats if s.name != "Mid"}  # Mid is the card the deck lacks
    base = run(stats, deck)
    assert names(base.high_performers) == ["GemAt25", "At25", "Tiny"]
    assert names(base.hidden_gems) == [] and names(base.consider_cutting) == []
    assert names(base.popular_missing) == ["Mid"]

    wider = run(stats, deck, InsightRules(popular_play_rate=0.30))
    assert names(wider.high_performers) == ["Tiny"]  # only 0.50 stays popular above 0.30
    assert "At25" in names(wider.hidden_gems) and "GemAt25" in names(wider.hidden_gems)
    assert names(wider.consider_cutting) == ["CutAt25"]
    assert names(run(stats, deck, InsightRules(high_performer_delta=0.01)).high_performers) == ["GemAt25", "At25"]
    assert names(run(stats, deck, InsightRules(cut_delta=-0.0005)).consider_cutting) == ["HairCut"]
    assert names(run(stats, deck, InsightRules(missing_play_rate=0.60)).popular_missing) == []


def test_the_gem_threshold_comes_from_the_rules_not_a_literal():
    stats = [stat("Mid", 0.10, 0.015, low=0.005)]
    assert names(run(stats, {"Mid"}).hidden_gems) == ["Mid"]  # default gem_delta 0.01
    assert names(run(stats, {"Mid"}, InsightRules(gem_delta=0.02)).hidden_gems) == []


def test_the_gem_minimum_decks_predicate_fires_on_a_hand_made_stat():
    # the old insights() path could not reach this: card_stats drops a 12-deck card before it is grouped
    twelve = stat("Twelve", 0.10, 0.05, low=0.02, decks_with=12)
    assert names(insights_from_stats({"Twelve": twelve}, frozenset({"Twelve"}), {KINNAN}, InsightRules(), RatingRules()).hidden_gems) == []
    lenient = insights_from_stats({"Twelve": twelve}, frozenset({"Twelve"}), {KINNAN}, InsightRules(), RatingRules(min_decks_with=10))
    assert names(lenient.hidden_gems) == ["Twelve"]
