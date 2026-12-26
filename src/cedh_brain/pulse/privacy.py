"""Keep public event facts and drop staff, contact and identity fields."""

from __future__ import annotations

from typing import Any, Mapping

SENSITIVE_KEYS = frozenset(
    {
        "email",
        "e-mail",
        "discord",
        "discordid",
        "discord_id",
        "discordId",
        "phone",
        "contact",
        "staff",
        "attendees",
        "address",
        "payment",
    }
)


def strip_sensitive(value: Any) -> Any:
    """Return a copy with staff and contact keys removed. Player names are dropped later."""
    if isinstance(value, Mapping):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in {name.lower() for name in SENSITIVE_KEYS}:
                continue
            cleaned[key] = strip_sensitive(item)
        return cleaned
    if isinstance(value, list):
        return [strip_sensitive(item) for item in value]
    return value


def public_player_name(name: object) -> str | None:
    """Deleted User is retained as a public label; other names are not persisted."""
    if isinstance(name, str) and name.strip() == "Deleted User":
        return "Deleted User"
    return None
