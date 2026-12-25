"""Build-specific 100-card draft from an observed representative list."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable

from cedh_brain.cards.resolve import resolve_deck
from cedh_brain.cards.store import CardStore
from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.deckstats.tags import tag_card
from cedh_brain.field.associations import builds, staple_cards
from cedh_brain.field.field import BASIC_LANDS, build_field, windowed
from cedh_brain.fieldstats import commander_entries
from cedh_brain.snapshot import Snapshot, front_face, is_complete

CORE_FROM = 0.75
TARGET = 100


def _complete_rows(snapshot: Snapshot, commanders: Iterable[str]) -> list[dict]:
    wanted = commander_names(commanders)
    rows = []
    for tournament, standing in commander_entries(snapshot, wanted):
        if not is_complete(standing):
            continue
        counts: dict[str, int] = {}
        for name, _, count in standing.cards or ():
            front = front_face(name)
            counts[front] = counts.get(front, 0) + count
        rows.append(
            {
                "tid": tournament.tid,
                "player_id": standing.player_id,
                "player": standing.player,
                "tournament": tournament.name,
                "started_at": tournament.started_at or 0,
                "size": len(tournament.standings),
                "wins": standing.wins if standing.wins is not None else -1,
                "draws": standing.draws,
                "losses": standing.losses,
                "commanders": tuple(sorted(wanted)),
                "cards": counts,
                "names": frozenset(counts) - BASIC_LANDS - wanted,
            }
        )
    return rows


def _deck_from_counts(commanders: tuple[str, ...], cards: dict[str, int]) -> Deck:
    return Deck(
        tuple(CardEntry(name, 1, "commander") for name in commanders),
        tuple(CardEntry(name, quantity, "main") for name, quantity in sorted(cards.items()) if quantity > 0),
    )


def _count(cards: dict[str, int], commanders: tuple[str, ...]) -> int:
    return sum(cards.values()) + len(commanders)


def _inclusion(rows: list[dict], name: str) -> tuple[int, int]:
    decks = sum(1 for row in rows if name in row["cards"] or name in row["commanders"])
    players = len({row["player_id"] or f"{row['tid']}:{row['player']}" for row in rows if name in row["cards"] or name in row["commanders"]})
    return decks, players


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left and not right:
        return 1.0
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _packages(rows: list[dict], defining: tuple[str, ...]) -> list[frozenset[str]]:
    packages = []
    wanted = [name for name in defining if name]
    for i, first in enumerate(wanted):
        for second in wanted[i + 1 :]:
            pair = frozenset((first, second))
            if any(pair <= row["names"] for row in rows):
                packages.append(pair)
    return packages


def _coverage(rows: list[dict], draft_names: frozenset[str], packages: list[frozenset[str]]) -> dict:
    if not rows:
        return {"value": None, "reason": "n/a (no held-out lists)", "lists": 0, "basis": "counted"}
    intact = 0
    possible = 0
    overlap = 0.0
    for row in rows:
        overlap += _jaccard(row["names"], draft_names)
        for package in packages:
            if package <= row["names"]:
                possible += 1
                if package <= draft_names:
                    intact += 1
    return {
        "jaccard": overlap / len(rows),
        "intact_packages": None if possible == 0 else intact / possible,
        "held_out_lists": len(rows),
        "packages": possible,
        "basis": "counted",
        "reason": None if possible else "n/a (no held-out package in these lists)",
    }


def _popularity_list(rows: list[dict], commanders: tuple[str, ...]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    basics: Counter[str] = Counter()
    for row in rows:
        for name, quantity in row["cards"].items():
            if name in BASIC_LANDS:
                basics[name] += quantity
            elif name not in commanders:
                counts[name] += 1
    chosen: dict[str, int] = {}
    for name, _ in counts.most_common():
        if _count(chosen, commanders) >= TARGET:
            break
        chosen[name] = 1
    basic_names = [name for name, _ in basics.most_common()] or ["Forest"]
    index = 0
    while _count(chosen, commanders) < TARGET:
        name = basic_names[index % len(basic_names)]
        chosen[name] = chosen.get(name, 0) + 1
        index += 1
    return chosen


def _role_counts(deck: Deck, store: CardStore | None) -> tuple[dict[str, int], list[str]]:
    if store is None:
        return {}, ["n/a (card data unavailable for role floors)"]
    resolved = resolve_deck(deck, store)
    counts: dict[str, int] = defaultdict(int)
    missing = list(resolved.missing)
    for card in resolved.cards:
        if card.data is None:
            continue
        for tag in tag_card(card.data):
            counts[tag.category] += card.entry.quantity
    return dict(counts), missing


def build_draft(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    since_days: int | None,
    min_players: int | None,
    build_label: str | None = None,
    locked: tuple[str, ...] = (),
    role_floors: dict[str, int] | None = None,
    store: CardStore | None = None,
) -> dict:
    names = tuple(sorted(commander_names(commanders)))
    window = windowed(snapshot, since_days, min_players)
    field = build_field(window, names, since_days=None, min_players=None)
    rows = _complete_rows(window, names)
    floors = role_floors or {}
    empty = {
        "commander": commander_label(names),
        "abstain": True,
        "reason": None,
        "deck": None,
        "slots": [],
        "basis": "counted",
    }
    if not rows:
        return {**empty, "reason": "n/a (no complete lists for this commander in the window)"}
    grouped = builds(field, min_size=1 if len(field) < 25 else 25) if field.entries else ()
    if not grouped:
        return {**empty, "reason": "n/a (no build could be formed)"}
    chosen = next((build for build in grouped if build.label == build_label), None) if build_label else grouped[0]
    if chosen is None:
        return {**empty, "reason": f"n/a (build {build_label} is not in this window)"}
    by_key = {(row["tid"], row["player_id"]): row for row in rows}
    staples = staple_cards(field)
    leader = frozenset(chosen.leader_cards)
    members = []
    for entry in field.entries:
        row = by_key.get((entry.tid, entry.player_id))
        if row is None:
            continue
        close = (not leader) or _jaccard(entry.cards - staples, leader) >= 0.5
        if chosen.label == "other" or close:
            members.append(row)
    if not members:
        members = rows
    representative = max(
        members,
        key=lambda row: (_jaccard(row["names"], leader) if leader else 0, row["size"], row["wins"], row["tid"], row["player_id"]),
    )
    observed = set()
    for row in rows:
        observed.update(row["cards"])
        observed.update(row["commanders"])
    invented = [name for name in locked if front_face(name) not in observed and front_face(name) not in BASIC_LANDS]
    if invented:
        return {**empty, "reason": f"n/a (locked cards were never observed: {', '.join(invented)})"}
    build_counts: Counter[str] = Counter()
    for row in members:
        for name in row["names"]:
            build_counts[name] += 1
    core = {name for name, count in build_counts.items() if members and count / len(members) >= CORE_FROM}
    core.update(chosen.defining_cards)
    win_lines = tuple(name for name in chosen.defining_cards if name in representative["cards"])
    locks = {front_face(name) for name in locked} | set(names) | core | set(win_lines)
    cards = dict(representative["cards"])
    origin = {name: "representative list" for name in cards}
    for name in locks:
        if name in names or name in BASIC_LANDS:
            continue
        if name not in cards:
            donor = next((row for row in members if name in row["cards"]), None)
            if donor is None:
                return {**empty, "reason": f"n/a (locked card {name} is missing from the build lists)"}
            cards[name] = donor["cards"][name]
            origin[name] = "observed package fill"
    # Drop unlocked flex until 100, then fill from compatible observed packages.
    def flex_rank(name: str) -> tuple:
        return (name in locks, build_counts[name], name)

    while _count(cards, names) > TARGET:
        droppable = [name for name in cards if name not in locks and name not in names]
        if not droppable:
            return {**empty, "reason": "n/a (locks and core leave more than 100 cards)"}
        name = min(droppable, key=flex_rank)
        if cards[name] > 1 and name in BASIC_LANDS:
            cards[name] -= 1
        else:
            cards.pop(name)
    package_cards = []
    for row in members:
        if core <= row["names"] or not core:
            package_cards.extend(sorted(row["names"] - set(cards)))
    for name in package_cards:
        if _count(cards, names) >= TARGET:
            break
        if name not in cards and name in observed:
            cards[name] = 1
            origin[name] = "compatible observed package"
    basics = [name for name in representative["cards"] if name in BASIC_LANDS] or ["Forest"]
    while _count(cards, names) < TARGET:
        filler = basics[0]
        if filler not in observed:
            return {**empty, "reason": "n/a (cannot fill to 100 from observed cards)"}
        cards[filler] = cards.get(filler, 0) + 1
        origin.setdefault(filler, "representative list")
    if _count(cards, names) != TARGET:
        return {**empty, "reason": "n/a (draft is not 100 cards)"}
    missing_locks = [name for name in locks if name not in names and name not in cards]
    if missing_locks:
        return {**empty, "reason": f"n/a (locks dropped: {', '.join(missing_locks)})"}
    deck = _deck_from_counts(names, cards)
    roles, unresolved = _role_counts(deck, store)
    if floors:
        if store is None:
            return {**empty, "reason": "n/a (role floors need card data)"}
        short = [f"{role} {roles.get(role, 0)}/{need}" for role, need in floors.items() if roles.get(role, 0) < need]
        if short:
            return {**empty, "reason": f"n/a (role minima unmet: {', '.join(short)})"}
    field_rows = rows
    slots = []
    for name, quantity in sorted(cards.items()):
        field_decks, players = _inclusion(field_rows, name)
        build_decks, _ = _inclusion(members, name)
        alternatives = [other for other, _ in build_counts.most_common(8) if other != name][:3]
        slots.append(
            {
                "name": name,
                "quantity": quantity,
                "origin": origin.get(name, "representative list"),
                "field_inclusion": None if not field_rows else field_decks / len(field_rows),
                "build_inclusion": None if not members else build_decks / len(members),
                "players": players,
                "alternatives": alternatives,
                "unresolved": name in unresolved,
                "locked": name in locks,
                "basis": "counted",
            }
        )
    dated = sorted(rows, key=lambda row: (row["started_at"], row["tid"]))
    cut = max(1, len(dated) // 5)
    train, held = dated[:-cut], dated[-cut:]
    packages = _packages(members, chosen.defining_cards)
    draft_names = frozenset(name for name in cards if name not in BASIC_LANDS and name not in names)
    popularity = _popularity_list(train or rows, names)
    popularity_names = frozenset(name for name in popularity if name not in BASIC_LANDS and name not in names)
    return {
        "commander": commander_label(names),
        "abstain": False,
        "reason": None,
        "build": chosen.label,
        "builds": [{"label": build.label, "decks": build.decks} for build in grouped],
        "representative": {
            "player": representative["player"],
            "tournament": representative["tournament"],
            "tid": representative["tid"],
            "player_id": representative["player_id"],
        },
        "locks": sorted(locks),
        "core": sorted(core),
        "win_lines": list(win_lines),
        "role_floors": floors,
        "roles": roles,
        "unresolved": unresolved,
        "deck": {
            "commanders": [{"name": name, "quantity": 1, "board": "commander"} for name in names],
            "cards": [{"name": name, "quantity": quantity, "board": "main"} for name, quantity in sorted(cards.items())],
        },
        "card_count": TARGET,
        "slots": slots,
        "held_out": {
            "draft": _coverage(held, draft_names, packages),
            "popularity": _coverage(held, popularity_names, packages),
            "note": "Held-out package coverage is compared with a popularity-only baseline. This is not a performance claim.",
        },
        "basis": "counted",
        "note": "The draft starts from one observed complete list of the chosen build. Every card was seen in this field. Locks are kept or the draft abstains.",
    }
