"""Hand-built card data and resolved decks, shared by the statistics tests."""
from __future__ import annotations

from cedh_brain.cards.resolve import ResolvedCard, ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.deck import CardEntry, Deck


def card(
    name: str,
    *,
    mana_cost: str = "",
    type_line: str = "Sorcery",
    produced_mana: tuple[str, ...] = (),
    oracle_text: str = "",
    layout: str = "normal",
    front_type_line: str | None = None,
    front_mana_cost: str | None = None,
    color_identity: tuple[str, ...] = (),
) -> CardData:
    """CardData with the statistics-relevant fields spelled out.

    ``mana_cost`` and ``type_line`` double as the front face unless a test
    gives the front face explicitly, the same way a single-faced card behaves.
    """
    return CardData(
        name=name,
        mana_cost=mana_cost,
        cmc=0.0,
        type_line=type_line,
        oracle_text=oracle_text,
        color_identity=tuple(color_identity),
        legalities={},
        image_uri=None,
        produced_mana=tuple(produced_mana),
        layout=layout,
        front_type_line=type_line if front_type_line is None else front_type_line,
        front_mana_cost=mana_cost if front_mana_cost is None else front_mana_cost,
    )


def resolved_card(
    name: str,
    quantity: int = 1,
    *,
    board: str = "main",
    data: CardData | None = None,
) -> ResolvedCard:
    return ResolvedCard(CardEntry(name, quantity, board, tags=None), data)


def resolved_deck(
    commanders: tuple[ResolvedCard, ...] = (),
    cards: tuple[ResolvedCard, ...] = (),
) -> ResolvedDeck:
    deck = Deck(
        commanders=tuple(resolved.entry for resolved in commanders),
        cards=tuple(resolved.entry for resolved in cards),
    )
    return ResolvedDeck(deck=deck, commanders=commanders, cards=cards)
