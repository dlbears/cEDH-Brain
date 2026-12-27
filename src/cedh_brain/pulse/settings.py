"""Local Pulse settings. MCP stays off until the owner opts in."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Mapping

from cedh_brain.pulse.store import PulseStore

DEFAULTS = {
    "enabled": False,
    "paused": False,
    "notifications": False,
    "mcp_enabled": False,
    "chat": False,
    "included_quota": True,
    "retention_compatible": True,
}


@dataclass(frozen=True)
class PulseSettings:
    enabled: bool = False
    paused: bool = False
    notifications: bool = False
    mcp_enabled: bool = False
    chat: bool = False
    included_quota: bool = True
    retention_compatible: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def active(self) -> bool:
        return self.enabled and not self.paused


def load_settings(store: PulseStore) -> PulseSettings:
    values = dict(DEFAULTS)
    for key in DEFAULTS:
        raw = store.get_meta(f"setting.{key}")
        if raw is not None:
            values[key] = raw == "1"
    if store.enabled():
        values["enabled"] = True
    return PulseSettings(**values)


def save_settings(store: PulseStore, settings: PulseSettings) -> PulseSettings:
    for key, value in settings.to_dict().items():
        store.set_meta(f"setting.{key}", "1" if value else "0")
    store.set_enabled(settings.enabled and not settings.paused)
    return settings


def apply_settings(current: PulseSettings, body: Mapping[str, Any]) -> PulseSettings:
    allowed = set(DEFAULTS)
    unknown = [key for key in body if key not in allowed and key not in {"watch", "watches", "comparison"}]
    if unknown:
        raise ValueError(f"unknown setting {unknown[0]}")
    changes = {}
    for key in allowed:
        if key not in body:
            continue
        value = body[key]
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        changes[key] = value
    return replace(current, **changes)
