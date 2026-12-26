"""Stage a results revision, validate it, then swap the current pointer."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from cedh_brain.pulse.models import PulseEvent
from cedh_brain.pulse.store import PulseStore


class PublishInterrupted(RuntimeError):
    """Staging finished but the revision pointer was not swapped."""


def publish_revision(
    store: PulseStore,
    events: dict[str, PulseEvent],
    separate: list[PulseEvent],
    meta: dict,
    *,
    interrupt_before_swap: bool = False,
) -> str:
    store.discard_staging()
    revision = uuid.uuid4().hex
    staged = store.staging_path(revision)
    store.write_revision(staged, events, separate, meta)
    store.validate_revision(staged)
    if interrupt_before_swap:
        raise PublishInterrupted("publish interrupted before the revision pointer swap")
    final = store.revision_path(revision)
    os.replace(staged, final)
    store.set_current_revision(revision)
    _prune_old_revisions(store)
    return revision


def recover_interrupted(store: PulseStore) -> None:
    """Drop leftover staging. The previous revision pointer stays current."""
    store.discard_staging()
    current = store.current_revision()
    if current and not store.revision_path(current).is_file():
        last_good = store.last_good_revision()
        if last_good and store.revision_path(last_good).is_file():
            store.set_meta("current_revision", last_good)


def _prune_old_revisions(store: PulseStore) -> None:
    keep = {store.current_revision(), store.last_good_revision()}
    for path in store.revisions.glob("*.duckdb"):
        if path.stem not in keep:
            path.unlink()


def current_revision_file(store: PulseStore) -> Path | None:
    revision = store.current_revision()
    if not revision:
        return None
    path = store.revision_path(revision)
    return path if path.is_file() else None
