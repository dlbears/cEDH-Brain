"""Injectable clock so Pulse tests can freeze time and record waits."""

from __future__ import annotations

import time
from typing import Protocol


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
