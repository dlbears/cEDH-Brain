"""Preview a trim of a 101–150 card pool down to 100 without saving."""
from __future__ import annotations

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.deckstats.tags import tag_card

TARGET = 100


def _count(deck: Deck) -> int:
    return deck.card_count()


def _roles(resolved: ResolvedDeck) -> dict[str, int]:
    counts: dict[str, int] = {}
    for card in resolved.cards:
        if card.data is None:
            continue
        for tag in tag_card(card.data):
            counts[tag.category] = counts.get(tag.category, 0) + card.entry.quantity
    return counts


def trim_preview(
    resolved: ResolvedDeck,
    *,
    locked: tuple[str, ...] = (),
    role_floors: dict[str, int] | None = None,
) -> dict:
    """Remove unlocked cards until the list is 100, or explain why that cannot be done."""
    deck = resolved.deck
    floors = role_floors or {}
    locked_names = {name.casefold() for name in locked}
    locked_names.update(entry.name.casefold() for entry in deck.commanders)
    if _count(deck) <= TARGET:
        return {"deck": deck, "removed": [], "reason": None, "roles": _roles(resolved), "basis": "exact"}
    candidates = []
    for card in resolved.cards:
        if card.entry.name.casefold() in locked_names:
            continue
        mv = card.data.cmc if card.data is not None else 0
        candidates.append((-(mv or 0), card.entry.name, card))
    candidates.sort()
    working = deck
    removed: list[str] = []
    roles = _roles(resolved)
    for _, name, card in candidates:
        if _count(working) <= TARGET:
            break
        tags = tuple(tag.category for tag in tag_card(card.data)) if card.data is not None else ()
        if any(roles.get(tag, 0) - 1 < floors.get(tag, 0) for tag in tags):
            continue
        quantity = next(entry.quantity for entry in working.cards if entry.name == name)
        if quantity > 1:
            cards = tuple(
                CardEntry(entry.name, entry.quantity - 1, entry.board, entry.printing, entry.set_code, entry.tags)
                if entry.name == name else entry
                for entry in working.cards
            )
        else:
            cards = tuple(entry for entry in working.cards if entry.name != name)
        working = Deck(working.commanders, cards, working.source_url, working.importer, working.extra_boards, working.warnings)
        removed.append(name)
        for tag in tags:
            roles[tag] = roles.get(tag, 0) - 1
    if _count(working) > TARGET:
        return {
            "deck": working,
            "removed": removed,
            "reason": f"cannot reach {TARGET} without breaking locks or role floors; {_count(working)} cards remain",
            "roles": roles,
            "basis": "exact",
        }
    return {"deck": working, "removed": removed, "reason": None, "roles": roles, "basis": "exact"}
