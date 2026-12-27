"""48-hour Pulse scheduler: wake catch-up, one digest, local effective dates."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from cedh_brain.pulse.clock import Clock
from cedh_brain.pulse.delivery import Delivery, Lead, lead_from_mapping
from cedh_brain.pulse.effective import apply_effective_dates
from cedh_brain.pulse.refresh import RefreshWorker, TickResult
from cedh_brain.pulse.schedule import BATCH_SECONDS, next_due_after
from cedh_brain.pulse.settings import PulseSettings, load_settings


@dataclass
class ScheduleResult:
    ran: bool
    reason: str
    catch_up: bool = False
    missed_deadlines: int = 0
    digest: dict[str, Any] | None = None
    effective: tuple[dict, ...] = ()
    tick: TickResult | None = None
    next_due: int | None = None
    feed_checks: int = 0
    revision: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)


class PulseScheduler:
    def __init__(
        self,
        worker: RefreshWorker,
        *,
        clock: Clock | None = None,
        leads: Callable[[], Sequence[Lead | Mapping[str, Any]]] | None = None,
        extra_changes: Iterable[Mapping[str, object]] | None = None,
        deck_cards: Callable[[], Mapping[str, Iterable[str]]] | None = None,
        model_step: Callable[[], None] | None = None,
    ) -> None:
        self.worker = worker
        self.clock = clock if clock is not None else worker.clock
        self.delivery = Delivery(worker.store)
        self.leads = leads
        self.extra_changes = extra_changes
        self.deck_cards = deck_cards
        self.model_step = model_step
        self.settings_loader = lambda: load_settings(worker.store)

    def settings(self) -> PulseSettings:
        return self.settings_loader()

    def wake(self) -> ScheduleResult:
        """On login or wake: apply known dates, then coalesce missed cycles into one batch."""
        return self.tick(waking=True)

    def tick(self, *, waking: bool = False) -> ScheduleResult:
        now = self.clock.now()
        effective = apply_effective_dates(self.worker.store, now, extra=self.extra_changes)
        settings = self.settings()
        if not settings.enabled or settings.paused:
            return ScheduleResult(
                ran=False,
                reason="paused" if settings.paused else "disabled",
                effective=effective,
                next_due=self.worker.store.next_due(),
                revision=self.worker.store.current_revision(),
            )
        due_at = self.worker.store.next_due()
        missed = 0
        if due_at is not None and now >= due_at:
            missed = 1 + max(0, (now - due_at) // BATCH_SECONDS)
        catch_up = missed > 1 or (waking and missed >= 1)
        result = self.worker.tick()
        digest = None
        if result.ran and result.reason == "batch":
            if result.changed_tids and result.previous_revision:
                for tid in result.changed_tids:
                    self.delivery.withdraw_topic("results", f"event:{tid}", now=now, reason=f"corrected finish for {tid}")
            digest = self._digest_after_batch(now, catch_up=catch_up or missed > 1)
            self._run_model()
        elif result.ran and result.reason == "publish_interrupted":
            digest = None
        return ScheduleResult(
            ran=result.ran,
            reason=result.reason if result.ran else result.reason,
            catch_up=bool(result.ran and (catch_up or missed > 1)),
            missed_deadlines=missed if result.ran else 0,
            digest=digest,
            effective=effective,
            tick=result,
            next_due=self.worker.store.next_due(),
            feed_checks=result.feed_checks,
            revision=result.revision,
        )

    def _digest_after_batch(self, now: int, *, catch_up: bool) -> dict[str, Any] | None:
        started = int(self.worker.store.get_meta("last_batch_started_at") or now)
        leads = self._leads()
        settings = self.settings()
        decks = self.deck_cards() if self.deck_cards is not None else None
        return self.delivery.issue_digest(
            leads,
            now=now,
            batch_started_at=started,
            notifications=settings.notifications,
            source_cutoff=now,
            deck_cards=decks,
            catch_up=catch_up,
        )

    def _leads(self) -> list[Lead]:
        if self.leads is None:
            return []
        rows = []
        for item in self.leads():
            rows.append(item if isinstance(item, Lead) else lead_from_mapping(item))
        return rows

    def _run_model(self) -> None:
        if self.model_step is None:
            return
        try:
            self.model_step()
        except Exception:
            self.worker.store.set_meta("model_status", "failed")
            return
        self.worker.store.set_meta("model_status", "ok")


def elapsed_next_due(batch_started_at: int) -> int:
    return next_due_after(batch_started_at)
