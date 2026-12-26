"""Synthetic tournaments and Pulse fixtures. Nothing here contacts a network."""
from __future__ import annotations

from pathlib import Path

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.snapshot import Snapshot, Standing, Tournament

KINNAN = ("Kinnan, Bonder Prodigy",)
ROGSI = ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept")
BLUE_FARM = ("Kraum, Ludevic's Opus", "Tymna the Weaver")


def standing(player, commanders, cards, *, wins=2, draws=0, losses=1, player_id=None):
    packed = tuple((name, None, count) for name, count in cards)
    return Standing(player, player_id or player, wins, draws, losses, tuple(commanders), packed, 1)


def complete_cards(*names):
    """A 99-card main deck for a one-commander list: named cards once, Forests fill the rest."""
    cards = [(name, 1) for name in names]
    need = 99 - sum(count for _, count in cards)
    return tuple(cards + [("Forest", max(need, 0))])


def tournament(tid, started_at, standings, *, name=None, size=None):
    rows = tuple(standings)
    if size is not None and len(rows) < size:
        filler = [
            standing(f"fill-{tid}-{i}", ("Filler Commander",), complete_cards("Sol Ring"), player_id=f"fill-{tid}-{i}")
            for i in range(size - len(rows))
        ]
        rows = rows + tuple(filler)
    return Tournament(tid, name or tid, started_at, 0, rows, frozenset(), True)


def snapshot_of(path: Path, tournaments) -> Snapshot:
    return Snapshot(path, tournaments)


def kinnan_deck(name_cards=None) -> Deck:
    cards = name_cards or ("Sol Ring", "Mana Vault", "Basalt Monolith")
    entries = [CardEntry(card, 1, "main") for card in cards]
    remaining = 99 - len(entries)
    entries.append(CardEntry("Forest", remaining, "main"))
    return Deck((CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),), tuple(entries))
