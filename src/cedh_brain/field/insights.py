"""Four insight groups for a deck, from the card statistics of its commander's field.

A deck card has a *usable* win-rate difference when it is known and was really shrunk (``factor > 0``: the field
showed spread between cards). Only usable cards are listed in the first three groups. The rest are counted, never
listed: ``unrated_in_deck`` counts cards rated ``Not enough data`` (too few decks or players, no measurable spread, a
card no field deck holds), and ``no_usable_difference`` counts cards that are rated (``Average``) but were shrunk
entirely to the commander average (``factor == 0``), where no card individually outperforms. ``rate_deck`` is not
contradictory: it keeps such an ``Average`` card among the rated ones, because its number (the commander average) is
real; only these insight groups leave it out.

- High Performers: assessed deck cards played in at least ``popular_play_rate`` of the field's decks with a shrunk
  difference of at least ``high_performer_delta``; best first.
- Hidden Gems: assessed deck cards played in fewer than that share, in at least ``min_decks_with`` decks, with a
  shrunk difference of at least ``gem_delta`` and a likely range above 0; best first.
- Consider Cutting: assessed deck cards played in fewer than that share with a shrunk difference of at most
  ``cut_delta``; worst first.
- Popular Cards Missing: field cards the deck does not hold (not the commander, not basic lands) played in at least
  ``missing_play_rate`` of the decks; most played first. Non-basic lands count as cards.

Every group is cut to ``limit`` after sorting (ties by card name); ``totals`` keep the number that qualified.
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import Callable, Collection, Iterable, Mapping

from cedh_brain.field.field import CommanderField, normalise_cards
from cedh_brain.field.ratings import NOT_ENOUGH, CardStat, RatingRules, card_stats, points
from cedh_brain.field.shrinkage import Shrunk

GROUPS = ("high_performers", "hidden_gems", "consider_cutting", "popular_missing")
TITLES = ("High Performers", "Hidden Gems", "Consider Cutting", "Popular Cards Missing")


@dataclass(frozen=True)
class InsightRules:
    popular_play_rate: float = 0.25
    high_performer_delta: float = 0.005
    gem_delta: float = 0.01
    cut_delta: float = -0.005
    missing_play_rate: float = 0.50
    limit: int = 5


@dataclass(frozen=True)
class Insight:
    name: str
    play_rate: float
    win_delta: Shrunk | None
    decks_with: int
    reason: str


@dataclass(frozen=True)
class Insights:
    high_performers: tuple[Insight, ...]
    hidden_gems: tuple[Insight, ...]
    consider_cutting: tuple[Insight, ...]
    popular_missing: tuple[Insight, ...]
    totals: dict[str, int]
    unrated_in_deck: int
    no_usable_difference: int
    rules: dict[str, str]
    note: str | None = None
    basis: str = "estimate"


def percent(value: float) -> str:
    """A share as a percentage with one decimal, cut toward zero so a shown 25.0% always reached 25%."""
    return f"{math.floor(value * 1000 + 1e-9) / 10:.1f}%"


def rule_texts(rules: InsightRules, rating_rules: RatingRules = RatingRules()) -> dict[str, str]:
    popular, limit = percent(rules.popular_play_rate), f"at most {rules.limit} shown"
    return {
        TITLES[0]: (
            f"Popular cards with above-average win rates: deck cards in at least {popular} of the field's decks "
            f"with a shrunk win-rate difference of at least {points(rules.high_performer_delta)} points; "
            f"best first, {limit}."
        ),
        TITLES[1]: (
            f"Lower play rate but outperforming expectations: deck cards in under {popular} of the decks, in at least "
            f"{rating_rules.min_decks_with} decks, with a shrunk difference of at least {points(rules.gem_delta)} "
            f"points and a likely range above 0; best first, {limit}."
        ),
        TITLES[2]: (
            f"Low play rate and below-average win rates: deck cards in under {popular} of the decks with a shrunk "
            f"difference of at most {points(rules.cut_delta)} points; worst first, {limit}. Cards without a usable "
            "difference are never listed: those rated Not enough data are counted as unrated cards in this deck, "
            "those shrunk entirely to the common average as cards with no usable difference."
        ),
        TITLES[3]: (
            f"High play rate cards not in this deck: cards in at least {percent(rules.missing_play_rate)} of the "
            f"field's decks that the deck does not hold (not the commander, not basic lands); most played first, {limit}."
        ),
    }


def _usable(stat: CardStat | None) -> bool:
    return stat is not None and stat.win_delta is not None and stat.win_delta.factor > 0


def _deck_cards(stats: Mapping[str, CardStat], deck: frozenset[str]) -> tuple[list[CardStat], int, int]:
    """The usable deck cards, the count rated Not enough data, and the count rated but without usable difference."""
    usable, unrated, no_usable = [], 0, 0
    for name in deck:
        stat = stats.get(name)
        if stat is None or stat.rating == NOT_ENOUGH:
            unrated += 1
        elif _usable(stat):
            usable.append(stat)
        else:
            no_usable += 1
    return usable, unrated, no_usable


def _reason(stat: CardStat) -> str:
    size = stat.decks_with + stat.decks_without
    sample = f"in {stat.decks_with} of {size} decks ({percent(stat.play_rate)})"
    delta = stat.win_delta
    if delta is None:
        return f"{sample}; win-rate difference not available ({stat.reasons[0] if stat.reasons else 'not enough data'})"
    return (
        f"{sample}; shrunk win-rate difference {points(delta.shrunk)} points "
        f"(likely range {points(delta.low)} to {points(delta.high)})"
    )


def _insight(stat: CardStat) -> Insight:
    return Insight(stat.name, stat.play_rate, stat.win_delta, stat.decks_with, _reason(stat))


def _group(
    stats: Iterable[CardStat], keep: Callable[[CardStat], bool], key: Callable[[CardStat], tuple], limit: int
) -> tuple[tuple[Insight, ...], int]:
    chosen = sorted((stat for stat in stats if keep(stat)), key=key)
    return tuple(_insight(stat) for stat in chosen[:limit]), len(chosen)


def _by_difference(stat: CardStat) -> tuple[float, str]:
    return -stat.win_delta.shrunk, stat.name


def _by_difference_worst_first(stat: CardStat) -> tuple[float, str]:
    return stat.win_delta.shrunk, stat.name


def _is_high(stat: CardStat, rules: InsightRules) -> bool:
    return stat.play_rate >= rules.popular_play_rate and stat.win_delta.shrunk >= rules.high_performer_delta


def _is_gem(stat: CardStat, rules: InsightRules, min_decks: int) -> bool:
    return (
        stat.play_rate < rules.popular_play_rate
        and stat.decks_with >= min_decks
        and stat.win_delta.shrunk >= rules.gem_delta
        and stat.win_delta.low > 0
    )


def _is_cut(stat: CardStat, rules: InsightRules) -> bool:
    return stat.play_rate < rules.popular_play_rate and stat.win_delta.shrunk <= rules.cut_delta


def insights_from_stats(
    stats: Mapping[str, CardStat],
    deck: frozenset[str],
    commanders: Collection[str],
    rules: InsightRules = InsightRules(),
    rating_rules: RatingRules = RatingRules(),
) -> Insights:
    """The groups from per-card statistics; ``deck`` holds normalised card names."""
    deck_stats, unrated, no_usable = _deck_cards(stats, deck)
    high = _group(deck_stats, lambda s: _is_high(s, rules), _by_difference, rules.limit)
    gems = _group(deck_stats, lambda s: _is_gem(s, rules, rating_rules.min_decks_with), _by_difference, rules.limit)
    cutting = _group(deck_stats, lambda s: _is_cut(s, rules), _by_difference_worst_first, rules.limit)
    missing = _group(
        (stat for name, stat in stats.items() if name not in deck and name not in commanders),
        lambda s: s.play_rate is not None and s.play_rate >= rules.missing_play_rate,
        lambda s: (-s.play_rate, s.name),
        rules.limit,
    )
    groups = dict(zip(GROUPS, (high, gems, cutting, missing)))
    return Insights(
        high_performers=high[0],
        hidden_gems=gems[0],
        consider_cutting=cutting[0],
        popular_missing=missing[0],
        totals={name: total for name, (_, total) in groups.items()},
        unrated_in_deck=unrated,
        no_usable_difference=no_usable,
        rules=rule_texts(rules, rating_rules),
    )


def insights(
    field: CommanderField,
    deck_cards: Iterable[str],
    rules: InsightRules = InsightRules(),
    rating_rules: RatingRules = RatingRules(),
) -> Insights:
    """The four groups for a deck (front-face names; basics and the commanders are dropped) in a commander's field."""
    deck = normalise_cards(deck_cards, field.commanders)
    field_cards = frozenset().union(*(entry.cards for entry in field.entries))
    stats = card_stats(field, deck | field_cards, rating_rules)
    result = insights_from_stats(stats, deck, field.commanders, rules, rating_rules)
    if not field.entries:
        return dataclasses.replace(result, note="no field data: the field has no decks")
    return result
