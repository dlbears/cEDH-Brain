"""Commander-first meta index: one grouping per window, then cards, builds and lists."""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.field.associations import field_builds
from cedh_brain.field.field import BASIC_LANDS, build_field, windowed
from cedh_brain.field.results import best_lists
from cedh_brain.field.summary import summarize_commanders
from cedh_brain.fieldstats import commander_entries
from cedh_brain.snapshot import Snapshot, is_complete

STAPLE_FROM = 0.75
FLEX_FROM = 0.30
PAGE_SIZE = 25


def band_for(rate: float | None) -> str:
    if rate is None:
        return "n/a"
    if rate >= STAPLE_FROM:
        return "staple"
    if rate >= FLEX_FROM:
        return "flex"
    return "fringe"


def cut_lift(card_cut: int, cut_lists: int, card_miss: int, miss_lists: int) -> dict:
    """P(card | cut) / P(card | missed cut) among eligible complete lists."""
    if cut_lists <= 0 or miss_lists <= 0 or card_miss <= 0:
        return {
            "value": None,
            "reason": "n/a (missing or zero baseline)",
            "card_given_cut": None if cut_lists <= 0 else card_cut / cut_lists,
            "card_given_miss": None if miss_lists <= 0 else card_miss / miss_lists,
            "cut_lists": cut_lists,
            "miss_lists": miss_lists,
            "basis": "counted",
        }
    given_cut = card_cut / cut_lists
    given_miss = card_miss / miss_lists
    return {
        "value": given_cut / given_miss,
        "reason": None,
        "card_given_cut": given_cut,
        "card_given_miss": given_miss,
        "cut_with": card_cut,
        "miss_with": card_miss,
        "cut_lists": cut_lists,
        "miss_lists": miss_lists,
        "basis": "counted",
    }


def commander_index(snapshot: Snapshot, *, since_days: int | None, min_players: int | None) -> list[dict]:
    window = windowed(snapshot, since_days, min_players)
    groups: dict[tuple[str, ...], int] = defaultdict(int)
    for tournament in window.tournaments():
        for standing in tournament.standings:
            if standing.commanders:
                groups[commander_names(standing.commanders)] += 1
    rows = []
    for names, participation in groups.items():
        summary = summarize_commanders(window, names, since_days=None, min_players=None)
        rows.append(
            {
                "commander": commander_label(names),
                "commanders": list(names),
                "participation": participation,
                "decks": summary.decks,
                "players": summary.players,
                "games": summary.games,
                "win": summary.win.value,
                "draw": summary.draw.value,
                "conversion": summary.conversion.value,
                "cut_rate": summary.cut_rate,
                "share": summary.share.share,
                "coverage": summary.coverage.to_dict(),
            }
        )
    rows.sort(key=lambda row: (-(row["share"] or 0), -row["participation"], row["commander"]))
    return rows


def commander_detail(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    since_days: int | None,
    min_players: int | None,
    latest_per_pilot: bool = False,
    place_max: int | None = None,
) -> dict:
    names = commander_names(commanders)
    window = windowed(snapshot, since_days, min_players)
    field = build_field(window, names, since_days=None, min_players=None)
    entries = list(field.entries)
    unknown_ids = sum(1 for entry in entries if not entry.player_id)
    if latest_per_pilot:
        latest: dict[str, object] = {}
        undated = []
        for entry in entries:
            if not entry.player_id:
                undated.append(entry)
                continue
            current = latest.get(entry.player_id)
            if current is None or (entry.started_at or 0) >= (current.started_at or 0):
                latest[entry.player_id] = entry
        entries = list(latest.values()) + undated
    place_available = any(
        standing.place is not None
        for _, standing in commander_entries(window, names)
    )
    lists = best_lists(window, names, since_days=None, min_players=None, limit=50)
    if place_max is not None:
        if not place_available:
            lists = []
        else:
            allowed = {
                (tournament.tid, standing.player_id)
                for tournament, standing in commander_entries(window, names)
                if standing.place is not None and standing.place <= place_max and is_complete(standing)
            }
            lists = [item for item in lists if (item.tid, item.player_id) in allowed]
    card_counts: dict[str, int] = defaultdict(int)
    cut_lists = miss_lists = 0
    cut_cards: dict[str, int] = defaultdict(int)
    miss_cards: dict[str, int] = defaultdict(int)
    for entry in entries:
        cards = {name for name in entry.cards if name not in BASIC_LANDS}
        for name in cards:
            card_counts[name] += 1
        if entry.cut is True:
            cut_lists += 1
            for name in cards:
                cut_cards[name] += 1
        elif entry.cut is False:
            miss_lists += 1
            for name in cards:
                miss_cards[name] += 1
    decks = len(entries)
    cards = []
    for name, count in sorted(card_counts.items(), key=lambda item: (-item[1], item[0])):
        rate = count / decks if decks else None
        cards.append(
            {
                "name": name,
                "decks": count,
                "play_rate": rate,
                "band": band_for(rate),
                "cut_lift": cut_lift(cut_cards[name], cut_lists, miss_cards[name], miss_lists),
            }
        )
    grouped = field_builds(field) if field.entries else ()
    return {
        "commander": commander_label(names),
        "decks": decks,
        "unknown_ids": unknown_ids,
        "latest_per_pilot": latest_per_pilot,
        "place_available": place_available,
        "place_max": place_max,
        "cards": cards,
        "builds": [
            {
                "label": build.label,
                "decks": build.decks,
                "share": build.share_of_field,
                "defining_cards": list(build.defining_cards),
            }
            for build in grouped
        ],
        "lists": [item.to_dict() for item in lists[:10]],
        "bands": {"staple": "75%+", "flex": "30–<75%", "fringe": "<30%", "cluster_staple_exclusion": "60%"},
    }


def page(rows: list[dict], offset: int, limit: int = PAGE_SIZE) -> dict:
    return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset : offset + limit]}
