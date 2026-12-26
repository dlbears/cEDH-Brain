"""Optional saved-deck comparisons. Commander history stays intact when a deck is saved or removed."""
from __future__ import annotations

from dataclasses import dataclass

from cedh_brain.commanders import commander_names
from cedh_brain.deck import Deck
from cedh_brain.field.field import BASIC_LANDS
from cedh_brain.pulse.keys import commander_key
from cedh_brain.pulse.lists import Registration
from cedh_brain.pulse.variants import inclusion_bands
from cedh_brain.snapshot import front_face
from cedh_brain.store.decks import DeckStore

NEIGHBOURS = 5
MIN_LISTS = 15
MIN_EVENTS = 5


@dataclass(frozen=True)
class VersionReport:
    commander_key: str
    deck_id: str | None
    version: int | None
    nearest_variant: str | None
    missing_core: tuple[str, ...]
    unusual: tuple[str, ...]
    neighbours: tuple[dict, ...]
    gaps: tuple[str, ...]
    preview: dict | None

    def to_dict(self) -> dict:
        return {
            "commander_key": self.commander_key,
            "deck_id": self.deck_id,
            "version": self.version,
            "nearest_variant": self.nearest_variant,
            "missing_core": list(self.missing_core),
            "unusual": list(self.unusual),
            "neighbours": list(self.neighbours),
            "gaps": list(self.gaps),
            "preview": self.preview,
        }


def deck_cards(deck: Deck) -> frozenset[str]:
    commanders = {front_face(entry.name) for entry in deck.commanders}
    return frozenset(front_face(entry.name) for entry in deck.cards if front_face(entry.name) not in commanders)


def nonbasic_cards(cards: frozenset[str]) -> frozenset[str]:
    return frozenset(card for card in cards if card not in BASIC_LANDS)


def jaccard(left: frozenset[str], right: frozenset[str], *, ignore: frozenset[str] = frozenset()) -> float:
    a = nonbasic_cards(left) - ignore
    b = nonbasic_cards(right) - ignore
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def compare_version(
    deck: Deck,
    rows: list[Registration],
    *,
    deck_id: str | None = None,
    version: int | None = None,
    variants: tuple = (),
) -> VersionReport:
    key = commander_key(entry.name for entry in deck.commanders)
    cards = deck_cards(deck)
    wanted = commander_names(entry.name for entry in deck.commanders)
    complete = [row for row in rows if row.complete and commander_names(row.commanders) == wanted]
    bands = inclusion_bands(complete)
    core = tuple(item["card"] for item in bands["core"] if item["card"] not in cards)
    field_cards = {item["card"] for band in bands.values() for item in band}
    unusual = tuple(sorted(card for card in cards if card not in BASIC_LANDS and (card not in field_cards or _rate(complete, card) < 0.30)))
    neighbours = closest_neighbours(cards, complete)
    nearest = None
    if variants:
        nearest = max(variants, key=lambda item: _variant_overlap(cards, item)).label
    elif neighbours:
        nearest = neighbours[0]["label"]
    gaps = tuple(f"missing {card}" for card in core[:12])
    return VersionReport(
        commander_key=key,
        deck_id=deck_id,
        version=version,
        nearest_variant=nearest,
        missing_core=core,
        unusual=unusual[:20],
        neighbours=tuple(neighbours),
        gaps=gaps,
        preview=None,
    )


def compare_saved_versions(store: DeckStore, pins, rows: list[Registration], variants: tuple = ()) -> tuple[VersionReport, ...]:
    reports = []
    for pin in pins:
        loaded = store.load(pin.deck_id, pin.version)
        reports.append(compare_version(loaded.deck, rows, deck_id=pin.deck_id, version=loaded.number, variants=variants))
    return tuple(reports)


def closest_neighbours(cards: frozenset[str], rows: list[Registration], *, tested: frozenset[str] = frozenset()) -> list[dict]:
    distinct: dict[frozenset[str], Registration] = {}
    events = set()
    for row in rows:
        if row.complete:
            distinct.setdefault(row.fingerprint, row)
            events.add(row.tid)
    if len(distinct) < MIN_LISTS or len(events) < MIN_EVENTS:
        sample = [
            {
                "label": f"example {index + 1}",
                "tid": row.tid,
                "overlap": jaccard(cards, row.cards, ignore=tested),
                "cards": sorted(row.cards),
            }
            for index, row in enumerate(list(distinct.values())[:NEIGHBOURS])
        ]
        return sample
    ranked = sorted(
        distinct.values(),
        key=lambda row: (-jaccard(cards, row.cards, ignore=tested), row.tid, row.player_id),
    )
    chosen = []
    seen = set()
    for row in ranked:
        if row.fingerprint in seen:
            continue
        seen.add(row.fingerprint)
        chosen.append(
            {
                "label": f"{row.event_name} ({row.tid})",
                "tid": row.tid,
                "overlap": jaccard(cards, row.cards, ignore=tested),
                "cards": sorted(row.cards),
            }
        )
        if len(chosen) == NEIGHBOURS:
            break
    return chosen


def preview_substitution(deck: Deck, outgoing: str, incoming: str) -> dict:
    """Keep 100 cards and commander colors. Never auto-saves."""
    quantities = deck.quantities()
    commanders = {entry.name for entry in deck.commanders}
    if outgoing not in quantities:
        return {"ok": False, "reason": f"{outgoing} is not in the list", "saved": False}
    next_qty = dict(quantities)
    next_qty[outgoing] -= 1
    if next_qty[outgoing] <= 0:
        del next_qty[outgoing]
    next_qty[incoming] = next_qty.get(incoming, 0) + 1
    total = sum(next_qty.values())
    return {
        "ok": total == 100,
        "saved": False,
        "cards": next_qty,
        "commanders": sorted(commanders),
        "lost": [outgoing],
        "gained": [incoming],
        "note": "preview only; the saved deck is unchanged",
    }


def _rate(rows: list[Registration], card: str) -> float:
    if not rows:
        return 0.0
    return sum(1 for row in rows if card in row.cards) / len(rows)


def _variant_overlap(cards: frozenset[str], variant) -> float:
    defining = frozenset(getattr(variant, "defining_cards", ()) or variant.get("defining_cards", ()))
    if not defining:
        return 0.0
    return len(cards & defining) / len(defining)
