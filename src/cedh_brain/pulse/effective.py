"""Apply already-known Commander effective dates locally, on time or on wake."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from cedh_brain.pulse.clock import format_et
from cedh_brain.pulse.legality import KNOWN_CHANGES
from cedh_brain.pulse.store import PulseStore


@dataclass(frozen=True)
class EffectiveChange:
    card: str
    status: str
    effective_at: int
    source: str | None = None


def known_changes(extra: Iterable[Mapping[str, object]] | None = None) -> tuple[EffectiveChange, ...]:
    rows = []
    for card, payload in KNOWN_CHANGES.items():
        effective = payload.get("effective_at")
        if not isinstance(effective, int):
            continue
        rows.append(
            EffectiveChange(
                card=card,
                status=str(payload.get("status") or "unknown"),
                effective_at=effective,
                source=str(payload.get("source") or "") or None,
            )
        )
    for item in extra or ():
        effective = item.get("effective_at")
        if not isinstance(effective, int):
            continue
        rows.append(
            EffectiveChange(
                card=str(item["card"]),
                status=str(item.get("status") or "unknown"),
                effective_at=effective,
                source=str(item.get("source") or "") or None,
            )
        )
    return tuple(rows)


def apply_effective_dates(
    store: PulseStore,
    now: int,
    *,
    extra: Iterable[Mapping[str, object]] | None = None,
) -> tuple[dict, ...]:
    """Record changes whose effective instant has arrived. Does not poll a feed."""
    applied = []
    for change in known_changes(extra):
        key = f"effective.{change.card}.{change.effective_at}"
        already = store.get_meta(key) == "1"
        due = now >= change.effective_at
        row = {
            "card": change.card,
            "status": change.status,
            "effective_at": change.effective_at,
            "effective_at_et": format_et(change.effective_at),
            "source": change.source,
            "applied": due,
            "pending": not due,
        }
        if due and not already:
            store.set_meta(key, "1")
            store.set_meta("effective.revision", str(now))
            row["newly_applied"] = True
        else:
            row["newly_applied"] = False
        applied.append(row)
    return tuple(applied)


def invalidated_cards(store: PulseStore, now: int, extra: Iterable[Mapping[str, object]] | None = None) -> tuple[str, ...]:
    banned = []
    for change in known_changes(extra):
        if change.status == "banned" and now >= change.effective_at:
            banned.append(change.card)
        key = f"effective.{change.card}.{change.effective_at}"
        if store.get_meta(key) == "1" and change.status == "banned":
            banned.append(change.card)
    return tuple(dict.fromkeys(banned))
