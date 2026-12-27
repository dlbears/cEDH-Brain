"""Pulse clocks and Eastern display times.

Refresh tests freeze ``FakeClock``. Archive profiles format instants in America/New_York.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


class Clock(Protocol):
    def now(self) -> int: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> int:
        return int(time.time())

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class FakeClock:
    """A clock that stays still until ``advance``; sleeps are recorded, not applied."""

    def __init__(self, now: int) -> None:
        self._now = int(now)
        self.sleeps: list[float] = []

    def now(self) -> int:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))

    def advance(self, seconds: int) -> None:
        self._now += int(seconds)


def format_et(instant: int | None) -> str | None:
    if instant is None:
        return None
    return datetime.fromtimestamp(instant, ET).isoformat()


def format_day(instant: int | None) -> str | None:
    """Calendar day in America/New_York, for answers and status lines."""
    if instant is None:
        return None
    return datetime.fromtimestamp(instant, ET).date().isoformat()


def et_instant(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=ET).timestamp())
