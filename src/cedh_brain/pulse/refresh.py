"""48-hour Pulse refresh: local ticks, due batches, staged publish, profile hooks."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path

from cedh_brain.pulse.clock import Clock, SystemClock
from cedh_brain.pulse.feeds.base import AccessDenied, AdapterInactive, RateLimited
from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter
from cedh_brain.pulse.hooks import PublishEvent, ProfileUpdateHook, emit_publish
from cedh_brain.pulse.models import PulseEvent, SourceHealth
from cedh_brain.pulse.publish import PublishInterrupted, publish_revision, recover_interrupted
from cedh_brain.pulse.reconcile import pooled_entry_count, reconcile_events
from cedh_brain.pulse.schedule import BATCH_SECONDS, is_due, next_due_after, search_windows, unrecoverable_gap
from cedh_brain.pulse.store import PulseStore


@dataclass
class TickResult:
    ran: bool
    reason: str
    feed_checks: int = 0
    revision: str | None = None
    previous_revision: str | None = None
    results_status: str = "stale"
    changed_tids: tuple[str, ...] = ()
    hook_errors: list[str] = field(default_factory=list)
    coverage: dict = field(default_factory=dict)


class RefreshWorker:
    def __init__(
        self,
        data_dir: Path,
        *,
        clock: Clock | None = None,
        topdeck: TopDeckAdapter | None = None,
        edhtop16: EdhTop16Adapter | None = None,
        hooks: list[ProfileUpdateHook] | None = None,
        interrupt_publish: bool = False,
        min_players: int | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.clock = clock if clock is not None else SystemClock()
        self.store = PulseStore(self.data_dir)
        self.topdeck = topdeck
        self.edhtop16 = edhtop16
        self.hooks = hooks or []
        self.interrupt_publish = interrupt_publish
        self.min_players = min_players
        self.lock_path = self.store.root / "pulse.lock"

    def close(self) -> None:
        self.store.close()

    def enable(self) -> TickResult:
        with self._lock():
            recover_interrupted(self.store)
            self.store.set_enabled(True)
            if self.store.next_due() is None:
                return self._run_batch_locked()
            return self.tick_locked()

    def tick(self) -> TickResult:
        with self._lock():
            recover_interrupted(self.store)
            return self.tick_locked()

    def tick_locked(self) -> TickResult:
        now = self.clock.now()
        enabled = self.store.enabled()
        due_at = self.store.next_due()
        if not is_due(now, due_at, enabled=enabled):
            return TickResult(
                ran=False,
                reason="disabled" if not enabled else "not_due",
                feed_checks=0,
                revision=self.store.current_revision(),
                results_status=self.results_status(),
            )
        return self._run_batch_locked()

    def status(self) -> dict:
        return {
            "enabled": self.store.enabled(),
            "next_due": self.store.next_due(),
            "revision": self.store.current_revision(),
            "results_status": self.results_status(),
            "sources": {
                "topdeck": self.store.source("topdeck").__dict__,
                "edhtop16": self.store.source("edhtop16").__dict__,
            },
            "gaps": self.store.gaps(),
        }

    def results_status(self) -> str:
        topdeck = self.store.source("topdeck")
        edh = self.store.source("edhtop16")
        healthy = [item for item in (topdeck, edh) if item.last_ok and not item.disabled]
        if not healthy:
            return "stale"
        if self.store.gaps():
            return "partial"
        now = self.clock.now()
        due = self.store.next_due()
        if due is not None and now >= due and all((item.last_ok or 0) < due for item in healthy):
            return "overdue"
        if any(item.status == "stale" for item in (topdeck, edh) if item.last_attempt):
            if not healthy:
                return "stale"
        return "fresh"

    def _run_batch_locked(self) -> TickResult:
        started = self.clock.now()
        previous_revision = self.store.current_revision()
        previous_events = self.store.read_events()
        feed_checks = 0
        topdeck_events: list[PulseEvent] = []
        edh_events: list[PulseEvent] = []
        topdeck_ok = False
        edh_ok = False

        topdeck_health = self.store.source("topdeck")
        edh_health = self.store.source("edhtop16")

        if self._source_due(topdeck_health, started) and self.topdeck is not None and self.topdeck.active():
            try:
                topdeck_events, feed_checks, topdeck_health = self._refresh_topdeck(started, previous_events, feed_checks)
                topdeck_ok = True
            except RateLimited as error:
                topdeck_health = self._defer_source(topdeck_health, started, error.retry_after, str(error))
                feed_checks += 1
            except (AccessDenied, AdapterInactive) as error:
                topdeck_health = self._fail_source(topdeck_health, started, str(error), disable=isinstance(error, AccessDenied))
                feed_checks += 1
        elif self.topdeck is None or not self.topdeck.active():
            topdeck_health.status = "inactive"
            topdeck_health.error = "TopDeck key unavailable" if self.topdeck is None or not self.topdeck.api_key else topdeck_health.error
            topdeck_health.disabled = bool(self.topdeck and self.topdeck.denied)
        self.store.save_source(topdeck_health)

        known = list(previous_events)
        known.extend(event.tid for event in topdeck_events)
        if self._source_due(edh_health, started) and self.edhtop16 is not None and self.edhtop16.active():
            try:
                edh_events, extra, edh_health = self._refresh_edhtop16(started, known, feed_checks)
                feed_checks = extra
                edh_ok = True
            except RateLimited as error:
                edh_health = self._defer_source(edh_health, started, error.retry_after, str(error))
                feed_checks += 1
            except (AccessDenied, AdapterInactive) as error:
                disable = isinstance(error, AccessDenied) or "persisted query" in str(error).lower()
                edh_health = self._fail_source(edh_health, started, str(error), disable=disable)
                if self.edhtop16.invalid_query:
                    edh_health.disabled = True
                    edh_health.status = "inactive"
                feed_checks += 1
        elif self.edhtop16 is None or not self.edhtop16.active():
            edh_health.status = "inactive"
            if self.edhtop16 is None or not getattr(self.edhtop16, "token", None):
                edh_health.error = "EDHTop16 credential unavailable"
            edh_health.disabled = bool(self.edhtop16 and (self.edhtop16.denied or self.edhtop16.invalid_query))
        self.store.save_source(edh_health)

        if not topdeck_ok:
            topdeck_events = [event for event in previous_events.values() if event.source == "topdeck"]
        if not edh_ok:
            edh_events = [event for event in previous_events.values() if event.source == "edhtop16"]

        pooled, separate, changed = reconcile_events(previous_events, topdeck_events, edh_events)
        results_status = "fresh" if (topdeck_ok or edh_ok) else "stale"
        if self.store.gaps():
            results_status = "partial" if results_status == "fresh" else results_status

        published = previous_revision
        hook_errors: list[str] = []
        should_publish = bool(changed) or previous_revision is None or topdeck_ok or edh_ok
        if should_publish:
            meta = {
                "known_at": started,
                "results_status": results_status,
                "filter_version": "edh-ge32-noleague-noteam-nocasual-v1",
                "pooled_entries": pooled_entry_count(pooled),
                "credit": "Data provided by TopDeck.gg",
            }
            try:
                published = publish_revision(
                    self.store,
                    pooled,
                    separate,
                    meta,
                    interrupt_before_swap=self.interrupt_publish,
                )
            except PublishInterrupted:
                recover_interrupted(self.store)
                self.store.set_next_due(next_due_after(started))
                return TickResult(
                    ran=True,
                    reason="publish_interrupted",
                    feed_checks=feed_checks,
                    revision=previous_revision,
                    previous_revision=previous_revision,
                    results_status=self.results_status() if previous_revision else "stale",
                    changed_tids=(),
                )
            event = PublishEvent(
                revision=published,
                previous_revision=previous_revision,
                changed_tids=changed,
                known_at=started,
                coverage={"status": results_status, "pooled_entries": pooled_entry_count(pooled)},
                results_status=results_status,
            )
            hook_errors = emit_publish(event, self.hooks)

        self.store.set_next_due(next_due_after(started))
        self.store.set_meta("last_batch_started_at", str(started))
        return TickResult(
            ran=True,
            reason="batch",
            feed_checks=feed_checks,
            revision=published,
            previous_revision=previous_revision,
            results_status=results_status,
            changed_tids=changed,
            hook_errors=hook_errors,
            coverage={"status": results_status},
        )

    def _refresh_topdeck(
        self,
        now: int,
        previous: dict[str, PulseEvent],
        feed_checks: int,
    ) -> tuple[list[PulseEvent], int, SourceHealth]:
        assert self.topdeck is not None
        health = self.store.source("topdeck")
        health.last_attempt = now
        gap = unrecoverable_gap(now, health.covered_through)
        if gap:
            self.store.add_gap("topdeck", gap[0], gap[1], "beyond 90-day recovery horizon")
        windows, oldest = search_windows(now, health.covered_through, health.oldest_rotated)
        discovered: dict[str, dict] = {}
        for start, end in windows:
            rows = self.topdeck.discover(start, end)
            feed_checks += 1
            for item in rows:
                tid = item.get("TID") or item.get("tid")
                if tid:
                    discovered[str(tid)] = item
        recheck = set(previous)
        recheck.update(self.store.incomplete_tids())
        recheck.update(discovered)
        events = self.topdeck.fetch_tids(sorted(recheck)) if recheck else []
        if recheck:
            feed_checks += 1
        health.last_ok = now
        health.status = "ok"
        health.error = None
        health.disabled = False
        health.documents = self.topdeck.documents_read
        if windows:
            health.covered_from = min(start for start, _ in windows)
            health.covered_through = now
        health.oldest_rotated = oldest
        starts = [event.started_at for event in events if event.started_at is not None]
        health.latest_event_at = max(starts) if starts else health.latest_event_at
        complete = [event.started_at for event in events if event.complete and event.started_at is not None]
        health.latest_complete_list_at = max(complete) if complete else health.latest_complete_list_at
        health.due = next_due_after(now)
        for event in events:
            self.store.remember_item("topdeck", event.tid, event.fingerprint(), now, f"https://topdeck.gg/bracket/{event.tid}")
        return events, feed_checks, health

    def _refresh_edhtop16(
        self,
        now: int,
        known_tids: list[str],
        feed_checks: int,
    ) -> tuple[list[PulseEvent], int, SourceHealth]:
        assert self.edhtop16 is not None
        health = self.store.source("edhtop16")
        health.last_attempt = now
        tids = list(dict.fromkeys(known_tids))
        if not self.edhtop16.validated and tids:
            self.edhtop16.validate(tids[0])
            feed_checks += 1
            discovered = self.edhtop16.discover()
            if discovered:
                feed_checks += 1
                tids.extend(discovered)
        events = self.edhtop16.reconcile(tids)
        feed_checks += len(tids)
        health.last_ok = now
        health.status = "ok"
        health.error = None
        health.disabled = False
        health.due = next_due_after(now)
        health.covered_through = now
        for event in events:
            self.store.remember_item("edhtop16", event.tid, event.fingerprint(), now, None)
        return events, feed_checks, health

    def _source_due(self, health: SourceHealth, now: int) -> bool:
        if health.disabled:
            return False
        if health.due is None:
            return True
        return now >= health.due

    def _defer_source(self, health: SourceHealth, now: int, retry_after: float, error: str) -> SourceHealth:
        health.last_attempt = now
        health.status = "deferred"
        health.error = error
        health.due = now + int(retry_after)
        return health

    def _fail_source(self, health: SourceHealth, now: int, error: str, *, disable: bool) -> SourceHealth:
        health.last_attempt = now
        health.status = "inactive" if disable else "stale"
        health.error = _redact(error)
        health.disabled = disable
        health.due = next_due_after(now)
        return health

    def _lock(self):
        self.lock_path.touch(exist_ok=True)
        handle = open(self.lock_path, "a+", encoding="utf-8")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        worker = self

        class _Guard:
            def __enter__(self_inner):
                return worker

            def __exit__(self_inner, *args):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                handle.close()
                return False

        return _Guard()


def _redact(text: str) -> str:
    for name in ("TOPDECK_API_KEY", "EDHTOP16_API_TOKEN"):
        secret = os.environ.get(name, "")
        if secret:
            text = text.replace(secret, "***")
    return text


def batch_interval() -> int:
    return BATCH_SECONDS
