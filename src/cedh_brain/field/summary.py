"""The field's own figures: the yardstick every package and card analysis is read against.

Same definitions as the card ratings: win rate = wins / games (draws in the denominator, entries with an unknown
record add no games); draw rate = draws / games for those same entries. Conversion score = 100 x cuts / expected
cuts, over the entries with a known cut, each expecting top cut size / tournament size of a cut. A Swiss standing is
not a cut. Intervals are player-clustered 95% normal intervals from the single
``estimates.ratio_from_cluster_sums``. The ratios are "counted"; the intervals are "estimate".
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from cedh_brain.field.estimates import Ratio, normal_interval, ratio_from_cluster_sums
from cedh_brain.field.field import CommanderField, FieldEntry, cluster_key
from cedh_brain.field.ratings import Item, Sums, cluster_sums, win_item

BASIS = "counted for the ratios, estimate for the intervals"
CONVERSION_SCALE = 100.0


@dataclass(frozen=True)
class Figure:
    """A clustered ratio: its value, 95% interval (None when not estimable), and the counts it stands on."""

    value: float | None
    low: float | None
    high: float | None
    numerator: float
    denominator: float
    players: int


@dataclass(frozen=True)
class FieldSummary:
    decks: int
    players: int
    games: int
    win: Figure
    draw: Figure
    cut_entries: int
    cuts: int
    expected_cuts: float
    cut_rate: float | None
    conversion: Figure  # a score: 100 means as many cuts as expected
    basis: str = BASIS


@dataclass(frozen=True)
class EntryItems:
    """Per-entry cluster keys and items of a field, the input of every sum below."""

    keys: tuple[str, ...]
    win: tuple[Item, ...]
    draw: tuple[Item, ...]
    conversion: tuple[Item, ...]


def draw_item(entry: FieldEntry) -> Item:
    """Draws and games of one entry. None when the record is unknown or the entry played no games."""
    if None in (entry.wins, entry.draws, entry.losses):
        return None
    games = entry.wins + entry.draws + entry.losses
    return (entry.draws, games) if games > 0 else None


def conversion_item(entry: FieldEntry) -> Item:
    if entry.cut is None or not entry.tournament_size or not entry.top_cut:
        return None
    return (int(entry.cut), entry.top_cut / entry.tournament_size)


def entry_items(field: CommanderField) -> EntryItems:
    entries = field.entries
    keys = tuple(cluster_key(index, entry) for index, entry in enumerate(entries))
    return EntryItems(
        keys,
        tuple(map(win_item, entries)),
        tuple(map(draw_item, entries)),
        tuple(map(conversion_item, entries)),
    )


def figure(ratio: Ratio, scale: float = 1.0, *, lone_value: bool = False) -> Figure:
    """``lone_value`` keeps the point value of a single player (no interval); a conversion score needs two."""
    value = ratio.value
    if value is None and lone_value and ratio.denominator:
        value = ratio.numerator / ratio.denominator
    if value is None:
        return Figure(None, None, None, ratio.numerator, ratio.denominator, ratio.clusters)
    if ratio.variance is None:
        return Figure(scale * value, None, None, ratio.numerator, ratio.denominator, ratio.clusters)
    low, high = normal_interval(value, math.sqrt(ratio.variance))
    return Figure(scale * value, scale * low, scale * high, ratio.numerator, ratio.denominator, ratio.clusters)


def win_figure(sums: Sums) -> Figure:
    return figure(ratio_from_cluster_sums(sums), lone_value=True)


def conversion_figure(sums: Sums) -> Figure:
    return figure(ratio_from_cluster_sums(sums), CONVERSION_SCALE)


def summarize(field: CommanderField) -> FieldSummary:
    items = entry_items(field)
    everything = range(len(field.entries))
    win = cluster_sums(items.keys, items.win, everything)
    drawn = cluster_sums(items.keys, items.draw, everything)
    cut = cluster_sums(items.keys, items.conversion, everything)
    cuts = sum(int(y) for y, _ in cut.values())
    known = sum(item is not None for item in items.conversion)
    return FieldSummary(
        decks=len(field.entries),
        players=len(set(items.keys)),
        games=sum(x for _, x in win.values()),
        win=win_figure(win),
        draw=win_figure(drawn),
        cut_entries=known,
        cuts=cuts,
        expected_cuts=sum(x for _, x in cut.values()),
        cut_rate=cuts / known if known else None,
        conversion=conversion_figure(cut),
    )


# --- the dashboard's commander summary: the field figures of one commander set plus its meta share ---

from typing import TYPE_CHECKING, Iterable  # noqa: E402

if TYPE_CHECKING:  # noqa: E402
    from cedh_brain.field.slices import CommanderSlices

from cedh_brain.field.field import DEFAULT_WINDOW_DAYS, build_field, windowed  # noqa: E402
from cedh_brain.field.presentation import day_text, round_value  # noqa: E402
from cedh_brain.fieldstats import WindowCoverage, commander_entries, deck_entries, window_coverage  # noqa: E402
from cedh_brain.snapshot import Snapshot  # noqa: E402

NO_SUBMITTED_DECKS = "no deck lists in the window"


@dataclass(frozen=True)
class MetaShare:
    """Entries of exactly this commander set over the entries with a submitted deck, in the same window.

    The definition is fieldstats': a submitted deck is any standings row naming its commanders; the share is
    None only when no deck was submitted at all.
    """

    matching: int
    submitted: int
    basis: str = "counted"

    @property
    def share(self) -> float | None:
        return self.matching / self.submitted if self.submitted else None

    @property
    def reason(self) -> str | None:
        return None if self.submitted else NO_SUBMITTED_DECKS


def meta_share(window: Snapshot, commanders: Iterable[str]) -> MetaShare:
    """The meta share of a commander set inside an already-windowed snapshot."""
    return MetaShare(len(commander_entries(window, commanders)), len(deck_entries(window)))


def figure_dict(figure: Figure) -> dict:
    """One Figure as plain data: four-significant-figure values, the raw counts it stands on."""
    return {
        "value": round_value(figure.value),
        "low": round_value(figure.low),
        "high": round_value(figure.high),
        "numerator": round_value(figure.numerator),
        "denominator": round_value(figure.denominator),
        "players": figure.players,
    }


@dataclass(frozen=True)
class CommanderSummary:
    """The field summary of one commander set with its meta share; what the page's commander row shows."""

    commanders: tuple[str, ...]
    decks: int
    players: int
    games: int
    win: Figure
    draw: Figure
    conversion: Figure
    cut_entries: int
    cuts: int
    expected_cuts: float
    cut_rate: float | None
    share: MetaShare
    span: tuple[int, int] | None
    window_days: int | None
    coverage: WindowCoverage
    slices: CommanderSlices
    min_players: int | None = None
    basis: str = BASIS

    def to_dict(self) -> dict:
        return {
            "commanders": list(self.commanders),
            "decks": self.decks,
            "players": self.players,
            "games": self.games,
            "win": figure_dict(self.win),
            "draw": figure_dict(self.draw),
            "conversion": figure_dict(self.conversion),
            "cut_entries": self.cut_entries,
            "cuts": self.cuts,
            "expected_cuts": round_value(self.expected_cuts),
            "cut_rate": round_value(self.cut_rate),
            "meta_share": {
                "share": round_value(self.share.share),
                "matching": self.share.matching,
                "submitted": self.share.submitted,
                "reason": self.share.reason,
            },
            "span": None if self.span is None else [day_text(self.span[0]), day_text(self.span[1])],
            "window_days": self.window_days,
            "min_players": self.min_players,
            "coverage": self.coverage.to_dict(),
            "slices": self.slices.to_dict(),
            "basis": self.basis,
        }


def summarize_commanders(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    since_days: int | None = DEFAULT_WINDOW_DAYS,
    min_players: int | None = None,
) -> CommanderSummary:
    """The dashboard's commander figures: the field summary of the set plus its meta share, under the same filters.

    The field counts complete decks; the meta share follows fieldstats' definition over every standings row that
    names its commanders.
    """
    from cedh_brain.field.slices import commander_slices

    window = windowed(snapshot, since_days, min_players)
    field = build_field(window, commanders, since_days=None, min_players=None)
    summary = summarize(field)
    return CommanderSummary(
        field.commanders,
        summary.decks,
        summary.players,
        summary.games,
        summary.win,
        summary.draw,
        summary.conversion,
        summary.cut_entries,
        summary.cuts,
        summary.expected_cuts,
        summary.cut_rate,
        meta_share(window, commanders),
        field.snapshot_span,
        since_days,
        window_coverage(window, commanders),
        commander_slices(window, commanders, field=field),
        min_players=min_players,
    )
