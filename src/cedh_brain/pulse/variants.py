"""Variant clusters that keep small groups visible, plus package signatures with optional OR groups."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.pulse.lists import Registration

STAPLE_RATE = 0.60
CORE_RATE = 0.75
FLEX_FROM = 0.30
SIGNATURE_JACCARD = 0.6
LIFT_FROM = 2.0


@dataclass(frozen=True)
class Variant:
    key: str
    label: str
    decks: int
    defining_cards: tuple[str, ...]
    fingerprints: tuple[frozenset[str], ...]
    events: int


@dataclass(frozen=True)
class Signature:
    name: str
    required: tuple[str, ...]
    any_of: tuple[tuple[str, ...], ...]
    lists: int
    events: int
    configurations: int


def staple_cards(rows: list[Registration], rate: float = STAPLE_RATE) -> frozenset[str]:
    if not rows:
        return frozenset()
    counts: dict[str, int] = {}
    for row in rows:
        for card in row.cards:
            counts[card] = counts.get(card, 0) + 1
    return frozenset(card for card, count in counts.items() if count / len(rows) >= rate)


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def cluster_variants(rows: list[Registration], *, staple_rate: float = STAPLE_RATE, similarity: float = 0.5) -> tuple[Variant, ...]:
    """Group complete lists. Small clusters stay separate; they are never merged into 'other'."""
    complete = [row for row in rows if row.complete]
    if not complete:
        return ()
    staples = staple_cards(complete, staple_rate)
    groups: list[tuple[frozenset[str], list[Registration]]] = []
    for row in complete:
        signature = row.cards - staples
        for index, (leader, members) in enumerate(groups):
            if _jaccard(signature, leader) >= similarity:
                members.append(row)
                break
        else:
            groups.append((signature, [row]))
    variants = []
    for index, (leader, members) in enumerate(groups):
        defining = _defining(complete, members, staples)
        variants.append(
            Variant(
                key=f"v{index + 1}",
                label=_label(defining, index),
                decks=len(members),
                defining_cards=defining,
                fingerprints=tuple(row.fingerprint for row in members),
                events=len({row.tid for row in members}),
            )
        )
    variants.sort(key=lambda item: (-item.decks, item.label))
    return tuple(variants)


def _defining(field: list[Registration], members: list[Registration], staples: frozenset[str]) -> tuple[str, ...]:
    field_n = len(field)
    member_n = len(members)
    counts: dict[str, int] = {}
    field_counts: dict[str, int] = {}
    for row in field:
        for card in row.cards - staples:
            field_counts[card] = field_counts.get(card, 0) + 1
    for row in members:
        for card in row.cards - staples:
            counts[card] = counts.get(card, 0) + 1
    scored = []
    for card, count in counts.items():
        member_rate = count / member_n
        field_rate = field_counts.get(card, 0) / field_n
        scored.append((member_rate - field_rate, card))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return tuple(card for delta, card in scored[:8] if delta > 0)


def _label(defining: tuple[str, ...], index: int) -> str:
    if defining:
        return " / ".join(defining[:3])
    return f"Variant {index + 1}"


def inclusion_bands(rows: list[Registration]) -> dict[str, list[dict[str, object]]]:
    complete = [row for row in rows if row.complete]
    n = len(complete)
    counts: dict[str, int] = {}
    for row in complete:
        for card in row.cards:
            counts[card] = counts.get(card, 0) + 1
    bands: dict[str, list[dict[str, object]]] = {"core": [], "flex": [], "fringe": []}
    for card, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        rate = count / n if n else 0.0
        entry = {"card": card, "lists": count, "of": n, "rate": rate}
        if rate >= CORE_RATE:
            bands["core"].append(entry)
        elif rate >= FLEX_FROM:
            bands["flex"].append(entry)
        else:
            bands["fringe"].append(entry)
    return bands


def detect_signatures(rows: list[Registration], *, staple_rate: float = STAPLE_RATE) -> tuple[Signature, ...]:
    """Pairs with lift ≥ 2, a third distinguishing card, and ≥3 configurations across ≥2 events."""
    complete = [row for row in rows if row.complete]
    n = len(complete)
    if n < 3:
        return ()
    staples = staple_cards(complete, staple_rate)
    counts: dict[str, int] = {}
    for row in complete:
        for card in row.cards - staples:
            counts[card] = counts.get(card, 0) + 1
    cards = [card for card, count in counts.items() if count >= 3]
    found: list[Signature] = []
    for i, left in enumerate(cards):
        for right in cards[i + 1 :]:
            both = [row for row in complete if left in row.cards and right in row.cards]
            if len(both) < 3:
                continue
            p_left = counts[left] / n
            p_right = counts[right] / n
            p_both = len(both) / n
            if p_left * p_right == 0 or p_both / (p_left * p_right) < LIFT_FROM:
                continue
            third = _third_card(both, {left, right} | staples)
            if third is None:
                continue
            configs = {row.fingerprint for row in both}
            events = {row.tid for row in both}
            if len(configs) < 3 or len(events) < 2:
                continue
            found.append(
                Signature(
                    name=f"{left} + {right} + {third}",
                    required=(left, right, third),
                    any_of=(),
                    lists=len(both),
                    events=len(events),
                    configurations=len(configs),
                )
            )
    return tuple(_join_signatures(found))


def pinned_signature(rows: Iterable[Registration], required: tuple[str, ...], any_of: tuple[tuple[str, ...], ...] = ()) -> Signature:
    matched = []
    for row in rows:
        if not row.complete:
            continue
        if any(card not in row.cards for card in required):
            continue
        if any(not any(option in row.cards for option in group) for group in any_of):
            continue
        matched.append(row)
    label = " AND ".join(required)
    if any_of:
        label += " AND " + " AND ".join("(" + " OR ".join(group) + ")" for group in any_of)
    return Signature(
        name=label,
        required=required,
        any_of=any_of,
        lists=len(matched),
        events=len({row.tid for row in matched}),
        configurations=len({row.fingerprint for row in matched}),
    )


def _third_card(rows: list[Registration], excluded: set[str]) -> str | None:
    counts: dict[str, int] = {}
    for row in rows:
        for card in row.cards - excluded:
            counts[card] = counts.get(card, 0) + 1
    ranked = sorted(counts, key=lambda card: (-counts[card], card))
    for card in ranked:
        if counts[card] >= 3:
            return card
    return None


def _join_signatures(found: list[Signature]) -> list[Signature]:
    kept: list[Signature] = []
    for signature in sorted(found, key=lambda item: (-item.lists, item.name)):
        cards = frozenset(signature.required)
        merged = False
        for index, existing in enumerate(kept):
            other = frozenset(existing.required)
            if _jaccard(cards, other) >= SIGNATURE_JACCARD:
                union = tuple(sorted(cards | other))
                kept[index] = Signature(
                    name=" + ".join(union),
                    required=union,
                    any_of=existing.any_of,
                    lists=max(existing.lists, signature.lists),
                    events=max(existing.events, signature.events),
                    configurations=max(existing.configurations, signature.configurations),
                )
                merged = True
                break
        if not merged:
            kept.append(signature)
    return kept
