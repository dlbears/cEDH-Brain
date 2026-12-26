"""Opening-hand odds and early color access, exact from the card list."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deckstats.production import commander_identity, produced_colors, raw_production

DRAW_HAND = 7
KEEP_MIN_SOURCES = 2
KEEP_MAX_LANDS = 5
LAND_RULE = (
    "A land is a main-deck card whose front face type includes Land. Other sources are "
    "non-land main-deck cards that produce mana. A modal double-faced card is never a land: "
    "it counts as another source only when its type line shows a non-land back, because the "
    "card data joins both faces' mana production and a land back makes mana only once it is "
    "played as a land; cards without Scryfall data are counted in the library as non-source cards."
)
COLOR_SYMBOLS = ("W", "U", "B", "R", "G", "C")
COLOR_RULE = (
    "Cards seen are 7 plus the draws taken before the turn starts: turn - 1 on the play, "
    "turn on the draw, at most every card in the library. The chance of seeing a card of "
    "a color is 1 - C(N - m, n) / C(N, n) for a library of N cards, n seen and m cards "
    "that produce the color, reported for land sources alone and for all sources."
)


def _choose(total: int, picked: int) -> int:
    return math.comb(total, picked) if 0 <= picked <= total else 0


def hypergeom_at_least_one(population: int, successes: int, draws: int) -> float:
    """Chance at least one success in ``draws`` cards from ``population``."""
    drawn = min(draws, population)
    if drawn <= 0:
        return 0.0
    misses = _choose(population - max(successes, 0), drawn)
    return 1 - misses / _choose(population, drawn)


def land_count_distribution(lands: int, library: int = 99, hand: int = 7) -> dict[int, float]:
    """Chance of 0 through ``hand`` lands in an opening hand; a small library is all drawn."""
    drawn = min(hand, library)
    total = _choose(library, drawn)
    if not total:
        return {count: 0.0 for count in range(hand + 1)}
    return {
        count: _choose(lands, count) * _choose(library - lands, drawn - count) / total
        for count in range(hand + 1)
    }


def keepable_rule(min_sources: int = KEEP_MIN_SOURCES, max_lands: int = KEEP_MAX_LANDS) -> str:
    return (
        f"a hand is keepable if it has at least {min_sources} mana sources (lands or other "
        f"mana cards) and at most {max_lands} lands"
    )


def _kept_ways(
    lands: int, other_sources: int, rest: int, drawn: int, min_sources: int, max_lands: int
) -> int:
    ways = 0
    for kept_lands in range(min(lands, drawn, max_lands) + 1):
        for kept_sources in range(min(other_sources, drawn) + 1):
            if kept_lands + kept_sources < min_sources:
                continue
            ways += (
                _choose(lands, kept_lands)
                * _choose(other_sources, kept_sources)
                * _choose(rest, drawn - kept_lands - kept_sources)
            )
    return ways


def keepable_chance(
    lands: int,
    other_sources: int,
    library: int = 99,
    hand: int = 7,
    min_sources: int = KEEP_MIN_SOURCES,
    max_lands: int = KEEP_MAX_LANDS,
) -> float:
    """Chance a hand holds enough sources and not too many lands."""
    if lands + other_sources > library:
        raise ValueError("lands and other sources exceed the library")
    drawn = min(hand, library)
    total = _choose(library, drawn)
    if not total:
        return 0.0
    rest = library - lands - other_sources
    ways = _kept_ways(lands, other_sources, rest, drawn, min_sources, max_lands)
    return ways / total


def _produces_from_hand(data: CardData) -> bool:
    return bool(raw_production(data)) and not data.back_is_land


def _add_colors(counts: dict[str, int], colors: tuple[str, ...], quantity: int) -> None:
    for color in colors:
        counts[color] = counts.get(color, 0) + quantity


@dataclass(frozen=True)
class _Pools:
    library: int
    lands: int
    other_sources: int
    land_colors: dict[str, int]
    other_colors: dict[str, int]
    missing: tuple[str, ...]


def _pools(deck: ResolvedDeck) -> _Pools:
    land_colors: dict[str, int] = {}
    other_colors: dict[str, int] = {}
    library = lands = other_sources = 0
    identity = commander_identity(deck)
    for resolved in deck.cards:
        quantity = resolved.entry.quantity
        library += quantity
        data = resolved.data
        if data is None:
            continue
        colors = produced_colors(data, identity) + tuple(c for c in raw_production(data) if c == "C")
        if data.is_land:
            lands += quantity
            _add_colors(land_colors, colors, quantity)
        elif _produces_from_hand(data):
            other_sources += quantity
            _add_colors(other_colors, colors, quantity)
    return _Pools(library, lands, other_sources, land_colors, other_colors, deck.missing)


@dataclass(frozen=True)
class ColorAccess:
    color: str
    turn: int
    on_the_play: bool
    draws: int
    cards_seen: int
    hand: int
    library: int
    lands: int
    other_sources: int
    land_sources: int
    all_sources: int
    land_probability: float
    any_probability: float
    rule: str = COLOR_RULE
    basis: str = "exact"


@dataclass(frozen=True)
class HandOdds:
    library: int
    hand: int
    lands: int
    other_sources: int
    distribution: dict[int, float] | None
    four_or_more: float | None
    keepable: float | None
    keepable_rule: str = field(default_factory=keepable_rule)
    land_rule: str = LAND_RULE
    basis: str = "exact"
    missing: tuple[str, ...] = ()


def color_access(deck: ResolvedDeck, color: str, turn: int, on_the_play: bool) -> ColorAccess:
    """Chance of seeing a card that produces ``color`` by ``turn``."""
    symbol = color.strip().upper()
    if symbol not in COLOR_SYMBOLS:
        raise ValueError(f"unknown color: {color}")
    if turn < 1:
        raise ValueError("turn is at least 1")
    pools = _pools(deck)
    draws = turn - 1 if on_the_play else turn
    seen = min(DRAW_HAND + draws, pools.library)
    land_sources = pools.land_colors.get(symbol, 0)
    all_sources = land_sources + pools.other_colors.get(symbol, 0)
    return ColorAccess(
        color=symbol,
        turn=turn,
        on_the_play=on_the_play,
        draws=draws,
        cards_seen=seen,
        hand=DRAW_HAND,
        library=pools.library,
        lands=pools.lands,
        other_sources=pools.other_sources,
        land_sources=land_sources,
        all_sources=all_sources,
        land_probability=hypergeom_at_least_one(pools.library, land_sources, seen),
        any_probability=hypergeom_at_least_one(pools.library, all_sources, seen),
    )


def hand_odds(deck: ResolvedDeck) -> HandOdds:
    """Land distribution, chance of four or more lands, and the keepable chance; none without a main deck."""
    pools = _pools(deck)
    if pools.library == 0:
        return HandOdds(0, DRAW_HAND, 0, 0, None, None, None, missing=pools.missing)
    distribution = land_count_distribution(pools.lands, pools.library, DRAW_HAND)
    return HandOdds(
        library=pools.library,
        hand=DRAW_HAND,
        lands=pools.lands,
        other_sources=pools.other_sources,
        distribution=distribution,
        four_or_more=sum(distribution[count] for count in range(4, DRAW_HAND + 1)),
        keepable=keepable_chance(pools.lands, pools.other_sources, pools.library, DRAW_HAND),
        missing=pools.missing,
    )
