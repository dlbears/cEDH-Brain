"""Replay a frozen draft against later events. No future leakage, no matchup odds."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from cedh_brain.cards.resolve import resolve_deck
from cedh_brain.cards.store import CardStore
from cedh_brain.commanders import commander_label, commander_names, commander_set
from cedh_brain.deckstats.tags import COUNTERSPELL, REMOVAL, tag_card
from cedh_brain.field.draft import _complete_rows, _coverage, _deck_from_counts, _jaccard, _packages, _popularity_list, build_draft
from cedh_brain.field.field import BASIC_LANDS, windowed
from cedh_brain.field.presentation import day_text
from cedh_brain.fieldstats import commander_entries
from cedh_brain.snapshot import Snapshot

RULES = (
    "Inputs are frozen before the cutoff. Later events are used only for scoring. "
    "Pod overlay is separate from observed prevalence. Known lines with interaction in the list "
    "are plausible answers, not matchup odds."
)


def _split(snapshot: Snapshot, cutoff: int) -> tuple[Snapshot, Snapshot]:
    before = snapshot._copy(t for t in snapshot.tournaments() if t.started_at is not None and t.started_at < cutoff)
    after = snapshot._copy(t for t in snapshot.tournaments() if t.started_at is not None and t.started_at >= cutoff)
    return before, after


def _names(cards: dict[str, int], commanders: tuple[str, ...]) -> frozenset[str]:
    return frozenset(name for name in cards if name not in BASIC_LANDS and name not in commanders)


def _last_list(rows: list[dict]) -> dict[str, int] | None:
    if not rows:
        return None
    latest = max(rows, key=lambda row: (row["started_at"], row["tid"], row["player_id"]))
    return dict(latest["cards"])


def _score(rows: list[dict], cards: dict[str, int] | None, commanders: tuple[str, ...], packages) -> dict:
    if not cards:
        return {"inclusion_error": None, "reason": "n/a (no frozen list)", "basis": "counted"}
    names = _names(cards, commanders)
    if not rows:
        return {"inclusion_error": None, "reason": "n/a (no later lists)", "basis": "counted"}
    jaccard = sum(_jaccard(row["names"], names) for row in rows) / len(rows)
    coverage = _coverage(rows, names, packages)
    return {
        "inclusion_error": 1 - jaccard,
        "jaccard": jaccard,
        "intact_packages": coverage.get("intact_packages"),
        "later_lists": len(rows),
        "basis": "counted",
        "reason": None,
    }


def _answers(deck_cards: dict[str, int], commanders: tuple[str, ...], store: CardStore | None) -> dict:
    if store is None:
        return {"value": None, "reason": "n/a (card data unavailable)", "basis": "counted"}
    resolved = resolve_deck(_deck_from_counts(commanders, deck_cards), store)
    answers = []
    for card in resolved.cards:
        if card.data is None:
            continue
        tags = {tag.category for tag in tag_card(card.data)}
        if COUNTERSPELL in tags or REMOVAL in tags:
            answers.append(card.entry.name)
    return {
        "cards": answers,
        "count": len(answers),
        "reason": None if answers else "n/a (no tagged interaction in this list)",
        "basis": "counted",
        "reading": "plausible answers from tagged interaction, not matchup odds",
    }


def field_replay(
    snapshot: Snapshot,
    commanders: Iterable[str],
    *,
    cutoff: int | None = None,
    pod: tuple[str, ...] = (),
    store: CardStore | None = None,
    revision: str | None = None,
) -> dict:
    names = tuple(sorted(commander_names(commanders)))
    dated = [t.started_at for t in snapshot.tournaments() if t.started_at is not None]
    if not dated:
        return {"abstain": True, "reason": "n/a (no dated events)", "promote": False, "basis": "counted"}
    cuts = [cutoff] if cutoff is not None else sorted({dated[len(dated) // 3], dated[(2 * len(dated)) // 3]})
    windows = []
    drafts = []
    for cut in cuts:
        before, after = _split(snapshot, cut)
        draft = build_draft(before, names, since_days=None, min_players=None, store=store)
        later = _complete_rows(after, names)
        earlier = _complete_rows(before, names)
        packages = _packages(earlier, tuple(draft.get("win_lines") or ()))
        draft_cards = None if draft["abstain"] else {card["name"]: card["quantity"] for card in draft["deck"]["cards"]}
        last_cards = _last_list(earlier)
        pop_cards = _popularity_list(earlier, names) if earlier else None
        windows.append(
            {
                "cutoff": cut,
                "cutoff_day": day_text(cut),
                "frozen_lists": len(earlier),
                "later_lists": len(later),
                "abstain": draft["abstain"],
                "reason": draft.get("reason"),
                "draft": _score(later, draft_cards, names, packages),
                "last_list": _score(later, last_cards, names, packages),
                "popularity": _score(later, pop_cards, names, packages),
                "leakage": "later events were not used to build the draft",
            }
        )
        if draft_cards:
            drafts.append(_names(draft_cards, names))
    stability = None
    if len(drafts) >= 2:
        stability = sum(_jaccard(drafts[i], drafts[i + 1]) for i in range(len(drafts) - 1)) / (len(drafts) - 1)
    advantages = 0
    compared = 0
    for window in windows:
        draft_err = window["draft"].get("inclusion_error")
        last_err = window["last_list"].get("inclusion_error")
        pop_err = window["popularity"].get("inclusion_error")
        if draft_err is None or last_err is None or pop_err is None:
            continue
        compared += 1
        if draft_err < last_err and draft_err < pop_err:
            advantages += 1
    promote = compared > 0 and advantages == compared
    overlay = None
    if pod:
        window = windowed(snapshot, None, None)
        overlay = []
        for label in pod:
            pod_names = tuple(sorted(commander_set(label)))
            entries = commander_entries(window, pod_names)
            overlay.append(
                {
                    "commander": commander_label(pod_names),
                    "observed_entries": len(entries),
                    "basis": "counted",
                    "reading": "observed prevalence, separate from the pod overlay",
                }
            )
    current = build_draft(snapshot, names, since_days=None, min_players=None, store=store)
    answers = None
    if not current["abstain"]:
        answers = _answers({card["name"]: card["quantity"] for card in current["deck"]["cards"]}, names, store)
    return {
        "commander": commander_label(names),
        "abstain": False,
        "reason": None,
        "revision": revision,
        "rules": RULES,
        "windows": windows,
        "draft_stability": stability,
        "abstentions": sum(1 for window in windows if window["abstain"]),
        "promote": promote,
        "recommendation": (
            "The draft beat last-list and popularity baselines on inclusion error in every scored window."
            if promote
            else "No consistent advantage over last-list and popularity baselines. Keep the comparison; do not promote a default recommendation."
        ),
        "pod_overlay": overlay,
        "answers": answers,
        "basis": "counted",
        "note": "Replay scores later inclusion and intact packages. It does not estimate matchup odds.",
    }


def save_evidence(directory: Path, record: dict) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    token = f"{record.get('commander', 'draft').replace(' / ', '-').replace(',', '')}-{record.get('revision') or 'local'}"
    path = directory / f"{token}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True))
    return {"path": str(path.name), "saved": True, "basis": "exact"}
