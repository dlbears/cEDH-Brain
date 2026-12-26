"""Scoped lexical and semantic retrieval over the typed fixture corpus.

Scope is applied before ranking. DuckDB FTS indexes stay static until a rebuild publishes a
matching revision. When the local encoder is absent, search stays lexical.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol, Sequence

from cedh_brain.pulse.corpus import EMBEDDING_DIM, Catalog, Chunk, Corpus, fts_schema_name, fts_table_name, tokenize

RRF_K = 60
BRANCH_LIMIT = 20
RESULT_LIMIT = 5
SLICE_WORDPIECES = 220
SLICE_OVERLAP = 24
WORDPIECE = re.compile(r"[A-Za-z0-9]+|[^\sA-Za-z0-9]")


class Encoder(Protocol):
    fingerprint: str

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        ...

    def wordpieces(self, text: str) -> list[str]:
        ...


@dataclass(frozen=True)
class SearchScope:
    audience: str
    as_of: datetime
    commander_key: str | None = None
    channel_id: str | None = None
    thread_id: str | None = None
    time_start: datetime | None = None
    time_end: datetime | None = None
    requested_scopes: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Citation:
    scope_id: str
    channel_id: str
    message_id: str
    revision: int
    span: str
    role: str


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    origin_id: str
    score: float
    text: str
    citations: tuple[Citation, ...]
    branches: tuple[str, ...]
    scope_id: str


@dataclass(frozen=True)
class SearchResult:
    hits: tuple[SearchHit, ...]
    coverage: str
    lexical_mode: str
    semantic_mode: str
    revisions: dict[str, int]
    caveats: tuple[str, ...]


class FixtureEncoder:
    """Deterministic local encoder for tests and offline fixtures. Not a MiniLM substitute."""

    fingerprint = "fixture-encoder-v1"

    def __init__(self, concepts: dict[str, Sequence[str]] | None = None):
        self.concepts = {key: tuple(phrases) for key, phrases in (concepts or {}).items()}

    def wordpieces(self, text: str) -> list[str]:
        return WORDPIECE.findall(text)

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        return [normalize_vector(self._embed(text)) for text in texts]

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIM
        lowered = text.lower()
        for concept, phrases in self.concepts.items():
            if any(phrase.lower() in lowered for phrase in phrases):
                vector[_bucket("concept:" + concept)] += 3.0
        for token in tokenize(text):
            vector[_bucket("tok:" + token.lower())] += 1.0
        if not any(vector):
            vector[0] = 1.0
        return vector


class MiniLMEncoder:
    """Locally provisioned all-MiniLM-L6-v2. Never downloads a model."""

    fingerprint = "all-MiniLM-L6-v2"

    def __init__(self, model: object):
        self._model = model

    def wordpieces(self, text: str) -> list[str]:
        tokenizer = getattr(self._model, "tokenizer", None)
        if tokenizer is None:
            return WORDPIECE.findall(text)
        encoded = tokenizer.encode(text, add_special_tokens=False)
        return [str(piece) for piece in encoded]

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(list(texts), normalize_embeddings=True)
        return [normalize_vector([float(value) for value in vector]) for vector in vectors]


def load_local_encoder(model_dir: Path | str | None = None) -> Encoder | None:
    path = Path(model_dir or os.environ.get("CEDH_BRAIN_MINILM", "") or "")
    if not path or not path.exists():
        return None
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        return None
    return MiniLMEncoder(SentenceTransformer(str(path)))


def fixture_encoder_from_payload(payload: dict) -> FixtureEncoder:
    return FixtureEncoder(payload.get("encoder_concepts") or {})


def normalize_vector(values: Sequence[float]) -> list[float]:
    if len(values) != EMBEDDING_DIM:
        raise ValueError(f"expected {EMBEDDING_DIM} dimensions, got {len(values)}")
    numbers = [float(value) for value in values]
    if any(not math.isfinite(value) for value in numbers):
        raise ValueError("embedding contains a non-finite value")
    norm = math.sqrt(sum(value * value for value in numbers))
    if norm == 0.0:
        raise ValueError("embedding is the zero vector")
    return [value / norm for value in numbers]


def slice_text(text: str, encoder: Encoder | None = None) -> list[str]:
    pieces = encoder.wordpieces(text) if encoder is not None else WORDPIECE.findall(text)
    if not pieces:
        return [text] if text else []
    if len(pieces) <= SLICE_WORDPIECES:
        return [text]
    slices: list[str] = []
    start = 0
    step = SLICE_WORDPIECES - SLICE_OVERLAP
    while start < len(pieces):
        window = pieces[start : start + SLICE_WORDPIECES]
        slices.append(" ".join(window))
        if start + SLICE_WORDPIECES >= len(pieces):
            break
        start += step
    return slices


def index_embeddings(corpus: Corpus, encoder: Encoder | None) -> int:
    """Embed new or changed slices. Returns the number of encoder calls' texts, not cache hits."""
    if encoder is None:
        return 0
    pending: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for chunk in corpus.live_chunks():
        for slice_no, text in enumerate(slice_text(corpus.chunk_text(chunk.chunk_id), encoder)):
            digest = _slice_hash(text)
            if digest in seen:
                continue
            seen.add(digest)
            exists = corpus.con.execute(
                "SELECT 1 FROM vector WHERE text_hash = ? AND encoder_fingerprint = ?",
                [digest, encoder.fingerprint],
            ).fetchone()
            if exists:
                continue
            pending.append((digest, text, slice_no))
    if not pending:
        return 0
    vectors = encoder.encode([text for _digest, text, _slice_no in pending])
    for (digest, _text, slice_no), vector in zip(pending, vectors, strict=True):
        normalized = normalize_vector(vector)
        corpus.con.execute(
            "INSERT INTO vector VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            [digest, encoder.fingerprint, slice_no, normalized],
        )
    return len(pending)


def search(
    corpus: Corpus,
    query: str,
    scope: SearchScope,
    *,
    encoder: Encoder | None = None,
    limit: int = RESULT_LIMIT,
) -> SearchResult:
    allowed = _authorized_scope_ids(corpus, scope)
    candidates = _scoped_chunks(corpus, allowed, scope)
    caveats: list[str] = []
    lexical_mode = "bm25"
    if corpus.fts_is_fresh():
        lexical_ids = _lexical_rank(corpus, query, candidates, allowed)
    else:
        lexical_mode = "sql-fallback"
        caveats.append("reduced lexical coverage: FTS index is stale or unavailable")
        lexical_ids = _sql_rank(corpus, query, candidates)
    semantic_mode = "absent"
    semantic_ids: list[str] = []
    if encoder is None:
        caveats.append("semantic branch omitted: local encoder is absent")
    else:
        semantic_mode = "exact-cosine"
        index_embeddings(corpus, encoder)
        semantic_ids = _semantic_rank(corpus, query, candidates, encoder)
    fused = reciprocal_rank_fusion({"lexical": lexical_ids, "semantic": semantic_ids})
    hits = _materialize_hits(corpus, fused, lexical_ids, semantic_ids, candidates, scope, limit)
    return SearchResult(
        hits=tuple(hits),
        coverage="full" if lexical_mode == "bm25" and semantic_mode == "exact-cosine" else "reduced",
        lexical_mode=lexical_mode,
        semantic_mode=semantic_mode,
        revisions={"source": corpus.revision(), "fts": corpus.fts_revision()},
        caveats=tuple(caveats),
    )


def reciprocal_rank_fusion(rankings: dict[str, Sequence[str]], *, k: int = RRF_K) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ids in rankings.values():
        seen: set[str] = set()
        rank = 0
        for chunk_id in ids:
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            rank += 1
            if rank > BRANCH_LIMIT:
                break
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _authorized_scope_ids(corpus: Corpus, scope: SearchScope) -> tuple[str, ...]:
    allowed = corpus.authorized_scopes(scope.audience, scope.as_of)
    if scope.requested_scopes is None:
        return allowed
    requested = set(scope.requested_scopes)
    return tuple(scope_id for scope_id in allowed if scope_id in requested)


def _scoped_chunks(corpus: Corpus, allowed: Sequence[str], scope: SearchScope) -> dict[str, Chunk]:
    selected: dict[str, Chunk] = {}
    grants = {grant.scope_id: grant for grant in corpus.grants()}
    for chunk in corpus.live_chunks():
        if chunk.scope_id not in allowed:
            continue
        if chunk.expires_at is not None and chunk.expires_at <= scope.as_of:
            continue
        if scope.time_start and chunk.time_end < scope.time_start:
            continue
        if scope.time_end and chunk.time_start >= scope.time_end:
            continue
        grant = grants[chunk.scope_id]
        if scope.channel_id and grant.channel_id != scope.channel_id and chunk.root_channel_id != scope.channel_id:
            continue
        if scope.thread_id and grant.thread_id != scope.thread_id:
            continue
        if scope.commander_key and not _chunk_matches_commander(corpus, chunk, scope.commander_key):
            continue
        if not _chunk_revisions_current(corpus, chunk):
            continue
        selected[chunk.chunk_id] = chunk
    return selected


def _chunk_matches_commander(corpus: Corpus, chunk: Chunk, commander_key: str) -> bool:
    members = corpus.chunk_members(chunk.chunk_id)
    for member in members:
        rows = corpus.con.execute(
            """
            SELECT commander_key FROM message_context
            WHERE scope_id = ? AND channel_id = ? AND message_id = ?
            """,
            [member.scope_id, member.channel_id, member.message_id],
        ).fetchall()
        keys = {row[0] for row in rows}
        if commander_key in keys:
            return True
        grant = next(item for item in corpus.grants() if item.scope_id == chunk.scope_id)
        if commander_key in grant.commander_hints or commander_key in " / ".join(sorted(grant.commander_hints)):
            return True
    return False


def _chunk_revisions_current(corpus: Corpus, chunk: Chunk) -> bool:
    for member in corpus.chunk_members(chunk.chunk_id):
        message = corpus.get_message(member.scope_id, member.channel_id, member.message_id)
        if message is None or message.withdrawn or message.revision != member.message_revision:
            return False
    return True


def _lexical_rank(corpus: Corpus, query: str, candidates: dict[str, Chunk], allowed: Sequence[str]) -> list[str]:
    exact = _exact_rank(corpus, query, candidates)
    bm25: list[tuple[str, float]] = []
    for scope_id in allowed:
        table = fts_table_name(scope_id)
        schema = fts_schema_name(scope_id)
        try:
            rows = corpus.con.execute(
                f"""
                SELECT chunk_id, score FROM (
                    SELECT chunk_id, {schema}.match_bm25(chunk_id, ?) AS score FROM {table}
                ) WHERE score IS NOT NULL
                ORDER BY score DESC, chunk_id
                """,
                [query],
            ).fetchall()
        except Exception:
            rows = []
        for chunk_id, score in rows:
            if chunk_id in candidates:
                bm25.append((chunk_id, float(score)))
    bm25.sort(key=lambda item: (-item[1], item[0]))
    ordered = list(dict.fromkeys([*exact, *[chunk_id for chunk_id, _score in bm25]]))
    return ordered[:BRANCH_LIMIT]


def _exact_rank(corpus: Corpus, query: str, candidates: dict[str, Chunk]) -> list[str]:
    catalog: Catalog = corpus.catalog
    resolved = catalog.resolve(query)
    needles = {query.lower(), *[item.canonical.lower() for item in resolved], *[item.surface.lower() for item in resolved]}
    oracle_ids = {item.oracle_id for item in resolved if item.oracle_id}
    hits: list[str] = []
    for chunk_id, chunk in candidates.items():
        text = corpus.chunk_text(chunk_id)
        lowered = text.lower()
        terms = {item.oracle_id for item in catalog.resolve(text) if item.oracle_id}
        if any(needle and needle in lowered for needle in needles) or (oracle_ids & terms):
            hits.append(chunk_id)
        elif any(oracle_id in text for oracle_id in oracle_ids):
            hits.append(chunk_id)
    hits.sort()
    return hits


def _sql_rank(corpus: Corpus, query: str, candidates: dict[str, Chunk]) -> list[str]:
    exact = _exact_rank(corpus, query, candidates)
    tokens = [token.lower() for token in tokenize(query)]
    scored: list[tuple[int, str]] = []
    for chunk_id in candidates:
        text = corpus.chunk_text(chunk_id).lower()
        aliases = " ".join(corpus.catalog.index_terms(corpus.chunk_text(chunk_id))).lower()
        haystack = text + " " + aliases
        score = sum(haystack.count(token) for token in tokens)
        if score:
            scored.append((score, chunk_id))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return list(dict.fromkeys([*exact, *[chunk_id for _score, chunk_id in scored]]))[:BRANCH_LIMIT]


def _semantic_rank(corpus: Corpus, query: str, candidates: dict[str, Chunk], encoder: Encoder) -> list[str]:
    query_slices = slice_text(query, encoder) or [query]
    query_vectors = [normalize_vector(vector) for vector in encoder.encode(query_slices)]
    best: dict[str, float] = {}
    for chunk_id in candidates:
        distances: list[float] = []
        for slice_no, text in enumerate(slice_text(corpus.chunk_text(chunk_id), encoder)):
            digest = _slice_hash(text)
            row = corpus.con.execute(
                "SELECT embedding FROM vector WHERE text_hash = ? AND encoder_fingerprint = ?",
                [digest, encoder.fingerprint],
            ).fetchone()
            if row is None:
                continue
            for query_vector in query_vectors:
                distance = corpus.con.execute(
                    "SELECT array_cosine_distance(?::FLOAT[384], ?::FLOAT[384])",
                    [list(row[0]), query_vector],
                ).fetchone()[0]
                distances.append(float(distance))
        if distances:
            best[chunk_id] = min(distances)
    return [chunk_id for chunk_id, _distance in sorted(best.items(), key=lambda item: (item[1], item[0]))][:BRANCH_LIMIT]


def _materialize_hits(
    corpus: Corpus,
    fused: Sequence[tuple[str, float]],
    lexical_ids: Sequence[str],
    semantic_ids: Sequence[str],
    candidates: dict[str, Chunk],
    scope: SearchScope,
    limit: int,
) -> list[SearchHit]:
    allowed = set(_authorized_scope_ids(corpus, scope))
    hits: list[SearchHit] = []
    for chunk_id, score in fused:
        chunk = candidates.get(chunk_id)
        if chunk is None or chunk.scope_id not in allowed:
            continue
        if not _chunk_revisions_current(corpus, chunk):
            continue
        branches = tuple(
            name
            for name, ids in (("lexical", lexical_ids), ("semantic", semantic_ids))
            if chunk_id in ids
        )
        hits.append(
            SearchHit(
                chunk_id=chunk_id,
                origin_id=f"{chunk.scope_id}:{chunk.root_channel_id}:{chunk.root_message_id}",
                score=score,
                text=corpus.chunk_text(chunk_id),
                citations=_citations(corpus, chunk_id),
                branches=branches,
                scope_id=chunk.scope_id,
            )
        )
    hits = _reserve_counterevidence(corpus, hits, limit)
    return hits[:limit]


def _reserve_counterevidence(corpus: Corpus, hits: list[SearchHit], limit: int) -> list[SearchHit]:
    if len(hits) <= limit:
        chosen = list(hits)
    else:
        chosen = list(hits[:limit])
    dissent = [
        hit
        for hit in hits
        if _is_dissent(corpus, hit.chunk_id) and hit.chunk_id not in {item.chunk_id for item in chosen}
    ]
    if dissent and not any(_is_dissent(corpus, hit.chunk_id) for hit in chosen):
        if chosen:
            chosen[-1] = dissent[0]
        else:
            chosen.append(dissent[0])
    return chosen


def _is_dissent(corpus: Corpus, chunk_id: str) -> bool:
    row = corpus.con.execute(
        """
        SELECT 1 FROM evidence e
        JOIN support s ON s.claim_id = e.claim_id
        WHERE s.chunk_id = ? AND e.relation = 'disputes'
        LIMIT 1
        """,
        [chunk_id],
    ).fetchone()
    if row:
        return True
    text = corpus.chunk_text(chunk_id).lower()
    return "reverted" in text or "no earlier activations" in text


def _citations(corpus: Corpus, chunk_id: str) -> tuple[Citation, ...]:
    citations: list[Citation] = []
    for member in corpus.chunk_members(chunk_id):
        message = corpus.get_message(member.scope_id, member.channel_id, member.message_id)
        if message is None or message.withdrawn:
            continue
        citations.append(
            Citation(
                scope_id=member.scope_id,
                channel_id=member.channel_id,
                message_id=member.message_id,
                revision=member.message_revision,
                span=message.body[member.span_start : member.span_end],
                role=member.role,
            )
        )
    return tuple(citations)


def _slice_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bucket(token: str) -> int:
    return int(hashlib.sha256(token.encode("utf-8")).hexdigest(), 16) % EMBEDDING_DIM
