"""The deck's own combos against its commander's field: every combo the deck holds, and the ones one or two cards away.

The deck's Commander Spellbook report gives its included combos and its almost-included ones (a combo one or more
named cards away). Each combo gets the field's numbers from ``combo_stats.field_combo_stats``, measured over the field
itself rather than over the field's pool request: a pool lists only combos made of cards that at least ten decks run,
so a combo with a rarer card would wrongly read as not seen. A missing card gets its own field play rate and rating
label (``ratings.card_stats``). A combo no field deck runs is "not seen in this field". Wording is "associated with",
never causal, and combos are credited to Commander Spellbook.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cedh_brain.cards.store import Fetcher
from cedh_brain.combos import Combo, ComboReport, UnexpectedComboResponse, find_combos
from cedh_brain.deck import Deck
from cedh_brain.field.combo_stats import ComboRow, FieldComboStats, combo_row_line, field_combo_stats
from cedh_brain.field.field import BASIC_LANDS, CommanderField
from cedh_brain.field.insights import percent
from cedh_brain.field.package_report import count_text
from cedh_brain.field.presentation import round_value
from cedh_brain.field.ratings import NOT_ENOUGH, CardStat, card_stats
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.snapshot import front_face

RELATION = (
    "the combos of this deck: each combo it holds or is one or two cards away from, with its field play rate (counted) "
    "and differences (estimate); Associations above print only the combos whose win-rate or top-cut difference passed "
    "their guard, so a combo can be in both sections"
)
PLAYED = "played"
NOT_SEEN = "not seen"
UNTRACKED = "untracked"
UNCOUNTED = "uncounted"
NOTES = {
    NOT_SEEN: "not seen in this field (no field deck holds every card it names; counted)",
    UNTRACKED: "only the commander and basic lands, which a field does not track: no play rate",
    UNCOUNTED: "names no card: not counted",
}
BASIC_NOTE = "basic land, not tracked by a field: no play rate"
NO_DECKS = "the field has no decks, so no combo has a play rate"
NO_COMBO_REPORT = "no Commander Spellbook combo data for this deck"
SOURCE = "Commander Spellbook"
ONE_CARD, TWO_CARDS = 1, 2  # the missing counts listed; more are counted


@dataclass(frozen=True)
class MissingCard:
    """A card a near-combo needs and the deck lacks: its field statistics, or why there are none."""

    name: str
    stat: CardStat | None  # None for a basic land (not tracked) and when the field has no decks
    reason: str | None


@dataclass(frozen=True)
class DeckCombo:
    combo: Combo
    status: str  # "played", "not seen", "untracked" or "uncounted": the field's answer for the combo
    row: ComboRow | None  # the field's figures when the combo is played
    missing: tuple[MissingCard, ...]  # empty for an included combo


@dataclass(frozen=True)
class DeckCombos:
    commanders: tuple[str, ...]
    field_decks: int
    included: tuple[DeckCombo, ...]
    one_missing: tuple[DeckCombo, ...]
    two_missing: tuple[DeckCombo, ...]
    more_missing: int | None  # almost-included combos missing three or more named cards: counted, not listed; None unknown
    templates_only: int | None  # almost-included combos whose named cards the deck holds: only templates missing; None unknown
    reason: str | None  # why there are no combo figures; None when the deck's report is in
    retrieved_at: str | None
    source: str = SOURCE


def load_deck_combos(
    deck: Deck, cache_dir: Path, fetch: Fetcher, refresh: bool
) -> tuple[ComboReport | None, str | None]:
    """The deck's own Spellbook report from the cached request, or None with the reason it failed."""
    try:
        return find_combos(deck, cache_dir, fetch, refresh), None
    except (ImportFailed, UnexpectedComboResponse) as error:
        return None, str(error)


def _empty(field: CommanderField, reason: str, retrieved_at: str | None) -> DeckCombos:
    return DeckCombos(field.commanders, len(field.entries), (), (), (), None, None, reason, retrieved_at)


def _held(deck: Deck) -> frozenset[str]:
    """The deck's front-face names, basic lands included: a deck that lists a Forest holds it."""
    return frozenset(front_face(entry.name) for entry in deck.cards)


def _missing_names(combo: Combo, held: frozenset[str], commanders: tuple[str, ...]) -> tuple[str, ...]:
    """The named cards the deck lacks, each once in the combo's order; a commander is never missing."""
    names = dict.fromkeys(front_face(card) for card in combo.cards)
    return tuple(name for name in names if name not in held and name not in commanders)


def _statuses(stats: FieldComboStats) -> dict[str, tuple[str, ComboRow | None]]:
    """Each combo id of the field's statistics with its status and, when played, its row."""
    found = {combo.id: (UNTRACKED, None) for combo in stats.untracked_combos}
    found.update({combo.id: (NOT_SEEN, None) for combo in stats.unplayed})
    found.update({row.combo.id: (PLAYED, row) for row in stats.rows})
    return found


def _missing_card(name: str, stats: dict[str, CardStat]) -> MissingCard:
    if name in BASIC_LANDS:
        return MissingCard(name, None, BASIC_NOTE)
    return MissingCard(name, stats[name], None)


def _deck_combo(combo: Combo, statuses, names: tuple[str, ...], cards: dict[str, CardStat]) -> DeckCombo:
    status, row = statuses.get(combo.id, (UNCOUNTED, None))
    return DeckCombo(combo, status, row, tuple(_missing_card(name, cards) for name in names))


def deck_combos(
    field: CommanderField, deck: Deck, combos: ComboReport | None, reason: str | None = None
) -> DeckCombos:
    """The deck's combos with the field's figures; ``combos`` None (the deck's request failed) gives ``reason``."""
    if combos is None:
        return _empty(field, reason or NO_COMBO_REPORT, None)
    if not field.entries:
        return _empty(field, NO_DECKS, combos.retrieved_at)
    union = ComboReport(
        included=tuple({combo.id: combo for combo in (*combos.included, *combos.almost_included)}.values()),
        almost_included=(),
        retrieved_at=combos.retrieved_at,
    )
    statuses = _statuses(field_combo_stats(field, union))
    held = _held(deck)
    near = [(combo, _missing_names(combo, held, field.commanders)) for combo in combos.almost_included]
    listed = {name for _, names in near if len(names) <= TWO_CARDS for name in names}
    cards = card_stats(field, listed - BASIC_LANDS)
    included = tuple(_deck_combo(combo, statuses, (), cards) for combo in combos.included)
    one: list[DeckCombo] = []
    two: list[DeckCombo] = []
    more = templates = 0
    for combo, names in near:
        if not names:
            templates += 1
        elif len(names) > TWO_CARDS:
            more += 1
        else:
            (one if len(names) == ONE_CARD else two).append(_deck_combo(combo, statuses, names, cards))
    return DeckCombos(
        commanders=field.commanders,
        field_decks=len(field.entries),
        included=included,
        one_missing=tuple(one),
        two_missing=tuple(two),
        more_missing=more,
        templates_only=templates,
        reason=None,
        retrieved_at=combos.retrieved_at,
    )


def _missing_text(card: MissingCard, field_decks: int) -> str:
    if card.stat is None:
        return card.reason or ""
    stat = card.stat
    text = (
        f"field play rate {percent(stat.play_rate)} ({stat.decks_with} of {field_decks} decks, counted); "
        f"rating {stat.rating}"
    )
    return f"{text} ({stat.reasons[0]})" if stat.rating == NOT_ENOUGH else text


def _combo_lines(item: DeckCombo, field_decks: int) -> list[str]:
    if item.row is not None:
        head = combo_row_line(item.row)
    else:
        head = f"  {' + '.join(item.combo.cards)} [{item.combo.id}]: {NOTES[item.status]}"
    return [head] + [f"    missing {card.name}: {_missing_text(card, field_decks)}" for card in item.missing]


def _count(count: int, word: str) -> str:
    return "none" if count == 0 else count_text(count, word)


def deck_combo_lines(result: DeckCombos) -> list[str]:
    lines = [RELATION]
    if result.reason is not None:
        return lines + [f"no combo rows: {result.reason}"]
    lines.append(
        f"included in this deck: {_count(len(result.included), 'combo')} (counted; {result.source} for this deck, "
        f"retrieved {result.retrieved_at})"
    )
    for item in result.included:
        lines += _combo_lines(item, result.field_decks)
    for title, group in (("one card missing", result.one_missing), ("two cards missing", result.two_missing)):
        lines.append(f"{title}: {_count(len(group), 'combo')} (counted)")
        for item in group:
            lines += _combo_lines(item, result.field_decks)
    lines.append(f"three or more cards missing: {_count(result.more_missing, 'combo')} (counted), not listed")
    lines.append(
        f"almost included with only templates missing: {_count(result.templates_only, 'combo')} (counted), not listed"
    )
    return lines


def _missing_dict(card: MissingCard) -> dict:
    stat = card.stat
    return {
        "name": card.name,
        "decks_with": stat.decks_with if stat else None,
        "play_rate": round_value(stat.play_rate) if stat else None,
        "rating": stat.rating if stat else None,
        "rating_reason": stat.reasons[0] if stat and stat.rating == NOT_ENOUGH else None,
        "reason": card.reason,
    }


def _combo_dict(item: DeckCombo) -> dict:
    return {
        "combo_id": item.combo.id,
        "cards": list(item.combo.cards),
        "templates": list(item.combo.templates),
        "status": item.status,
        "missing": [_missing_dict(card) for card in item.missing],
        "field": item.row.to_dict() if item.row is not None else None,
    }


def deck_combos_dict(result: DeckCombos | None) -> dict | None:
    if result is None:
        return None
    if result.reason is not None:  # no figures at all: every count and list is unknown, not zero
        return {
            "reason": result.reason,
            "source": result.source,
            "retrieved_at": result.retrieved_at,
            "field_decks": result.field_decks,
            "counts": None,
            "included": None,
            "one_missing": None,
            "two_missing": None,
        }
    return {
        "reason": None,
        "source": result.source,
        "retrieved_at": result.retrieved_at,
        "field_decks": result.field_decks,
        "counts": {
            "included": len(result.included),
            "one_missing": len(result.one_missing),
            "two_missing": len(result.two_missing),
            "three_or_more_missing": result.more_missing,
            "templates_only": result.templates_only,
        },
        "included": [_combo_dict(item) for item in result.included],
        "one_missing": [_combo_dict(item) for item in result.one_missing],
        "two_missing": [_combo_dict(item) for item in result.two_missing],
    }
