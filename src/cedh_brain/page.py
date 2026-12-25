"""Data for the read-only page.

Counts of saved records are exact. Rates, shares and scores are estimates from
those records, so each carries the number of entries or games behind it.
"""
from __future__ import annotations

from collections import Counter
from typing import Iterable

from cedh_brain.commanders import commander_identity, commander_label

from cedh_brain.field.slices import commander_slices
from cedh_brain.fieldstats import (
    commander_entries,
    conversion_rate,
    conversion_score,
    coverage,
    deck_entries,
    draw_rate,
    entry_stats,
    is_reliable,
    meta_share,
    selection_gap,
    window_coverage,
    win_rate,
)
from cedh_brain.snapshot import Snapshot, is_complete

ATTRIBUTION = "Data provided by TopDeck.gg"


def _rate(value: float | None) -> float | None:
    return None if value is None else round(100 * value, 1)


def gap_with_samples(snapshot: Snapshot) -> dict | None:
    gap = selection_gap(snapshot)
    if gap is None:
        return None
    known = [
        standing
        for tournament in snapshot.tournaments()
        if tournament.top_cut and tournament.cut_known
        for standing in tournament.standings
    ]
    covered = [standing for standing in known if is_complete(standing)]
    rates = {key: _rate(gap[key]) for key in gap}
    return {**rates, "covered entries": len(covered), "all entries": len(known)}


def summary_data(snapshot: Snapshot, *, revision: str | None = None) -> dict:
    deck_coverage = coverage(snapshot)
    deck_coverage["share"] = _rate(deck_coverage["share"])
    tournaments = snapshot.tournaments()
    span = snapshot.span()
    return {
        "tournaments": len(tournaments),
        "span": span,
        "coverage": deck_coverage,
        "selection gap": gap_with_samples(snapshot),
        "credit": snapshot.credit,
        "revision": revision,
        "last event": None if span is None else span[1],
        "import time": None,
        "import time reason": "import time unknown",
        "positive cut tournaments": sum(1 for tournament in tournaments if tournament.cut_known and tournament.top_cut),
        "zero cut tournaments": sum(1 for tournament in tournaments if tournament.cut_known and not tournament.top_cut),
        "unknown cut tournaments": sum(1 for tournament in tournaments if not tournament.cut_known),
    }


def commander_data(snapshot: Snapshot, commander: str | Iterable[str], limit: int = 20) -> dict | None:
    """The report of a commander: a label (``"A / B"``) or the names of its set; only decks of exactly that set."""
    commanders = commander_identity(commander)
    pairs = commander_entries(snapshot, commanders)
    stats = entry_stats(pairs)
    if stats is None:
        return None
    complete = [standing for _, standing in pairs if is_complete(standing)]
    counts = Counter(
        name for standing in complete for name, _, _ in (standing.cards or ())
    )
    cards = [
        {"name": name, "with": count, "of": len(complete)}
        for name, count in counts.most_common(limit)
    ]
    all_entries = len(deck_entries(snapshot))
    score = conversion_score(stats)
    return {
        "commander": commander_label(commanders),
        "entries": stats.entries,
        "reliable": is_reliable(stats.entries),
        "win rate": _rate(win_rate(stats)),
        "win rate basis": "counted",
        "draw rate": _rate(draw_rate(stats)),
        "draw rate basis": "counted",
        "games": stats.wins + stats.draws + stats.losses,
        "top cuts": stats.top_cuts,
        "conversion rate": _rate(conversion_rate(stats)),
        "known cuts": stats.known_cut_entries,
        "conversion score": None if score is None else round(score, 1),
        "expected top cuts": round(stats.expected_top_cuts, 1),
        "meta share": _rate(meta_share(snapshot, commanders)),
        "all entries": all_entries,
        "complete decks": len(complete),
        "coverage": window_coverage(snapshot, commanders).to_dict(),
        "slices": commander_slices(snapshot, commanders).to_dict(),
        "cards": cards,
        "populations": {
            "participation": {
                "label": "entries naming this exact commander set",
                "entries": stats.entries,
            },
            "lists": {
                "label": "complete 100-card entries",
                "entries": len(complete),
            },
        },
        "conversion rate population": "eligible entries in tournaments with a known top cut",
        "conversion score population": "eligible entries in tournaments with a known top cut",
        "win rate population": "recorded wins, draws and losses",
        "draw rate population": "recorded wins, draws and losses",
        "meta share population": "entries naming a commander",
    }
