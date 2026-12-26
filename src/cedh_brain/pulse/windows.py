"""Time windows for Pulse. Seed ranking uses Snapshot.last_days; comparisons use open-left, closed-right."""
from __future__ import annotations

from dataclasses import dataclass

from cedh_brain.pulse.clock import et_instant
from cedh_brain.snapshot import Snapshot, Tournament
from cedh_brain.windows import DAY_SECONDS

SEED_DAYS = 90
SEED_MIN_PLAYERS = 32
COMPARE_DAYS = 28
PROVISIONAL_DAYS = 7
LOOKBACKS = (7, 28, 90)

# Archive regression boundaries named in the plan (open left / closed right).
ARCHIVE_PREVIOUS = (et_instant(2026, 10, 18, 14), et_instant(2026, 11, 15, 13))
ARCHIVE_RECENT = (et_instant(2026, 11, 15, 13), et_instant(2026, 12, 13, 13))
ROGSI_YEAR = (et_instant(2025, 12, 12, 0), et_instant(2026, 12, 13, 13))
GRISELBRAND_LEGAL_AT = et_instant(2026, 12, 14, 0)


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    left_open: bool = True

    def contains(self, started_at: int | None) -> bool:
        if started_at is None:
            return False
        if self.left_open:
            return self.start < started_at <= self.end
        return self.start <= started_at <= self.end


def snapshot_as_of(snapshot: Snapshot, as_of: int | None) -> Snapshot:
    """Keep tournaments that had already started at ``as_of``. Later events stay out of the replay."""
    if as_of is None:
        return snapshot
    kept = [tournament for tournament in snapshot.tournaments() if tournament.started_at is not None and tournament.started_at <= as_of]
    copy = Snapshot(snapshot.path, kept)
    copy.credit = snapshot.credit
    return copy


def seed_window(snapshot: Snapshot, *, days: int = SEED_DAYS, min_players: int = SEED_MIN_PLAYERS) -> Snapshot:
    window = snapshot.last_days(days)
    return window.min_players(min_players) if min_players else window


def adjacent_windows(cutoff: int, days: int = COMPARE_DAYS) -> tuple[Window, Window]:
    span = days * DAY_SECONDS
    previous = Window(cutoff - 2 * span, cutoff - span, left_open=True)
    recent = Window(cutoff - span, cutoff, left_open=True)
    return previous, recent


def trailing(cutoff: int, days: int) -> Window:
    return Window(cutoff - days * DAY_SECONDS, cutoff, left_open=True)


def events_in(snapshot: Snapshot, window: Window, *, min_players: int | None = None) -> list[Tournament]:
    found = []
    for tournament in snapshot.tournaments():
        if not window.contains(tournament.started_at):
            continue
        if min_players is not None and len(tournament.standings) < min_players:
            continue
        found.append(tournament)
    return found
