"""The workspace's JSON endpoints: routes, parameter reading, and the mapping of library errors to statuses.

The functions here only read parameters and call the ``Workspace``; every figure is a report object's own data.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
from typing import Any, Callable

from cedh_brain.cards.store import CardDataError
from cedh_brain.commanders import commander_set
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.store.decks import (
    DeckStoreError,
    DeleteNotConfirmed,
    StaleBaseVersion,
    UnknownDeck,
    UnknownVersion,
)
from cedh_brain.store.suggestions import (
    NotPendingSuggestion,
    StaleSuggestion,
    SuggestionStoreError,
    UnknownSuggestion,
)
from cedh_brain.workspace.errors import (
    ApiError,
    bad_input,
    conflicts,
    data_source_failed,
    forbidden,
    internal,
    method_not_allowed,
    no_route,
    not_found,
    stored_data,
    unloadable,
)
from cedh_brain.workspace.refs import Query, filters_from, ref_from, ref_from_body
from cedh_brain.workspace.service import Workspace

Handler = Callable[[Workspace, dict[str, str], Query, dict[str, Any]], Any]
CREATED = 201


def _id(params: dict[str, str]) -> str:
    return params["deck"]


def _create(ws: Workspace, params, query, body) -> Any:
    copy_of = body.get("copy_of")
    return ws.create_deck(
        source=body.get("source"),
        ref=None if copy_of is None else ref_from_body(copy_of, "copy_of"),
        name=body.get("name"),
    )


def _package(ws: Workspace, params, query, body) -> Any:
    label = query.one("commander")
    ref = ref_from(query) if query.has("deck") else None
    commanders = None
    if label is not None:
        commanders = tuple(sorted(commander_set(label)))
        if not commanders:
            raise bad_input("commander is empty: give a name, or a partner pair as 'A / B'")
    if commanders is None and ref is None:
        raise bad_input("package analysis needs commander=<label> or deck=<id>")
    return ws.package(
        filters_from(query),
        commanders=commanders,
        ref=ref,
        include=query.many("include"),
        exclude=query.many("exclude"),
        any_=query.many("any"),
    )


def _meta_commander(ws: Workspace, params, query, body) -> Any:
    from cedh_brain.commanders import commander_set

    label = (query.one("commander") or "").strip()
    if not label:
        raise bad_input("commander is required")
    latest = (query.one("latest_per_pilot") or "") in {"1", "true", "yes"}
    return ws.meta_commander(
        filters_from(query),
        tuple(sorted(commander_set(label))),
        latest_per_pilot=latest,
        place_max=query.whole("place_max"),
    )


def _replay(ws: Workspace, params, query, body) -> Any:
    from cedh_brain.field.replay import save_evidence

    label = (query.one("commander") or body.get("commander") or "").strip()
    if not label:
        raise bad_input("commander is required")
    commanders = tuple(sorted(commander_set(label)))
    if not commanders:
        raise bad_input("commander is empty: give a name, or a partner pair as 'A / B'")
    cutoff = query.whole("cutoff") if query.one("cutoff") else body.get("cutoff")
    if cutoff is not None and (not isinstance(cutoff, int) or isinstance(cutoff, bool)):
        raise bad_input("cutoff must be a unix timestamp")
    pod = query.many("pod") or tuple(body.get("pod") or ())
    report = ws.replay(filters_from(query), commanders, cutoff=cutoff, pod=tuple(pod))
    if body.get("save"):
        report = {**report, "evidence": save_evidence(ws.data_dir / "evidence", report)}
    return report


def _alternatives(ws: Workspace, params, query, body) -> Any:
    label = (query.one("commander") or "").strip()
    if not label:
        raise bad_input("commander is required")
    commanders = tuple(sorted(commander_set(label)))
    if not commanders:
        raise bad_input("commander is empty: give a name, or a partner pair as 'A / B'")
    return ws.alternatives(filters_from(query), commanders, build_label=query.one("build"))


def _draft(ws: Workspace, params, query, body) -> Any:
    label = (query.one("commander") or "").strip()
    if not label:
        raise bad_input("commander is required")
    commanders = tuple(sorted(commander_set(label)))
    if not commanders:
        raise bad_input("commander is empty: give a name, or a partner pair as 'A / B'")
    floors = {}
    raw = query.one("role_floors")
    if raw:
        for part in raw.split(","):
            if not part.strip():
                continue
            role, _, need = part.partition(":")
            if not need.isdigit():
                raise bad_input("role_floors must look like ramp:8,draw:10")
            floors[role.strip()] = int(need)
    return ws.draft(
        filters_from(query),
        commanders,
        build_label=query.one("build"),
        locked=query.many("lock"),
        role_floors=floors or None,
    )


def _card(ws: Workspace, params, query, body) -> Any:
    name = (query.one("name") or "").strip()
    if not name:
        raise bad_input("name is required: the card to show")
    return ws.card(ref_from(query), filters_from(query), name)


def _casting_lab(ws: Workspace, params, query, body) -> Any:
    from cedh_brain.cards.resolve import resolve_deck
    from cedh_brain.deckstats.casting import run_trials
    from cedh_brain.workspace.preview import deck_from_body

    deck = deck_from_body(body.get("deck"))
    seed = body.get("seed", 1)
    trials = body.get("trials", 2000)
    mulligan = body.get("mulligan", True)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise bad_input("seed must be a whole number")
    if not isinstance(trials, int) or isinstance(trials, bool) or trials < 1 or trials > 20000:
        raise bad_input("trials must be a whole number from 1 to 20000")
    return run_trials(resolve_deck(deck, ws.store), seed=seed, trials=trials, mulligan=bool(mulligan))


def _trim_preview(ws: Workspace, params, query, body) -> Any:
    from cedh_brain.cards.resolve import resolve_deck
    from cedh_brain.deckstats.trim import trim_preview
    from cedh_brain.store.codec import deck_to_dict
    from cedh_brain.workspace.preview import deck_from_body

    deck = deck_from_body(body.get("deck"))
    locked = tuple(body.get("locked") or ())
    floors = body.get("role_floors") or {}
    result = trim_preview(resolve_deck(deck, ws.store), locked=locked, role_floors=floors)
    preview = result["deck"]
    return {
        "removed": result["removed"],
        "reason": result["reason"],
        "roles": result["roles"],
        "basis": result["basis"],
        "cards": preview.card_count(),
        "deck": deck_to_dict(preview),
        "saved": False,
    }


def _search(ws: Workspace, params, query, body) -> Any:
    return ws.search(ref_from(query), filters_from(query), query.one("q") or "")


ROUTES: list[tuple[str, str, Handler, int]] = [
    ("GET", r"/api/config", lambda ws, p, q, b: ws.config(), 200),
    ("GET", r"/api/decks", lambda ws, p, q, b: ws.list_decks(), 200),
    ("POST", r"/api/decks", _create, CREATED),
    ("POST", r"/api/decks/preview", lambda ws, p, q, b: ws.preview(b.get("source")), 200),
    ("GET", r"/api/decks/entry", lambda ws, p, q, b: ws.entry(q.one("tid"), q.one("player")), 200),
    ("GET", r"/api/decks/(?P<deck>[^/]+)", lambda ws, p, q, b: ws.deck_detail(_id(p), q.whole("version")), 200),
    ("GET", r"/api/decks/(?P<deck>[^/]+)/versions", lambda ws, p, q, b: ws.versions(_id(p)), 200),
    (
        "POST",
        r"/api/decks/(?P<deck>[^/]+)/versions",
        lambda ws, p, q, b: ws.save_version(_id(p), b.get("deck"), base_version=b.get("base_version"), note=b.get("note")),
        CREATED,
    ),
    (
        "POST",
        r"/api/decks/(?P<deck>[^/]+)/edit",
        lambda ws, p, q, b: ws.edit(_id(p), b.get("operation"), base_version=b.get("base_version"), note=b.get("note")),
        200,
    ),
    (
        "POST",
        r"/api/decks/(?P<deck>[^/]+)/revert",
        lambda ws, p, q, b: ws.revert(_id(p), b.get("to_version"), base_version=b.get("base_version")),
        200,
    ),
    ("POST", r"/api/decks/(?P<deck>[^/]+)/rename", lambda ws, p, q, b: ws.rename(_id(p), b.get("name")), 200),
    ("POST", r"/api/decks/(?P<deck>[^/]+)/delete", lambda ws, p, q, b: ws.delete(_id(p), b.get("confirm_id")), 200),
    ("GET", r"/api/decks/(?P<deck>[^/]+)/suggestions", lambda ws, p, q, b: ws.list_suggestions(_id(p), q.one("status")), 200),
    ("POST", r"/api/decks/(?P<deck>[^/]+)/suggestions", lambda ws, p, q, b: ws.create_suggestion(_id(p), b), CREATED),
    (
        "POST",
        r"/api/decks/(?P<deck>[^/]+)/suggestions/(?P<suggestion>[^/]+)/apply",
        lambda ws, p, q, b: ws.apply_suggestion(_id(p), p["suggestion"]),
        200,
    ),
    (
        "POST",
        r"/api/decks/(?P<deck>[^/]+)/suggestions/(?P<suggestion>[^/]+)/dismiss",
        lambda ws, p, q, b: ws.dismiss_suggestion(_id(p), p["suggestion"], b),
        200,
    ),
    ("POST", r"/api/edit-preview", lambda ws, p, q, b: ws.preview_edit(b.get("deck"), b.get("operation")), 200),
    ("POST", r"/api/trim-preview", _trim_preview, 200),
    ("POST", r"/api/casting-lab", _casting_lab, 200),
    ("GET", r"/api/search", _search, 200),
    ("GET", r"/api/analysis/summary", lambda ws, p, q, b: ws.summary(ref_from(q), filters_from(q)), 200),
    ("GET", r"/api/analysis/ratings", lambda ws, p, q, b: ws.ratings(ref_from(q), filters_from(q)), 200),
    ("GET", r"/api/analysis/stats", lambda ws, p, q, b: ws.stats(ref_from(q), filters_from(q)), 200),
    ("GET", r"/api/analysis/combos", lambda ws, p, q, b: ws.deck_combos(ref_from(q), filters_from(q)), 200),
    ("GET", r"/api/analysis/card", _card, 200),
    ("GET", r"/api/analysis/package", _package, 200),
    ("GET", r"/api/analysis/threat", lambda ws, p, q, b: ws.threat(filters_from(q), q.many("commander")), 200),
    ("GET", r"/api/analysis/meta", lambda ws, p, q, b: ws.meta_index(filters_from(q), q.one("q") or "", q.whole("offset", minimum=0) or 0, q.one("sort") or "share"), 200),
    ("GET", r"/api/analysis/meta/commander", _meta_commander, 200),
    ("GET", r"/api/analysis/draft", _draft, 200),
    ("GET", r"/api/analysis/alternatives", _alternatives, 200),
    ("GET", r"/api/analysis/replay", _replay, 200),
    ("POST", r"/api/analysis/replay", _replay, 200),
    (
        "GET",
        r"/api/analysis/compare",
        lambda ws, p, q, b: ws.compare(filters_from(q), ref_from(q, "first"), ref_from(q, "second")),
        200,
    ),
    (
        "GET",
        r"/api/pulse",
        lambda ws, p, q, b: ws.pulse().timeline(
            commander=q.one("commander"), deck=q.one("deck"), as_of=q.whole("as_of", minimum=0)
        ),
        200,
    ),
    ("GET", r"/api/pulse/health", lambda ws, p, q, b: ws.pulse().health(), 200),
    ("POST", r"/api/pulse/settings", lambda ws, p, q, b: ws.pulse().update_settings(b), 200),
    ("POST", r"/api/pulse/query", lambda ws, p, q, b: ws.pulse().query(b), 200),
    ("POST", r"/api/pulse/mcp", lambda ws, p, q, b: ws.pulse().mcp_call(b), 200),
]
COMPILED = [(method, re.compile(pattern + "$"), handler, status) for method, pattern, handler, status in ROUTES]


def to_api_error(error: Exception) -> ApiError:
    """The response a library error becomes; anything unforeseen is a 500 whose cause is only logged."""
    mapped = _mapped(error)
    if mapped is not None:
        return mapped
    print(f"cedh-brain: {type(error).__name__}: {error}", file=sys.stderr)
    return internal()


# The first entry an error is an instance of decides its response, so subclasses come before their bases.
_MAPPING: tuple[tuple[type | tuple[type, ...], Callable[[Any], ApiError]], ...] = (
    (UnknownDeck, lambda error: not_found("deck", error.deck_id)),
    (UnknownVersion, lambda error: not_found("version", str(error))),
    (UnknownSuggestion, lambda error: not_found("suggestion", str(error))),
    ((StaleBaseVersion, NotPendingSuggestion, StaleSuggestion), lambda error: conflicts(str(error))),
    (DeleteNotConfirmed, lambda error: bad_input(str(error))),
    (ImportFailed, lambda error: unloadable(str(error))),
    (CardDataError, lambda error: data_source_failed(str(error))),
    ((DeckStoreError, SuggestionStoreError), lambda error: stored_data(str(error))),
    (PermissionError, lambda error: forbidden(str(error))),
    (ValueError, lambda error: bad_input(str(error))),
)


def _mapped(error: Exception) -> ApiError | None:
    if isinstance(error, ApiError):
        return error
    return next((build(error) for kinds, build in _MAPPING if isinstance(error, kinds)), None)


class Api:
    """Routes a method and path to the workspace and returns ``(status, payload)``; failures are raised as ``ApiError``."""

    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    def handle(self, method: str, path: str, query_text: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        matched = [(m, pattern.match(path), handler, status) for m, pattern, handler, status in COMPILED]
        matched = [item for item in matched if item[1] is not None]
        if not matched:
            raise no_route(path)
        for route_method, match, handler, status in matched:
            if route_method == method:
                params = {name: urllib.parse.unquote(value) for name, value in match.groupdict().items()}
                try:
                    return status, handler(self.workspace, params, Query(query_text, self.workspace.default_window_days), body or {})
                except Exception as error:
                    raise to_api_error(error) from error
        raise method_not_allowed(method, sorted({item[0] for item in matched}))
