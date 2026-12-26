"""One labelled report of a deck's card ratings, insight groups and its commander's field associations.

The field is the deck's commander, the set of its commanders' names, over ``since_days`` before the newest saved
tournament. Ratings and insights come
from ``ratings`` and ``insights``; associations from ``associations`` (card pairs, combos, builds), each family with
the counts of tests run, passed and confirmed. Every number is labelled exact (counts of saved records) or estimate
(modelled, shrunk or tested). A failed combo request is reported and the rest of the report still prints; only the
plan 3 errors are caught, so an internal bug propagates.
The deck's own combos, with the field's numbers for each, are the last section (``deck_combos``).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cedh_brain.cards.resolve import resolve_deck
from cedh_brain.cards.store import CardStore
from cedh_brain.combos import ComboReport, UnexpectedComboResponse
from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.deck import Deck
from cedh_brain.deckstats.composition import composition
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.field.associations import Build, card_pairs, combo_associations, field_builds, staple_cards
from cedh_brain.field.composition import FieldComposition, Spread, field_composition
from cedh_brain.field.deck_combos import DeckCombos, deck_combo_lines, deck_combos, deck_combos_dict, load_deck_combos
from cedh_brain.field.field import CommanderField, build_field, normalise_cards, windowed
from cedh_brain.field.slices import CommanderSlices, commander_slices, slice_lines
from cedh_brain.field.summary import summarize
from cedh_brain.field.insights import Insights, insights, percent
from cedh_brain.field.pool import field_combos
from cedh_brain.field.presentation import CARD_CREDIT, COMBO_CREDIT, WORDING, day_text, round_value, window_line
from cedh_brain.fieldstats import WindowCoverage, coverage_text, window_coverage
from cedh_brain.field.ratings import CardStat, RatingRules, card_stats, points, rate_deck, rules_text
from cedh_brain.field.safeguards import FamilyResult
from cedh_brain.importers.load import load_deck
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.legality import legality_warnings
from cedh_brain.snapshot import Snapshot, front_face

WEAK_FIELD = 100
NO_RATINGS = 30


def _figure_line(name: str, figure) -> str:
    """A counted ratio, with its player-clustered interval labelled estimate when one exists."""
    if figure.value is None:
        return f"{name}: n/a (no games)"
    line = f"{name}: {percent(figure.value)} ({int(figure.denominator)} games, counted)"
    if figure.low is None:
        return f"{line}; likely range n/a (fewer than two players)"
    return f"{line}; likely {percent(figure.low)} to {percent(figure.high)} (estimate)"


PAIR_LIMIT = 10
ASSOCIATIONS_RELATION = (
    "the combo lines here are the associations that passed their guard; every combo of this deck with its field play "
    "rate is under Combos against the field"
)
ASSOCIATIONS_RELATION_UNAVAILABLE = (
    "the combo lines here are the associations that passed their guard; the deck's combos are not listed under "
    "Combos against the field: its request failed (see its no combo rows line)"
)


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


@dataclass(frozen=True)
class RatingReport:
    commander: str
    field: CommanderField
    since_days: int | None
    deck_cards: tuple[str, ...]
    stats: dict[str, CardStat]
    groups: Insights
    pairs: FamilyResult | None
    combos: FamilyResult | None
    builds: tuple[Build, ...]
    warnings: tuple
    combos_unavailable: str | None
    credits: tuple[str, ...]
    against_field: FieldComposition | None = None
    deck_combos: DeckCombos | None = None
    coverage: WindowCoverage | None = None
    slices: CommanderSlices | None = None
    nonland_cards: tuple[str, ...] = ()

    # ---- text

    def _players_text(self) -> str:
        minimum = self.field.min_players
        return "" if minimum is None else f", tournaments of {minimum}+ players"

    def _header_lines(self) -> list[str]:
        """The commander, the window with its tournament-size filter, and, with no decks, why there is no data."""
        lines = [f"commander: {self.commander}"]
        if self.field.snapshot_span is not None:
            start, end = self.field.snapshot_span
            days = "all time" if self.since_days is None else f"{self.since_days} days"
            lines.append(window_line(start, end, f"{days}{self._players_text()}"))
        if not self.field:
            period = "over all time" if self.since_days is None else f"in the last {self.since_days} days"
            lines.append(f"no field data for {self.commander} {period}{self._players_text()} (0 decks)")
        return lines

    def _field_lines(self) -> list[str]:
        lines = self._header_lines()
        if self.coverage is not None:
            lines.append(coverage_text(self.coverage))
        if not self.field:
            return lines + self._rate_lines() + self._slice_lines()
        lines += self._count_lines()
        lines += self._rate_lines()
        lines += self._slice_lines()
        lines += self._size_lines()
        lines += [f"deck warning: {warning.kind}: {warning.card}: {warning.detail}" for warning in self.warnings]
        return lines

    def _count_lines(self) -> list[str]:
        known = sum(1 for entry in self.field.entries if entry.cut is not None)
        players = len({entry.player_id for entry in self.field.entries if entry.player_id})
        games = sum(
            entry.wins + entry.draws + entry.losses
            for entry in self.field.entries
            if None not in (entry.wins, entry.draws, entry.losses)
        )
        return [
            f"decks: {len(self.field)} (exact)",
            f"decks with a known cut: {known} (exact)",
            f"players: {players} (exact)",
            f"games: {games} (exact)",
        ]

    def _rate_lines(self) -> list[str]:
        summary = summarize(self.field)
        return [_figure_line("win rate", summary.win), _figure_line("draw rate", summary.draw)]

    def _slice_lines(self) -> list[str]:
        return [] if self.slices is None else slice_lines(self.slices)

    def _size_lines(self) -> list[str]:
        if len(self.field) < NO_RATINGS:
            return [f"no ratings: field too small ({len(self.field)} decks, needs {NO_RATINGS})"]
        if len(self.field) < WEAK_FIELD:
            return [f"rating and association figures are weak below {WEAK_FIELD} decks ({len(self.field)} decks)"]
        return []

    def _rating_lines(self) -> list[str]:
        if len(self.field) < NO_RATINGS:
            return [f"not enough data ({len(self.field)} decks)"]
        lines = [rules_text(RatingRules())]
        for stat in rate_deck(self.field, self.deck_cards):
            sample = f"{stat.decks_with} with / {stat.decks_without} without"
            if stat.win_delta is None:
                lines.append(f"{stat.name}: not enough data ({sample} decks) - {stat.reasons[0]}")
                continue
            delta = stat.win_delta
            lines.append(
                f"{stat.name}: {stat.rating}; shrunk {points(delta.shrunk)} points "
                f"(likely range {points(delta.low)} to {points(delta.high)}), "
                f"win rate {percent(stat.win_rate_with)} vs {percent(stat.win_rate_without)}, "
                f"{sample} decks, play rate {percent(stat.play_rate)}, {_cut_phrase(stat)} - {stat.reasons[0]}"
            )
        return lines

    def _insight_lines(self) -> list[str]:
        if len(self.field) < NO_RATINGS:
            return [f"not enough data ({len(self.field)} decks)"]
        groups = self.groups
        lines = []
        for key, title in (
            ("high_performers", "High Performers"),
            ("hidden_gems", "Hidden Gems"),
            ("consider_cutting", "Consider Cutting"),
            ("popular_missing", "Popular Cards Missing"),
        ):
            group = getattr(groups, key)
            lines.append(f"{title} ({len(group)} of {groups.totals.get(key, len(group))}): {groups.rules[title]}")
            lines += [f"  {item.name}: {item.reason}" for item in group]
        lines.append(
            f"unrated in this deck: {groups.unrated_in_deck}; no usable difference: {groups.no_usable_difference}"
        )
        return lines

    def _association_lines(self) -> list[str]:
        if len(self.field) < NO_RATINGS:
            return [f"not enough data ({len(self.field)} decks)"]
        lines = [f"wording: {WORDING}."]
        if self.pairs is not None:
            lines.append(_family_count("card pairs", self.pairs))
            deck = set(self.deck_cards)
            rows = _pair_rows(self.pairs)
            relevant = [f for f in self.pairs.findings if deck & set(f.label.split(" + "))]
            relevant.sort(key=lambda finding: -_lift_of(rows.get(finding.label)))
            lines += [_pair_line(finding, rows.get(finding.label)) for finding in relevant[:PAIR_LIMIT]]
            if len(relevant) > PAIR_LIMIT:
                lines.append(f"  and {len(relevant) - PAIR_LIMIT} more")
        if self.combos_unavailable is not None:
            lines.append(f"Combos unavailable: {self.combos_unavailable}")
        elif self.combos is not None:
            lines.append(_family_count("combos", self.combos))
            lines.append(ASSOCIATIONS_RELATION_UNAVAILABLE if self.deck_combos.reason else ASSOCIATIONS_RELATION)
            lines += self._combo_lines()
        lines += self._build_lines()
        return lines

    def _combo_lines(self) -> list[str]:
        deck = set(self.deck_cards) | set(self.field.commanders)
        known = {detail.combo_id: detail for detail in self.combos.details}
        lines = []
        for finding in self.combos.findings:
            detail = known.get(finding.label.split(": ")[1])
            pieces = " + ".join(detail.pieces) if detail else finding.label
            runs = "this deck runs it" if detail and set(detail.pieces) <= deck else "this deck does not run it"
            statistic = "win rate" if finding.label.startswith("win") else "top cut"
            lines.append(
                f"  {pieces}: {statistic} {finding.estimate:+.3f} (estimate, {finding.n_confirmation} decks) - {runs}"
            )
        return lines

    def closest(self) -> tuple[Build | None, float]:
        """The build whose leader is most alike this deck's non-staple cards (staples are not in a build's set)."""
        if not self.builds:
            return None, 0.0
        non_staple = frozenset(self.deck_cards) - staple_cards(self.field, 0.60)
        led = [build for build in self.builds if build.leader_cards]
        if not led:
            return None, 0.0
        chosen = max(led, key=lambda build: _jaccard(non_staple, frozenset(build.leader_cards)))
        return chosen, _jaccard(non_staple, frozenset(chosen.leader_cards))

    def _build_lines(self) -> list[str]:
        if not self.builds:
            return []
        closest, similarity = self.closest()
        lines = []
        for build in self.builds:
            mark = f" <- closest to this deck ({similarity:.2f} alike)" if build is closest else ""
            cards = ", ".join(build.defining_cards) or "no defining cards"
            lines.append(
                f"  {build.label}: {build.decks} decks ({percent(build.share_of_field)}); non-staple cards: "
                f"{cards}; win rate {_rate(build.win_rate.value, build.win_interval, build.games, 'games')}; "
                f"conversion {_rate(build.conversion_rate.value, build.conversion_interval, build.entries_with_cut_outcome, 'cut entries')}; "
                f"{build.note}{mark}"
            )
        if closest is None or similarity == 0:
            lines.append("  no build resembles this deck")
        return lines

    def _composition_lines(self) -> list[str]:
        return composition_lines(self.against_field, len(self.field))

    def _deck_combo_lines(self) -> list[str]:
        if self.deck_combos is None:  # computed only for a field of NO_RATINGS decks or more
            return [f"not enough data ({len(self.field)} decks)"]
        return deck_combo_lines(self.deck_combos)

    def sections(self) -> list[tuple[str, str, list[str]]]:
        return [
            ("Field", "exact", self._field_lines()),
            ("Composition against the field", "counted", self._composition_lines()),
            ("Card ratings", "estimate", self._rating_lines()),
            ("Insights", "estimate", self._insight_lines()),
            ("Associations", "estimate", self._association_lines()),
            ("Combos against the field", "estimate", self._deck_combo_lines()),
        ]

    def to_dict(self) -> dict:
        return _to_dict(self)


RATING_WORDS = ("Strong", "Average", "Sub-optimal")
DECK_RATING_RULE = (
    "derived from the deck's per-card ratings: the word most rated cards hold; a tie goes to the more cautious "
    "word. Not a composite score: every card's rating stands on its own sample."
)
NO_RATED_CARDS = "no card in the deck has enough field data to be rated"


def deck_rating_summary(ratings: dict[str, str]) -> dict:
    """The dashboard's deck rating: the share of the deck's rated cards holding each rating word.

    The word is the one most rated cards hold, ties to the more cautious word; cards with no rating (Not enough
    data) are counted but never change the word. With no rated card the rating is None with the reason, never 0.
    """
    counts = {word: 0 for word in RATING_WORDS}
    for word in ratings.values():
        if word in counts:
            counts[word] += 1
    rated = sum(counts.values())
    if not rated:
        return {
            "rating": None,
            "reason": NO_RATED_CARDS,
            "shares": {word: None for word in RATING_WORDS},
            "rated": 0,
            "rated_of": len(ratings),
            "rule": DECK_RATING_RULE,
            "basis": "counted",
        }
    word = max(RATING_WORDS, key=lambda name: (counts[name], RATING_WORDS.index(name)))
    return {
        "rating": word,
        "reason": None,
        "shares": {name: round(count / rated, 4) for name, count in counts.items()},
        "rated": rated,
        "rated_of": len(ratings),
        "rule": DECK_RATING_RULE,
        "basis": "counted",
    }


def _pair_rows(result: FamilyResult) -> dict[str, tuple]:
    """The reported row per pair label: confirmation when present (the finding's own half), else discovery."""
    found: dict[str, tuple] = {}
    for row in result.details:
        found.setdefault(row.half, {})[f"{row.a} + {row.b}"] = row
    rows = {}
    for label in {f"{row.a} + {row.b}" for row in result.details}:
        rows[label] = found.get("confirmation", {}).get(label) or found.get("discovery", {}).get(label)
    return rows


def _family_count(name: str, result: FamilyResult) -> str:
    return (
        f"{name}: {result.tests_run} tests run / {result.passed_discovery} passed discovery / "
        f"{result.confirmed} confirmed (estimate)"
    )


def _cut_phrase(stat: CardStat) -> str:
    if stat.cut_delta is None:
        return "top-cut difference not available"
    delta = stat.cut_delta
    if delta.factor == 0:
        return f"top-cut difference not available ({delta.reason})"
    return f"top-cut {points(delta.shrunk)} points (likely {points(delta.low)} to {points(delta.high)})"


def _value(value: float | None) -> str:
    return "n/a" if value is None else f"{round(value, 2):g}"


def _names_line(label: str, names: tuple[str, ...]) -> str:
    if not names:
        return f"{label}: none (counted)"
    return f"{label}: {len(names)} (counted): {', '.join(names)}"


def _no_position_reason(row: Spread, result: FieldComposition) -> str | None:
    """Why a row has no position: None where it has one; the owner's unresolved cards blank every row."""
    if row.position is not None:
        return None
    if result.own_missing:
        return "own deck has unresolved cards"
    if row.deck is None:
        return "this deck has no value for this row"
    return "fewer than two decks"


def _row_line(row: Spread, result: FieldComposition) -> str:
    reason = _no_position_reason(row, result)
    position = f"position: {row.position} the middle half" if reason is None else f"position: n/a ({reason})"
    return (
        f"{row.label}: this deck {_value(row.deck)}, field mean {_value(row.mean)} over {row.decks} decks; "
        f"middle half {_value(row.lower)} to {_value(row.upper)} (25th to 75th percentile); {position}"
    )


def composition_lines(result: FieldComposition | None, field_decks: int) -> list[str]:
    """The section's lines: the rule and counts, the unresolved names, then each row or the reason none was compared."""
    if result is None:
        return [f"not enough data ({field_decks} decks)"]
    head = [
        result.rule,
        "position words: above, inside or below describe where this deck sits against the field; they are not advice",
        f"{result.compared} of {result.decks} decks compared (counted); {result.without_list} with no list (counted)",
    ]
    own = _names_line("own deck's unresolved cards", result.own_missing)
    if result.reason is not None:
        # the reason already names the unresolved field cards, so they are not listed a second time
        return head + [own, f"no comparison: {result.reason}"]
    head.append(_names_line("unresolved field cards", result.unresolved))
    return head + [own] + [_row_line(row, result) for row in result.rows]


def _spread_dict(row: Spread, result: FieldComposition) -> dict:
    return {
        "label": row.label,
        "deck": round_value(row.deck),
        "mean": round_value(row.mean),
        "lower": round_value(row.lower),
        "upper": round_value(row.upper),
        "decks": row.decks,
        "position": row.position,
        "position_reason": _no_position_reason(row, result),
    }


def _composition_dict(result: FieldComposition | None) -> dict | None:
    if result is None:
        return None
    return {
        "decks": result.decks,
        "compared": result.compared,
        "without_list": result.without_list,
        "unresolved": list(result.unresolved),
        "own_missing": list(result.own_missing),
        "reason": result.reason,
        "rule": result.rule,
        "basis": result.basis,
        "rows": [_spread_dict(row, result) for row in result.rows],
    }


def _rate(value, interval, sample: int, noun: str) -> str:
    if value is None:
        return f"n/a ({sample} {noun})"
    span = "" if interval is None else f" (likely {percent(interval[0])} to {percent(interval[1])})"
    return f"{percent(value)}{span}, {sample} {noun}"


def _lift_of(row) -> float:
    return row.lift if row is not None else 0.0


def _pair_line(finding, row) -> str:
    if row is None:
        return f"  {finding.label}: log odds {finding.estimate:+.3f} (likely {finding.interval[0]:.2f} to {finding.interval[1]:.2f} on the lift scale)"
    return (
        f"  {finding.label}: lift {row.lift:.2f} "
        f"({row.both} decks with both, {row.only_a} only {row.a}, {row.only_b} only {row.b})"
    )


def _delta_dict(delta) -> dict | None:
    if delta is None:
        return None
    return {
        "raw": round_value(delta.raw),
        "se": round_value(delta.se),
        "shrunk": round_value(delta.shrunk),
        "low": round_value(delta.low),
        "high": round_value(delta.high),
        "tau2": round_value(delta.tau2),
        "factor": round_value(delta.factor),
        "reason": delta.reason,
    }


def _finding_dict(finding) -> dict:
    return {
        "label": finding.label,
        "estimate": round_value(finding.estimate),
        "interval": [round_value(finding.interval[0]), round_value(finding.interval[1])],
        "p_discovery": round_value(finding.p_discovery),
        "p_confirmation": round_value(finding.p_confirmation),
        "passed_discovery": finding.passed_discovery,
        "confirmed": finding.confirmed,
        "n_discovery": finding.n_discovery,
        "n_confirmation": finding.n_confirmation,
        "reason": finding.reason,
    }


def _pair_family_dict(report: RatingReport) -> dict | None:
    if report.pairs is None:
        return None
    base = _family_dict(report.pairs)
    rows = _pair_rows(report.pairs)
    findings = []
    for finding in report.pairs.findings:
        row = rows.get(finding.label)
        entry = _finding_dict(finding)
        entry["interval_on_lift"] = entry.pop("interval")
        entry["log_odds"] = entry["estimate"]
        entry.update(
            {
                "lift": round_value(row.lift) if row else None,
                "both": row.both if row else None,
                "only_first": row.only_a if row else None,
                "only_second": row.only_b if row else None,
                "field_size": len(report.field),
            }
        )
        findings.append(entry)
    base["findings"] = findings
    return base


def _combo_family_dict(report: RatingReport) -> dict | None:
    if report.combos is None:
        return None
    base = _family_dict(report.combos)
    known = {detail.combo_id: detail for detail in report.combos.details}
    deck = set(report.deck_cards) | set(report.field.commanders)
    findings = []
    for finding in report.combos.findings:
        detail = known.get(finding.label.split(": ")[1])
        entry = _finding_dict(finding)
        entry.update(
            {
                "decks_running": detail.decks_running if detail else None,
                "share_of_field": round_value(detail.share) if detail else None,
                "deck_runs_it": bool(detail and set(detail.pieces) <= deck),
            }
        )
        findings.append(entry)
    base["findings"] = findings
    return base


def _family_dict(result: FamilyResult | None) -> dict | None:
    if result is None:
        return None
    return {
        "family": result.family,
        "tests_run": result.tests_run,
        "passed_discovery": result.passed_discovery,
        "confirmed": result.confirmed,
        "findings": [_finding_dict(finding) for finding in result.findings],
        "skipped": list(result.skipped),
        "note": result.note,
        "wording": result.wording,
    }


def _insight_dict(item) -> dict:
    return {
        "name": item.name,
        "play_rate": round_value(item.play_rate),
        "decks_with": item.decks_with,
        "win_delta": _delta_dict(item.win_delta),
        "reason": item.reason,
    }


def _build_dict(build: Build) -> dict:
    return {
        "label": build.label,
        "index": build.index,
        "decks": build.decks,
        "share_of_field": round_value(build.share_of_field),
        "defining_cards": list(build.defining_cards),
        "win_rate": round_value(build.win_rate.value),
        "win_interval": [round_value(value) for value in build.win_interval] if build.win_interval else None,
        "conversion_rate": round_value(build.conversion_rate.value),
        "conversion_interval": [round_value(value) for value in build.conversion_interval]
        if build.conversion_interval
        else None,
        "games": build.games,
        "entries_with_cut_outcome": build.entries_with_cut_outcome,
        "leader_cards": list(build.leader_cards),
        "basis": build.basis,
        "note": build.note,
    }


def rating_row_dict(stat: CardStat) -> dict:
    """One card's rating line as plain data; unknown figures stay None."""
    return {
        "name": stat.name,
        "decks_with": stat.decks_with,
        "decks_without": stat.decks_without,
        "play_rate": round_value(stat.play_rate),
        "games_with": stat.games_with,
        "games_without": stat.games_without,
        "win_rate_with": round_value(stat.win_rate_with),
        "win_rate_without": round_value(stat.win_rate_without),
        "cut_with": round_value(stat.cut_with),
        "cut_without": round_value(stat.cut_without),
        "win_delta": _delta_dict(stat.win_delta),
        "cut_delta": _delta_dict(stat.cut_delta),
        "rating": stat.rating,
        "reasons": list(stat.reasons),
        "basis": stat.basis,
    }


def _nonland_names(resolved, commanders) -> tuple[str, ...]:
    """Unique main-deck nonland names, commanders excluded."""
    names: list[str] = []
    banned = set(commanders)
    for card in resolved.cards:
        if card.data is not None and card.data.is_land:
            continue
        name = front_face(card.entry.name)
        if name not in banned and name not in names:
            names.append(name)
    return tuple(names)


def _cards_analysed(report: RatingReport) -> dict:
    names = report.nonland_cards or report.deck_cards
    analysed = sum(1 for name in names if name in report.stats)
    return {"analysed": analysed, "total": len(names), "basis": "counted", "scope": "nonland cards"}


def _to_dict(report: RatingReport) -> dict:
    field = report.field
    start, end = field.snapshot_span if field.snapshot_span else (None, None)
    groups = report.groups
    closest, similarity = report.closest()
    warning = None
    if len(field) < WEAK_FIELD:
        warning = f"rating and association figures are weak below {WEAK_FIELD} decks ({len(field)} decks)"
    return {
        "commander": report.commander,
        "since_days": report.since_days,
        "window": {"start": day_text(start), "end": day_text(end)},
        "field": {
            "min_players": field.min_players,
            "decks": len(field),
            "decks_with_known_cut": sum(1 for entry in field.entries if entry.cut is not None),
            "players": len({entry.player_id for entry in field.entries if entry.player_id}),
            "games": sum(
                entry.wins + entry.draws + entry.losses
                for entry in field.entries
                if None not in (entry.wins, entry.draws, entry.losses)
            ),
            "too_small": len(field) < NO_RATINGS,
            "field_too_small": len(field) < NO_RATINGS,
            "field_warning": warning,
        },
        "warnings": [
            {"kind": item.kind, "card": item.card, "detail": item.detail} for item in report.warnings
        ],
        "ratings": [rating_row_dict(stat) for stat in report.stats.values()],
        "deck_rating": deck_rating_summary({name: stat.rating for name, stat in report.stats.items()}),
        "cards_analysed": _cards_analysed(report),
        "insights": {
            "high_performers": [_insight_dict(item) for item in groups.high_performers],
            "hidden_gems": [_insight_dict(item) for item in groups.hidden_gems],
            "consider_cutting": [_insight_dict(item) for item in groups.consider_cutting],
            "popular_missing": [_insight_dict(item) for item in groups.popular_missing],
            "totals": dict(groups.totals),
            "unrated_in_deck": groups.unrated_in_deck,
            "no_usable_difference": groups.no_usable_difference,
            "rules": dict(groups.rules),
            "note": groups.note,
        },
        "associations": {
            "pairs": _pair_family_dict(report),
            "combos": _combo_family_dict(report),
            "combos_unavailable": report.combos_unavailable,
            "builds": [_build_dict(build) for build in report.builds],
            "closest_build": closest.label if closest else None,
            "closest_similarity": round_value(similarity),
        },
        "credits": list(report.credits),
        "composition": _composition_dict(report.against_field),
        "deck_combos": deck_combos_dict(report.deck_combos),
    }


def _no_commander() -> ImportFailed:
    return ImportFailed("the deck names no commander")


def _pool_associations(
    field: CommanderField, combo_cache: Path, fetch, refresh: bool
) -> tuple[FamilyResult | None, str | None]:
    """The field's pool combos as associations; a failed request is its reason, and the rest of the report prints."""
    try:
        report = field_combos(field, combo_cache, fetch, refresh)
    except (ImportFailed, UnexpectedComboResponse) as error:
        return None, str(error)
    return combo_associations(field, report), None


def rating_report(
    source: str,
    snapshot: Snapshot,
    store: CardStore,
    combo_cache: Path,
    fetch=default_fetch,
    since_days: int | None = 180,
    refresh_combos: bool = False,
    min_players: int | None = None,
) -> RatingReport:
    """Load a deck from a link or text and rate it against its field; see ``rating_report_of``."""
    return rating_report_of(
        load_deck(source, fetch),
        snapshot,
        store,
        combo_cache,
        fetch,
        since_days=since_days,
        refresh_combos=refresh_combos,
        min_players=min_players,
    )


def rating_report_of(
    deck: Deck,
    snapshot: Snapshot,
    store: CardStore,
    combo_cache: Path,
    fetch=default_fetch,
    since_days: int | None = 180,
    refresh_combos: bool = False,
    min_players: int | None = None,
) -> RatingReport:
    """Build a deck's commander field and rate its cards; a combo failure does not stop the report."""
    if not deck.commanders:
        raise _no_commander()
    commanders = commander_names(entry.name for entry in deck.commanders)
    window = windowed(snapshot, since_days, min_players)
    field = build_field(snapshot, commanders, since_days=since_days, min_players=min_players)
    covered = window_coverage(window, commanders)
    slices = commander_slices(window, commanders, field=field)
    normalised = normalise_cards((entry.name for entry in deck.cards), commanders)
    stats = card_stats(field, normalised) if field else {}
    groups = insights(field, normalised)
    pairs: FamilyResult | None = None
    combos: FamilyResult | None = None
    group_builds: tuple[Build, ...] = ()
    combos_unavailable: str | None = None
    own: DeckCombos | None = None
    deck_report: ComboReport | None = None
    if len(field) >= NO_RATINGS:
        pairs = card_pairs(field)
        group_builds = field_builds(field)
        combos, combos_unavailable = _pool_associations(field, combo_cache, fetch, refresh_combos)
        deck_report, deck_unavailable = load_deck_combos(deck, combo_cache, fetch, refresh_combos)
        own = deck_combos(field, deck, deck_report, deck_unavailable)
    resolved = resolve_deck(deck, store)  # every deck name looked up in one call, as plan 3 does
    composed = field_composition(field, composition(resolved), store.get_many) if len(field) >= NO_RATINGS else None
    warnings = tuple(legality_warnings(deck, store))
    credits = [snapshot.credit]
    if combos is not None or deck_report is not None:
        credits.append(COMBO_CREDIT)
    credits.append(CARD_CREDIT)
    return RatingReport(
        commander=commander_label(commanders),
        field=field,
        since_days=since_days,
        deck_cards=tuple(sorted(normalised)),
        nonland_cards=_nonland_names(resolved, commanders),
        stats=stats,
        groups=groups,
        pairs=pairs,
        combos=combos,
        builds=group_builds,
        warnings=warnings,
        combos_unavailable=combos_unavailable,
        credits=tuple(credits),
        against_field=composed,
        deck_combos=own,
        coverage=covered,
        slices=slices,
    )
