"""Inclusion movement between adjacent windows, with headline suppression rules."""
from __future__ import annotations

from dataclasses import dataclass

from cedh_brain.pulse.lists import Registration, inclusion
from cedh_brain.snapshot import front_face

FIELD_PP = 1.0
FIELD_NAMED = 500
CARD_PP = 5.0
CARD_LISTS = 30
CARD_SUPPORT = 5
CARD_EVENTS = 3
COVERAGE_SWING = 10.0


@dataclass(frozen=True)
class Movement:
    card: str
    previous: tuple[int, int]
    recent: tuple[int, int]
    previous_rate: float | None
    recent_rate: float | None
    delta_pp: float | None
    supporting_lists: int
    supporting_events: int
    headline: bool
    suppressed: str | None


def rate(pair: tuple[int, int]) -> float | None:
    num, den = pair
    return None if den == 0 else num / den


def card_movement(
    previous: list[Registration],
    recent: list[Registration],
    card: str,
    *,
    legality_boundary: bool = False,
    unmatched_provider: bool = False,
) -> Movement:
    prev = inclusion(previous, card)
    rec = inclusion(recent, card)
    prev_rate = rate(prev)
    rec_rate = rate(rec)
    delta = None if prev_rate is None or rec_rate is None else (rec_rate - prev_rate) * 100
    face = front_face(card)
    supporting = [row for row in recent if row.complete and face in row.cards]
    events = {row.tid for row in supporting}
    fingerprints = {row.fingerprint for row in supporting}
    suppressed = _suppress(
        previous,
        recent,
        delta,
        rec,
        len(fingerprints),
        len(events),
        legality_boundary=legality_boundary,
        unmatched_provider=unmatched_provider,
    )
    headline = suppressed is None and delta is not None and abs(delta) >= CARD_PP
    return Movement(
        card=face,
        previous=prev,
        recent=rec,
        previous_rate=prev_rate,
        recent_rate=rec_rate,
        delta_pp=delta,
        supporting_lists=len(fingerprints),
        supporting_events=len(events),
        headline=headline,
        suppressed=suppressed,
    )


def field_share_movement(previous_named: int, previous_field: int, recent_named: int, recent_field: int) -> dict:
    prev = None if previous_field == 0 else previous_named / previous_field
    rec = None if recent_field == 0 else recent_named / recent_field
    delta = None if prev is None or rec is None else (rec - prev) * 100
    headline = (
        delta is not None
        and abs(delta) >= FIELD_PP
        and previous_named >= FIELD_NAMED
        and recent_named >= FIELD_NAMED
    )
    return {
        "previous": (previous_named, previous_field),
        "recent": (recent_named, recent_field),
        "delta_pp": delta,
        "headline": headline,
    }


def _suppress(
    previous: list[Registration],
    recent: list[Registration],
    delta: float | None,
    rec: tuple[int, int],
    supporting_lists: int,
    supporting_events: int,
    *,
    legality_boundary: bool,
    unmatched_provider: bool,
) -> str | None:
    if legality_boundary:
        return "legality boundary"
    if unmatched_provider:
        return "unmatched provider transition"
    prev_n = sum(1 for row in previous if row.complete)
    rec_n = sum(1 for row in recent if row.complete)
    if prev_n and rec_n:
        coverage_change = abs(rec_n - prev_n) / prev_n * 100
        if coverage_change > COVERAGE_SWING:
            return "coverage change over 10 percentage points"
    if rec_n < CARD_LISTS or prev_n < CARD_LISTS:
        return "fewer than 30 complete lists in a window"
    if supporting_lists < CARD_SUPPORT or supporting_events < CARD_EVENTS:
        return "fewer than 5 distinct lists across 3 events"
    if delta is None:
        return "missing denominator"
    return None


def one_vote_rates(rows: list[Registration], card: str) -> dict[str, tuple[int, int]]:
    """Rerun inclusion with one vote per exact list and per event."""
    face = front_face(card)
    complete = [row for row in rows if row.complete]
    by_list: dict[frozenset[str], bool] = {}
    by_event: dict[str, list[bool]] = {}
    for row in complete:
        present = face in row.cards
        by_list[row.fingerprint] = by_list.get(row.fingerprint, False) or present
        by_event.setdefault(row.tid, []).append(present)
    list_hits = sum(1 for present in by_list.values() if present)
    event_hits = sum(1 for flags in by_event.values() if any(flags))
    return {"per_list": (list_hits, len(by_list)), "per_event": (event_hits, len(by_event))}
