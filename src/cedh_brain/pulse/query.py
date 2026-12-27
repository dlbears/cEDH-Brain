"""One read service for Pulse questions. Permissions are derived server-side."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping, Sequence

import duckdb

from cedh_brain.pulse.clock import format_day
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.discovery import Board, match_board, parse_export
from cedh_brain.pulse.keys import commander_key
from cedh_brain.pulse.lists import inclusion, iter_registrations
from cedh_brain.pulse.present import count_phrase
from cedh_brain.pulse.profiles import build_profile
from cedh_brain.pulse.retrieval import Encoder, SearchScope, search
from cedh_brain.pulse.router import RoutedQuestion, route_question
from cedh_brain.pulse.versions import compare_version, deck_cards, preview_substitution
from cedh_brain.pulse.windows import Window, trailing
from cedh_brain.snapshot import Snapshot, front_face
from cedh_brain.store.decks import DeckStore

HISTORY_LIMIT = 20
RESULT_LIMIT = 5


@dataclass
class QueryContext:
    snapshot: Snapshot
    audience: str = "owner"
    as_of: int | None = None
    corpus: Corpus | None = None
    encoder: Encoder | None = None
    decks: DeckStore | None = None
    spellbook: Mapping[str, Any] | None = None
    graph: Any = None
    min_players: int | None = 32
    history: list[dict[str, Any]] = field(default_factory=list)
    public_only: bool = False


def answer_question(body: Mapping[str, Any], context: QueryContext) -> dict[str, Any]:
    routed = route_question(body)
    routed = _with_deck_commander(routed, body, context)
    as_of = _as_of(body, context)
    filters = body.get("filters") if isinstance(body.get("filters"), Mapping) else {}
    limit = body.get("limit", RESULT_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a whole number")
    allowed = authorized_scopes(context, as_of, body)
    if routed.route == "sql":
        payload = _answer_sql(routed, context, as_of, filters)
    elif routed.route == "text":
        payload = _answer_text(routed, context, as_of, allowed, min(limit, RESULT_LIMIT))
    elif routed.route == "compare":
        payload = _answer_compare(routed, context, as_of, body)
    else:
        payload = _answer_multihop(routed, context, as_of, allowed, body)
    payload["route"] = routed.route
    payload.setdefault("caveats", [])
    payload["caveats"] = list(dict.fromkeys([*routed.caveats, *payload["caveats"]]))
    payload["revisions"] = _revisions(context)
    payload.setdefault("coverage", _coverage(context))
    payload.setdefault("facts", [])
    payload.setdefault("citations", [])
    payload.setdefault("answer", "")
    _remember(context, routed, payload)
    return payload


def authorized_scopes(context: QueryContext, as_of: int, body: Mapping[str, Any]) -> tuple[str, ...]:
    if context.corpus is None:
        return ()
    when = datetime.fromtimestamp(as_of, UTC)
    audience = "public" if context.public_only else context.audience
    allowed = context.corpus.authorized_scopes(audience, when)
    requested = body.get("scope_ids") or body.get("scopes")
    if requested is None:
        return allowed
    if not isinstance(requested, (list, tuple)):
        raise ValueError("scope_ids must be a list")
    wanted = {str(item) for item in requested}
    return tuple(scope_id for scope_id in allowed if scope_id in wanted)


def personal_report(
    snapshot: Snapshot,
    deck,
    *,
    deck_id: str | None = None,
    version: int | None = None,
    as_of: int | None = None,
    spellbook: Mapping[str, Any] | None = None,
    profile=None,
) -> dict[str, Any]:
    rows = iter_registrations(snapshot, commander_key(entry.name for entry in deck.commanders), complete_only=True)
    report = compare_version(deck, rows, deck_id=deck_id, version=version)
    cards = deck_cards(deck)
    own = commander_key(entry.name for entry in deck.commanders)
    threats = [
        item
        for item in (profile.opponents if profile is not None else ())
        if (item.get("commander") or item.get("card")) != own
    ][:8]
    lines = {"gained": [], "lost": [], "one_away": [], "included": []}
    if spellbook:
        export = parse_export(spellbook)
        board = Board(
            commander_key=report.commander_key,
            commanders=tuple(entry.name for entry in deck.commanders),
            cards=cards | frozenset(entry.name for entry in deck.commanders),
            quantities={entry.name: entry.quantity for entry in deck.cards},
            color_identity=frozenset({"G", "U"}),
            commander_zone=frozenset(entry.name for entry in deck.commanders),
        )
        matched = match_board(export, board)
        lines = {
            "included": [item.canonical_id for item in matched.included],
            "one_away": [item.canonical_id for item in matched.one_piece_away],
            "gained": [],
            "lost": [item.canonical_id for item in matched.invalidated],
        }
    tests = []
    for card in report.missing_core[:3]:
        outgoing = next((name for name in sorted(cards) if name not in report.missing_core), None)
        if outgoing:
            tests.append(preview_substitution(deck, outgoing, card))
    package_fit = None
    if report.neighbours:
        package_fit = report.neighbours[0].get("overlap")
    return {
        **report.to_dict(),
        "standard_inclusions_missing": list(report.missing_core),
        "unusual_slots": list(report.unusual),
        "package_fit": package_fit,
        "new_threats": threats,
        "lines_gained": lines["gained"],
        "lines_lost": lines["lost"],
        "lines_one_away": lines["one_away"],
        "reversible_tests": tests,
        "as_of": as_of,
    }


def _answer_sql(routed: RoutedQuestion, context: QueryContext, as_of: int, filters: Mapping[str, Any]) -> dict[str, Any]:
    commander = routed.commander_key or "Kinnan, Bonder Prodigy"
    card = front_face(routed.card or "Basalt Monolith")
    days = int(filters.get("since_days") or 28)
    window = trailing(as_of, days)
    rows = iter_registrations(
        context.snapshot,
        commander,
        window=window,
        min_players=filters.get("min_players", context.min_players),
        complete_only=True,
    )
    counted, denominator = _sql_counts(rows, commander, card, window)
    py_counted, py_den = inclusion(rows, card)
    if (counted, denominator) != (py_counted, py_den):
        counted, denominator = py_counted, py_den
    ending = format_day(as_of) or str(as_of)
    answer = (
        f"{commander} ran {card} in {counted}/{denominator} complete lists "
        f"in the {days}-day window ending {ending}."
    )
    citation = {
        "kind": "registration-count",
        "commander_key": commander,
        "card": card,
        "numerator": counted,
        "denominator": denominator,
        "window": {"start": window.start, "end": window.end},
    }
    return {
        "answer": answer,
        "facts": [{"counted": counted, "denominator": denominator, "card": card, "commander_key": commander, "days": days}],
        "citations": [citation],
        "coverage": {"results": "local", "complete_lists": denominator},
        "caveats": [] if denominator else ["no eligible complete lists in this window"],
    }


def _sql_counts(rows, commander: str, card: str, window: Window) -> tuple[int, int]:
    con = duckdb.connect(":memory:")
    try:
        con.execute(
            "CREATE TABLE regs (commander VARCHAR, card VARCHAR, complete BOOLEAN, started_at BIGINT, holds BOOLEAN)"
        )
        payload = []
        for row in rows:
            payload.append((row.commander_key, card, row.complete, row.started_at or 0, card in row.cards))
        if payload:
            con.executemany("INSERT INTO regs VALUES (?, ?, ?, ?, ?)", payload)
        denominator = con.execute(
            """
            SELECT count(*) FROM regs
            WHERE commander = ? AND complete AND started_at > ? AND started_at <= ?
            """,
            [commander_key(commander), window.start, window.end],
        ).fetchone()[0]
        counted = con.execute(
            """
            SELECT count(*) FROM regs
            WHERE commander = ? AND complete AND holds AND started_at > ? AND started_at <= ?
            """,
            [commander_key(commander), window.start, window.end],
        ).fetchone()[0]
        return int(counted), int(denominator)
    finally:
        con.close()


def _answer_text(
    routed: RoutedQuestion,
    context: QueryContext,
    as_of: int,
    allowed: Sequence[str],
    limit: int,
) -> dict[str, Any]:
    if context.corpus is None or not allowed:
        return {
            "answer": "No authorized text evidence is available for this question.",
            "facts": [],
            "citations": [],
            "coverage": "none",
            "caveats": ["chat is off or no eligible scope remains"],
        }
    when = datetime.fromtimestamp(as_of, UTC)
    scope = SearchScope(
        audience="public" if context.public_only else context.audience,
        as_of=when,
        commander_key=routed.commander_key,
        requested_scopes=tuple(allowed),
    )
    result = search(context.corpus, routed.question, scope, encoder=context.encoder, limit=limit)
    citations = []
    facts = []
    for hit in result.hits:
        if hit.scope_id not in allowed:
            continue
        if not hit.citations:
            continue
        resolved = []
        for citation in hit.citations:
            message = context.corpus.get_message(citation.scope_id, citation.channel_id, citation.message_id)
            if message is None or message.withdrawn:
                continue
            resolved.append(
                {
                    "scope_id": citation.scope_id,
                    "channel_id": citation.channel_id,
                    "message_id": citation.message_id,
                    "revision": citation.revision,
                    "span": citation.span,
                    "chunk_id": hit.chunk_id,
                }
            )
        if not resolved:
            continue
        citations.extend(resolved)
        facts.append({"chunk_id": hit.chunk_id, "origin_id": hit.origin_id, "text": hit.text, "branches": list(hit.branches)})
    if not citations:
        return {
            "answer": "The retrieved text did not resolve to surviving citations, so the answer is withheld.",
            "facts": [],
            "citations": [],
            "coverage": result.coverage,
            "caveats": [*result.caveats, "missing citations"],
        }
    answer = f"{count_phrase(len(facts), 'cited exchange')} match this question."
    return {
        "answer": answer,
        "facts": facts,
        "citations": citations,
        "coverage": result.coverage,
        "caveats": list(result.caveats),
    }


def _answer_compare(routed: RoutedQuestion, context: QueryContext, as_of: int, body: Mapping[str, Any]) -> dict[str, Any]:
    commander = routed.commander_key or (body.get("watch") if isinstance(body.get("watch"), str) else None) or "Kinnan, Bonder Prodigy"
    profile = build_profile(context.snapshot, commander, as_of=as_of)
    facts = [profile.to_dict()]
    citations = list(profile.citations)
    caveats = ["chat off"] if profile.chat == "off" else []
    report = None
    filters = body.get("filters") if isinstance(body.get("filters"), Mapping) else {}
    deck_id = body.get("deck") or filters.get("deck")
    if deck_id and context.decks is not None:
        loaded = context.decks.load(str(deck_id), body.get("version") if isinstance(body.get("version"), int) else None)
        report = personal_report(
            context.snapshot,
            loaded.deck,
            deck_id=str(deck_id),
            version=loaded.number,
            as_of=as_of,
            spellbook=context.spellbook,
            profile=profile,
        )
        try:
            report["deck_name"] = context.decks.get(str(deck_id)).name
        except Exception:
            report["deck_name"] = str(deck_id)
        facts.append(report)
    answer = f"{profile.commander_key}: {profile.named} named registrations, {profile.complete} complete lists."
    if report:
        missing = len(report["standard_inclusions_missing"])
        answer += f" Saved version is missing {count_phrase(missing, 'core card')}."
    if not citations:
        citations = [{"kind": "profile", "commander_key": profile.commander_key, "as_of": profile.as_of}]
    return {
        "answer": answer,
        "facts": facts,
        "citations": citations,
        "coverage": profile.coverage,
        "caveats": caveats,
        "report": report,
    }


def _answer_multihop(
    routed: RoutedQuestion,
    context: QueryContext,
    as_of: int,
    allowed: Sequence[str],
    body: Mapping[str, Any],
) -> dict[str, Any]:
    commander = routed.commander_key or "Kinnan, Bonder Prodigy"
    card = routed.card or "Basalt Monolith"
    hops = []
    citations = []
    caveats = ["a path suggests a connection, not a causal proof"]
    graph_used = False
    if context.graph is not None and allowed:
        start = f"card:{card}"
        try:
            paths = context.graph.traverse(start, allowed_scopes=allowed)
        except Exception:
            paths = ()
        for path in paths:
            hops.append({"nodes": list(path.nodes), "hops": path.hops, "causal": False})
            for citation in path.citations:
                citations.append(dict(citation) if isinstance(citation, Mapping) else {"span": str(citation)})
        graph_used = bool(paths)
    text = _answer_text(routed, context, as_of, allowed, RESULT_LIMIT) if context.corpus is not None else None
    if text:
        citations.extend(text["citations"])
    finishes = None
    if "finish" in routed.question.casefold() or "improve" in routed.question.casefold():
        finishes = {
            "verdict": "insufficient",
            "reason": "chat reports are not tournament outcomes; independent comparable finishes are required",
        }
        caveats.append("insufficient evidence for finish claims")
    line_note = None
    if context.spellbook:
        export = parse_export(context.spellbook)
        rows = iter_registrations(context.snapshot, commander, complete_only=True)
        lost = []
        for row in rows[:20]:
            if card not in row.cards:
                continue
            board = Board(
                commander_key=row.commander_key,
                commanders=row.commanders,
                cards=row.cards,
                quantities={name: count for name, count in row.quantities},
                color_identity=frozenset({"G", "U"}),
                commander_zone=frozenset(row.commanders),
            )
            matched = match_board(export, board)
            reduced_cards = frozenset(card_name for card_name in row.cards if card_name != card)
            after = match_board(
                export,
                Board(
                    commander_key=row.commander_key,
                    commanders=row.commanders,
                    cards=reduced_cards,
                    quantities={name: count for name, count in row.quantities if name != card},
                    color_identity=frozenset({"G", "U"}),
                    commander_zone=frozenset(row.commanders),
                ),
            )
            lost.extend(item.canonical_id for item in matched.included if item.canonical_id not in {line.canonical_id for line in after.included})
        line_note = {"card": card, "lines_lost": sorted(set(lost))}
        citations.append({"kind": "spellbook", "card": card, "lines_lost": line_note["lines_lost"]})
    if not citations:
        citations = [{"kind": "profile", "commander_key": commander, "card": card}]
    answer = f"Multi-hop view for {commander} around {card}."
    if finishes:
        answer = "The proposed change does not have independent comparable finishes; evidence is insufficient."
    return {
        "answer": answer,
        "facts": [{"hops": hops, "graph_used": graph_used, "text": None if text is None else text["facts"], "lines": line_note, "finishes": finishes}],
        "citations": citations,
        "coverage": _coverage(context),
        "caveats": caveats,
    }


def _deck_commander(body: Mapping[str, Any], context: QueryContext) -> str | None:
    filters = body.get("filters") if isinstance(body.get("filters"), Mapping) else {}
    deck_id = body.get("deck") or filters.get("deck")
    if not deck_id or context.decks is None:
        return None
    try:
        loaded = context.decks.load(str(deck_id), body.get("version") if isinstance(body.get("version"), int) else None)
    except Exception:
        return None
    if not loaded.deck.commanders:
        return None
    return commander_key(entry.name for entry in loaded.deck.commanders)


def _with_deck_commander(routed: RoutedQuestion, body: Mapping[str, Any], context: QueryContext) -> RoutedQuestion:
    watch = body.get("watch")
    watch_given = isinstance(watch, str) and bool(watch.strip())
    if routed.route != "compare" and watch_given:
        return routed
    deck_commander = _deck_commander(body, context)
    if not deck_commander:
        return routed
    if routed.route == "compare" or not watch_given:
        return RoutedQuestion(
            routed.question,
            routed.route,
            deck_commander,
            routed.card,
            routed.override,
            routed.caveats,
        )
    return routed


def _as_of(body: Mapping[str, Any], context: QueryContext) -> int:
    raw = body.get("as_of", context.as_of)
    if raw is None:
        span = context.snapshot.span()
        return int(span[1]) if span and span[1] is not None else 0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("as_of must be a unix timestamp")
    return int(raw)


def _revisions(context: QueryContext) -> dict[str, Any]:
    revisions = {"snapshot": str(context.snapshot.path)}
    if context.corpus is not None:
        revisions["corpus"] = context.corpus.revision()
        revisions["fts"] = context.corpus.fts_revision()
    return revisions


def _coverage(context: QueryContext) -> dict[str, Any]:
    span = context.snapshot.span()
    return {"results": "archive", "span": list(span) if span else None, "chat": "on" if context.corpus is not None else "off"}


def _remember(context: QueryContext, routed: RoutedQuestion, payload: Mapping[str, Any]) -> None:
    context.history.append({"question": routed.question, "route": routed.route, "answer": payload.get("answer")})
    if len(context.history) > HISTORY_LIMIT:
        del context.history[:-HISTORY_LIMIT]
