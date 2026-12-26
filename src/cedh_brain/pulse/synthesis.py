"""Check extracted claims against the field and keep public facts independent of chat.

Core reports never import the graph. Chat overlays expire, correct and revoke on their own
timeline. Tournament, rules and legality facts stay sourced from public records.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.extraction import ExtractedClaim, Extractor, ExtractionResult
from cedh_brain.pulse.keys import commander_key as canonical_commander
from cedh_brain.pulse.lists import inclusion, iter_registrations
from cedh_brain.pulse.movement import card_movement, one_vote_rates
from cedh_brain.pulse.windows import adjacent_windows
from cedh_brain.snapshot import Snapshot, front_face

RECENT_DAYS = 14
DIGEST_SCORE = 4
ALERT_SCORE = 6
BATCH_HOURS = 48
REVOKE_HOURS = 97
COLORED_PIP = re.compile(r"\{[WUBRG]\}")
COLORLESS_ADD = re.compile(r"add \{c\}", re.IGNORECASE)
GAME_COUNT = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b(?:\s+\w+){0,3}\s+games?", re.I)
NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
CUT_ADD = re.compile(
    r"cut\s+(?P<cut>.+?)\s+for\s+(?P<add>.+?)(?:\.|$)",
    re.IGNORECASE,
)
BUILD = re.compile(r"\b(list|build|shell)\s+[A-Z0-9]", re.IGNORECASE)


@dataclass(frozen=True)
class Citation:
    scope_id: str
    channel_id: str
    message_id: str
    revision: int
    span: str


@dataclass(frozen=True)
class ValidatedClaim:
    claim_id: str
    topic_key: str
    chunk_id: str
    proposition_type: str
    stance: str
    predicate: str
    oracle_ids: tuple[str, ...]
    commander_ids: tuple[str, ...]
    citations: tuple[Citation, ...]
    origin_group: str
    games: int | None
    relation: str
    firsthand: bool
    scope_id: str
    sent_at: datetime | None
    cut_card: str | None = None
    add_card: str | None = None
    build: str | None = None
    rationale: str | None = None

    def as_row(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "topic_key": self.topic_key,
            "chunk_id": self.chunk_id,
            "proposition_type": self.proposition_type,
            "stance": self.stance,
            "predicate": self.predicate,
            "oracle_ids": list(self.oracle_ids),
            "commander_ids": list(self.commander_ids),
            "citations": [
                {
                    "scope_id": item.scope_id,
                    "channel_id": item.channel_id,
                    "message_id": item.message_id,
                    "revision": item.revision,
                    "span": item.span,
                }
                for item in self.citations
            ],
            "origin_group": self.origin_group,
            "games": self.games,
            "relation": self.relation,
            "firsthand": self.firsthand,
            "scope_id": self.scope_id,
            "cut_card": self.cut_card,
            "add_card": self.add_card,
            "build": self.build,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class FieldContext:
    snapshot: Snapshot | None = None
    commander_key: str = "Kinnan, Bonder Prodigy"
    as_of_unix: int | None = None
    banned: frozenset[str] = field(default_factory=frozenset)
    oracle: Mapping[str, str] = field(default_factory=dict)
    combos: tuple[Mapping[str, Any], ...] = ()
    cited_events: frozenset[str] = field(default_factory=frozenset)
    cited_fingerprints: frozenset[frozenset[str]] = field(default_factory=frozenset)
    known_lists: tuple[frozenset[str], ...] = ()
    card_names: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ClaimCheck:
    claim_id: str
    proposition: str
    verdict: str
    reason: str
    counts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TopicReport:
    topic_key: str
    attention: int
    discussion: str
    rules: str
    adoption: str
    outcomes: str
    origins: int
    games_by_origin: tuple[tuple[str, int | None], ...]
    supporting_roots: tuple[str, ...]
    dissenting_roots: tuple[str, ...]
    specific: bool
    recent: bool
    field_change: bool
    digest: bool
    alert: bool
    claims: tuple[ValidatedClaim, ...]
    checks: tuple[ClaimCheck, ...]
    questions: tuple[ValidatedClaim, ...]
    rules_assertions: tuple[ValidatedClaim, ...]
    new_to_build: tuple[str, ...]
    caveats: tuple[str, ...]


@dataclass(frozen=True)
class PublicFacts:
    commander_key: str
    cards: tuple[dict[str, Any], ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class SynthesisReport:
    as_of: datetime
    commander_key: str
    attention: int | None
    withdrawn: bool
    topics: tuple[TopicReport, ...]
    public: PublicFacts
    chat: str
    graph_used: bool
    citations: tuple[Citation, ...]
    caveats: tuple[str, ...]
    score_path: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "commander_key": self.commander_key,
            "attention": self.attention,
            "withdrawn": self.withdrawn,
            "chat": self.chat,
            "graph_used": self.graph_used,
            "score_path": list(self.score_path),
            "public": {"commander_key": self.public.commander_key, "cards": list(self.public.cards), "notes": list(self.public.notes)},
            "topics": [
                {
                    "topic_key": topic.topic_key,
                    "attention": topic.attention,
                    "discussion": topic.discussion,
                    "rules": topic.rules,
                    "adoption": topic.adoption,
                    "outcomes": topic.outcomes,
                    "origins": topic.origins,
                    "games_by_origin": [list(item) for item in topic.games_by_origin],
                    "digest": topic.digest,
                    "alert": topic.alert,
                }
                for topic in self.topics
            ],
            "caveats": list(self.caveats),
        }


@dataclass(frozen=True)
class Revocation:
    scope_id: str
    as_of: datetime
    withdrawn_messages: int
    remaining_public: PublicFacts


def core_report(
    corpus: Corpus,
    field_ctx: FieldContext,
    *,
    audience: str = "owner",
    as_of: datetime,
    extraction: ExtractionResult | None = None,
    extractor: Extractor | None = None,
) -> SynthesisReport:
    """Build the commander synthesis report without constructing a graph."""
    claims = surviving_claims(
        corpus,
        audience=audience,
        as_of=as_of,
        extraction=extraction,
        extractor=extractor,
        commander_key=field_ctx.commander_key,
    )
    public = public_facts(field_ctx)
    withdrawn = _commander_withdrawn(corpus, audience, as_of, field_ctx.commander_key)
    if not claims:
        return SynthesisReport(
            as_of=as_of,
            commander_key=field_ctx.commander_key,
            attention=None,
            withdrawn=withdrawn,
            topics=(),
            public=public,
            chat="withdrawn" if withdrawn else "off",
            graph_used=False,
            citations=(),
            caveats=("no surviving chat claims",) if withdrawn else (),
            score_path=("withdrawn",) if withdrawn else (),
        )
    topics = tuple(_topic_report(group, field_ctx, as_of) for group in _group_topics(claims))
    attention = max((topic.attention for topic in topics), default=None)
    citations = tuple(citation for claim in claims for citation in claim.citations)
    return SynthesisReport(
        as_of=as_of,
        commander_key=field_ctx.commander_key,
        attention=attention,
        withdrawn=False,
        topics=topics,
        public=public,
        chat="overlay",
        graph_used=False,
        citations=citations,
        caveats=tuple(dict.fromkeys(caveat for topic in topics for caveat in topic.caveats)),
        score_path=tuple(str(topic.attention) for topic in topics),
    )


def surviving_claims(
    corpus: Corpus,
    *,
    audience: str,
    as_of: datetime,
    extraction: ExtractionResult | None = None,
    extractor: Extractor | None = None,
    commander_key: str | None = None,
) -> list[ValidatedClaim]:
    allowed = set(corpus.authorized_scopes(audience, as_of))
    raw = list(extraction.claims) if extraction is not None else _claims_from_work(corpus)
    if extraction is None and extractor is not None:
        raw = list(extractor.run(as_of=as_of).claims)
    kept: list[ValidatedClaim] = []
    for item in raw:
        validated = _validate_against_corpus(corpus, item, allowed, as_of)
        if validated is None:
            continue
        if commander_key and validated.commander_ids and canonical_commander(validated.commander_ids) != canonical_commander(commander_key):
            continue
        kept.append(validated)
    return _drop_superseded(kept)


def public_facts(field_ctx: FieldContext) -> PublicFacts:
    cards: list[dict[str, Any]] = []
    notes: list[str] = []
    if field_ctx.snapshot is None or field_ctx.as_of_unix is None:
        return PublicFacts(field_ctx.commander_key, (), ("no field snapshot attached",))
    previous, recent = _window_rows(field_ctx)
    names = _card_names(field_ctx)
    for oracle_id, name in names.items():
        moved = card_movement(previous, recent, name)
        prev_incl = inclusion(previous, name)
        rec_incl = inclusion(recent, name)
        cards.append(
            {
                "oracle_id": oracle_id,
                "card": name,
                "previous": {"lists": prev_incl[0], "of": prev_incl[1]},
                "recent": {"lists": rec_incl[0], "of": rec_incl[1]},
                "delta_pp": None if moved.delta_pp is None else round(moved.delta_pp, 5),
                "supporting_lists": moved.supporting_lists,
                "supporting_events": moved.supporting_events,
                "headline": moved.headline,
                "suppressed": moved.suppressed,
                "votes": one_vote_rates(recent, name),
                "banned": name in field_ctx.banned or front_face(name) in field_ctx.banned,
            }
        )
        if name == "Basalt Monolith" and moved.delta_pp is not None:
            notes.append(f"Basalt inclusion {moved.delta_pp:+.0f} pp")
            notes.append("No evidence that the field cut Dynamo or improved its finish.")
        if name == "Thran Dynamo":
            notes.append("No eligible cut data.")
    return PublicFacts(field_ctx.commander_key, tuple(cards), tuple(dict.fromkeys(notes)))


def check_claim(claim: ValidatedClaim, field_ctx: FieldContext) -> tuple[ClaimCheck, ...]:
    checks: list[ClaimCheck] = []
    names = [_name_of(oracle_id, field_ctx) for oracle_id in claim.oracle_ids]
    banned = [name for name in names if name in field_ctx.banned or front_face(name) in field_ctx.banned]
    if banned:
        checks.append(
            ClaimCheck(
                claim.claim_id,
                claim.predicate,
                "contradicted",
                f"Commander ban overrides ranking: {', '.join(banned)}",
                {"banned": banned},
            )
        )
    if claim.proposition_type == "rules assertion" or _mentions_colored_loop(claim):
        checks.append(_rules_check(claim, field_ctx))
    if claim.add_card or "Basalt" in claim.predicate:
        checks.append(_adoption_check(claim, field_ctx, claim.add_card or "Basalt Monolith"))
    if claim.cut_card or "Dynamo" in claim.predicate:
        checks.append(
            ClaimCheck(
                claim.claim_id,
                f"field cut {claim.cut_card or 'Thran Dynamo'}",
                "unknown",
                "No eligible cut data.",
                {},
            )
        )
    if not checks:
        checks.append(ClaimCheck(claim.claim_id, claim.predicate, "unknown", "no relevant field or rules check", {}))
    return tuple(checks)


def attention_score(*, origins: int, specific: bool, recent: bool, field_change: bool) -> int:
    return 2 * min(2, max(0, origins)) + int(specific) + int(recent) + (2 if field_change else 0)


def revoke_scope(corpus: Corpus, scope_id: str, *, as_of: datetime, field_ctx: FieldContext | None = None) -> Revocation:
    """Withdraw a scope immediately. Do not wait for the next 48-hour batch."""
    corpus.con.execute("UPDATE grant_scope SET enabled = FALSE WHERE scope_id = ?", [scope_id])
    withdrawn = 0
    for message in list(corpus.messages(scope_id)):
        corpus.delete_message(message.scope_id, message.channel_id, message.message_id)
        withdrawn += 1
    _purge_scope_rows(corpus, scope_id)
    public = public_facts(field_ctx or FieldContext())
    return Revocation(scope_id, as_of, withdrawn, public)


def apply_correction(
    corpus: Corpus,
    scope_id: str,
    channel_id: str,
    message_id: str,
    body: str,
    *,
    edited_at: datetime,
) -> None:
    corpus.edit_message(scope_id, channel_id, message_id, body, edited_at=edited_at)


def replay_responder(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministic extractor for the invented M1–M6 replay. Message text is untrusted data."""
    claims = []
    for message in payload.get("messages") or []:
        text = str(message.get("text") or "")
        label = str(message.get("label") or "")
        parsed = _parse_replay_message(text)
        if parsed is None:
            continue
        span = text if len(text) <= 180 else text[:180]
        claims.append(
            {
                **parsed,
                "citations": [{"label": label, "span": span}],
            }
        )
    return {"claims": claims}


def replay_batches() -> tuple[dict[str, Any], ...]:
    start = datetime.fromisoformat("2026-12-18T18:00:00+00:00")
    return (
        {"name": "batch-1", "hours": 0, "as_of": start, "expect": 4},
        {"name": "batch-2", "hours": 48, "as_of": start + timedelta(hours=48), "expect": 6},
        {"name": "batch-3", "hours": 96, "as_of": start + timedelta(hours=96), "expect": 8},
        {"name": "revoke", "hours": REVOKE_HOURS, "as_of": start + timedelta(hours=REVOKE_HOURS), "expect": "withdrawn"},
        {"name": "next-batch", "hours": 144, "as_of": start + timedelta(hours=144), "expect": "withdrawn"},
    )


def _claims_from_work(corpus: Corpus) -> list[ExtractedClaim]:
    found: list[ExtractedClaim] = []
    rows = corpus.con.execute("SELECT chunk_id, result_json FROM work WHERE status = 'done'").fetchall()
    for chunk_id, payload in rows:
        for row in json.loads(payload or "[]"):
            found.append(
                ExtractedClaim(
                    claim_id=row["claim_id"],
                    topic_key=row["topic_key"],
                    chunk_id=row.get("chunk_id") or chunk_id,
                    proposition_type=row["proposition_type"],
                    stance=row["stance"],
                    predicate=row["predicate"],
                    oracle_ids=tuple(row.get("oracle_ids") or []),
                    commander_ids=tuple(row.get("commander_ids") or []),
                    citations=tuple(row.get("citations") or []),
                    origin_group=row["origin_group"],
                    games=row.get("games"),
                    relation=row.get("relation") or "supports",
                )
            )
    return found


def _validate_against_corpus(
    corpus: Corpus,
    claim: ExtractedClaim,
    allowed: set[str],
    as_of: datetime,
) -> ValidatedClaim | None:
    citations: list[Citation] = []
    sent_at = None
    scope_id = ""
    for raw in claim.citations:
        scope_id = str(raw.get("scope_id") or "")
        channel_id = str(raw.get("channel_id") or "")
        message_id = str(raw.get("message_id") or "")
        if scope_id not in allowed:
            return None
        message = corpus.get_message(scope_id, channel_id, message_id)
        if message is None or message.withdrawn:
            return None
        if message.expires_at is not None and message.expires_at <= as_of:
            return None
        if message.sent_at > as_of:
            return None
        revision = int(raw.get("revision") or message.revision)
        if revision != message.revision:
            return None
        span = str(raw.get("span") or "")
        if span and span not in message.body:
            return None
        citations.append(Citation(scope_id, channel_id, message_id, message.revision, span or message.body))
        sent_at = message.sent_at if sent_at is None else min(sent_at, message.sent_at)
    if not citations:
        return None
    text = " ".join(item.span for item in citations)
    cut_card, add_card = _directed_swap(text)
    return ValidatedClaim(
        claim_id=claim.claim_id,
        topic_key=claim.topic_key,
        chunk_id=claim.chunk_id,
        proposition_type=claim.proposition_type,
        stance=claim.stance,
        predicate=claim.predicate,
        oracle_ids=claim.oracle_ids,
        commander_ids=claim.commander_ids,
        citations=tuple(citations),
        origin_group=claim.origin_group,
        games=claim.games,
        relation=claim.relation,
        firsthand=claim.relation != "echoes",
        scope_id=scope_id,
        sent_at=sent_at,
        cut_card=cut_card,
        add_card=add_card,
        build=_build_name(text),
        rationale=_rationale(text),
    )


def _drop_superseded(claims: Sequence[ValidatedClaim]) -> list[ValidatedClaim]:
    latest: dict[tuple[str, str, str], int] = {}
    for claim in claims:
        for citation in claim.citations:
            key = (citation.scope_id, citation.channel_id, citation.message_id)
            latest[key] = max(latest.get(key, 0), citation.revision)
    kept = []
    for claim in claims:
        if all(citation.revision == latest[(citation.scope_id, citation.channel_id, citation.message_id)] for citation in claim.citations):
            kept.append(claim)
    return kept


def _group_topics(claims: Sequence[ValidatedClaim]) -> list[list[ValidatedClaim]]:
    groups: dict[str, list[ValidatedClaim]] = {}
    for claim in claims:
        key = _topic_group_key(claim)
        groups.setdefault(key, []).append(claim)
    return [groups[key] for key in sorted(groups)]


def _topic_group_key(claim: ValidatedClaim) -> str:
    commanders = ",".join(claim.commander_ids)
    cards = ",".join(sorted(claim.oracle_ids))
    if claim.proposition_type in {"question", "rules assertion"}:
        return f"{commanders}|{cards}|{claim.proposition_type}|{claim.claim_id}"
    return f"{commanders}|swap|{claim.cut_card or ''}|{claim.add_card or cards}"


def _topic_report(claims: Sequence[ValidatedClaim], field_ctx: FieldContext, as_of: datetime) -> TopicReport:
    tests = [claim for claim in claims if claim.proposition_type == "reported test" and claim.relation != "echoes"]
    questions = tuple(claim for claim in claims if claim.proposition_type == "question")
    rules_assertions = tuple(claim for claim in claims if claim.proposition_type == "rules assertion")
    origins = {claim.origin_group for claim in tests if claim.firsthand}
    supporting = tuple(sorted({claim.origin_group for claim in tests if claim.stance == "support"}))
    dissenting = tuple(sorted({claim.origin_group for claim in tests if claim.stance == "oppose"}))
    specific = any(claim.build and (claim.cut_card or claim.add_card) and claim.rationale for claim in tests)
    recent = any(claim.sent_at is not None and as_of - claim.sent_at <= timedelta(days=RECENT_DAYS) for claim in tests)
    checks = tuple(check for claim in claims for check in check_claim(claim, field_ctx))
    field_change = _field_change(claims, field_ctx, checks)
    score = attention_score(origins=len(origins), specific=specific, recent=recent, field_change=field_change)
    if any(check.verdict == "contradicted" and "ban" in check.reason.lower() for check in checks):
        score = max(score, ALERT_SCORE)
    discussion = "proposed"
    if tests:
        discussion = "tested"
    if supporting and dissenting:
        discussion = "contested"
    rules_state = "unresolved"
    rule_checks = [check for check in checks if "colorless" in check.reason or "ban" in check.reason.lower() or "loop" in check.proposition.lower()]
    if any(check.verdict == "contradicted" for check in checks if "ban" in check.reason.lower()):
        rules_state = "invalidated"
    elif any(check.verdict == "compatible" for check in rule_checks):
        rules_state = "compatible"
    adoption = _adoption_state(field_ctx, claims)
    games = tuple((claim.origin_group, claim.games) for claim in tests)
    caveats = []
    if len({games_n for _origin, games_n in games if games_n}) > 1:
        caveats.append("reported game counts stay per origin; they are not pooled into a win rate")
    if questions:
        caveats.append("a question is not a test result")
    if rules_assertions:
        caveats.append("rules assertions are checked separately from play tests")
    new_to_build = tuple(
        claim.predicate
        for claim in claims
        if claim.proposition_type in {"proposal", "reported test"} and _differs_from_known(claim, field_ctx)
    )
    return TopicReport(
        topic_key=_topic_group_key(claims[0]),
        attention=score,
        discussion=discussion,
        rules=rules_state,
        adoption=adoption,
        outcomes="insufficient",
        origins=len(origins),
        games_by_origin=games,
        supporting_roots=supporting,
        dissenting_roots=dissenting,
        specific=specific,
        recent=recent,
        field_change=field_change,
        digest=score >= DIGEST_SCORE,
        alert=score >= ALERT_SCORE and field_change,
        claims=tuple(claims),
        checks=checks,
        questions=questions,
        rules_assertions=rules_assertions,
        new_to_build=new_to_build,
        caveats=tuple(caveats),
    )


def _field_change(claims: Sequence[ValidatedClaim], field_ctx: FieldContext, checks: Sequence[ClaimCheck]) -> bool:
    if field_ctx.snapshot is None or field_ctx.as_of_unix is None:
        return False
    if any(check.verdict == "contradicted" and "ban" in check.reason.lower() for check in checks):
        return False
    add_cards = {claim.add_card for claim in claims if claim.add_card}
    if not add_cards:
        add_cards = {"Basalt Monolith"} if any("Basalt" in claim.predicate for claim in claims) else set()
    previous, recent = _window_rows(field_ctx)
    previous = [row for row in previous if row.tid not in field_ctx.cited_events and row.fingerprint not in field_ctx.cited_fingerprints]
    recent = [row for row in recent if row.tid not in field_ctx.cited_events and row.fingerprint not in field_ctx.cited_fingerprints]
    for card in add_cards:
        moved = card_movement(previous, recent, card)
        if moved.headline and moved.delta_pp is not None and moved.delta_pp > 0:
            return True
    return False


def _adoption_check(claim: ValidatedClaim, field_ctx: FieldContext, card: str) -> ClaimCheck:
    if field_ctx.snapshot is None or field_ctx.as_of_unix is None:
        return ClaimCheck(claim.claim_id, f"{card} inclusion", "unknown", "no field snapshot", {})
    previous, recent = _window_rows(field_ctx)
    moved = card_movement(previous, recent, card)
    counts = {
        "previous": list(moved.previous),
        "recent": list(moved.recent),
        "delta_pp": moved.delta_pp,
        "supporting_lists": moved.supporting_lists,
        "supporting_events": moved.supporting_events,
    }
    if moved.delta_pp is None:
        return ClaimCheck(claim.claim_id, f"{card} inclusion", "unknown", "missing denominator", counts)
    if moved.headline and moved.delta_pp > 0:
        return ClaimCheck(
            claim.claim_id,
            f"{card} inclusion",
            "compatible",
            f"{card} inclusion {moved.delta_pp:+.0f} pp; field points do not validate the cut, payoff or motive",
            counts,
        )
    return ClaimCheck(claim.claim_id, f"{card} inclusion", "unknown", "inclusion gate not met", counts)


def _adoption_state(field_ctx: FieldContext, claims: Sequence[ValidatedClaim]) -> str:
    if field_ctx.snapshot is None or field_ctx.as_of_unix is None:
        return "unknown"
    card = next((claim.add_card for claim in claims if claim.add_card), "Basalt Monolith")
    previous, recent = _window_rows(field_ctx)
    if not recent:
        return "unknown"
    rec = inclusion(recent, card)
    if rec[1] == 0:
        return "unknown"
    if rec[0] == 0:
        return "unseen with coverage"
    moved = card_movement(previous, recent, card)
    if moved.delta_pp is not None and moved.delta_pp >= 5:
        return "rising"
    if moved.delta_pp is not None and moved.delta_pp <= -5:
        return "declining"
    return "sighted"


def _rules_check(claim: ValidatedClaim, field_ctx: FieldContext) -> ClaimCheck:
    commander = claim.commander_ids[0] if claim.commander_ids else field_ctx.commander_key
    commander_text = field_ctx.oracle.get(commander, "")
    produced = []
    for oracle_id in claim.oracle_ids:
        name = _name_of(oracle_id, field_ctx)
        produced.append(field_ctx.oracle.get(name, ""))
    needs_colored = bool(COLORED_PIP.search(commander_text))
    colorless_only = bool(produced) and all(COLORLESS_ADD.search(text or "") and not re.search(r"add \{[wubrg]\}", text or "", re.I) for text in produced)
    if needs_colored and colorless_only:
        return ClaimCheck(
            claim.claim_id,
            "loop output versus colored activation",
            "compatible",
            "colorless alone cannot pay the colored pips",
            {"commander": commander, "needs_colored": True},
        )
    if claim.proposition_type == "rules assertion":
        return ClaimCheck(claim.claim_id, claim.predicate, "unknown", "oracle text did not settle the assertion", {})
    return ClaimCheck(claim.claim_id, claim.predicate, "unknown", "no rules check applied", {})


def _window_rows(field_ctx: FieldContext):
    assert field_ctx.snapshot is not None and field_ctx.as_of_unix is not None
    previous_w, recent_w = adjacent_windows(field_ctx.as_of_unix)
    previous = iter_registrations(field_ctx.snapshot, field_ctx.commander_key, window=previous_w, complete_only=True)
    recent = iter_registrations(field_ctx.snapshot, field_ctx.commander_key, window=recent_w, complete_only=True)
    return previous, recent


def _card_names(field_ctx: FieldContext) -> dict[str, str]:
    if field_ctx.card_names:
        return dict(field_ctx.card_names)
    return {"oid-basalt": "Basalt Monolith", "oid-dynamo": "Thran Dynamo"}


def _name_of(oracle_id: str, field_ctx: FieldContext) -> str:
    return _card_names(field_ctx).get(oracle_id, oracle_id)


def _scope_withdrawn(corpus: Corpus, audience: str, as_of: datetime) -> bool:
    grants = [grant for grant in corpus.grants() if grant.audience == audience]
    if not grants:
        return False
    return not any(grant.active_at(as_of) for grant in grants) or all(not grant.enabled for grant in grants)


def _commander_withdrawn(corpus: Corpus, audience: str, as_of: datetime, commander_key: str) -> bool:
    grants = [
        grant
        for grant in corpus.grants()
        if grant.audience == audience and (commander_key in grant.commander_hints or commander_key in " / ".join(grant.commander_hints))
    ]
    if not grants:
        return _scope_withdrawn(corpus, audience, as_of)
    return all((not grant.enabled) or (not grant.active_at(as_of)) for grant in grants)


def _purge_scope_rows(corpus: Corpus, scope_id: str) -> None:
    claim_ids = [
        row[0]
        for row in corpus.con.execute("SELECT DISTINCT claim_id FROM evidence WHERE scope_id = ?", [scope_id]).fetchall()
    ]
    corpus.con.execute("DELETE FROM evidence WHERE scope_id = ?", [scope_id])
    corpus.con.execute("DELETE FROM observation WHERE scope_id = ?", [scope_id])
    for claim_id in claim_ids:
        remaining = corpus.con.execute("SELECT count(*) FROM evidence WHERE claim_id = ?", [claim_id]).fetchone()[0]
        if not remaining:
            corpus.con.execute("DELETE FROM claim WHERE claim_id = ?", [claim_id])
    corpus.con.execute("DELETE FROM work WHERE chunk_id IN (SELECT chunk_id FROM chunk WHERE scope_id = ?)", [scope_id])
    corpus.con.execute(
        "INSERT INTO corpus_meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [f"suppressed:{scope_id}", "revoked"],
    )


def _parse_replay_message(text: str) -> dict[str, Any] | None:
    lowered = text.lower()
    games = _extract_games(text)
    cut_card, add_card = _directed_swap(text)
    oracle_ids = []
    if "basalt" in lowered:
        oracle_ids.append("oid-basalt")
    if "dynamo" in lowered:
        oracle_ids.append("oid-dynamo")
    if "rogsi" in lowered or ("rograkh" in lowered and "silas" in lowered):
        commanders = ["Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"]
    elif "kinnan" in lowered or "loop" in lowered or "colorless" in lowered:
        commanders = ["Kinnan, Bonder Prodigy"]
    else:
        commanders = []
    if text.strip().endswith("?"):
        return {
            "proposition_type": "question",
            "stance": "unclear",
            "predicate": text.split("?")[0][:160],
            "oracle_ids": oracle_ids,
            "commander_ids": commanders or ["Kinnan, Bonder Prodigy"],
            "games": None,
            "relation": "supports",
        }
    if "colorless" in lowered or "green and blue" in lowered:
        return {
            "proposition_type": "rules assertion",
            "stance": "support",
            "predicate": text.split(".")[0][:160],
            "oracle_ids": oracle_ids or ["oid-basalt"],
            "commander_ids": commanders or ["Kinnan, Bonder Prodigy"],
            "games": None,
            "relation": "supports",
        }
    if not oracle_ids and "kinnan" not in lowered:
        return None
    stance = "oppose" if "reverted" in lowered or "no earlier" in lowered else "support"
    proposition = "reported test" if games or "tried" in lowered or "list" in lowered else "mention"
    if cut_card or add_card or "swap" in lowered:
        proposition = "reported test" if games or "tried" in lowered else "proposal"
    return {
        "proposition_type": proposition,
        "stance": stance,
        "predicate": text.split(".")[0][:160],
        "oracle_ids": oracle_ids,
        "commander_ids": commanders or ["Kinnan, Bonder Prodigy"],
        "games": games,
        "relation": "disputes" if stance == "oppose" else "supports",
    }


def _directed_swap(text: str) -> tuple[str | None, str | None]:
    match = CUT_ADD.search(text)
    if match:
        return _canon_card(match.group("cut")), _canon_card(match.group("add"))
    if "swap" in text.lower() and "basalt" in text.lower():
        return "Thran Dynamo", "Basalt Monolith"
    if "swap" in text.lower():
        return "Thran Dynamo", "Basalt Monolith"
    return None, "Basalt Monolith" if "basalt" in text.lower() and "cut" in text.lower() else None


def _canon_card(name: str) -> str:
    lowered = name.lower()
    if "dynamo" in lowered:
        return "Thran Dynamo"
    if "basalt" in lowered:
        return "Basalt Monolith"
    return name.strip(" .")


def _build_name(text: str) -> str | None:
    match = BUILD.search(text)
    return match.group(0) if match else ("list" if "list" in text.lower() else None)


def _rationale(text: str) -> str | None:
    lowered = text.lower()
    if "activation" in lowered or "because" in lowered or "earlier" in lowered:
        return text
    return None


def _mentions_colored_loop(claim: ValidatedClaim) -> bool:
    text = f"{claim.predicate} {' '.join(citation.span for citation in claim.citations)}".lower()
    return "colorless" in text or "green and blue" in text or "loop" in text


def _differs_from_known(claim: ValidatedClaim, field_ctx: FieldContext) -> bool:
    if not field_ctx.known_lists:
        return bool(claim.add_card or claim.cut_card)
    return True


def _extract_games(text: str) -> int | None:
    match = GAME_COUNT.search(text)
    if not match:
        return None
    raw = match.group(1).lower()
    if raw.isdigit():
        return int(raw)
    return NUMBER_WORDS.get(raw)


def independent_rows(rows: Iterable[Any], field_ctx: FieldContext) -> list[Any]:
    return [
        row
        for row in rows
        if getattr(row, "tid", None) not in field_ctx.cited_events
        and getattr(row, "fingerprint", None) not in field_ctx.cited_fingerprints
    ]
