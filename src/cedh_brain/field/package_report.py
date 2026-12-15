"""The package report: one package analysed in one field, as labelled text and as plain data.

It joins the package analysis (``package``), the 30-day trend (``trend``), the best results (``results``) and the package
in other commanders (``elsewhere``), and prints every figure with its label and sample: counts are counted, rates and
differences are estimates with their 95% intervals, and anything unknown is "n/a (reason)", never zero. Wording is
"associated with", never causal. Only TopDeck.gg is credited: a package reads no card data, so no Scryfall credit is due.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.field.elsewhere import NO_POOLED_AVERAGE, Elsewhere, ElsewhereRow, package_elsewhere
from cedh_brain.field.field import DEFAULT_WINDOW_DAYS, build_field
from cedh_brain.field.insights import percent
from cedh_brain.field.package import NEEDS_PLAYERS, Comparison, PackageResult, analyse_package
from cedh_brain.field.presentation import TOP_DECK_CREDIT, WORDING, day_text, round_value, window_text
from cedh_brain.field.ratings import points
from cedh_brain.field.results import BEST_RESULTS_LIMIT, BestResult, best_results
from cedh_brain.field.summary import Figure
from cedh_brain.field.trend import PackageTrend, Rate, TrendSlice, package_trend
from cedh_brain.snapshot import Snapshot


def count_text(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def players_text(count: int) -> str:
    return count_text(count, "player")


def _win_sample(figure: Figure) -> str:
    wins, games = count_text(int(figure.numerator), "win"), count_text(int(figure.denominator), "game")
    return f"{wins} of {games} from {players_text(figure.players)}"


def _score_sample(figure: Figure) -> str:
    cuts = count_text(round(figure.numerator), "cut")
    return f"{cuts} of {figure.denominator:.1f} expected from {players_text(figure.players)}"


@dataclass(frozen=True)
class Kind:
    """How one comparison reads: its figure, its difference, its unit, and why a figure can be unknown."""

    show: Callable[[float], str]
    show_difference: Callable[[float], str]
    unit: str
    none_reason: str
    sample: Callable[[Figure], str]


WIN = Kind(percent, points, "points", "no games with a known record", _win_sample)
SCORE = Kind(
    lambda value: f"{value:.1f}",
    lambda value: f"{value:+.1f}",
    "score points",
    "no entries with a known cut",
    _score_sample,
)


SIDE_NO_INTERVAL = f"no interval, {NEEDS_PLAYERS}"


def _figure_text(
    figure: Figure,
    kind: Kind,
    empty_side: str = "no decks on this side",
    no_interval: str = "no interval, fewer than two players",
) -> str:
    if figure.value is None:
        reason = empty_side if figure.players == 0 else kind.none_reason
        return f"n/a ({reason})"
    spread = no_interval if figure.low is None else f"95% interval {kind.show(figure.low)} to {kind.show(figure.high)}"
    return f"{kind.show(figure.value)} ({spread}; {kind.sample(figure)}; estimate)"


def difference_text(comparison: Comparison, kind: Kind) -> str:
    if comparison.delta is None:
        return f"n/a ({comparison.reason})"
    spread = f"95% interval {kind.show_difference(comparison.low)} to {kind.show_difference(comparison.high)}"
    return f"{kind.show_difference(comparison.delta)} {kind.unit} ({spread}; estimate)"


def percent_or(value: float | None, reason: str) -> str:
    return f"n/a ({reason})" if value is None else percent(value)


def _share_line(share: float | None) -> str:
    if share is None:
        return "share of the field's decks: n/a (the field has no decks)"
    return f"share of the field's decks: {percent(share)} (counted)"


def _evidence_line(result: PackageResult) -> str:
    if result.evidence is None:
        return "evidence: none (no matching decks)"
    return f"evidence: {result.evidence} ({result.decks} matching decks)"


def _role_line(name: str, cards: tuple[str, ...], meaning: str) -> str:
    return f"{name}: {', '.join(cards)} ({meaning})" if cards else f"{name}: none"


def _rate_text(rate: Rate, unit: str) -> str:
    if rate.value is None:
        return f"n/a (no {unit} in this slice)"
    return f"{percent(rate.value)} ({rate.numerator} of {rate.denominator} {unit}, counted)"


def _slice_line(item: TrendSlice) -> str:
    return (
        f"  {day_text(item.older_edge)} to {day_text(item.newer_edge)}: {item.decks} decks, {item.matching} matching; "
        f"inclusion {_rate_text(item.inclusion, 'decks')}; "
        f"win rate matching {_rate_text(item.win_with, 'games')}, rest {_rate_text(item.win_rest, 'games')}"
    )


def _best_line(item: BestResult) -> str:
    record = "n/a (no record)" if item.wins is None else f"{item.wins}-{item.draws}-{item.losses}"
    date = day_text(item.started_at) or "no date"
    return (
        f"  {item.player_name}: {item.tournament_name}, {item.tournament_size} players, {date}; "
        f"record {record} (exact)"
    )


def _row_line(row: ElsewhereRow) -> str:
    play = percent_or(row.play_rate, "the field has no decks")
    return (
        f"  {row.label}: {row.decks} matching of {row.field_decks} decks (counted; play rate {play}); "
        f"{players_text(row.players)} (counted); evidence {row.evidence or 'none'}; "
        f"win rate difference {difference_text(row.win, WIN)}; "
        f"conversion score difference {difference_text(row.conversion, SCORE)}"
    )


@dataclass(frozen=True)
class PackageReport:
    result: PackageResult
    span: tuple[int, int] | None  # the unix seconds of the first and newest tournament the field reads
    since_days: int | None
    min_players: int | None
    from_deck: bool  # the include list came from a deck's cards
    trend: PackageTrend
    best: tuple[BestResult, ...]
    elsewhere: Elsewhere
    source_credit: str = TOP_DECK_CREDIT

    @property
    def credits(self) -> tuple[str, ...]:
        return (self.source_credit,)

    def sections(self) -> list[tuple[str, str, list[str]]]:
        return [
            ("Filter", "exact", self._filter_lines()),
            ("Package", "counted", self._package_lines()),
            ("Matching versus the rest", "estimate", self._comparison_lines()),
            ("Trend", "counted", self._trend_lines()),
            ("Best results", "exact", self._best_lines()),
            ("Elsewhere", "estimate", self._elsewhere_lines()),
        ]

    def to_dict(self) -> dict:
        return _to_dict(self)

    # ---- text

    def _filter_lines(self) -> list[str]:
        result = self.result
        lines = [f"commander: {commander_label(result.commanders)}", self._window_line(), self._size_line()]
        lines += [
            _role_line("includes", result.include, "the deck must hold all of them"),
            _role_line("excludes", result.exclude, "the deck must hold none of them"),
            _role_line("any", result.any_, "shown, never filters"),
        ]
        if self.from_deck:
            lines.append("include source: the deck's main-deck cards, without basic lands and commanders")
        lines.append("matching rule: a deck matches when it holds every include card and no exclude card")
        return lines

    def _window_line(self) -> str:
        return window_text(self.span, self.since_days)

    def _size_line(self) -> str:
        if self.min_players is None:
            return "tournaments: any size (exact)"
        return f"tournaments: at least {self.min_players} players (exact)"

    def _package_lines(self) -> list[str]:
        result = self.result
        lines = [
            f"matching decks: {result.decks} of {result.field_decks} in the field (counted)",
            _share_line(result.share),
            f"players among the matching decks: {result.players} (counted)",
            f"games of the matching decks: {result.games} (counted)",
            _evidence_line(result),
            result.evidence_rule,
            f"wording: {WORDING}.",
            f"basis: {result.basis}",
        ]
        lines += [f"any {name}: in {count} of the {result.decks} matching decks (counted)" for name, count in result.any_decks.items()]
        lines += [f"note: {note}" for note in result.notes]
        return lines

    def _comparison_lines(self) -> list[str]:
        result = self.result
        lines = []
        for label, kind, comparison, average in (
            ("win rate", WIN, result.win, result.field_win),
            ("conversion score", SCORE, result.conversion, result.field_conversion),
        ):
            lines += [
                f"{label}, matching decks: {_figure_text(comparison.with_, kind, no_interval=SIDE_NO_INTERVAL)}",
                f"{label}, rest of the field: {_figure_text(comparison.rest, kind, no_interval=SIDE_NO_INTERVAL)}",
                f"{label}, field average (includes the matching decks): {_figure_text(average, kind, 'no decks in the field')}",
                f"{label} difference, matching minus rest: {difference_text(comparison, kind)}",
            ]
        lines.append(f"reading: {result.reading}")
        return lines

    def _trend_lines(self) -> list[str]:
        trend = self.trend
        if trend.newest is None:
            return [f"no dated decks in the window; undated decks, left out: {trend.undated} (counted)"]
        lines = [
            f"newest dated deck: {day_text(trend.newest)}",
            f"undated decks, left out: {trend.undated} (counted)",
            trend.rule,
            f"basis: {trend.basis}",
        ]
        return lines + [_slice_line(item) for item in trend.slices]

    def _best_lines(self) -> list[str]:
        if not self.best:
            return ["best results: none (no matching deck with a known top cut, exact)"]
        header = f"best results: {len(self.best)} shown, best first, at most {BEST_RESULTS_LIMIT} (exact)"
        return [header] + [_best_line(item) for item in self.best]

    def _elsewhere_lines(self) -> list[str]:
        elsewhere = self.elsewhere
        lines = [NO_POOLED_AVERAGE, elsewhere.evidence_rule]
        if not elsewhere.rows:
            return lines + ["other commanders with a matching deck: none in this window (counted)"]
        lines.append(f"other commanders with a matching deck: {len(elsewhere.rows)} (counted)")
        return lines + [_row_line(row) for row in elsewhere.rows]


def package_report(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    include: Iterable[str] = (),
    exclude: Iterable[str] = (),
    any_: Iterable[str] = (),
    since_days: int | None = DEFAULT_WINDOW_DAYS,
    min_players: int | None = None,
    from_deck: bool = False,
) -> PackageReport:
    """The package report of a commander set (names, any order) over ``since_days`` and ``min_players``."""
    names = commander_names(commanders)
    include, exclude, any_ = tuple(include), tuple(exclude), tuple(any_)
    field = build_field(snapshot, names, since_days=since_days, min_players=min_players)
    return PackageReport(
        result=analyse_package(field, include, exclude, any_),
        span=field.snapshot_span,
        since_days=since_days,
        min_players=min_players,
        from_deck=from_deck,
        trend=package_trend(field, include, exclude),
        best=best_results(field, include, exclude),
        elsewhere=package_elsewhere(snapshot, include, exclude, since_days, min_players, names),
        source_credit=snapshot.credit,
    )


# ---- plain data

def figure_dict(figure: Figure) -> dict:
    return {
        "value": round_value(figure.value),
        "low": round_value(figure.low),
        "high": round_value(figure.high),
        "numerator": round_value(figure.numerator),
        "denominator": round_value(figure.denominator),
        "players": figure.players,
        "basis": "estimate",
    }


def comparison_dict(comparison: Comparison) -> dict:
    return {
        "matching": figure_dict(comparison.with_),
        "rest": figure_dict(comparison.rest),
        "difference": {
            "value": round_value(comparison.delta),
            "low": round_value(comparison.low),
            "high": round_value(comparison.high),
            "reason": comparison.reason,
            "basis": "estimate",
        },
    }


def _rate_dict(rate: Rate) -> dict:
    return {
        "value": round_value(rate.value),
        "numerator": rate.numerator,
        "denominator": rate.denominator,
        "basis": rate.basis,
    }


def _slice_dict(item: TrendSlice) -> dict:
    return {
        "from": day_text(item.older_edge),
        "to": day_text(item.newer_edge),
        "decks": item.decks,
        "matching": item.matching,
        "inclusion": _rate_dict(item.inclusion),
        "games_matching": item.games_with,
        "games_rest": item.games_rest,
        "win_rate_matching": _rate_dict(item.win_with),
        "win_rate_rest": _rate_dict(item.win_rest),
    }


def _trend_dict(trend: PackageTrend) -> dict:
    return {
        "newest": day_text(trend.newest),
        "undated": trend.undated,
        "rule": trend.rule,
        "basis": trend.basis,
        "slices": [_slice_dict(item) for item in trend.slices],
    }


def _best_dict(item: BestResult) -> dict:
    return {
        "tournament": item.tournament_name,
        "started": day_text(item.started_at),
        "tournament_size": item.tournament_size,
        "player": item.player_name,
        "wins": item.wins,
        "draws": item.draws,
        "losses": item.losses,
    }


def _row_dict(row: ElsewhereRow) -> dict:
    return {
        "commanders": list(row.commanders),
        "label": row.label,
        "matching_decks": row.decks,
        "field_decks": row.field_decks,
        "play_rate": round_value(row.play_rate),
        "players": row.players,
        "win_rate": comparison_dict(row.win),
        "conversion_score": comparison_dict(row.conversion),
        "evidence": row.evidence,
    }


def _package_dict(result: PackageResult) -> dict:
    return {
        "matching_decks": result.decks,
        "field_decks": result.field_decks,
        "share": {"value": round_value(result.share), "basis": "counted"},
        "players": result.players,
        "games": result.games,
        "evidence": result.evidence,
        "evidence_rule": result.evidence_rule,
        "any_decks": dict(result.any_decks),
        "never_seen": list(result.never_seen),
        "notes": list(result.notes),
        "basis": result.basis,
        "wording": WORDING,
    }


def _to_dict(report: PackageReport) -> dict:
    result, elsewhere = report.result, report.elsewhere
    start, end = report.span if report.span else (None, None)
    return {
        "commander": commander_label(result.commanders),
        "commanders": list(result.commanders),
        "filter": {
            "since_days": report.since_days,
            "all_time": report.since_days is None,
            "min_players": report.min_players,
            "include": list(result.include),
            "exclude": list(result.exclude),
            "any": list(result.any_),
            "from_deck": report.from_deck,
        },
        "window": {"start": day_text(start), "end": day_text(end)},
        "package": _package_dict(result),
        "matching_versus_rest": {
            "reading": result.reading,
            "win_rate": {**comparison_dict(result.win), "field_average": figure_dict(result.field_win)},
            "conversion_score": {
                **comparison_dict(result.conversion),
                "field_average": figure_dict(result.field_conversion),
            },
        },
        "trend": _trend_dict(report.trend),
        "best_results": [_best_dict(item) for item in report.best],
        "elsewhere": {
            "reason": elsewhere.reason,
            "evidence_rule": elsewhere.evidence_rule,
            "rows": [_row_dict(row) for row in elsewhere.rows],
        },
        "credits": list(report.credits),
    }
