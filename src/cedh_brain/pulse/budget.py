"""Hosted-model budget and retention guards. No paid fallback."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class DispatchBudget:
    included_quota: bool
    retention_compatible: bool
    overage: bool = False
    paid_fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "included_quota": self.included_quota,
            "retention_compatible": self.retention_compatible,
            "overage": self.overage,
            "paid_fallback": False,
        }


@dataclass
class DispatchLog:
    attempts: int = 0
    dispatches: int = 0
    skipped: int = 0
    paid_fallback: int = 0
    failures: int = 0


def may_dispatch(budget: DispatchBudget) -> bool:
    if budget.paid_fallback:
        return False
    if budget.overage:
        return False
    return bool(budget.included_quota and budget.retention_compatible)


def dispatch_hosted(
    budget: DispatchBudget,
    call: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    payload: Mapping[str, Any],
    log: DispatchLog | None = None,
) -> Mapping[str, Any] | None:
    """Call the hosted adapter only when included quota and retention both allow it."""
    tracker = log if log is not None else DispatchLog()
    tracker.attempts += 1
    if not may_dispatch(budget):
        tracker.skipped += 1
        return None
    try:
        result = call(payload)
    except Exception:
        tracker.failures += 1
        raise
    tracker.dispatches += 1
    return result


def budget_from_settings(settings: Any) -> DispatchBudget:
    return DispatchBudget(
        included_quota=bool(getattr(settings, "included_quota", True)),
        retention_compatible=bool(getattr(settings, "retention_compatible", True)),
        overage=False,
        paid_fallback=False,
    )
