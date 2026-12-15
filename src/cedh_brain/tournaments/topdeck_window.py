"""Which TopDeck event URLs fall in 13 December 2025 through 13 December 2026, US Eastern.

A bracket or deck already stored from EDHTop16 is left out by the caller. A known Cloudflare
block is left out here so the crawl does not request it again.
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from cedh_brain.tournaments.coverage import parse_topdeck

ET = ZoneInfo("America/New_York")
WINDOW_START = "2025-12-13"
WINDOW_END = "2026-12-13"
# Months whose every day is inside the window. December on either end is not.
INSIDE_MONTHS = tuple(f"2026-{month:02d}" for month in range(1, 12))
BLOCKED_URLS = frozenset(
    {
        "https://topdeck.gg/bracket/monday-night-cedh-591",
        "https://topdeck.gg/deck/the-wizards-of-oss-2/MNGFFwe4fWgKSAGW50hg9ahuVJl2",
    }
)
_SLUG_DATE = re.compile(r"(20\d\d-\d\d-\d\d)")


def eastern_day(started_at: int) -> str:
    return datetime.fromtimestamp(started_at, tz=ET).strftime("%Y-%m-%d")


def in_window(day: str) -> bool:
    return WINDOW_START <= day <= WINDOW_END


def event_day(url: str, catalog_days: dict[str, str], sitemap_month: str | None = None) -> str | None:
    """The US Eastern day used to choose the file, or None when the URL is outside the window.

    ``catalog_days`` maps a lowercase tournament id to ``YYYY-MM-DD`` in US Eastern.
    A slug with no date is kept only when its sitemap month sits entirely inside the window,
    and then the file key is that month (``2026-06``) so one writer still owns it.
    """
    if url in BLOCKED_URLS:
        return None
    parsed = parse_topdeck(url)
    if parsed is None:
        return None
    slug = parsed[1].lower()
    known = catalog_days.get(slug)
    if known is not None:
        return known if in_window(known) else None
    found = _SLUG_DATE.search(parsed[1])
    if found is not None:
        return found.group(1) if in_window(found.group(1)) else None
    if sitemap_month in INSIDE_MONTHS:
        return sitemap_month
    return None


def parse_locs(xml: str) -> list[str]:
    return [loc.strip() for loc in re.findall(r"<loc>([^<]+)</loc>", xml)]


def window_sitemaps() -> list[str]:
    """Event and deck sitemaps that can hold a page in the window."""
    months = ["2025-12", *[f"2026-{month:02d}" for month in range(1, 13)]]
    urls = []
    for month in months:
        urls.append(f"https://topdeck.gg/sitemaps/events/{month}.xml")
        urls.append(f"https://topdeck.gg/sitemaps/decks/{month}-1.xml")
        urls.append(f"https://topdeck.gg/sitemaps/decks/{month}-2.xml")
    return urls


def sitemap_month(url: str) -> str | None:
    found = re.search(r"/sitemaps/(?:events|decks)/(20\d\d-\d\d)", url)
    return None if found is None else found.group(1)


def assign_days(urls: list[tuple[str, str | None]], catalog_days: dict[str, str]) -> dict[str, list[str]]:
    """Group URLs by the file key from ``event_day``. ``urls`` are ``(url, sitemap month)``."""
    grouped: dict[str, list[str]] = {}
    seen: set[str] = set()
    for url, month in urls:
        if url in seen:
            continue
        day = event_day(url, catalog_days, month)
        if day is None:
            continue
        seen.add(url)
        grouped.setdefault(day, []).append(url)
    return grouped
