"""Callback interface so profile recomputation can run after a staged publish."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

ProfileUpdateHook = Callable[["PublishEvent"], None]


@dataclass(frozen=True)
class PublishEvent:
    """A successfully published Pulse results revision."""

    revision: str
    previous_revision: str | None
    changed_tids: tuple[str, ...]
    known_at: int
    coverage: dict = field(default_factory=dict)
    results_status: str = "fresh"


_HOOKS: list[ProfileUpdateHook] = []


def register_profile_hook(hook: ProfileUpdateHook) -> None:
    if hook not in _HOOKS:
        _HOOKS.append(hook)


def unregister_profile_hook(hook: ProfileUpdateHook) -> None:
    if hook in _HOOKS:
        _HOOKS.remove(hook)


def clear_profile_hooks() -> None:
    _HOOKS.clear()


def registered_hooks() -> tuple[ProfileUpdateHook, ...]:
    return tuple(_HOOKS)


def emit_publish(event: PublishEvent, extra: list[ProfileUpdateHook] | None = None) -> list[str]:
    """Call registered hooks. A hook failure is recorded; the published revision stays."""
    errors: list[str] = []
    hooks = list(_HOOKS)
    if extra:
        hooks.extend(extra)
    seen: set[int] = set()
    for hook in hooks:
        marker = id(hook)
        if marker in seen:
            continue
        seen.add(marker)
        try:
            hook(event)
        except Exception as error:  # noqa: BLE001 — hooks must not roll back a good publish
            errors.append(f"{type(error).__name__}: {error}")
    return errors
