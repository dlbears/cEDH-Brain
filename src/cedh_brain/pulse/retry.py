"""Honor a provider Retry-After in full, including quota resets past five minutes."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def retry_after_seconds(headers, now: int, fallback: float) -> float:
    """Seconds to wait. Unlike the shared fetch helper, this does not clamp at 300 seconds."""
    raw = None
    if headers is not None:
        raw = headers.get("Retry-After") if hasattr(headers, "get") else None
        if raw is None and hasattr(headers, "get"):
            raw = headers.get("retry-after")
    if raw is None or raw == "":
        return float(fallback)
    try:
        requested = float(raw)
    except (TypeError, ValueError):
        requested = _http_date_seconds(str(raw), now)
        if requested is None:
            return float(fallback)
    if not math.isfinite(requested) or requested < 0:
        return float(fallback)
    return float(requested)


def seconds_until_utc_midnight(now: int) -> float:
    current = datetime.fromtimestamp(int(now), tz=timezone.utc)
    midnight = datetime(current.year, current.month, current.day, tzinfo=timezone.utc)
    elapsed = (current - midnight).total_seconds()
    remaining = 86_400 - elapsed
    return remaining if remaining > 0 else 86_400.0


def _http_date_seconds(raw: str, now: int) -> float | None:
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    delta = when.timestamp() - int(now)
    return delta if delta > 0 else 0.0
