"""Mana a card can actually make in this deck: identity lands, inferred oracle production, fetch targets."""
from __future__ import annotations

import re

from cedh_brain.cards.resolve import ResolvedDeck
from cedh_brain.cards.store import CardData
from cedh_brain.snapshot import front_face

COLORS = ("W", "U", "B", "R", "G")
MANA_SYMBOLS = COLORS + ("C",)
BASIC_TYPES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
_IDENTITY = re.compile(r"commander'?s color identity", re.I)
_ANY_COLOR = re.compile(r"any colou?r", re.I)
_ADD_SYMBOLS = re.compile(r"\bAdd ((?:\{[WUBRGC]\})+)", re.I)
_SYMBOL = re.compile(r"\{([WUBRGC])\}")
_LAND_TYPE = re.compile(r"\b(" + "|".join(BASIC_TYPES) + r")\b")
_LAND_WORD = re.compile(r"\blands?\b", re.I)
_BASIC_WORD = re.compile(r"\bbasic\b", re.I)
_BASIC_LAND_TYPE = re.compile(r"basic land types?", re.I)
_YOUR_LIBRARY = re.compile(r"search your library", re.I)
_INTO_HAND = re.compile(r"into your hand", re.I)


def commander_identity(deck: ResolvedDeck) -> tuple[str, ...]:
    """The commanders' combined color identity, in the order the commanders name the colors."""
    found = []
    for resolved in deck.commanders:
        if resolved.data is None:
            continue
        for color in resolved.data.color_identity:
            if color in COLORS and color not in found:
                found.append(color)
    return tuple(found)


def identity_dependent(data: CardData) -> bool:
    """True when the card's mana depends on the commanders' color identity."""
    return bool(_IDENTITY.search(data.oracle_text or ""))


def inferred_production(data: CardData) -> tuple[str, ...]:
    """Colors named by oracle text when Scryfall produced_mana is empty."""
    text = data.oracle_text or ""
    found: list[str] = []
    if identity_dependent(data) or (_ANY_COLOR.search(text) and "mana" in text.casefold()):
        found.extend(COLORS)
    for match in _ADD_SYMBOLS.finditer(text):
        for symbol in _SYMBOL.findall(match.group(1)):
            if symbol not in found:
                found.append(symbol)
    return tuple(found)


def raw_production(data: CardData) -> tuple[str, ...]:
    """Printed or inferred production, including colorless."""
    return data.produced_mana or inferred_production(data)


def produced_colors(data: CardData, identity: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Colored mana this card can make in a deck of ``identity``."""
    colors = tuple(color for color in raw_production(data) if color in COLORS)
    if identity and identity_dependent(data):
        allowed = set(identity)
        colors = tuple(color for color in colors if color in allowed)
    return tuple(dict.fromkeys(colors))


def land_subtypes(data: CardData) -> frozenset[str]:
    """Land subtypes on every face, such as Island or Swamp."""
    found: set[str] = set()
    for face in (data.type_line or "").split(" // "):
        _, _, rest = face.partition("—")
        found.update(word for word in rest.split() if word in BASIC_TYPES)
    return frozenset(found)


def searches_library_for_land(data: CardData) -> bool:
    """True when this card searches its controller's library for a land."""
    text = data.oracle_text or ""
    if not _YOUR_LIBRARY.search(text):
        return False
    return bool(_LAND_WORD.search(text) or _LAND_TYPE.search(text))


def is_fetch_land(data: CardData) -> bool:
    """A land whose mana comes from the land it finds, not from its own tap ability."""
    if not data.is_land or raw_production(data):
        return False
    text = data.oracle_text or ""
    if _INTO_HAND.search(text) or "landcycling" in text.casefold():
        return False
    return searches_library_for_land(data)


def fetch_targets(fetch: CardData, lands: list[CardData]) -> tuple[str, ...]:
    """Lands in this list that ``fetch`` can find: matching basic land types, basics, or any land."""
    if not searches_library_for_land(fetch):
        return ()
    text = fetch.oracle_text or ""
    wanted = tuple(dict.fromkeys(_LAND_TYPE.findall(text)))
    basic_only = bool(_BASIC_WORD.search(text)) and not _BASIC_LAND_TYPE.search(text)
    found: list[str] = []
    for land in lands:
        name = front_face(land.name)
        if name == front_face(fetch.name) or name in found:
            continue
        if not _fetchable(land, wanted, basic_only):
            continue
        found.append(name)
    return tuple(found)


def _fetchable(land: CardData, wanted: tuple[str, ...], basic_only: bool) -> bool:
    if basic_only and "Basic" not in (land.type_line or ""):
        return False
    if wanted:
        return bool(land_subtypes(land) & set(wanted))
    return True
