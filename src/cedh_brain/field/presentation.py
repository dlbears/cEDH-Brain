"""Formatting shared by the field reports: the credit lines, dates, and the four-figure rounding of JSON values."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

TOP_DECK_CREDIT = "Data provided by TopDeck.gg"
EDH_TOP_16_CREDIT = "Data provided by EDHTop16"
COMBO_CREDIT = "Combos from Commander Spellbook"
CARD_CREDIT = "Card data from Scryfall"
WORDING = "associated with, not caused by"


def tournament_credit(sources: Iterable[str]) -> str:
    """The credit line for the sites a tournament file was scraped from."""
    found = {source for source in sources if source}
    if found == {"edhtop16"}:
        return EDH_TOP_16_CREDIT
    names = []
    if "topdeck" in found:
        names.append("TopDeck.gg")
    if "edhtop16" in found:
        names.append("EDHTop16")
    if "cedh.events" in found:
        names.append("stats.cedh.events")
    if names and found <= {"topdeck", "edhtop16", "cedh.events"}:
        if names == ["TopDeck.gg"]:
            return TOP_DECK_CREDIT
        return "Data provided by " + " and ".join(names)
    return TOP_DECK_CREDIT


def day_text(seconds: int | None) -> str | None:
    """The UTC date of unix seconds as YYYY-MM-DD; None stays None."""
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%d")


def round_value(value: float | None) -> float | None:
    """Four significant figures; None stays a JSON null."""
    return None if value is None else float(f"{value:.4g}")


def window_line(start: int, end: int, detail: str) -> str:
    """The window of the snapshot the field reads, as both field reports print it; detail is the window and its filters."""
    return f"window: {day_text(start)} to {day_text(end)} ({detail}, exact)"


def window_text(span: tuple[int, int] | None, since_days: int | None) -> str:
    """The window line of a field report from its tournaments' span and the window asked for (None: all time)."""
    if span is None:
        return "window: no tournaments in the window (exact)"
    days = "all time" if since_days is None else f"last {since_days} days"
    return window_line(span[0], span[1], days)
