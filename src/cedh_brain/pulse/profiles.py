"""Longitudinal commander profiles reconstructed from dated tournament observations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.pulse.version import FILTER_VERSION
from cedh_brain.pulse.clock import format_et
from cedh_brain.pulse.keys import commander_key, nickname
from cedh_brain.pulse.legality import known_change, post_change_coverage
from cedh_brain.pulse.lists import Registration, inclusion, iter_registrations
from cedh_brain.pulse.movement import card_movement, one_vote_rates
from cedh_brain.pulse.pairs import collapse_summary, one_slot_pairs
from cedh_brain.pulse.seed import INVESTIGATE
from cedh_brain.pulse.variants import cluster_variants, detect_signatures, inclusion_bands, pinned_signature
from cedh_brain.pulse.windows import (
    ARCHIVE_PREVIOUS,
    ARCHIVE_RECENT,
    LOOKBACKS,
    ROGSI_YEAR,
    SEED_MIN_PLAYERS,
    Window,
    seed_window,
    snapshot_as_of,
    trailing,
)
from cedh_brain.snapshot import Snapshot, front_face

GRISELBRAND_SIGNATURE = (("Griselbrand",), (("Polymorph", "Reality Scramble", "Transmogrify"),))


@dataclass(frozen=True)
class Profile:
    commander_key: str
    nickname: str | None
    as_of: int | None
    known_at: int | None
    filter_version: str
    named: int
    complete: int
    pilots_with_lists: int
    variants: tuple[dict, ...]
    bands: dict
    packages: tuple[dict, ...]
    movement: dict | None
    lookbacks: tuple[dict, ...]
    representative: tuple[dict, ...]
    opponents: tuple[dict, ...]
    legality: dict | None
    pairs: dict | None
    signatures: tuple[dict, ...]
    unresolved: tuple[str, ...]
    citations: tuple[dict, ...]
    coverage: dict
    chat: str = "off"

    def to_dict(self) -> dict:
        return {
            "commander_key": self.commander_key,
            "nickname": self.nickname,
            "as_of": self.as_of,
            "as_of_et": format_et(self.as_of),
            "known_at": self.known_at,
            "known_at_et": format_et(self.known_at),
            "filter_version": self.filter_version,
            "named": self.named,
            "complete": self.complete,
            "pilots_with_lists": self.pilots_with_lists,
            "variants": list(self.variants),
            "bands": self.bands,
            "packages": list(self.packages),
            "movement": self.movement,
            "lookbacks": list(self.lookbacks),
            "representative": list(self.representative),
            "opponents": list(self.opponents),
            "legality": self.legality,
            "pairs": self.pairs,
            "signatures": list(self.signatures),
            "unresolved": list(self.unresolved),
            "citations": list(self.citations),
            "coverage": self.coverage,
            "chat": self.chat,
        }


def build_profile(
    snapshot: Snapshot,
    commander: str | Iterable[str],
    *,
    as_of: int | None = None,
    known_at: int | None = None,
    min_players: int = SEED_MIN_PLAYERS,
    investigate: str | None = None,
) -> Profile:
    visible = snapshot_as_of(snapshot, as_of)
    key = commander_key(commander)
    span = visible.span()
    cutoff = as_of if as_of is not None else (span[1] if span else None)
    window_snap = seed_window(visible, min_players=min_players)
    named_rows = iter_registrations(window_snap, key, named_only=True)
    complete_rows = [row for row in named_rows if row.complete]
    pilots = {row.player_id for row in complete_rows if row.player_id}
    variants = cluster_variants(complete_rows)
    bands = inclusion_bands(complete_rows)
    card = investigate or INVESTIGATE.get(key)
    movement = None
    pairs = None
    if card and cutoff is not None:
        previous, recent = _comparison_rows(visible, key, cutoff, min_players)
        moved = card_movement(previous, recent, card)
        movement = {
            "card": moved.card,
            "previous": {"lists": moved.previous[0], "of": moved.previous[1], "rate": moved.previous_rate},
            "recent": {"lists": moved.recent[0], "of": moved.recent[1], "rate": moved.recent_rate},
            "delta_pp": moved.delta_pp,
            "supporting_lists": moved.supporting_lists,
            "supporting_events": moved.supporting_events,
            "headline": moved.headline,
            "suppressed": moved.suppressed,
            "votes": one_vote_rates(recent, card),
            "variants": _card_variants(recent, card),
        }
        if key == "Kinnan, Bonder Prodigy":
            matches = one_slot_pairs(recent, "Wandering Archaic", "Rok-Tahk, Budding Scientist")
            summary = collapse_summary(matches)
            pairs = {
                **summary,
                "outgoing": "Wandering Archaic",
                "incoming": "Rok-Tahk, Budding Scientist",
                "note": "matching lists that differ by one slot are alternatives, not a witnessed swap",
                "with_basalt": _cooccur(recent, "Rok-Tahk, Budding Scientist", "Basalt Monolith"),
                "without_basalt": _cooccur_absent(recent, "Rok-Tahk, Budding Scientist", "Basalt Monolith"),
                "with_bellower": _cooccur(recent, "Rok-Tahk, Budding Scientist", "Woodland Bellower"),
            }
    signatures = [_signature_dict(item) for item in detect_signatures(complete_rows)]
    legality = None
    if key.endswith("Silas Renn, Seeker Adept"):
        year_rows = iter_registrations(
            visible,
            key,
            window=Window(*ROGSI_YEAR, left_open=False),
            complete_only=True,
        )
        signatures.append(_signature_dict(pinned_signature(year_rows, *GRISELBRAND_SIGNATURE)))
        legality = _griselbrand(year_rows, visible)
    unresolved = []
    if movement and movement["delta_pp"] and movement["delta_pp"] >= 5:
        unresolved.append(f"{movement['card']} rose in complete lists; show variants before suggesting a cut")
    if legality and legality["status"] == "no eligible post-change coverage":
        unresolved.append("Griselbrand builds have no eligible post-change coverage")
    return Profile(
        commander_key=key,
        nickname=nickname(key),
        as_of=cutoff,
        known_at=known_at if known_at is not None else cutoff,
        filter_version=FILTER_VERSION,
        named=len(named_rows),
        complete=len(complete_rows),
        pilots_with_lists=len(pilots),
        variants=tuple(_variant_dict(item) for item in variants),
        bands=bands,
        packages=tuple(signatures),
        movement=movement,
        lookbacks=tuple(_lookbacks(visible, key, cutoff, min_players)),
        representative=tuple(_representative(complete_rows, variants)),
        opponents=tuple(_opponents(window_snap, key)),
        legality=legality,
        pairs=pairs,
        signatures=tuple(signatures),
        unresolved=tuple(unresolved),
        citations=tuple(_citations(complete_rows)),
        coverage={
            "min_players": min_players,
            "window_events": len(window_snap.tournaments()),
            "results": "archive",
            "chat": "off",
        },
    )


def _comparison_rows(snapshot: Snapshot, key: str, cutoff: int, min_players: int) -> tuple[list[Registration], list[Registration]]:
    span = snapshot.span()
    if span and span[1] == ARCHIVE_RECENT[1] and cutoff == ARCHIVE_RECENT[1]:
        previous = _window_rows(snapshot, key, Window(*ARCHIVE_PREVIOUS), min_players)
        recent = _window_rows(snapshot, key, Window(*ARCHIVE_RECENT), min_players)
        return previous, recent
    from cedh_brain.pulse.windows import adjacent_windows

    prev_w, rec_w = adjacent_windows(cutoff)
    return _window_rows(snapshot, key, prev_w, min_players), _window_rows(snapshot, key, rec_w, min_players)


def _lookbacks(snapshot: Snapshot, key: str, cutoff: int | None, min_players: int) -> list[dict]:
    if cutoff is None:
        return []
    rows = []
    for days in LOOKBACKS:
        window = trailing(cutoff, days)
        found = iter_registrations(snapshot, key, window=window, min_players=min_players, complete_only=True)
        rows.append({"days": days, "complete": len(found), "end": cutoff, "end_et": format_et(cutoff)})
    return rows


def _window_rows(snapshot: Snapshot, key: str, window: Window, min_players: int) -> list[Registration]:
    return iter_registrations(snapshot, key, window=window, min_players=min_players, complete_only=True)


def _variant_dict(variant) -> dict:
    return {
        "key": variant.key,
        "label": variant.label,
        "decks": variant.decks,
        "defining_cards": list(variant.defining_cards),
        "events": variant.events,
    }


def _signature_dict(signature) -> dict:
    return {
        "name": signature.name,
        "required": list(signature.required),
        "any_of": [list(group) for group in signature.any_of],
        "lists": signature.lists,
        "events": signature.events,
        "configurations": signature.configurations,
    }


def _card_variants(rows: list[Registration], card: str) -> list[dict]:
    face = front_face(card)
    holding = [row for row in rows if face in row.cards]
    clustered = cluster_variants(holding) if holding else ()
    return [_variant_dict(item) for item in clustered]


def _cooccur(rows: list[Registration], left: str, right: str) -> dict[str, int]:
    holding = [row for row in rows if left in row.cards]
    return {"lists": sum(1 for row in holding if right in row.cards), "of": len(holding)}


def _cooccur_absent(rows: list[Registration], missing: str, card: str) -> dict[str, int]:
    holding = [row for row in rows if missing not in row.cards]
    return {"lists": sum(1 for row in holding if card in row.cards), "of": len(holding)}


def _representative(rows: list[Registration], variants) -> list[dict]:
    chosen = []
    by_fp = {}
    for row in rows:
        by_fp.setdefault(row.fingerprint, row)
    for variant in variants[:5]:
        sample = next((by_fp[fp] for fp in variant.fingerprints if fp in by_fp), None)
        if sample is None:
            continue
        chosen.append(
            {
                "variant": variant.label,
                "tid": sample.tid,
                "event": sample.event_name,
                "cards": sorted(sample.cards),
            }
        )
    return chosen


def _opponents(snapshot: Snapshot, key: str) -> list[dict]:
    counts: dict[str, int] = {}
    watched_events = {row.tid for row in iter_registrations(snapshot, key, named_only=True)}
    for tournament in snapshot.tournaments():
        if tournament.tid not in watched_events:
            continue
        for standing in tournament.standings:
            if not standing.commanders:
                continue
            other = commander_key(standing.commanders)
            if other == key:
                continue
            counts[other] = counts.get(other, 0) + 1
    ranked = sorted(counts, key=lambda name: (-counts[name], name))[:12]
    return [{"commander": name, "named": counts[name], "section": "what you may face"} for name in ranked]


def _citations(rows: list[Registration]) -> list[dict]:
    seen = []
    for row in rows[:8]:
        seen.append({"tid": row.tid, "event": row.event_name, "started_at": row.started_at, "source": "tournament archive"})
    return seen


def _griselbrand(rows: list[Registration], snapshot: Snapshot) -> dict:
    change = known_change("Griselbrand") or {}
    span = snapshot.span()
    verdict = post_change_coverage(
        rows,
        "Griselbrand",
        effective_at=change.get("effective_at"),  # type: ignore[arg-type]
        latest_event=span[1] if span else None,
        source=str(change.get("source") or ""),
    )
    polymorph = inclusion(rows, "Polymorph")
    pilots = {row.player_id for row in rows if row.complete and "Polymorph" in row.cards and row.player_id}
    broodlord = sum(1 for row in rows if row.complete and "Polymorph" in row.cards and "Hoarding Broodlord" in row.cards)
    return {
        "card": "Griselbrand",
        "status": verdict.status,
        "message": verdict.message,
        "eligible_lists": verdict.eligible_lists,
        "inclusions": verdict.inclusions,
        "effective_at": verdict.effective_at,
        "effective_et": format_et(verdict.effective_at),
        "source": verdict.source,
        "polymorph_year": {"lists": polymorph[0], "of": polymorph[1], "pilots": len(pilots), "with_broodlord": broodlord},
        "note": "a delayed event predating the change is not post-change coverage",
    }


def profiles_for(snapshot: Snapshot, commanders: Iterable[str], **kwargs) -> list[Profile]:
    return [build_profile(snapshot, commander, **kwargs) for commander in commanders]
