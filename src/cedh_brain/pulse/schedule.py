"""48-hour batch deadlines and TopDeck catch-up windows."""

from __future__ import annotations

from cedh_brain.windows import DAY_SECONDS

BATCH_SECONDS = 172_800
HOUR_SECONDS = 3_600
SLICE_SECONDS = 14 * DAY_SECONDS
HORIZON_SECONDS = 90 * DAY_SECONDS
OVERLAP_SECONDS = 48 * HOUR_SECONDS
SEARCH_GAP_SECONDS = 13
FILTER_VERSION = "edh-ge32-noleague-noteam-nocasual-v1"
MIN_PARTICIPANTS = 32


def next_due_after(batch_started_at: int) -> int:
    return int(batch_started_at) + BATCH_SECONDS


def is_due(now: int, next_due: int | None, *, enabled: bool) -> bool:
    if not enabled:
        return False
    if next_due is None:
        return True
    return int(now) >= int(next_due)


def split_newest_first(start: int, end: int, size: int = SLICE_SECONDS) -> list[tuple[int, int]]:
    if end <= start:
        return []
    windows: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        stop = min(cursor + size, end)
        windows.append((cursor, stop))
        cursor = stop
    windows.reverse()
    return windows


def catchup_start(now: int, last_boundary: int | None) -> int:
    """Earlier of 14 days ago or 48 hours before the last contiguous successful boundary."""
    recent = now - SLICE_SECONDS
    if last_boundary is None:
        start = recent
    else:
        start = min(recent, int(last_boundary) - OVERLAP_SECONDS)
    return max(start, now - HORIZON_SECONDS)


def search_windows(
    now: int,
    last_boundary: int | None,
    oldest_rotated: int | None,
) -> tuple[list[tuple[int, int]], int | None]:
    """Bounded start-date slices for this cycle, newest first, plus one older rotation.

    Returns the windows and the new oldest-rotated marker. Gaps beyond the 90-day
    horizon are reported separately by ``unrecoverable_gap``.
    """
    start = catchup_start(now, last_boundary)
    windows = split_newest_first(start, now)
    horizon = now - HORIZON_SECONDS
    # Recheck the slice just before the catch-up window so a delayed completion
    # whose start date has left the latest 14 days is still found.
    late_end = start
    late_start = max(horizon, start - SLICE_SECONDS)
    if late_start < late_end and (late_start, late_end) not in windows:
        windows.append((late_start, late_end))
    oldest = late_start if oldest_rotated is None else min(int(oldest_rotated), late_start)
    new_oldest = oldest
    if oldest > horizon:
        older_end = oldest
        older_start = max(horizon, older_end - SLICE_SECONDS)
        if older_start < older_end and (older_start, older_end) not in windows:
            windows.append((older_start, older_end))
            new_oldest = older_start
    return windows, new_oldest


def unrecoverable_gap(now: int, last_boundary: int | None) -> tuple[int, int] | None:
    """A gap older than the rolling 90-day horizon cannot be recovered."""
    if last_boundary is None:
        return None
    horizon = now - HORIZON_SECONDS
    if last_boundary < horizon:
        return (int(last_boundary), horizon)
    return None
