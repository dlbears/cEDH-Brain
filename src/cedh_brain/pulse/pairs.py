"""One-slot list alternatives. Matching fingerprints collapse duplicate pairings; they are not witnessed swaps."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from cedh_brain.pulse.lists import Registration


@dataclass(frozen=True)
class PairMatch:
    left: frozenset[str]
    right: frozenset[str]
    outgoing: str
    incoming: str
    left_tids: tuple[str, ...]
    right_tids: tuple[str, ...]

    @property
    def list_pair_matches(self) -> int:
        return len(self.left_tids) * len(self.right_tids)


def fingerprint_groups(rows: Iterable[Registration]) -> dict[frozenset[str], list[Registration]]:
    groups: dict[frozenset[str], list[Registration]] = defaultdict(list)
    for row in rows:
        if row.complete:
            groups[row.fingerprint].append(row)
    return groups


def one_slot_pairs(rows: Iterable[Registration], outgoing: str, incoming: str) -> tuple[PairMatch, ...]:
    """Lists that differ only by ``outgoing`` versus ``incoming``. Duplicate fingerprints count once."""
    left_groups: dict[frozenset[str], list[Registration]] = defaultdict(list)
    right_groups: dict[frozenset[str], list[Registration]] = defaultdict(list)
    for row in rows:
        if not row.complete:
            continue
        cards = row.cards
        if outgoing in cards and incoming not in cards:
            left_groups[cards - {outgoing}].append(row)
        elif incoming in cards and outgoing not in cards:
            right_groups[cards - {incoming}].append(row)
    matches = []
    for key, left_rows in left_groups.items():
        right_rows = right_groups.get(key)
        if not right_rows:
            continue
        left_fp = next(iter(left_rows)).fingerprint
        right_fp = next(iter(right_rows)).fingerprint
        matches.append(
            PairMatch(
                left=left_fp,
                right=right_fp,
                outgoing=outgoing,
                incoming=incoming,
                left_tids=tuple(row.tid for row in left_rows),
                right_tids=tuple(row.tid for row in right_rows),
            )
        )
    matches.sort(key=lambda item: (sorted(item.left), sorted(item.right)))
    return tuple(matches)


def collapse_summary(matches: tuple[PairMatch, ...]) -> dict[str, int]:
    return {
        "list_pair_matches": sum(item.list_pair_matches for item in matches),
        "distinct_pairs": len(matches),
    }
