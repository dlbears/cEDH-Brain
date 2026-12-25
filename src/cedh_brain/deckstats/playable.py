"""Playable mana sources, kept separate from printed production counts."""
from __future__ import annotations

import re
from dataclasses import dataclass

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deckstats.mana import COLORS
from cedh_brain.snapshot import front_face

FETCH_BASIC = re.compile(r"search your library for a(?: basic)?(?: \w+)? land", re.I)
TAPPED = re.compile(r"enters(?: the battlefield)? tapped", re.I)
RESTRICTED = re.compile(r"spend this mana only|activate only", re.I)
CONDITIONAL = re.compile(r"if you control|unless|only if", re.I)


@dataclass(frozen=True)
class SourceRow:
    name: str
    kind: str
    colors: tuple[str, ...]
    quantity: int
    note: str


def _identity(deck: ResolvedDeck) -> tuple[str, ...]:
    colors = []
    for resolved in deck.commanders:
        if resolved.data:
            for color in resolved.data.color_identity:
                if color in COLORS and color not in colors:
                    colors.append(color)
    return tuple(colors)


def _fetch_targets(data: CardData, lands: list[CardData]) -> tuple[str, ...]:
    text = data.oracle_text or ""
    if "search your library" not in text.casefold() or "land" not in text.casefold():
        return ()
    wanted = []
    for land in lands:
        name = front_face(land.name)
        if name == front_face(data.name):
            continue
        if "basic" in text.casefold() and "Basic" not in land.type_line:
            continue
        if name not in wanted:
            wanted.append(name)
    return tuple(wanted)


def playable_sources(deck: ResolvedDeck) -> dict:
    lands = [resolved.data for resolved in deck.cards if resolved.data and (resolved.data.is_land or resolved.data.back_is_land)]
    rows: list[SourceRow] = []
    unresolved = list(deck.missing)
    for resolved in (*deck.commanders, *deck.cards):
        data = resolved.data
        if data is None:
            continue
        quantity = resolved.entry.quantity
        name = resolved.entry.name
        if data.back_is_land and not data.is_land:
            rows.append(SourceRow(name, "land_back_option", tuple(c for c in data.produced_mana if c in COLORS), quantity, "counted once as a land option, not as both spell and land"))
            continue
        if data.is_land and not data.produced_mana:
            targets = _fetch_targets(data, [land for land in lands if land is not None])
            if targets:
                colors = tuple(dict.fromkeys(color for land in lands if land and front_face(land.name) in targets for color in land.produced_mana if color in COLORS))
                rows.append(SourceRow(name, "fetch", colors, quantity, f"legal targets in this list: {', '.join(targets)}"))
            else:
                rows.append(SourceRow(name, "fetch_depleted", (), quantity, "no legal fetch target in this list"))
            continue
        colors = tuple(c for c in data.produced_mana if c in COLORS)
        if not colors and not data.is_land and not data.produced_mana:
            continue
        text = data.oracle_text or ""
        if RESTRICTED.search(text):
            kind = "restricted"
        elif TAPPED.search(text):
            kind = "tapped"
        elif CONDITIONAL.search(text):
            kind = "conditional"
        else:
            kind = "untapped" if data.is_land or colors else "other"
        rows.append(SourceRow(name, kind, colors, quantity, kind))
    identity = _identity(deck)
    five = {color: 0 for color in COLORS}
    in_identity = {color: 0 for color in identity}
    for row in rows:
        if row.kind in {"fetch_depleted"}:
            continue
        for color in row.colors:
            five[color] += row.quantity
            if color in in_identity:
                in_identity[color] += row.quantity
    return {
        "rows": [row.__dict__ for row in rows],
        "five_color": five,
        "commander_identity": {"colors": list(identity), "sources": in_identity},
        "unresolved": unresolved,
        "basis": "exact",
        "note": "Playable sources are a separate scenario from printed production. Color-seen odds remain draw odds, not cast probabilities.",
    }
