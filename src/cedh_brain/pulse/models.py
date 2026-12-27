"""Normalized Pulse tournament records. Entry keys are event-local."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class PulseEntry:
    entry_id: str
    standing: int | None
    wins: int | None
    draws: int | None
    losses: int | None
    commanders: tuple[str, ...]
    cards: tuple[tuple[str, int], ...] | None
    in_cut: bool | None
    deleted_user: bool = False

    @property
    def list_status(self) -> str:
        if self.cards is None:
            return "results_only"
        return "complete"


@dataclass(frozen=True)
class PulseEvent:
    tid: str
    name: str
    started_at: int | None
    top_cut: int | None
    source: str
    competitive: str
    filter_version: str
    entries: tuple[PulseEntry, ...]
    cut_known: bool
    results_only: bool
    source_revision: str
    canonical_tid: str | None = None
    pooled: bool = True
    coverage_note: str | None = None
    venue: str | None = None

    @property
    def complete(self) -> bool:
        if not self.entries:
            return False
        if self.results_only:
            return True
        return all(entry.cards is not None for entry in self.entries)

    @property
    def list_count(self) -> int:
        return sum(1 for entry in self.entries if entry.cards is not None)

    def fingerprint(self) -> str:
        payload = {
            "tid": self.tid,
            "started_at": self.started_at,
            "top_cut": self.top_cut,
            "cut_known": self.cut_known,
            "results_only": self.results_only,
            "source": self.source,
            "source_revision": self.source_revision,
            "entries": [
                {
                    "entry_id": entry.entry_id,
                    "standing": entry.standing,
                    "wins": entry.wins,
                    "draws": entry.draws,
                    "losses": entry.losses,
                    "commanders": list(entry.commanders),
                    "cards": [list(card) for card in entry.cards] if entry.cards is not None else None,
                    "in_cut": entry.in_cut,
                }
                for entry in sorted(self.entries, key=lambda item: item.entry_id)
            ],
        }
        encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        return hashlib.sha256(encoded).hexdigest()


@dataclass
class SourceHealth:
    key: str
    status: str = "inactive"
    last_attempt: int | None = None
    last_ok: int | None = None
    covered_from: int | None = None
    covered_through: int | None = None
    oldest_rotated: int | None = None
    due: int | None = None
    error: str | None = None
    disabled: bool = False
    documents: int = 0
    latest_event_at: int | None = None
    latest_complete_list_at: int | None = None
