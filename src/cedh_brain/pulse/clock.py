"""Epoch instants for Pulse. Display uses America/New_York; storage uses UTC seconds."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def format_et(instant: int | None) -> str | None:
    if instant is None:
        return None
    return datetime.fromtimestamp(instant, ET).isoformat()


def et_instant(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=ET).timestamp())
