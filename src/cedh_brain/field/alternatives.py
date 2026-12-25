"""Mutually exclusive package swaps within one build. Associations, never summed card ratings."""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from cedh_brain.cards.resolve import resolve_deck
from cedh_brain.cards.store import CardStore
from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.deckstats.tags import tag_card
from cedh_brain.field.draft import _complete_rows, _count, _deck_from_counts, _jaccard, build_draft
from cedh_brain.field.estimates import difference
from cedh_brain.field.field import BASIC_LANDS, build_field, windowed
from cedh_brain.snapshot import Snapshot

MIN_PLAYERS = 5
CORE_SIMILARITY = 0.4


def _latest(rows: list[dict]) -> list[dict]:
    latest: dict[str, dict] = {}
    unknown = []
    for row in rows:
        key = row["player_id"]
        if not key:
            unknown.append(row)
            continue
        current = latest.get(key)
        if current is None or row["started_at"] >= current["started_at"]:
            latest[key] = row
    return list(latest.values()) + unknown


def _players(rows: list[dict]) -> set[str]:
    return {row["player_id"] or f"{row['tid']}:{row['player']}" for row in rows}


def _win_items(rows: list[dict]) -> list[tuple[str, float, float]]:
    items = []
    for row in rows:
        if row.get("wins") is None or row["wins"] < 0:
            continue
        games = (row["wins"] or 0) + (row.get("draws") or 0) + (row.get("losses") or 0)
        if games <= 0:
            continue
        cluster = row["player_id"] or f"{row['tid']}:{row['player']}"
        items.append((cluster, float(row["wins"]), float(games)))
    return items


def _shrink(raw: float | None, se: float | None, peers: list[float]) -> dict:
    if raw is None or se is None or se <= 0:
        return {"raw": raw, "shrunk": None, "reason": "n/a (no clustered win difference)", "basis": "estimate"}
    if len(peers) < 3:
        return {
            "raw": raw,
            "shrunk": raw,
            "factor": 1.0,
            "reason": "n/a (fewer than 3 comparisons to shrink toward)",
            "basis": "estimate",
        }
    mean = sum(peers) / len(peers)
    factor = 1 / (1 + se * se)
    shrunk = mean + factor * (raw - mean)
    return {"raw": raw, "shrunk": shrunk, "factor": factor, "reason": None, "basis": "estimate"}


def _roles(cards: dict[str, int], commanders: tuple[str, ...], store: CardStore | None) -> dict:
    if store is None:
        return {"roles": None, "lands": None, "reason": "n/a (card data unavailable)"}
    deck = _deck_from_counts(commanders, cards)
    resolved = resolve_deck(deck, store)
    roles: dict[str, int] = defaultdict(int)
    lands = 0
    for card in resolved.cards:
        if card.data is None:
            continue
        if card.data.is_land or card.data.back_is_land:
            lands += card.entry.quantity
        for tag in tag_card(card.data):
            roles[tag.category] += card.entry.quantity
    return {"roles": dict(roles), "lands": lands, "unresolved": list(resolved.missing), "reason": None, "basis": "exact"}


def _swap(cards: dict[str, int], remove: Iterable[str], add: Iterable[str], commanders: tuple[str, ...]) -> dict[str, int] | None:
    next_cards = dict(cards)
    for name in remove:
        next_cards.pop(name, None)
    for name in add:
        next_cards[name] = max(1, next_cards.get(name, 0))
    basics = [name for name in next_cards if name in BASIC_LANDS] or ["Forest"]
    while _count(next_cards, commanders) > 100:
        drop = next((name for name in basics if next_cards.get(name, 0) > 0), None)
        if drop is None:
            flex = [name for name in next_cards if name not in BASIC_LANDS and name not in add]
            if not flex:
                return None
            next_cards.pop(flex[0])
        else:
            next_cards[drop] -= 1
            if next_cards[drop] <= 0:
                next_cards.pop(drop)
    while _count(next_cards, commanders) < 100:
        next_cards[basics[0]] = next_cards.get(basics[0], 0) + 1
    return next_cards if _count(next_cards, commanders) == 100 else None


def package_alternatives(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    since_days: int | None,
    min_players: int | None,
    build_label: str | None = None,
    store: CardStore | None = None,
) -> dict:
    names = tuple(sorted(commander_names(commanders)))
    draft = build_draft(snapshot, names, since_days=since_days, min_players=min_players, build_label=build_label, store=store)
    if draft["abstain"]:
        return {
            "commander": commander_label(names),
            "abstain": True,
            "reason": draft["reason"],
            "proposals": [],
            "basis": "counted",
        }
    window = windowed(snapshot, since_days, min_players)
    rows = _complete_rows(window, names)
    field = build_field(window, names, since_days=None, min_players=None)
    counts: dict[str, int] = {}
    for row in rows:
        for name in row["names"]:
            counts[name] = counts.get(name, 0) + 1
    split = [
        name
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        if rows and 0.2 <= count / len(rows) <= 0.8
    ]
    defining = list(dict.fromkeys([*(draft.get("win_lines") or []), *split]))[:10]
    draft_cards = {card["name"]: card["quantity"] for card in draft["deck"]["cards"]}
    draft_names = frozenset(draft_cards) - BASIC_LANDS
    proposals = []
    raws = []
    candidates = []
    for i, first in enumerate(defining):
        for second in defining[i + 1 :]:
            left = [row for row in rows if first in row["cards"] and second not in row["cards"]]
            right = [row for row in rows if second in row["cards"] and first not in row["cards"]]
            if not left or not right:
                continue
            similar_left = [row for row in left if _jaccard(row["names"] - {first, second}, draft_names - {first, second}) >= CORE_SIMILARITY]
            similar_right = [row for row in right if _jaccard(row["names"] - {first, second}, draft_names - {first, second}) >= CORE_SIMILARITY]
            candidates.append((first, second, similar_left or left, similar_right or right))
    for first, second, left, right in candidates:
        left_players, right_players = _players(left), _players(right)
        if len(left_players) < MIN_PLAYERS or len(right_players) < MIN_PLAYERS:
            proposals.append(
                {
                    "remove": [first],
                    "add": [second],
                    "supported": False,
                    "reason": f"n/a (needs at least {MIN_PLAYERS} players on each side)",
                    "left_players": len(left_players),
                    "right_players": len(right_players),
                }
            )
            continue
        delta = difference(_win_items(left), _win_items(right))
        if delta.delta is not None:
            raws.append(delta.delta)
        latest_delta = difference(_win_items(_latest(left)), _win_items(_latest(right)))
        reversal = (
            delta.delta is not None
            and latest_delta.delta is not None
            and delta.delta != 0
            and latest_delta.delta != 0
            and (delta.delta > 0) != (latest_delta.delta > 0)
        )
        swapped = _swap(draft_cards, [first], [second], names)
        proposals.append(
            {
                "remove": [first],
                "add": [second],
                "supported": swapped is not None,
                "reason": None if swapped is not None else "n/a (swap cannot stay at 100)",
                "left": {"card": first, "lists": len(left), "players": len(left_players)},
                "right": {"card": second, "lists": len(right), "players": len(right_players)},
                "pilot_overlap": len(left_players & right_players),
                "win_difference": {
                    "raw": delta.delta,
                    "se": delta.se,
                    "sample": f"{len(left)} vs {len(right)} lists",
                    "basis": "estimate",
                    "reading": "matching package versus the exclusive alternative, not a summed card rating",
                },
                "latest_per_pilot": {
                    "raw": latest_delta.delta,
                    "sign_reversal": reversal,
                    "basis": "estimate",
                },
                "mana_roles": {
                    "before": _roles(draft_cards, names, store),
                    "after": None if swapped is None else _roles(swapped, names, store),
                },
                "preview": None
                if swapped is None
                else {
                    "commanders": [{"name": name, "quantity": 1, "board": "commander"} for name in names],
                    "cards": [{"name": name, "quantity": quantity, "board": "main"} for name, quantity in sorted(swapped.items())],
                },
                "revert": draft["deck"],
                "unit": "one swap bundle",
            }
        )
    supported = [item for item in proposals if item.get("supported")]
    for item in supported:
        item["win_difference"].update(_shrink(item["win_difference"]["raw"], item["win_difference"]["se"], raws))
    chosen = supported[:3] or proposals[:3]
    return {
        "commander": commander_label(names),
        "abstain": False,
        "reason": None if chosen else "n/a (no mutually exclusive packages in this build)",
        "build": draft["build"],
        "draft": draft["deck"],
        "proposals": chosen,
        "field_decks": len(field),
        "basis": "counted",
        "note": "Each proposal is one exclusive swap. Card differences are not added into a promised gain. Preview and revert stay one unit and do not save.",
    }
