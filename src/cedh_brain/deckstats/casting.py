"""Optional seeded London-mulligan trials. Estimates, not exact draws."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.deckstats.hands import KEEP_MAX_LANDS, KEEP_MIN_SOURCES
from cedh_brain.deckstats.playable import playable_sources

RULES = (
    "Commander multiplayer draw: opening hand of 7, first London mulligan is free, "
    "then one card is put on the bottom for each further mulligan. Keep when the hand "
    "has at least 2 mana sources and at most 5 lands. Bottom extra lands first, then "
    "cards that are not sources. Tapped sources count as sources but not as turn-1 untapped mana. "
    "On-curve means at least N untapped mana on turn N on the play, after one land drop per turn."
)
ON_CURVE_TURNS = (1, 2, 3, 4)
MAX_MULLIGANS = 3


@dataclass(frozen=True)
class TrialCard:
    name: str
    land: bool
    source: bool
    tapped: bool
    conditional: bool


def _interval(rate: float, trials: int) -> tuple[float, float, float]:
    se = math.sqrt(rate * (1 - rate) / trials) if trials else 0.0
    return se, max(0.0, rate - 1.96 * se), min(1.0, rate + 1.96 * se)


def _library(deck: ResolvedDeck) -> tuple[list[TrialCard], str | None, list[str]]:
    playable = playable_sources(deck)
    excluded: list[str] = []
    restricted = [row["name"] for row in playable["rows"] if row["kind"] == "restricted"]
    for resolved in deck.cards:
        text = (resolved.data.oracle_text or "") if resolved.data else ""
        if "doesn't untap" in text.casefold() or "does not untap" in text.casefold():
            if resolved.entry.name not in restricted:
                restricted.append(resolved.entry.name)
    if restricted:
        return [], f"n/a (restricted sources are not supported: {', '.join(restricted)})", restricted
    if deck.missing:
        return [], f"n/a (unresolved cards: {', '.join(deck.missing)})", list(deck.missing)
    cards: list[TrialCard] = []
    kinds = {row["name"]: row["kind"] for row in playable["rows"]}
    for resolved in deck.cards:
        data = resolved.data
        for _ in range(resolved.entry.quantity):
            land = bool(data and (data.is_land or data.back_is_land))
            kind = kinds.get(resolved.entry.name)
            source = kind is not None and kind != "fetch_depleted"
            tapped = kind == "tapped"
            conditional = kind == "conditional"
            if conditional and resolved.entry.name not in excluded:
                excluded.append(resolved.entry.name)
            cards.append(TrialCard(resolved.entry.name, land, source or land, tapped, conditional))
    if len(cards) < 7:
        return [], "n/a (library has fewer than 7 cards)", excluded
    return cards, None, excluded


def _keep(hand: list[TrialCard]) -> bool:
    sources = sum(1 for card in hand if card.source)
    lands = sum(1 for card in hand if card.land)
    return sources >= KEEP_MIN_SOURCES and lands <= KEEP_MAX_LANDS


def _bottom(hand: list[TrialCard], count: int) -> list[TrialCard]:
    ordered = sorted(hand, key=lambda card: (not card.land, card.source, card.name))
    return ordered[count:]


def _mana_on_turn(seen: list[TrialCard], turn: int) -> int:
    """Untapped mana on ``turn``: one land drop per turn; tapped sources wait until the next turn."""
    untapped = [card for card in seen if card.source and not card.tapped]
    tapped = [card for card in seen if card.source and card.tapped]
    lands_played = min(turn, sum(1 for card in seen if card.land and card.source))
    rocks = sum(1 for card in untapped if not card.land)
    tapped_online = min(max(0, turn - 1), len(tapped))
    return min(turn + rocks, lands_played + rocks) + tapped_online


def _draw_keep(library: list[TrialCard], rng: random.Random, mulligan: bool) -> tuple[list[TrialCard], list[TrialCard]]:
    mulligans = 0
    while True:
        pile = library[:]
        rng.shuffle(pile)
        hand = pile[:7]
        rest = pile[7:]
        if not mulligan or _keep(hand) or mulligans >= MAX_MULLIGANS:
            bottoms = max(0, mulligans - 1) if mulligan else 0
            kept = _bottom(hand, bottoms) if mulligan else hand
            return kept, rest
        mulligans += 1


def run_trials(deck: ResolvedDeck, *, seed: int = 1, trials: int = 2000, mulligan: bool = True) -> dict:
    library, reason, excluded = _library(deck)
    empty = {
        "keepable": None,
        "reason": reason,
        "seed": seed,
        "trials": 0,
        "standard_error": None,
        "low": None,
        "high": None,
        "mulligan": mulligan,
        "rules": RULES,
        "basis": "estimate",
        "excluded": excluded,
        "on_curve": None,
        "sample": "n/a (no trials)",
    }
    if reason:
        return empty
    rng = random.Random(seed)
    kept = 0
    curve_hits = {turn: 0 for turn in ON_CURVE_TURNS}
    for _ in range(trials):
        hand, rest = _draw_keep(library, rng, mulligan)
        kept += int(_keep(hand))
        seen = list(hand)
        for turn in ON_CURVE_TURNS:
            if turn > 1 and rest:
                seen.append(rest[turn - 2] if turn - 2 < len(rest) else rest[-1])
            curve_hits[turn] += int(_mana_on_turn(seen, turn) >= turn)
    rate = kept / trials
    se, low, high = _interval(rate, trials)
    on_curve = []
    for turn in ON_CURVE_TURNS:
        curve_rate = curve_hits[turn] / trials
        curve_se, curve_low, curve_high = _interval(curve_rate, trials)
        on_curve.append(
            {
                "turn": turn,
                "on_the_play": True,
                "rate": curve_rate,
                "standard_error": curve_se,
                "low": curve_low,
                "high": curve_high,
                "basis": "estimate",
                "sample": f"{trials} trials, seed {seed}",
            }
        )
    notes = []
    if excluded:
        notes.append("conditional sources counted as sources; their conditions are not simulated")
    return {
        "keepable": rate,
        "reason": None,
        "seed": seed,
        "trials": trials,
        "standard_error": se,
        "low": low,
        "high": high,
        "mulligan": mulligan,
        "rules": RULES,
        "basis": "estimate",
        "excluded": excluded,
        "notes": notes,
        "on_curve": on_curve,
        "sample": f"{trials} trials, seed {seed}",
        "library": len(library),
    }
