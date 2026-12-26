"""Commander legality windows. An unban with no later events is unavailable coverage, not zero adoption."""
from __future__ import annotations

from dataclasses import dataclass

from cedh_brain.pulse.clock import format_et
from cedh_brain.pulse.lists import Registration, inclusion
from cedh_brain.pulse.windows import GRISELBRAND_LEGAL_AT


# Known Commander status changes used when a live Scryfall watch has not yet run.
KNOWN_CHANGES: dict[str, dict[str, object]] = {
    "Griselbrand": {
        "status": "legal",
        "effective_at": GRISELBRAND_LEGAL_AT,
        "source": "https://magic.wizards.com/en/news/announcements/commander-banned-and-restricted-december-14-2026",
        "announced": "December 14, 2026",
    }
}


@dataclass(frozen=True)
class CoverageVerdict:
    card: str
    status: str
    eligible_lists: int
    inclusions: int
    message: str
    effective_at: int | None
    source: str | None


def post_change_coverage(
    rows: list[Registration],
    card: str,
    *,
    effective_at: int | None,
    latest_event: int | None,
    source: str | None = None,
) -> CoverageVerdict:
    if effective_at is None:
        num, den = inclusion(rows, card)
        return CoverageVerdict(card, "unknown", den, num, "effective date unavailable", None, source)
    eligible = [row for row in rows if row.complete and row.started_at is not None and row.started_at >= effective_at]
    if not eligible or (latest_event is not None and latest_event < effective_at):
        return CoverageVerdict(
            card,
            "no eligible post-change coverage",
            0,
            0,
            "no eligible post-change coverage",
            effective_at,
            source,
        )
    num, den = inclusion(eligible, card)
    return CoverageVerdict(card, "covered", den, num, f"{num}/{den} complete lists after {format_et(effective_at)}", effective_at, source)


def known_change(card: str) -> dict[str, object] | None:
    return KNOWN_CHANGES.get(card)
