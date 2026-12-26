"""Associations inside one commander's field: card pairs, combos and builds.

Card pairs are the 2x2 table of two cards over the field's decks. The statistic is the log odds ratio with the
Haldane correction, ``L = ln(((both + .5)(neither + .5)) / ((only_a + .5)(only_b + .5)))``, with
``se = sqrt(sum 1/(cell + .5))``; the likely range is ``exp(L +- 1.96 se)``. Pairs are found with Python-int bit
vectors (one int per card, one bit per deck): ``(a & b).bit_count()`` gives a pair's co-occurrence without touching
individual decks, so 500 candidate cards cost about 125,000 ANDs, not 500 x 3,500 deck lookups.

Combos are tested from the deck side: a deck runs a combo when it holds every piece (front-face names; the
commander counts). Win rate and top-cut rate of the decks running a combo against the rest are two families, each
guarded by ``safeguards.guard``.

Builds group decks by the non-staple cards they share: a deterministic leader clustering in ``(tid, player_id)``
order, Jaccard similarity ``>= similarity`` to a build's first deck, groups below ``min_size`` merged into "other".
Builds are descriptions, not tests: their likely ranges are printed, and two builds whose ranges overlap are not a
finding.

Every test runs in a discovery half and is confirmed in a held-out half of whole tournaments
(``safeguards.split_by_tournament``); results are "associated with", never causes, and each family result states
how many tests were run, passed discovery and were confirmed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable, Sequence

from cedh_brain.combos import ComboReport
from cedh_brain.field.estimates import Ratio, difference, normal_interval, ratio_estimate
from cedh_brain.field.field import CommanderField, cluster_key
from cedh_brain.snapshot import front_face
from cedh_brain.field.safeguards import Candidate, FamilyResult, Finding, guard, split_by_tournament

BUILD_NOTE = (
    "a group found by card overlap, not a named archetype; builds whose likely ranges overlap are not a finding"
)


@dataclass(frozen=True)
class PairAssociation:
    a: str
    b: str
    both: int
    only_a: int
    only_b: int
    neither: int
    log_odds: float
    se: float
    lift: float
    half: str = "discovery"
    confirmed: bool = False


@dataclass(frozen=True)
class ComboAssociation:
    combo_id: str
    pieces: tuple[str, ...]
    decks_running: int
    share: float
    win_difference: tuple[float, tuple[float, float]] | None = None
    cut_difference: tuple[float, tuple[float, float]] | None = None
    win_confirmed: bool = False
    cut_confirmed: bool = False
    note: str | None = None


@dataclass(frozen=True)
class Build:
    index: int
    label: str
    decks: int
    share_of_field: float
    defining_cards: tuple[str, ...]
    win_rate: Ratio
    win_interval: tuple[float, float] | None
    conversion_rate: Ratio
    conversion_interval: tuple[float, float] | None
    games: int
    entries_with_cut_outcome: int
    leader_cards: tuple[str, ...] = ()
    basis: str = "estimate"
    note: str = BUILD_NOTE


def _halves(field: CommanderField) -> tuple[list[int], list[int]]:
    discovery, confirmation = split_by_tournament({entry.tid for entry in field.entries})
    left = [i for i, entry in enumerate(field.entries) if entry.tid in discovery]
    right = [i for i, entry in enumerate(field.entries) if entry.tid in confirmation]
    return left, right


# ---- card pairs


def _bits(entries: Sequence, cards: Sequence[str], index: Iterable[int]) -> dict[str, int]:
    wanted = set(cards)
    bits: dict[str, int] = {}
    for position in index:
        bit = 1 << position
        for card in entries[position].cards & wanted:
            bits[card] = bits.get(card, 0) | bit
    return bits


def log_odds(both: int, only_a: int, only_b: int, neither: int) -> float:
    """Log odds ratio with the Haldane correction, ``ln(((both+.5)(neither+.5)) / ((only_a+.5)(only_b+.5)))``."""
    return math.log(((both + 0.5) * (neither + 0.5)) / ((only_a + 0.5) * (only_b + 0.5)))


def log_odds_se(both: int, only_a: int, only_b: int, neither: int) -> float:
    """Standard error of the corrected log odds: ``sqrt(sum 1/(cell + .5))``."""
    return math.sqrt(sum(1 / (cell + 0.5) for cell in (both, only_a, only_b, neither)))


def lift(both: int, only_a: int, only_b: int, size: int) -> float:
    """Observed over expected co-occurrence: ``both * N / ((both + only_a)(both + only_b))``."""
    return both * size / ((both + only_a) * (both + only_b))


def _pair_row(a: str, b: str, bits: dict[str, int], size: int, min_both: int) -> PairAssociation | None:
    # both cards are eligible in this half (a non-zero deck count), so each has an entry in ``bits``
    a_bits, b_bits = bits[a], bits[b]
    both = (a_bits & b_bits).bit_count()
    if both < min_both:
        return None
    only_a = a_bits.bit_count() - both
    only_b = b_bits.bit_count() - both
    neither = size - both - only_a - only_b
    return PairAssociation(
        a, b, both, only_a, only_b, neither,
        log_odds(both, only_a, only_b, neither),
        log_odds_se(both, only_a, only_b, neither),
        lift(both, only_a, only_b, size),
    )  # fmt: skip


def _label(row: PairAssociation) -> str:
    return f"{row.a} + {row.b}"


def _pair_finding(finding: Finding, row: PairAssociation) -> Finding:
    """The reason quotes the half whose numbers the finding reports (confirmation when confirmed)."""
    """The guard's numbers are on the log-odds scale; the likely range is reported on the lift scale."""
    return replace(
        finding,
        interval=(math.exp(finding.interval[0]), math.exp(finding.interval[1])),
        reason=_pair_reason(row),
    )


def _pair_reason(row: PairAssociation) -> str:
    direction = "more" if row.lift >= 1 else "less"
    return (
        f"appear together {direction} often than chance (lift {row.lift:.2f}; "
        f"{row.both} decks with both, {row.only_a} only {row.a}, {row.only_b} only {row.b})"
    )


def _eligible(entries: Sequence, index: list[int], min_play_rate: float) -> list[str]:
    """Cards meeting the play rate inside this half only: the confirmation half never picks the discovery cards."""
    counts: dict[str, int] = {}
    for position in index:
        for card in entries[position].cards:
            counts[card] = counts.get(card, 0) + 1
    return sorted(card for card, count in counts.items() if count / len(index) >= min_play_rate)


def _pair_candidates(entries: Sequence, index: list[int], min_both: int, min_play_rate: float, half: str):
    cards = _eligible(entries, index, min_play_rate)
    bits = _bits(entries, cards, index)
    rows = {}
    for position, a in enumerate(cards):
        for b in cards[position + 1:]:
            row = _pair_row(a, b, bits, len(index), min_both)
            if row is not None:
                rows[_label(row)] = replace(row, half=half)
    return [Candidate(label, row.log_odds, row.se, row.both) for label, row in rows.items()], rows


def card_pairs(field: CommanderField, *, min_play_rate: float = 0.10, min_both: int = 20) -> FamilyResult:
    """Pairs of cards seen together (or apart) more than chance, guarded by discovery and confirmation halves."""
    if not field:
        return guard("card pairs", [], [])
    left, right = _halves(field)
    discovery, rows = _pair_candidates(field.entries, left, min_both, min_play_rate, "discovery")
    confirmation, confirmed_rows = _pair_candidates(field.entries, right, min_both, min_play_rate, "confirmation")
    result = guard("card pairs", discovery, confirmation, min_decks=min_both)
    findings = tuple(_pair_finding(finding, confirmed_rows.get(finding.label) or rows[finding.label]) for finding in result.findings)
    passed = {finding.label for finding in (*result.findings, *result.unconfirmed)}
    winners = {finding.label for finding in result.findings}
    details = tuple(
        replace(row, confirmed=label in winners)
        for label in passed
        for row in (rows[label], confirmed_rows.get(label))
        if row is not None
    )
    return replace(result, findings=findings, details=details)


# ---- combos


def _combo_items(field: CommanderField, positions: Sequence[int], keys: Sequence[str], running: set[int], cut: bool):
    with_items, without_items = [], []
    for position in positions:
        entry = field.entries[position]
        if cut:
            item = None if entry.cut is None else (int(entry.cut), 1)
        else:
            known = None not in (entry.wins, entry.draws, entry.losses)
            games = (entry.wins + entry.draws + entry.losses) if known else 0
            item = (entry.wins, games) if games > 0 else None
        if item is None:
            continue
        (with_items if position in running else without_items).append((keys[position], *item))
    return with_items, without_items


def _combo_side(field, keys, positions, running, cut, support):
    """One half's difference; ``support`` is the smaller side's deck count inside that half."""
    with_items, without_items = _combo_items(field, positions, keys, running, cut)
    difference_ = difference(with_items, without_items)
    # ``difference`` sets delta and se together (both None or both numbers), so one None check is enough
    if difference_.delta is None or difference_.se <= 0:
        return None
    return Candidate("", difference_.delta, difference_.se, support), difference_


def _combo_pieces(combo) -> tuple[str, ...]:
    return tuple(front_face(piece) for piece in combo.cards)


def _combo_running(decks, pieces) -> set[int]:
    wanted = set(pieces)
    return {position for position, cards in enumerate(decks) if wanted <= cards}


def _combo_skip_note(running, total, pieces, all_cards, min_with, min_without) -> str | None:
    if len(running) >= min_with and total - len(running) >= min_without:
        return None
    missing = sorted(set(pieces) - all_cards)
    if missing:
        return f"no deck holds every piece (missing {', '.join(missing)})"
    return f"only {len(running)} of {total} decks run it (need {min_with} running and {min_without} not)"


def _combo_half(field, keys, positions, running, cut, tag, combo_id, label, bucket):
    """One half of one statistic: adds its candidate to the bucket and returns its (estimate, interval)."""
    in_half = sum(1 for position in positions if position in running)
    support = min(in_half, len(positions) - in_half)
    side = _combo_side(field, keys, positions, running, cut, support)
    if side is None:
        return None
    candidate, difference_ = side
    bucket.append(replace(candidate, label=f"{tag}: {combo_id}: {label}"))
    return difference_.delta, normal_interval(difference_.delta, difference_.se)


def _combo_row(field, keys, halves, running, combo, label, buckets) -> ComboAssociation:
    """One combo with enough decks: fills the candidate buckets and returns its detail row."""
    row = ComboAssociation(combo.id, _combo_pieces(combo), len(running), len(running) / len(field))
    for tag, cut, pair in (("win", False, buckets["win"]), ("cut", True, buckets["cut"])):
        found = []
        for positions, bucket in zip(halves, pair):
            span = _combo_half(field, keys, positions, running, cut, tag, combo.id, label, bucket)
            if span is not None:
                found.append(span)
        if found:
            row = replace(row, **{f"{tag}_difference": found[-1]})
    return row


def _mark_confirmed(details, confirmed) -> list[ComboAssociation]:
    win_ids = {label.split(": ")[1] for label in confirmed if label.startswith("win: ")}
    cut_ids = {label.split(": ")[1] for label in confirmed if label.startswith("cut: ")}
    return [
        replace(detail, win_confirmed=detail.combo_id in win_ids, cut_confirmed=detail.combo_id in cut_ids)
        for detail in details
    ]


def _empty_combo_family() -> FamilyResult:
    return FamilyResult(
        family="combo win rate / combo top cut",
        tests_run=0,
        passed_discovery=0,
        confirmed=0,
        findings=(),
        unconfirmed=(),
        skipped=(),
        note="no field data: the field has no decks",
        rules="no tests run: the field has no decks. Findings would be 'associated with', never causes.",
    )


def _combo_details(field, combos, min_with, min_without, keys, decks, halves, buckets):
    """Each combo's skipped reason or its detail row, with its candidates added to the four buckets."""
    details, skipped = [], []
    all_cards = set().union(*decks) if decks else set()
    for combo in combos.included:
        pieces = _combo_pieces(combo)
        running = _combo_running(decks, pieces)
        label = " + ".join(pieces)
        note = _combo_skip_note(running, len(field), pieces, all_cards, min_with, min_without)
        if note is None:
            details.append(_combo_row(field, keys, halves, running, combo, label, buckets))
        else:
            skipped.append(f"combo {label}: {note}")
            details.append(ComboAssociation(combo.id, pieces, len(running), len(running) / len(field), note=note))
    return details, tuple(skipped)


def combo_associations(
    field: CommanderField,
    combos: ComboReport,
    *,
    min_with: int = 20,
    min_without: int = 20,
) -> FamilyResult:
    """Run each combo's win rate and top-cut difference through the guard; skip combos with too few decks."""
    if not field:
        return _empty_combo_family()
    keys = [cluster_key(index, entry) for index, entry in enumerate(field.entries)]
    commanders = set(field.commanders)
    decks = [{front_face(card) for card in entry.cards} | commanders for entry in field.entries]
    halves = _halves(field)
    buckets: dict[str, tuple[list, list]] = {"win": ([], []), "cut": ([], [])}
    details, skipped = _combo_details(field, combos, min_with, min_without, keys, decks, halves, buckets)
    minimum = min(min_with, min_without)
    win = guard("combo win rate", buckets["win"][0], buckets["win"][1], min_decks=minimum)
    cut = guard("combo top cut", buckets["cut"][0], buckets["cut"][1], min_decks=minimum)
    confirmed = {finding.label for finding in (*win.findings, *cut.findings)}
    return FamilyResult(
        family="combo win rate / combo top cut",
        tests_run=win.tests_run + cut.tests_run,
        passed_discovery=win.passed_discovery + cut.passed_discovery,
        confirmed=win.confirmed + cut.confirmed,
        findings=win.findings + cut.findings,
        unconfirmed=win.unconfirmed + cut.unconfirmed,
        skipped=skipped + win.skipped + cut.skipped,
        wording="associated with",
        rules=win.rules + " " + cut.rules,
        details=tuple(_mark_confirmed(details, confirmed)),
    )


# ---- builds


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _interval(ratio: Ratio) -> tuple[float, float] | None:
    if ratio.value is None or ratio.variance is None:
        return None
    return normal_interval(ratio.value, math.sqrt(ratio.variance))


def _build_ratios(field: CommanderField, members: Sequence[int], keys: Sequence[str]):
    win_items, cut_items = [], []
    games = cuts = 0
    for position in members:
        entry = field.entries[position]
        if None not in (entry.wins, entry.draws, entry.losses):
            played = entry.wins + entry.draws + entry.losses
            if played:
                win_items.append((keys[position], entry.wins, played))
                games += played
        if entry.cut is not None:
            cut_items.append((keys[position], int(entry.cut), 1))
            cuts += 1
    return ratio_estimate(win_items), ratio_estimate(cut_items), games, cuts


def _defining_cards(field: CommanderField, members: Sequence[int], staples: frozenset[str]) -> tuple[str, ...]:
    inside: dict[str, int] = {}
    for position in members:
        for card in field.entries[position].cards:
            inside[card] = inside.get(card, 0) + 1
    field_counts: dict[str, int] = {}
    for entry in field.entries:
        for card in entry.cards:
            field_counts[card] = field_counts.get(card, 0) + 1
    scored = [
        (inside[card] / len(members) - field_counts[card] / len(field), card)
        for card in inside
        if card not in staples
    ]
    strongest = sorted((-difference_, card) for difference_, card in scored if difference_ >= 0.5)
    return tuple(card for _, card in strongest[:8])


def _groups(field: CommanderField, staples: frozenset[str], similarity: float) -> list[tuple[frozenset[str], list[int]]]:
    # (tid, player_id) order; entries with equal keys keep their field order (Python's stable sort), so the leader
    # of a build made of identical-key decks is the first such deck in the field
    ordered = sorted(range(len(field.entries)), key=lambda i: (field.entries[i].tid, field.entries[i].player_id))
    sets = {position: frozenset(field.entries[position].cards - staples) for position in ordered}
    groups: list[tuple[frozenset[str], list[int]]] = []
    for position in ordered:
        for leader, members in groups:
            if _jaccard(sets[position], leader) >= similarity:
                members.append(position)
                break
        else:
            groups.append((sets[position], [position]))
    return groups


def _build(
    field: CommanderField, index: int, label: str, members: Sequence[int], keys, staples, leader: frozenset[str] = frozenset()
) -> Build:
    win_rate, conversion, games, cuts = _build_ratios(field, members, keys)
    return Build(
        index=index,
        label=label,
        decks=len(members),
        share_of_field=len(members) / len(field),
        defining_cards=_defining_cards(field, members, staples),
        win_rate=win_rate,
        win_interval=_interval(win_rate),
        conversion_rate=conversion,
        conversion_interval=_interval(conversion),
        games=games,
        entries_with_cut_outcome=cuts,
        leader_cards=tuple(sorted(leader)),
    )


def staple_cards(field: CommanderField, staple_rate: float = 0.60) -> frozenset[str]:
    """Cards in at least ``staple_rate`` of the field's decks (the threshold is inclusive)."""
    if not field:
        return frozenset()
    counts: dict[str, int] = {}
    for entry in field.entries:
        for card in entry.cards:
            counts[card] = counts.get(card, 0) + 1
    return frozenset(card for card, count in counts.items() if count / len(field) >= staple_rate)


def builds(
    field: CommanderField, *, staple_rate: float = 0.60, min_size: int = 25, similarity: float = 0.5
) -> tuple[Build, ...]:
    """Groups of decks sharing non-staple cards; the small ones are merged into a last "other" group."""
    if not field:
        return ()
    staples = staple_cards(field, staple_rate)
    groups = _groups(field, staples, similarity)
    keys = [cluster_key(index, entry) for index, entry in enumerate(field.entries)]
    big = [group for group in groups if len(group[1]) >= min_size]
    small = [position for _, members in groups if len(members) < min_size for position in members]
    result = [
        _build(field, index, f"Build {index + 1}", members, keys, staples, leader)
        for index, (leader, members) in enumerate(big)
    ]
    if small:
        result.append(_build(field, len(big), "other", small, keys, staples))
    return tuple(result)


def field_builds(field: CommanderField) -> tuple[Build, ...]:
    """Builds for Meta, Draft and ratings: small fields keep every group instead of one "other" pile."""
    return builds(field, min_size=1 if len(field) < 25 else 25)
