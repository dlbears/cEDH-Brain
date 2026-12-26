"""Pod threat analysis: up to four commanders, each read in its own field, with its combos and win conditions.

A commander is read as its own field (``build_field``, with the window and the minimum tournament size as everywhere),
so its combo rows are the rows of ``field_combo_stats`` for that field. The meta share is the decks of the commander over
the decks with a complete list in the same window, all commanders. A win condition is a feature a combo produces
(``Combo.produces``), counted over the decks that run a combo producing it, so a deck counts once however many of those
combos it runs. A combo is shared when the same Commander Spellbook id is played in more than one commander's field.
Everything reads "associated with", never caused by. Steps and prerequisites are printed from the Spellbook response,
and the combo link is printed as text, never fetched.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

from cedh_brain.cards.store import Fetcher
from cedh_brain.combos import Combo
from cedh_brain.commanders import commander_label, commander_set
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.field.combo_stats import (
    ComboRow,
    FieldComboStats,
    combo_row_line,
    combo_stats_lines,
    fetch_field_combo_stats,
    field_combo_stats,
    running_decks,
)
from cedh_brain.field.estimates import proportion
from cedh_brain.field.field import DEFAULT_WINDOW_DAYS, CommanderField, build_field, windowed
from cedh_brain.field.package_report import count_text, percent_or
from cedh_brain.field.presentation import TOP_DECK_CREDIT, WORDING, day_text, round_value, window_text
from cedh_brain.snapshot import Snapshot, is_complete

MAX_COMMANDERS = 4
NO_COMMANDERS = 'give 1 to 4 commanders, each a name or a partner pair as "A / B"'
EMPTY_COMMANDER = 'a commander is empty: give a name, or a partner pair as "A / B"'
NO_FIELD = "no decks of this commander with a complete list in the window"
NO_WINNING_LISTS = "none listed by the played combos"
LINK = "https://commanderspellbook.com/combo/{}"
BASIS = (
    "counted for the deck, tournament and win-condition counts and the meta shares; "
    "estimate for the win rate and conversion differences"
)
READING = (
    "Each commander is read in its own field. A win condition is associated with the combos that produce it, not "
    "caused by them; a combo shared by two commanders has the same Commander Spellbook id in both fields."
)


@dataclass(frozen=True)
class WinCondition:
    feature: str  # a feature some played combo produces
    combos: int  # played combos that produce it
    decks: int  # decks of the field running at least one of those combos


@dataclass(frozen=True)
class CommanderThreat:
    commanders: tuple[str, ...]  # the sorted front-face names of the commander set
    field_decks: int  # decks of this commander with a complete list in the window
    decks_with_list: int  # decks with a complete list in the window, all commanders
    combos: FieldComboStats  # the field's combo rows, trimmed to ``top``
    win_conditions: tuple[WinCondition, ...]  # most decks first, then most combos, then name

    @property
    def meta_share(self) -> float | None:
        return proportion(self.field_decks, self.decks_with_list)


@dataclass(frozen=True)
class SharedCombo:
    combo: Combo
    by_commander: tuple[tuple[tuple[str, ...], ComboRow], ...]  # (commander set, its row), in the order asked


@dataclass(frozen=True)
class ThreatReport:
    threats: tuple[CommanderThreat, ...]
    shared: tuple[SharedCombo, ...]
    span: tuple[int, int] | None  # the unix seconds of the first and newest tournament in the window
    tournaments: int  # tournaments in the window
    since_days: int | None
    min_players: int | None
    top: int | None
    source_credit: str = TOP_DECK_CREDIT

    @property
    def credits(self) -> tuple[str, ...]:
        return (self.source_credit,)

    def sections(self) -> list[tuple[str, str, list[str]]]:
        sections = [("Filter", "exact", self._filter_lines())]
        for number, threat in enumerate(self.threats, 1):
            title = f"Commander {number}: {commander_label(threat.commanders)}"
            sections.append((title, "counted", _threat_lines(threat)))
        sections.append(("Shared combos", "counted", self._shared_lines()))
        return sections

    def to_dict(self) -> dict:
        start, end = self.span if self.span else (None, None)
        return {
            "commanders": [commander_label(threat.commanders) for threat in self.threats],
            "window": {"start": day_text(start), "end": day_text(end)},
            "tournaments": self.tournaments,
            "filter": {
                "since_days": self.since_days,
                "all_time": self.since_days is None,
                "min_players": self.min_players,
                "top": self.top,
            },
            "threats": [_threat_dict(threat) for threat in self.threats],
            "shared": [_shared_dict(item) for item in self.shared],
            "credits": list(self.credits),
            "reading": READING,
            "basis": BASIS,
            "wording": WORDING,
        }

    def _filter_lines(self) -> list[str]:
        lines = [
            f"commanders: {len(self.threats)}, each read in its own field",
            window_text(self.span, self.since_days),
            f"tournaments in the window: {self.tournaments} (counted)",
            "tournaments: any size (exact)" if self.min_players is None else f"tournaments: at least {self.min_players} players (exact)",
        ]
        if self.top is None:
            lines.append("rows: every played combo of each commander (counted)")
        else:
            lines.append(f"rows: top {self.top} played combos of each commander (counted)")
        return lines + [f"wording: {WORDING}.", f"reading: {READING}", f"basis: {BASIS}"]

    def _shared_lines(self) -> list[str]:
        if not self.shared:
            return ["combos shared by two or more commanders of the pod: none (counted)"]
        lines = [f"combos shared by two or more commanders of the pod: {len(self.shared)} (counted)"]
        for item in self.shared:
            plays = "; ".join(_play_text(names, row) for names, row in item.by_commander)
            lines.append(f"  {' + '.join(item.combo.cards)} [{item.combo.id}] ({LINK.format(item.combo.id)}): {plays}")
        return lines


def spellbook_url(combo_id: str) -> str:
    return LINK.format(combo_id)


def pod_sets(labels: Iterable[str]) -> tuple[frozenset[str], ...]:
    """The commander sets of ``labels``, in order; a pod has 1 to ``MAX_COMMANDERS`` distinct commanders."""
    labels = tuple(labels)
    if not labels:
        raise ValueError(NO_COMMANDERS)
    if len(labels) > MAX_COMMANDERS:
        raise ValueError(f"at most {MAX_COMMANDERS} commanders in a pod, not {len(labels)}")
    sets = tuple(commander_set(label) for label in labels)
    if any(not names for names in sets):
        raise ValueError(EMPTY_COMMANDER)
    seen: set[frozenset[str]] = set()
    for names in sets:
        if names in seen:
            raise ValueError(f"commander given twice: {commander_label(names)}")
        seen.add(names)
    return sets


def threat_analysis(
    snapshot: Snapshot,
    labels: Iterable[str],
    *,
    cache_dir: Path,
    fetch: Fetcher = default_fetch,
    refresh: bool = False,
    since_days: int | None = DEFAULT_WINDOW_DAYS,
    min_players: int | None = None,
    top: int | None = None,
) -> ThreatReport:
    """The threats of a pod of commanders (labels such as "A / B"), each read in its own field over the same window.

    Each commander's Spellbook request is cached in ``cache_dir``; a commander with no field skips its request.
    A failed request gives that commander its reason only. ``top`` keeps the first N combo rows of each commander, and
    the win conditions and shared combos are counted over every played combo.
    """
    sets = pod_sets(labels)
    if top is not None and top < 1:
        raise ValueError("top must be at least 1, or None to show every combo")
    window = windowed(snapshot, since_days, min_players)
    decks_with_list = sum(
        1 for tournament in window.tournaments() for standing in tournament.standings if is_complete(standing)
    )
    threats: list[CommanderThreat] = []
    full: list[tuple[tuple[str, ...], FieldComboStats]] = []
    for names in sets:
        field = build_field(snapshot, names, since_days=since_days, min_players=min_players)
        stats = _field_stats(field, cache_dir, fetch, refresh)
        full.append((field.commanders, stats))
        threats.append(
            CommanderThreat(
                commanders=field.commanders,
                field_decks=len(field.entries),
                decks_with_list=decks_with_list,
                combos=replace(stats, rows=stats.rows if top is None else stats.rows[:top], top=top),
                win_conditions=_win_conditions(field, stats.rows),
            )
        )
    return ThreatReport(
        threats=tuple(threats),
        shared=_shared(full),
        span=window.span(),
        tournaments=len(window.tournaments()),
        since_days=since_days,
        min_players=min_players,
        top=top,
        source_credit=snapshot.credit,
    )


def _field_stats(field: CommanderField, cache_dir: Path, fetch: Fetcher, refresh: bool) -> FieldComboStats:
    """A commander with no decks in the window has no combo figures, and its Spellbook request is not made."""
    if not field.entries:
        return field_combo_stats(field, None, reason=NO_FIELD)
    return fetch_field_combo_stats(field, cache_dir, fetch, refresh)


def _win_conditions(field: CommanderField, rows: tuple[ComboRow, ...]) -> tuple[WinCondition, ...]:
    combos: dict[str, int] = {}
    decks: dict[str, set[int]] = {}
    for row in rows:
        running = running_decks(field, row.combo)
        for feature in dict.fromkeys(row.combo.produces):
            combos[feature] = combos.get(feature, 0) + 1
            decks.setdefault(feature, set()).update(running)
    found = [WinCondition(feature, combos[feature], len(decks[feature])) for feature in combos]
    return tuple(sorted(found, key=lambda item: (-item.decks, -item.combos, item.feature)))


def _shared(full: list[tuple[tuple[str, ...], FieldComboStats]]) -> tuple[SharedCombo, ...]:
    by_id: dict[str, list[tuple[tuple[str, ...], ComboRow]]] = {}
    for names, stats in full:
        for row in stats.rows:
            by_id.setdefault(row.combo.id, []).append((names, row))
    shared = [
        SharedCombo(next(row.combo for _, row in entries), tuple(entries))
        for entries in by_id.values()
        if len(entries) > 1
    ]
    return tuple(sorted(shared, key=lambda item: (-len(item.by_commander), item.combo.id)))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _play_text(names: tuple[str, ...], row: ComboRow) -> str:
    play = percent_or(row.play_rate, "the field has no decks")
    return f"{commander_label(names)}: {row.decks} of {row.field_decks} decks (counted; play rate {play})"


def _win_line(threat: CommanderThreat) -> str:
    reason = threat.combos.reason
    if reason is not None:
        return f"win conditions: n/a ({reason})"
    if not threat.win_conditions:
        return f"win conditions: {NO_WINNING_LISTS} (counted)"
    items = "; ".join(
        f"{item.feature} {count_text(item.combos, 'combo')}, run by {item.decks} of {threat.field_decks} decks"
        for item in threat.win_conditions
    )
    return (
        f"win conditions: {items} (counted; decks running at least one of those combos, associated with; "
        "combos with templates are counted on their named cards only)"
    )


def _combo_lines(row: ComboRow) -> list[str]:
    return [
        combo_row_line(row),
        f"  steps: {_one_line(row.combo.steps) or 'none listed'}",
        f"  prerequisites: {_one_line(row.combo.prerequisites) or 'none listed'}",
        f"  spellbook: {spellbook_url(row.combo.id)} (text only, not fetched)",
    ]


def _threat_lines(threat: CommanderThreat) -> list[str]:
    lines = [
        f"field: {threat.field_decks} decks with a complete list in the window (counted)",
        f"meta share: {percent_or(threat.meta_share, 'no decks with a list in the window')} "
        f"({threat.field_decks} of {threat.decks_with_list} complete lists in the window, counted)",
    ]
    if threat.field_decks:
        lines += combo_stats_lines(threat.combos)
    else:
        lines.append(f"no combo rows: {threat.combos.reason}")
    lines.append(_win_line(threat))
    for row in threat.combos.rows:
        lines += _combo_lines(row)
    return lines


def _combos_dict(stats: FieldComboStats) -> dict:
    data = stats.to_dict()
    for row in data["rows"]:
        row["spellbook_url"] = spellbook_url(row["combo_id"])
    return data


def _threat_dict(threat: CommanderThreat) -> dict:
    reason = threat.combos.reason
    return {
        "commander": commander_label(threat.commanders),
        "commanders": list(threat.commanders),
        "field_decks": threat.field_decks,
        "decks_with_list": threat.decks_with_list,
        "complete_lists_in_window": threat.decks_with_list,
        "meta_share": {"value": round_value(threat.meta_share), "basis": "counted"},
        "win_conditions": None
        if reason is not None
        else [{"feature": item.feature, "combos": item.combos, "decks": item.decks} for item in threat.win_conditions],
        "win_conditions_reason": reason,
        "combos": _combos_dict(threat.combos),
    }


def _shared_dict(item: SharedCombo) -> dict:
    return {
        "combo_id": item.combo.id,
        "cards": list(item.combo.cards),
        "spellbook_url": spellbook_url(item.combo.id),
        "commanders": [
            {
                "commander": commander_label(names),
                "matching_decks": row.decks,
                "field_decks": row.field_decks,
                "play_rate": round_value(row.play_rate),
            }
            for names, row in item.by_commander
        ],
    }
