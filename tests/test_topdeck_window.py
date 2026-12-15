"""TopDeck URLs kept for 13 December 2025 through 13 December 2026, US Eastern."""

from datetime import datetime
from zoneinfo import ZoneInfo

from cedh_brain.tournaments.topdeck_window import assign_days, eastern_day, event_day

ET = ZoneInfo("America/New_York")


def _at(year, month, day, hour=12):
    return int(datetime(year, month, day, hour, tzinfo=ET).timestamp())


def test_the_window_is_us_eastern():
    assert eastern_day(_at(2025, 12, 13, 0)) == "2025-12-13"
    assert eastern_day(_at(2025, 12, 12, 23)) == "2025-12-12"
    assert eastern_day(_at(2026, 12, 13, 23)) == "2026-12-13"
    assert eastern_day(_at(2026, 12, 14, 0)) == "2026-12-14"


def test_a_known_block_and_an_out_of_window_slug_are_left_out():
    catalog = {"cup": "2026-06-02", "early": "2025-12-12", "late": "2026-12-14"}
    assert event_day("https://topdeck.gg/bracket/cup", catalog) == "2026-06-02"
    assert event_day("https://topdeck.gg/bracket/early", catalog) is None
    assert event_day("https://topdeck.gg/bracket/late", catalog) is None
    assert event_day("https://topdeck.gg/bracket/monday-night-cedh-591", catalog) is None
    assert event_day("https://topdeck.gg/bracket/winter-2026-06-02", {}) == "2026-06-02"
    assert event_day("https://topdeck.gg/bracket/no-date", {}, "2026-06") == "2026-06"
    assert event_day("https://topdeck.gg/bracket/no-date", {}, "2025-12") is None


def test_urls_are_grouped_by_the_file_key():
    catalog = {"cup": "2026-06-02"}
    grouped = assign_days(
        [
            ("https://topdeck.gg/bracket/cup", "2026-06"),
            ("https://topdeck.gg/deck/cup/abc", "2026-06"),
            ("https://topdeck.gg/bracket/cup", "2026-06"),
            ("https://topdeck.gg/bracket/no-date", "2026-06"),
            ("https://topdeck.gg/bracket/monday-night-cedh-591", "2026-12"),
        ],
        catalog,
    )
    assert grouped["2026-06-02"] == [
        "https://topdeck.gg/bracket/cup",
        "https://topdeck.gg/deck/cup/abc",
    ]
    assert grouped["2026-06"] == ["https://topdeck.gg/bracket/no-date"]
    assert "https://topdeck.gg/bracket/monday-night-cedh-591" not in grouped.get("2026-12", [])
