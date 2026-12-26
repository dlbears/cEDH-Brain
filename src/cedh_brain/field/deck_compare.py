"""Deck against deck: two decklists compared card by card, combo by combo and composition by composition.

Cards are compared by front-face name over the main decks; basic lands are never listed, each deck's count is given.
Composition, mana and tag summaries are the single-deck functions run once per deck. Combos are compared by their
Commander Spellbook id. Field ratings: when both decks have the same commander set they share one field and each
deck's unshared cards are rated in it; with different commanders each deck's unshared cards are rated in its own
field, and the two sets of ratings are not comparable with each other. Everything reads "associated with".
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from cedh_brain.cards.resolve import ResolvedDeck, resolve_deck
from cedh_brain.cards.store import CardStore
from cedh_brain.combos import CREDIT as COMBO_CREDIT
from cedh_brain.combos import Combo, ComboComparison, ComboReport, compare_combos
from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.deck import Deck
from cedh_brain.deckstats.composition import OVERFLOW_FROM, Composition, composition
from cedh_brain.deckstats.report import _load_combos
from cedh_brain.deckstats.mana import COLORS, ManaAnalysis, mana_analysis
from cedh_brain.deckstats.tags import COUNTERSPELL, DRAW, LIMITS as TAG_LIMITS, RAMP, REMOVAL, TagSummary, tag_summary
from cedh_brain.field.field import BASIC_LANDS, CommanderField, build_field
from cedh_brain.field.insights import percent
from cedh_brain.field.presentation import CARD_CREDIT, WORDING, window_line
from cedh_brain.field.rating_report import NO_RATINGS
from cedh_brain.field.ratings import CardStat, RatingRules, points, rate_deck, rules_text
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.importers.load import load_deck
from cedh_brain.snapshot import Snapshot, front_face

NO_FIELD = "the deck list names no commander, so it has no field"
ONE_WITHOUT_FIELD = "a deck with no commander has no field, so its field ratings are not shown"
SAME_COMMANDERS = "the commanders are the same in both decks, so both decks' unshared cards are rated in one field"
DIFFERENT_COMMANDERS = (
    "the commanders differ: each deck's unshared cards are rated in its own field, and the two sets of ratings "
    "are not comparable with each other"
)
NO_CURVE_VALUE = "n/a (no nonland cards)"
NO_RECORD = "n/a (no known record)"
COMBO_LINK = "https://commanderspellbook.com/combo/{}"
RULES = RatingRules()
TAG_LINES = (
    (COUNTERSPELL, "Counterspells"),
    (REMOVAL, "Removal"),
    (RAMP, "Ramp"),
    (DRAW, "Card draw"),
    ("free_always", "Free spells (always)"),
    ("free_conditional", "Free spells (conditional)"),
)


@dataclass(frozen=True)
class CardDiff:
    """A main-deck card by front-face name with the copies in each deck (0 when absent)."""

    name: str
    first: int
    second: int


@dataclass(frozen=True)
class BasicLands:
    first: int
    second: int


@dataclass(frozen=True)
class DeckSide:
    """One deck's own measurements; a field or combo that could not be made carries its reason instead."""

    resolved: ResolvedDeck
    commanders: frozenset[str]
    composition: Composition
    mana: ManaAnalysis
    tags: TagSummary
    combos: ComboReport | None
    combos_unavailable: str | None
    field: CommanderField | None
    field_unavailable: str | None

    @property
    def label(self) -> str:
        return commander_label(self.commanders) if self.commanders else "no commander"


@dataclass(frozen=True)
class DeckComparison:
    first: DeckSide
    second: DeckSide
    only_first: tuple[CardDiff, ...]
    only_second: tuple[CardDiff, ...]
    both: tuple[CardDiff, ...]
    basics: BasicLands
    same_commanders: bool
    first_ratings: tuple[CardStat, ...]
    second_ratings: tuple[CardStat, ...]
    combos: ComboComparison | None
    since_days: int | None
    min_players: int | None
    credits: tuple[str, ...]

    def sides(self) -> tuple[tuple[str, DeckSide], ...]:
        return (("first", self.first), ("second", self.second))

    # ---- text

    def lines(self) -> list[str]:
        out = self._header_lines()
        for title, basis, body in (
            ("Cards", "exact", self._card_lines()),
            ("Composition", "counted", self._composition_lines()),
            ("Mana", "counted", self._mana_lines()),
            ("Tags", "counted", self._tag_lines()),
            ("Combos", "exact", self._combo_lines()),
            ("Field ratings", "estimate", self._rating_lines()),
        ):
            out += [f"== {title} [{basis}] ==", *body, ""]
        out += list(self.credits)
        return out

    def _header_lines(self) -> list[str]:
        lines = [
            f"first: {self.first.label} ({self.first.resolved.deck.card_count()} cards)",
            f"second: {self.second.label} ({self.second.resolved.deck.card_count()} cards)",
        ]
        if self.same_commanders:
            lines.append(SAME_COMMANDERS)
        elif self.first.commanders and self.second.commanders:
            lines.append(DIFFERENT_COMMANDERS)
        else:
            lines.append(ONE_WITHOUT_FIELD)
        return lines

    def _card_lines(self) -> list[str]:
        lines = [
            _names_line("only in first", self.only_first, lambda diff: f"{diff.name} x{diff.first}"),
            _names_line("only in second", self.only_second, lambda diff: f"{diff.name} x{diff.second}"),
            _names_line(
                "in both (copies first / second)",
                self.both,
                lambda diff: f"{diff.name} {diff.first} / {diff.second}",
            ),
            f"basic lands: first {self.basics.first}, second {self.basics.second} "
            f"(difference {_signed(self.basics.second - self.basics.first)})",
        ]
        for position, side in self.sides():
            if side.resolved.missing:
                lines.append(
                    f"{position} unresolved cards: {', '.join(side.resolved.missing)} "
                    "(not in Scryfall, so left out of the composition, mana and tag counts)"
                )
        return lines

    def _composition_lines(self) -> list[str]:
        first, second = self.first.composition, self.second.composition
        lines = [
            f"lands: first {first.lands}, second {second.lands}",
            f"nonlands: first {first.nonlands}, second {second.nonlands}",
            _average_line(first, second),
        ]
        for value in range(OVERFLOW_FROM + 1):
            label = str(value) if value < OVERFLOW_FROM else f"{OVERFLOW_FROM}+"
            a, b = first.curve.get(value, 0), second.curve.get(value, 0)
            if a or b:
                lines.append(f"mana value {label}: first {a}, second {b} (difference {_signed(b - a)})")
        for name in sorted(set(first.types) | set(second.types)):
            a, b = first.types.get(name, 0), second.types.get(name, 0)
            lines.append(f"{name}: first {a}, second {b} (difference {_signed(b - a)})")
        return lines

    def _mana_lines(self) -> list[str]:
        first, second = self.first.mana, self.second.mana
        lines = [
            f"{title} {color}: first {left[color]}, second {right[color]}"
            for title, left, right in (
                ("pips", first.pips, second.pips),
                ("sources", first.all_sources, second.all_sources),
            )
            for color in COLORS
            if left[color] or right[color]
        ]
        return lines or ["no colored pips or mana sources in either deck"]

    def _tag_lines(self) -> list[str]:
        first, second = self.first.tags.counts, self.second.tags.counts
        lines = [f"{label}: first {first[key]}, second {second[key]}" for key, label in TAG_LINES]
        return [*lines, TAG_LIMITS]

    def _combo_lines(self) -> list[str]:
        if self.combos is None:
            reasons = [
                f"{position} combos not compared: {side.combos_unavailable}"
                for position, side in self.sides()
                if side.combos_unavailable
            ]
            return reasons or ["combos not compared"]
        return [
            *_combo_rows(f"both ({len(self.combos.both)})", self.combos.both, self.combos),
            *_combo_rows(f"only first ({len(self.combos.only_first)})", self.combos.only_first, self.combos),
            *_combo_rows(f"only second ({len(self.combos.only_second)})", self.combos.only_second, self.combos),
        ]

    def _rating_lines(self) -> list[str]:
        lines = [f"reading: ratings are {WORDING}; each deck's unshared cards, best first", rules_text(RULES)]
        window = self._window()
        if window is not None:
            lines.append(window)
        for position, side, ratings in (
            ("first", self.first, self.first_ratings),
            ("second", self.second, self.second_ratings),
        ):
            lines += _side_rating_lines(position, side, ratings)
        return lines

    def _window(self) -> str | None:
        span = next((side.field.snapshot_span for _, side in self.sides() if side.field is not None), None)
        if span is None:
            return None
        start, end = span
        days = "all time" if self.since_days is None else f"{self.since_days} days"
        players = "" if self.min_players is None else f", tournaments of {self.min_players}+ players"
        return window_line(start, end, f"{days}{players}")

    # ---- JSON

    def to_dict(self) -> dict:
        return {
            "first": _side_dict(self.first),
            "second": _side_dict(self.second),
            "same_commanders": self.same_commanders,
            "cards": {
                "only_first": [asdict(diff) for diff in self.only_first],
                "only_second": [asdict(diff) for diff in self.only_second],
                "both": [asdict(diff) for diff in self.both],
                "basic_lands": asdict(self.basics),
            },
            "composition": {
                "first": _composition_dict(self.first.composition),
                "second": _composition_dict(self.second.composition),
            },
            "mana": {"first": asdict(self.first.mana), "second": asdict(self.second.mana)},
            "tags": {"first": _tags_dict(self.first.tags), "second": _tags_dict(self.second.tags)},
            "combos": _combos_dict(self.combos),
            "field_ratings": {
                "first": [asdict(stat) for stat in self.first_ratings],
                "second": [asdict(stat) for stat in self.second_ratings],
            },
            "since_days": self.since_days,
            "min_players": self.min_players,
            "credits": list(self.credits),
        }


def _names_line(title: str, diffs: tuple[CardDiff, ...], text) -> str:
    if not diffs:
        return f"{title}: none"
    return f"{title} ({len(diffs)}): " + ", ".join(text(diff) for diff in diffs)


def _signed(value: int | float) -> str:
    return f"{value:+d}" if isinstance(value, int) else f"{value:+.2f}"


def _average_line(first: Composition, second: Composition) -> str:
    if first.average_mana_value is None or second.average_mana_value is None:
        return f"average mana value: first {_average_text(first)}, second {_average_text(second)}"
    difference = second.average_mana_value - first.average_mana_value
    return (
        f"average mana value: first {first.average_mana_value:.2f}, second {second.average_mana_value:.2f} "
        f"(difference {difference:+.2f})"
    )


def _average_text(comp: Composition) -> str:
    return f"{comp.average_mana_value:.2f}" if comp.average_mana_value is not None else NO_CURVE_VALUE


def _combo_rows(title: str, ids: tuple[str, ...], comparison: ComboReport | ComboComparison) -> list[str]:
    if not ids:
        return [f"{title}: none"]
    return [f"{title}:"] + [f"  {_combo_text(comparison.by_id[combo_id])}" for combo_id in ids]


def _combo_text(combo: Combo) -> str:
    text = f"{combo.id}: {' + '.join(combo.cards)}"
    if combo.templates:
        text += f"; also needs: {', '.join(combo.templates)} (counted on the named cards only)"
    return f"{text}; {COMBO_LINK.format(combo.id)}"


def _side_rating_lines(position: str, side: DeckSide, ratings: tuple[CardStat, ...]) -> list[str]:
    if side.field is None:
        return [f"{position} ({side.label}): n/a ({side.field_unavailable})"]
    decks = len(side.field)
    if decks < NO_RATINGS:
        return [f"{position} ({side.label}): no ratings: field too small ({decks} decks, needs {NO_RATINGS})"]
    if not ratings:
        return [
            f"{position} ({side.label}), {decks} decks in its field: "
            "every card of this deck is in the other deck too"
        ]
    return [f"{position} ({side.label}), {decks} decks in its field (exact), unshared cards:"] + [
        _stat_line(stat) for stat in ratings
    ]


def _stat_line(stat: CardStat) -> str:
    sample = f"{stat.decks_with} with / {stat.decks_without} without decks"
    if stat.win_delta is None:
        return f"  {stat.name}: n/a ({stat.reasons[0]}) - {sample}"
    delta = stat.win_delta
    return (
        f"  {stat.name}: {stat.rating}; shrunk {points(delta.shrunk)} points "
        f"(likely range {points(delta.low)} to {points(delta.high)}), win rate {_share(stat.win_rate_with)} vs "
        f"{_share(stat.win_rate_without)}, {sample}, play rate {_share(stat.play_rate)}"
    )


def _share(value: float | None) -> str:
    return percent(value) if value is not None else NO_RECORD


# Assembly


def _card_counts(deck: Deck) -> dict[str, int]:
    totals: dict[str, int] = {}
    for entry in deck.cards:
        name = front_face(entry.name)
        totals[name] = totals.get(name, 0) + entry.quantity
    return totals


def _card_lists(first: dict[str, int], second: dict[str, int]) -> tuple[tuple[CardDiff, ...], ...]:
    diffs = [
        CardDiff(name, first.get(name, 0), second.get(name, 0))
        for name in sorted(set(first) | set(second))
        if name not in BASIC_LANDS
    ]
    return (
        tuple(diff for diff in diffs if diff.second == 0),
        tuple(diff for diff in diffs if diff.first == 0),
        tuple(diff for diff in diffs if diff.first and diff.second),
    )


def _basic_count(counts: dict[str, int]) -> int:
    return sum(quantity for name, quantity in counts.items() if name in BASIC_LANDS)


def _field(
    commanders: frozenset[str], snapshot: Snapshot, options: dict, built: dict
) -> tuple[CommanderField | None, str | None]:
    """One build per commander set: two decks with the same set share it."""
    if not commanders:
        return None, NO_FIELD
    if commanders not in built:
        built[commanders] = build_field(
            snapshot, commanders, since_days=options["since_days"], min_players=options["min_players"]
        )
    return built[commanders], None


def _side(
    resolved: ResolvedDeck, snapshot: Snapshot, combo_cache: Path, fetch, options: dict, built: dict
) -> DeckSide:
    deck = resolved.deck
    commanders = commander_names(entry.name for entry in deck.commanders)
    combos, combos_unavailable = _load_combos(deck, combo_cache, fetch, options["refresh_combos"])
    field, field_unavailable = _field(commanders, snapshot, options, built)
    return DeckSide(
        resolved=resolved,
        commanders=commanders,
        composition=composition(resolved),
        mana=mana_analysis(resolved),
        tags=tag_summary(resolved),
        combos=combos,
        combos_unavailable=combos_unavailable,
        field=field,
        field_unavailable=field_unavailable,
    )


def _ratings(side: DeckSide, names: list[str]) -> tuple[CardStat, ...]:
    if side.field is None or len(side.field) < NO_RATINGS:
        return ()
    return tuple(rate_deck(side.field, names, RULES))


def compare_decks(
    first: ResolvedDeck,
    second: ResolvedDeck,
    *,
    snapshot: Snapshot,
    combo_cache: Path,
    fetch=default_fetch,
    since_days: int | None = 180,
    min_players: int | None = None,
    refresh_combos: bool = False,
) -> DeckComparison:
    """Compare two resolved decks of any commanders; a combo or field that cannot be made is reported, not raised."""
    options = {"since_days": since_days, "min_players": min_players, "refresh_combos": refresh_combos}
    built: dict[frozenset[str], CommanderField] = {}
    first_side = _side(first, snapshot, combo_cache, fetch, options, built)
    second_side = _side(second, snapshot, combo_cache, fetch, options, built)
    only_first, only_second, both = _card_lists(_card_counts(first.deck), _card_counts(second.deck))
    same = bool(first_side.commanders) and first_side.commanders == second_side.commanders
    combos = None
    if first_side.combos is not None and second_side.combos is not None:
        combos = compare_combos(first_side.combos, second_side.combos)
    credits = [CARD_CREDIT]
    if first_side.combos is not None or second_side.combos is not None:
        credits.append(COMBO_CREDIT)
    if first_side.field is not None or second_side.field is not None:
        credits.append(snapshot.credit)
    return DeckComparison(
        first=first_side,
        second=second_side,
        only_first=only_first,
        only_second=only_second,
        both=both,
        basics=BasicLands(_basic_count(_card_counts(first.deck)), _basic_count(_card_counts(second.deck))),
        same_commanders=same,
        first_ratings=_ratings(first_side, [diff.name for diff in only_first]),
        second_ratings=_ratings(second_side, [diff.name for diff in only_second]),
        combos=combos,
        since_days=since_days,
        min_players=min_players,
        credits=tuple(credits),
    )


def deck_comparison(
    first_source: str,
    second_source: str,
    store: CardStore,
    snapshot: Snapshot,
    combo_cache: Path,
    fetch=default_fetch,
    **options,
) -> DeckComparison:
    """Load both decks from links or text (ImportFailed when one cannot be read), resolve them, and compare."""
    first = resolve_deck(load_deck(first_source, fetch), store)
    second = resolve_deck(load_deck(second_source, fetch), store)
    return compare_decks(first, second, snapshot=snapshot, combo_cache=combo_cache, fetch=fetch, **options)


def _side_dict(side: DeckSide) -> dict:
    return {
        "commanders": sorted(side.commanders),
        "label": side.label,
        "cards": side.resolved.deck.card_count(),
        "unresolved": list(side.resolved.missing),
        "field_decks": None if side.field is None else len(side.field),
        "field_unavailable": side.field_unavailable,
        "combos_unavailable": side.combos_unavailable,
    }


def _composition_dict(comp: Composition) -> dict:
    """The curve's mana values become strings, so every key in the JSON-ready dict is a string."""
    return {**asdict(comp), "curve": {str(value): count for value, count in comp.curve.items()}}


def _tags_dict(tags: TagSummary) -> dict:
    labels = {key: title for key, title in TAG_LINES}
    return {
        "counts": tags.counts,
        "labels": {key: labels.get(key, key.replace("_", " ")) for key in tags.counts},
        "cards": tags.cards,
        "free": tags.free,
        "limits": tags.limits,
    }


def _combos_dict(comparison: ComboComparison | None) -> dict | None:
    if comparison is None:
        return None
    return {
        "both": [_combo_dict(comparison.by_id[combo_id]) for combo_id in comparison.both],
        "only_first": [_combo_dict(comparison.by_id[combo_id]) for combo_id in comparison.only_first],
        "only_second": [_combo_dict(comparison.by_id[combo_id]) for combo_id in comparison.only_second],
    }


def _combo_dict(combo: Combo) -> dict:
    return {
        "id": combo.id,
        "cards": list(combo.cards),
        "templates": list(combo.templates),
        "produces": list(combo.produces),
    }
