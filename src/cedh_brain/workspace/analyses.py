"""The analyses behind the API's JSON endpoints: every figure comes from an existing report object.

Each payload is the report's own ``to_dict()`` plus a provenance block (snapshot, window, filters, credits,
field sizes, deck identity), so the page's top bar is filled from the response and never recomputed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from cedh_brain.cards.store import CardData, CardDataError, CardStore
from cedh_brain.commanders import commander_label, commander_names, commander_set
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.deckstats.playable import playable_sources
from cedh_brain.deckstats.report import deck_report_of
from cedh_brain.field.deck_combos import deck_combos, deck_combos_dict, load_deck_combos
from cedh_brain.field.deck_compare import compare_decks, resolve_deck
from cedh_brain.field.field import build_field, normalise_cards, windowed
from cedh_brain.field.package_report import package_report
from cedh_brain.field.presentation import COMBO_CREDIT, TOP_DECK_CREDIT, day_text
from cedh_brain.field.results import best_lists
from cedh_brain.field.ratings import card_stats
from cedh_brain.field.rating_report import NO_RATINGS, rating_report_of, rating_row_dict
from cedh_brain.charts.data import composition_curve, composition_type_bars, ratings_forest
from cedh_brain.field.alternatives import package_alternatives
from cedh_brain.field.replay import field_replay
from cedh_brain.field.draft import build_draft
from cedh_brain.field.meta import commander_detail, commander_index, page as meta_page
from cedh_brain.field.summary import summarize_commanders
from cedh_brain.field.threat import MAX_COMMANDERS, threat_analysis
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.page import gap_with_samples
from cedh_brain.snapshot import Snapshot
from cedh_brain.workspace.errors import bad_input, data_source_failed, not_found, unloadable
from cedh_brain.workspace.refs import Filters

SMALL_SAMPLE = NO_RATINGS  # below this many decks in a field, every rate is an estimate on a small sample


def provenance(
    snapshot: Snapshot,
    filters: Filters,
    subject: dict[str, Any],
    *,
    credits: list[str] | tuple[str, ...],
    field_decks: dict[str, int | None],
    deck: dict[str, Any] | None = None,
    problems: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Where the numbers came from: the snapshot, its span, the window, the filters and the field sizes."""
    span = snapshot.span()
    used = windowed(snapshot, filters.since_days, filters.min_players)
    window = used.span()
    return {
        "subject": subject,
        "filters": filters.to_dict(),
        "snapshot": {
            "file": Path(snapshot.path).name,
            "tournaments": len(snapshot.tournaments()),
            "span": {"start": day_text(span[0] if span else None), "end": day_text(span[1] if span else None)},
            "mtime": snapshot_mtime(Path(snapshot.path)),
            "revision": snapshot_revision(Path(snapshot.path)),
            "credit": snapshot.credit,
            "import_time": None,
            "import_time_reason": "import time unknown",
        },
        "window": {
            "start": day_text(window[0] if window else None),
            "end": day_text(window[1] if window else None),
            "tournaments": len(used.tournaments()),
        },
        "credits": list(credits),
        "fields": [{"commander": label, "decks": decks} for label, decks in field_decks.items()],
        "small_sample": any(decks is not None and decks < SMALL_SAMPLE for decks in field_decks.values()),
        "deck": deck,
        "problems": problems or [],
    }


def snapshot_mtime(path: Path) -> float | None:
    """The snapshot file's last change, so a refreshed snapshot can invalidate cached results."""
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def snapshot_revision(path: Path) -> str:
    """A digest of every file the snapshot reads: the main file, day files and the cut overlay.

    File modification time is part of the digest so a replacement is noticed; it is not a freshness claim.
    """
    import hashlib

    from cedh_brain.config import tournament_bundle

    files = tournament_bundle(path) if path.suffix == ".duckdb" else [path]
    parts = []
    for file in files:
        try:
            stat = file.stat()
            parts.append(f"{file.name}:{stat.st_mtime}:{stat.st_size}")
        except OSError:
            parts.append(f"{file.name}:missing")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def card_dict(data: CardData | None, name: str) -> dict[str, Any]:
    """One card's details as plain data; an unknown name stays unknown with its reason."""
    if data is None:
        return {"name": name, "found": False, "reason": "no card of that name is in the local card cache"}
    return {
        "name": data.name,
        "found": True,
        "mana_cost": data.mana_cost,
        "cmc": data.cmc,
        "type_line": data.type_line,
        "oracle_text": data.oracle_text,
        "color_identity": list(data.color_identity),
        "legalities": dict(data.legalities),
        "image_uri": data.image_uri,
        "scryfall_uri": data.scryfall_uri,
        "produced_mana": list(data.produced_mana),
    }


def ratings_payload(
    deck: Deck,
    origin: dict[str, Any],
    snapshot: Snapshot,
    store: CardStore,
    combo_cache: Path,
    fetch: Callable,
    filters: Filters,
) -> dict[str, Any]:
    """The rating report with its provenance; a Spellbook failure stays a problem note, not an error."""
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    label = commander_label(entry.name for entry in deck.commanders)
    try:
        report = rating_report_of(
            deck,
            snapshot,
            store,
            combo_cache,
            fetch,
            since_days=filters.since_days,
            min_players=filters.min_players,
        )
    except ImportFailed as error:
        raise unloadable(str(error)) from error
    except CardDataError as error:
        raise data_source_failed(str(error)) from error
    data = report.to_dict()
    charts = [ratings_forest(data["ratings"])]
    if data.get("composition") and data["composition"].get("rows"):
        charts += [composition_curve(data["composition"]), composition_type_bars(data["composition"])]
    data["charts"] = charts
    problems: list[dict[str, str]] = []
    unavailable = (data.get("associations") or {}).get("combos_unavailable")
    if unavailable:
        problems.append({"part": "combos against the field", "detail": str(unavailable)})
    own = data.get("deck_combos") or {}
    if own.get("reason"):
        problems.append({"part": "the deck's own combos", "detail": str(own["reason"])})
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"deck": label},
            credits=data.get("credits", (TOP_DECK_CREDIT,)),
            field_decks={label: len(report.field)},
            deck={**origin, "commander": label},
            problems=problems,
        ),
        **data,
    }


def stats_payload(
    deck: Deck,
    origin: dict[str, Any],
    snapshot: Snapshot,
    store: CardStore,
    combo_cache: Path,
    fetch: Callable,
    filters: Filters,
) -> dict[str, Any]:
    """The deck report (composition, mana, hands, profile, tags) plus each card's type for grouping."""
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    label = commander_label(entry.name for entry in deck.commanders)
    try:
        report = deck_report_of(deck, store, combo_cache, fetch)
    except CardDataError as error:
        raise data_source_failed(str(error)) from error
    field = build_field(
        snapshot, commander_names(entry.name for entry in deck.commanders), since_days=filters.since_days, min_players=filters.min_players
    )
    problems = [{"part": "the deck's own combos", "detail": report.combos_unavailable}] if report.combos_unavailable else []
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"deck": label},
            credits=report.credits,
            field_decks={label: len(field)},
            deck={**origin, "commander": label},
            problems=problems,
        ),
        **report.to_dict(),
        "cards": [_card_row(resolved) for resolved in (*report.resolved.commanders, *report.resolved.cards)],
        "playable": playable_sources(report.resolved),
    }


def _card_row(resolved: Any) -> dict[str, Any]:
    entry, data = resolved.entry, resolved.data
    return {
        "name": entry.name,
        "board": entry.board,
        "quantity": entry.quantity,
        "found": data is not None,
        "type_line": None if data is None else data.type_line,
        "mana_cost": None if data is None else data.mana_cost,
    }


def deck_combos_payload(
    deck: Deck,
    origin: dict[str, Any],
    snapshot: Snapshot,
    combo_cache: Path,
    fetch: Callable,
    filters: Filters,
) -> dict[str, Any]:
    """The deck's combos against its field; the response is only this part, so a failure is an error."""
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    label = commander_label(entry.name for entry in deck.commanders)
    commanders = commander_names(entry.name for entry in deck.commanders)
    field = build_field(snapshot, commanders, since_days=filters.since_days, min_players=filters.min_players)
    report, reason = load_deck_combos(deck, combo_cache, fetch, refresh=False)
    if report is None:
        raise data_source_failed(f"the deck's combos are unavailable: {reason}")
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"deck": label},
            credits=(snapshot.credit, COMBO_CREDIT),
            field_decks={label: len(field)},
            deck={**origin, "commander": label},
        ),
        "combos": deck_combos_dict(deck_combos(field, deck, report)),
    }


def package_payload(
    snapshot: Snapshot,
    filters: Filters,
    *,
    commanders: tuple[str, ...] | None,
    deck: Deck | None,
    include: tuple[str, ...],
    exclude: tuple[str, ...],
    any_: tuple[str, ...],
) -> dict[str, Any]:
    """The package report of a commander set; without a card list, the deck's main-deck cards are the include list."""
    if commanders is None:
        if deck is None:
            raise bad_input("package analysis needs commanders or a deck")
        commanders = deck_commanders(deck)
    label = commander_label(commanders)
    include, from_deck = _include_list(deck, include, exclude)
    try:
        report = package_report(
            snapshot,
            commanders,
            include=include,
            exclude=exclude,
            any_=any_,
            since_days=filters.since_days,
            min_players=filters.min_players,
            from_deck=from_deck,
        )
    except ValueError as error:
        raise bad_input(str(error)) from error
    data = report.to_dict()
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"commander": label},
            credits=data.get("credits", (TOP_DECK_CREDIT,)),
            field_decks={label: (data.get("package") or {}).get("field_decks")},
            deck=None if deck is None else {"kind": "given deck"},
        ),
        **data,
    }


def _include_list(deck: Deck | None, include: tuple[str, ...], exclude: tuple[str, ...]) -> tuple[tuple[str, ...], bool]:
    """The cards to include: the ones named, or, when no card is named at all, the deck's non-basic main-deck cards."""
    if include or exclude:
        return include, False
    if deck is None:
        raise bad_input("name at least one include or exclude card, or give a deck")
    cards = sorted(normalise_cards((entry.name for entry in deck.cards), deck_commanders(deck)))
    if not cards:
        raise bad_input("the deck has no main-deck non-basic cards to use as the include list")
    return tuple(cards), True


def threat_payload(
    snapshot: Snapshot,
    combo_cache: Path,
    fetch: Callable,
    filters: Filters,
    labels: tuple[str, ...],
) -> dict[str, Any]:
    """The pod's threats; each commander is read in its own field over the same window."""
    try:
        sets = tuple(commander_set(label) for label in labels)
        report = threat_analysis(
            snapshot,
            labels,
            cache_dir=combo_cache,
            fetch=fetch,
            since_days=filters.since_days,
            min_players=filters.min_players,
        )
    except ValueError as error:
        raise bad_input(str(error)) from error
    data = report.to_dict()
    sizes: dict[str, int | None] = {}
    for label, names in zip(data["commanders"], sets):
        sizes[label] = len(build_field(snapshot, names, since_days=filters.since_days, min_players=filters.min_players))
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"commanders": list(data["commanders"])},
            credits=data.get("credits", (TOP_DECK_CREDIT,)),
            field_decks=sizes,
        ),
        **data,
    }


def summary_payload(
    deck: Deck,
    origin: dict[str, Any],
    snapshot: Snapshot,
    store: CardStore,
    filters: Filters,
) -> dict[str, Any]:
    """The dashboard's figures: the commander set's field summary and the deck read as a package against its field.

    The deltas are the package comparison of the deck's non-basic main-deck cards (matching decks versus the rest);
    a package report already states every label and sample, so nothing is recomputed here.
    """
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    commanders = deck_commanders(deck)
    label = commander_label(commanders)
    summary = summarize_commanders(
        snapshot, commanders, since_days=filters.since_days, min_players=filters.min_players
    )
    include, from_deck = _include_list(deck, (), ())
    try:
        report = package_report(
            snapshot,
            commanders,
            include=include,
            exclude=(),
            any_=(),
            since_days=filters.since_days,
            min_players=filters.min_players,
            from_deck=from_deck,
        )
    except ValueError as error:
        raise bad_input(str(error)) from error
    package = report.to_dict()
    versus = package.get("matching_versus_rest") or {}
    cards = store.get_many(commanders)
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"deck": label},
            credits=package.get("credits", (TOP_DECK_CREDIT,)),
            field_decks={label: summary.decks},
            deck=origin,
        ),
        "commander": summary.to_dict(),
        "deck": {
            "include_count": len(include),
            "field_decks": summary.decks,
            "matching_decks": (package.get("package") or {}).get("matching_decks"),
            "evidence": (package.get("package") or {}).get("evidence"),
            "win_rate": versus.get("win_rate"),
            "conversion_score": versus.get("conversion_score"),
            "reading": versus.get("reading"),
        },
        "commander_cards": [card_dict(cards.get(name), name) for name in commanders],
        "best_lists": [item.to_dict() for item in best_lists(
            snapshot, commanders, since_days=filters.since_days, min_players=filters.min_players
        )],
        "selection_gap": gap_with_samples(windowed(snapshot, filters.since_days, filters.min_players)),
    }


def entry_deck(snapshot: Snapshot, tid: str, player_id: str) -> Deck:
    """One tournament standing's deck, with the quantities and basics the list itself holds."""
    for tournament in snapshot.tournaments():
        if tournament.tid != tid:
            continue
        for standing in tournament.standings:
            if standing.player_id == player_id:
                return Deck(
                    tuple(CardEntry(name, 1, "commander") for name in standing.commanders),
                    tuple(CardEntry(name, count, "main") for name, _, count in standing.cards or ()),
                )
    raise not_found("tournament entry", f"{tid}/{player_id}")

def compare_payload(
    first: Deck,
    second: Deck,
    snapshot: Snapshot,
    store: CardStore,
    combo_cache: Path,
    fetch: Callable,
    filters: Filters,
) -> dict[str, Any]:
    """Two resolved decks side by side, against their own fields."""
    try:
        report = compare_decks(
            resolve_deck(first, store),
            resolve_deck(second, store),
            snapshot=snapshot,
            combo_cache=combo_cache,
            fetch=fetch,
            since_days=filters.since_days,
            min_players=filters.min_players,
        )
    except CardDataError as error:
        raise data_source_failed(str(error)) from error
    data = report.to_dict()
    sizes = {side["label"]: side["field_decks"] for side in (data["first"], data["second"])}
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"decks": [data["first"]["label"], data["second"]["label"]]},
            credits=data.get("credits", (TOP_DECK_CREDIT,)),
            field_decks=sizes,
            deck=None,
        ),
        **data,
    }


def card_payload(
    deck: Deck,
    name: str,
    snapshot: Snapshot,
    store: CardStore,
    filters: Filters,
) -> dict[str, Any]:
    """One card's Oracle text and its rating row in the deck's field; unknowns stay unknown with a reason."""
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    label = commander_label(entry.name for entry in deck.commanders)
    commanders = commander_names(entry.name for entry in deck.commanders)
    field = build_field(snapshot, commanders, since_days=filters.since_days, min_players=filters.min_players)
    stat = card_stats(field, [name]).get(name) if field else None
    try:
        found = store.get_many([name]).get(name)
    except CardDataError as error:
        raise data_source_failed(str(error)) from error
    return {
        "provenance": provenance(
            snapshot,
            filters,
            {"card": name, "deck": label},
            credits=(snapshot.credit, "Card data from Scryfall"),
            field_decks={label: len(field)},
            deck=None,
        ),
        "card": card_dict(found, name),
        "usage": rating_row_dict(stat) if stat is not None else None,
        "usage_reason": (
            None if stat is not None
            else "no field decks for this commander in the window" if not field
            else "the commanders have no card row in their own field"
        ),
    }


def deck_commanders(deck: Deck) -> tuple[str, ...]:
    if not deck.commanders:
        raise unloadable("the deck names no commander")
    return tuple(commander_names(entry.name for entry in deck.commanders))


def pod_labels(query: dict[str, str]) -> tuple[str, ...]:
    """The pod: one `commanders` parameter value holding 1 to 4 labels separated by |."""
    raw = query.get("commanders", "")
    labels = tuple(label.strip() for label in raw.split("|") if label.strip())
    if not labels:
        raise bad_input("commanders is required: 1 to 4 labels separated by |")
    if len(labels) > MAX_COMMANDERS:
        raise bad_input(f"at most {MAX_COMMANDERS} commanders in a pod, not {len(labels)}")
    return labels


def card_name(query: dict[str, str]) -> str:
    name = (query.get("name") or "").strip()
    if not name:
        raise bad_input("name is required: the card to show")
    return name


def meta_index_payload(snapshot: Snapshot, filters: Filters, *, query: str, offset: int, sort: str) -> dict[str, Any]:
    rows = commander_index(snapshot, since_days=filters.since_days, min_players=filters.min_players)
    needle = query.strip().casefold()
    if needle:
        rows = [row for row in rows if needle in row["commander"].casefold()]
    keys = {
        "share": lambda row: (-(row["share"] or 0), row["commander"]),
        "decks": lambda row: (-row["decks"], row["commander"]),
        "win": lambda row: (-(row["win"] or -1), row["commander"]),
        "conversion": lambda row: (-(row["conversion"] or -1), row["commander"]),
        "name": lambda row: row["commander"],
    }
    rows = sorted(rows, key=keys.get(sort, keys["share"]))
    return {
        "provenance": provenance(
            snapshot, filters, {"meta": query or "all commanders"},
            credits=(snapshot.credit,), field_decks={},
        ),
        **meta_page(rows, offset),
        "sort": sort,
        "query": query,
    }


def meta_commander_payload(
    snapshot: Snapshot,
    filters: Filters,
    commanders: tuple[str, ...],
    *,
    latest_per_pilot: bool,
    place_max: int | None,
) -> dict[str, Any]:
    detail = commander_detail(
        snapshot,
        commanders,
        since_days=filters.since_days,
        min_players=filters.min_players,
        latest_per_pilot=latest_per_pilot,
        place_max=place_max,
    )
    return {
        "provenance": provenance(
            snapshot, filters, {"commander": detail["commander"]},
            credits=(snapshot.credit,), field_decks={detail["commander"]: detail["decks"]},
        ),
        **detail,
    }


def draft_payload(
    snapshot: Snapshot,
    filters: Filters,
    commanders: tuple[str, ...],
    *,
    build_label: str | None,
    locked: tuple[str, ...],
    role_floors: dict[str, int] | None,
    store: CardStore | None,
) -> dict[str, Any]:
    report = build_draft(
        snapshot,
        commanders,
        since_days=filters.since_days,
        min_players=filters.min_players,
        build_label=build_label,
        locked=locked,
        role_floors=role_floors,
        store=store,
    )
    return {
        "provenance": provenance(
            snapshot, filters, {"commander": report["commander"], "draft": report.get("build")},
            credits=(snapshot.credit,), field_decks={report["commander"]: None},
        ),
        **report,
    }


def alternatives_payload(
    snapshot: Snapshot,
    filters: Filters,
    commanders: tuple[str, ...],
    *,
    build_label: str | None,
    store: CardStore | None,
) -> dict[str, Any]:
    report = package_alternatives(
        snapshot, commanders, since_days=filters.since_days, min_players=filters.min_players,
        build_label=build_label, store=store,
    )
    return {
        "provenance": provenance(
            snapshot, filters, {"commander": report["commander"], "alternatives": report.get("build")},
            credits=(snapshot.credit,), field_decks={report["commander"]: report.get("field_decks")},
        ),
        **report,
    }


def replay_payload(
    snapshot: Snapshot,
    filters: Filters,
    commanders: tuple[str, ...],
    *,
    cutoff: int | None,
    pod: tuple[str, ...],
    store: CardStore | None,
    revision: str | None,
) -> dict[str, Any]:
    report = field_replay(
        snapshot, commanders, cutoff=cutoff, pod=pod, store=store, revision=revision,
    )
    return {
        "provenance": provenance(
            snapshot, filters, {"commander": report.get("commander"), "replay": True},
            credits=(snapshot.credit,), field_decks={},
        ),
        **report,
    }


def dumps(data: Any) -> bytes:
    return json.dumps(data).encode()
