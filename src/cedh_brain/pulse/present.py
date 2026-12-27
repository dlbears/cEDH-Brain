"""Compact Pulse payloads for the local HTTP API. Internal replay structures stay off the wire."""
from __future__ import annotations

from typing import Any, Mapping

PROFILE_FIELDS = (
    "commander_key",
    "nickname",
    "as_of",
    "as_of_et",
    "known_at",
    "known_at_et",
    "filter_version",
    "named",
    "complete",
    "pilots_with_lists",
    "movement",
    "lookbacks",
    "opponents",
    "legality",
    "pairs",
    "unresolved",
    "coverage",
    "chat",
)
MOVEMENT_FIELDS = (
    "card",
    "previous",
    "recent",
    "delta_pp",
    "headline",
    "suppressed",
)
REPORT_FIELDS = (
    "commander_key",
    "deck_id",
    "deck_name",
    "version",
    "nearest_variant",
    "missing_core",
    "unusual",
    "gaps",
    "standard_inclusions_missing",
    "unusual_slots",
    "package_fit",
    "new_threats",
    "lines_gained",
    "lines_lost",
    "lines_one_away",
    "reversible_tests",
    "as_of",
)
BULKY_PROFILE_FIELDS = frozenset(
    {"variants", "bands", "packages", "signatures", "representative", "citations"}
)


def compact_profile(profile: Mapping[str, Any]) -> dict[str, Any]:
    payload = {key: profile[key] for key in PROFILE_FIELDS if key in profile}
    movement = payload.get("movement")
    if isinstance(movement, Mapping):
        payload["movement"] = {key: movement[key] for key in MOVEMENT_FIELDS if key in movement}
        previous = payload["movement"].get("previous")
        recent = payload["movement"].get("recent")
        if isinstance(previous, Mapping):
            payload["movement"]["previous"] = {
                key: previous[key] for key in ("lists", "of", "rate") if key in previous
            }
        if isinstance(recent, Mapping):
            payload["movement"]["recent"] = {key: recent[key] for key in ("lists", "of", "rate") if key in recent}
    return payload


def compact_report(report: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if report is None:
        return None
    payload = {key: report[key] for key in REPORT_FIELDS if key in report}
    payload["nearest_variant"] = clean_variant_label(payload.get("nearest_variant"))
    tests = []
    for item in payload.get("reversible_tests") or ():
        if not isinstance(item, Mapping):
            continue
        tests.append(
            {
                key: item[key]
                for key in ("ok", "saved", "lost", "gained", "note", "reason")
                if key in item
            }
        )
    payload["reversible_tests"] = tests
    threats = []
    own = payload.get("commander_key")
    for item in payload.get("new_threats") or ():
        if isinstance(item, Mapping):
            name = item.get("commander") or item.get("card")
            if own and name == own:
                continue
            threats.append({key: item[key] for key in ("commander", "card", "named", "section") if key in item})
        elif item and item != own:
            threats.append(item)
    payload["new_threats"] = threats
    return payload


def clean_variant_label(label: Any) -> Any:
    if not isinstance(label, str) or not label:
        return label
    if label.endswith(")") and " (" in label:
        head, tail = label.rsplit(" (", 1)
        slug = tail[:-1]
        if slug and " " not in slug:
            return head
    return label


def count_phrase(count: int, singular: str, plural: str | None = None) -> str:
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"
