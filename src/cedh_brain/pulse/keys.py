"""Commander keys and partner order. Reversed partners produce the same key."""
from __future__ import annotations

from typing import Iterable

from cedh_brain.commanders import SEPARATOR, commander_label, commander_names, commander_set
from cedh_brain.snapshot import front_face

# Display nicknames. Matching still uses the exact front-face set.
NICKNAMES: dict[str, str] = {
    "Kraum, Ludevic's Opus / Tymna the Weaver": "Blue Farm",
    "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept": "RogSi",
    "Rograkh, Son of Rohgahh / Thrasios, Triton Hero": "RogThras",
}

# Alias → commander set. Used for watchlist input, not for silent classification of unnamed lists.
ALIASES: dict[str, tuple[str, ...]] = {
    "blue farm": ("Kraum, Ludevic's Opus", "Tymna the Weaver"),
    "tymna / kraum": ("Kraum, Ludevic's Opus", "Tymna the Weaver"),
    "kraum / tymna": ("Kraum, Ludevic's Opus", "Tymna the Weaver"),
    "rogsi": ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"),
    "rog si": ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"),
    "rograkh / silas": ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"),
    "silas / rograkh": ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"),
    "rogthras": ("Rograkh, Son of Rohgahh", "Thrasios, Triton Hero"),
    "kinnan": ("Kinnan, Bonder Prodigy",),
    "sisay": ("Sisay, Weatherlight Captain",),
}


def commander_key(names: str | Iterable[str]) -> str:
    """Canonical label: sorted front-face names. Reversed partners produce the same key."""
    if isinstance(names, str):
        if SEPARATOR in names:
            return commander_label(commander_set(names))
        alias = ALIASES.get(_fold(names))
        if alias:
            return commander_label(alias)
        return commander_label((front_face(names),))
    return commander_label(commander_names(names))


def commander_tuple(names: str | Iterable[str]) -> tuple[str, ...]:
    if isinstance(names, str):
        return tuple(sorted(commander_set(commander_key(names))))
    return tuple(sorted(commander_names(names)))


def keys_match(left: str | Iterable[str], right: str | Iterable[str]) -> bool:
    return commander_key(left) == commander_key(right)


def nickname(key: str) -> str | None:
    return NICKNAMES.get(key)


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())
