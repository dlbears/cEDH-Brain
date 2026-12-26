"""Count mirrored events once and replace corrected facts."""

from __future__ import annotations

from cedh_brain.pulse.models import PulseEntry, PulseEvent


def canonical_key(event: PulseEvent) -> str | None:
    """Exact upstream organizer TID or a verified canonical reference. Hints never join."""
    if event.canonical_tid:
        return event.canonical_tid
    if event.source == "topdeck":
        return event.tid
    return None


def hint_tuple(event: PulseEvent) -> tuple:
    return (event.started_at, event.venue, len(event.entries), _normalize_name(event.name))


def _normalize_name(name: str) -> str:
    return " ".join(name.lower().split())


def merge_lists(primary: PulseEvent, secondary: PulseEvent) -> PulseEvent:
    """Enrich missing lists only when entry IDs match. Never join by player name."""
    secondary_by_id = {entry.entry_id: entry for entry in secondary.entries}
    primary_ids = {entry.entry_id for entry in primary.entries}
    if not primary_ids or primary_ids.isdisjoint(secondary_by_id):
        return primary
    merged = []
    changed = False
    for entry in primary.entries:
        other = secondary_by_id.get(entry.entry_id)
        if entry.cards is None and other is not None and other.cards is not None:
            merged.append(
                PulseEntry(
                    entry_id=entry.entry_id,
                    standing=entry.standing,
                    wins=entry.wins if entry.wins is not None else other.wins,
                    draws=entry.draws if entry.draws is not None else other.draws,
                    losses=entry.losses if entry.losses is not None else other.losses,
                    commanders=entry.commanders or other.commanders,
                    cards=other.cards,
                    in_cut=entry.in_cut if entry.in_cut is not None else other.in_cut,
                    deleted_user=entry.deleted_user,
                )
            )
            changed = True
        else:
            merged.append(entry)
    if not changed:
        return primary
    results_only = all(entry.cards is None for entry in merged)
    return PulseEvent(
        tid=primary.tid,
        name=primary.name,
        started_at=primary.started_at,
        top_cut=primary.top_cut,
        source=primary.source,
        competitive=primary.competitive,
        filter_version=primary.filter_version,
        entries=tuple(merged),
        cut_known=primary.cut_known or secondary.cut_known,
        results_only=results_only,
        source_revision=primary.source_revision,
        canonical_tid=primary.canonical_tid or secondary.canonical_tid,
        pooled=True,
        coverage_note=primary.coverage_note,
        venue=primary.venue,
    )


def should_replace(previous: PulseEvent | None, incoming: PulseEvent) -> bool:
    """Keep a prior complete event when the new payload is smaller or less final."""
    if previous is None:
        return True
    if previous.fingerprint() == incoming.fingerprint():
        return False
    if previous.complete and len(incoming.entries) < len(previous.entries):
        return False
    if previous.list_count > incoming.list_count:
        return False
    return True


def _mark_changed(pooled: dict[str, PulseEvent], key: str, event: PulseEvent, changed: list[str]) -> None:
    prior = pooled.get(key)
    if prior is not None and prior.fingerprint() == event.fingerprint():
        return
    if should_replace(prior, event):
        pooled[key] = event
        changed.append(key)


def reconcile_events(
    previous: dict[str, PulseEvent],
    topdeck: list[PulseEvent],
    edhtop16: list[PulseEvent],
) -> tuple[dict[str, PulseEvent], list[PulseEvent], tuple[str, ...]]:
    """Return pooled events, separate coverage rows, and changed canonical TIDs."""
    pooled: dict[str, PulseEvent] = dict(previous)
    separate: list[PulseEvent] = []
    changed: list[str] = []

    incoming_primary: dict[str, PulseEvent] = {}
    for event in topdeck:
        incoming_primary[canonical_key(event) or event.tid] = event

    mirrors: dict[str, PulseEvent] = {}
    unmatched: list[PulseEvent] = []
    for event in edhtop16:
        key = canonical_key(event)
        if key and (key in incoming_primary or key in pooled):
            mirrors[key] = event
        else:
            unmatched.append(event)

    for key, event in incoming_primary.items():
        if key in mirrors:
            event = merge_lists(event, mirrors[key])
        _mark_changed(pooled, key, event, changed)

    for key, mirror in mirrors.items():
        if key in incoming_primary:
            continue
        prior = pooled.get(key)
        if prior is None:
            continue
        _mark_changed(pooled, key, merge_lists(prior, mirror), changed)

    known_hints = {hint_tuple(event) for event in pooled.values()}
    topdeck_present = any(event.source == "topdeck" for event in pooled.values()) or bool(topdeck)
    for event in unmatched:
        key = canonical_key(event)
        if key and key not in pooled:
            _mark_changed(pooled, key, event, changed)
            continue
        if not key and not topdeck_present:
            _mark_changed(pooled, event.tid, event, changed)
            continue
        note = "unmatched mirror; kept as separate coverage"
        if hint_tuple(event) in known_hints:
            note = "hint match only; not pooled"
        separate.append(
            PulseEvent(
                tid=event.tid,
                name=event.name,
                started_at=event.started_at,
                top_cut=event.top_cut,
                source=event.source,
                competitive=event.competitive,
                filter_version=event.filter_version,
                entries=event.entries,
                cut_known=event.cut_known,
                results_only=event.results_only,
                source_revision=event.source_revision,
                canonical_tid=event.canonical_tid,
                pooled=False,
                coverage_note=note,
                venue=event.venue,
            )
        )

    return pooled, separate, tuple(dict.fromkeys(changed))


def pooled_entry_count(events: dict[str, PulseEvent]) -> int:
    return sum(len(event.entries) for event in events.values() if event.pooled)
