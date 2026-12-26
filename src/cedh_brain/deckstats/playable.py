"""Playable mana sources, kept separate from printed production counts."""
from __future__ import annotations

import re
from dataclasses import dataclass

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deckstats.mana import COLORS
from cedh_brain.deckstats.production import commander_identity, fetch_targets, produced_colors, raw_production
from cedh_brain.snapshot import front_face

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


def _is_fetch(data: CardData) -> bool:
    text = (data.oracle_text or "").casefold()
    return data.is_land and "search your library" in text and "land" in text


def playable_sources(deck: ResolvedDeck) -> dict:
    lands = [resolved.data for resolved in deck.cards if resolved.data and (resolved.data.is_land or resolved.data.back_is_land)]
    rows: list[SourceRow] = []
    unresolved = list(deck.missing)
    identity = commander_identity(deck)
    land_cards = [land for land in lands if land is not None]
    for resolved in (*deck.commanders, *deck.cards):
        data = resolved.data
        if data is None:
            continue
        quantity = resolved.entry.quantity
        name = resolved.entry.name
        if data.back_is_land and not data.is_land:
            rows.append(SourceRow(name, "land_back_option", produced_colors(data, identity), quantity, "counted once as a land option, not as both spell and land"))
            continue
        if _is_fetch(data):
            targets = fetch_targets(data, land_cards)
            if targets:
                colors = tuple(dict.fromkeys(
                    color
                    for land in land_cards
                    if front_face(land.name) in targets
                    for color in produced_colors(land, identity)
                ))
                rows.append(SourceRow(name, "fetch", colors, quantity, f"legal targets in this list: {', '.join(targets)}"))
            else:
                rows.append(SourceRow(name, "fetch_depleted", (), quantity, "no legal fetch target in this list"))
            continue
        colors = produced_colors(data, identity)
        if not colors and not data.is_land and not raw_production(data):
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
    five = {color: 0 for color in (identity or COLORS)}
    in_identity = {color: 0 for color in identity}
    for row in rows:
        if row.kind in {"fetch_depleted"}:
            continue
        for color in row.colors:
            if color in five:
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
