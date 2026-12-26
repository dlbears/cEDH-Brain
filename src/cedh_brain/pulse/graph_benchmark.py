"""Offline LightRAG adapter and retrieval benchmark against the non-graph baseline.

The reviewed contract is LightRAG v1.5.8. This module never imports LightRAG, never opens a
network connection and never asks a model to erase data. Custom KG writes are disposable;
journaled document insertion is benchmarked separately. Graph and DuckDB stores are not
counted as independent support.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.graph import MAX_HOPS, MAX_PATHS, ClaimGraph
from cedh_brain.pulse.retrieval import BRANCH_LIMIT, Encoder, SearchScope, reciprocal_rank_fusion, search

LIGHTRAG_CONTRACT = "v1.5.8"
QUERY_MODES = frozenset({"hybrid", "mix", "local", "global", "naive"})


class BenchmarkError(RuntimeError):
    """The graph benchmark refused an unsafe or incomplete operation."""


class FilterRequired(BenchmarkError):
    """A graph route could not enforce filters before retrieval."""


class ModelOffline(BenchmarkError):
    """Erasure refused to call a model."""


@dataclass
class DocumentRecord:
    document_id: str
    chunk_id: str
    revision: int
    text: str
    scope_id: str
    engine_chunk_ids: tuple[str, ...]
    edge_ids: tuple[str, ...]
    journal: str = "committed"


@dataclass
class Workspace:
    scope_id: str
    hidden: bool = False
    documents: dict[str, DocumentRecord] = field(default_factory=dict)
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    relations: dict[str, dict[str, Any]] = field(default_factory=dict)
    llm_cache: dict[str, str] = field(default_factory=dict)
    kv: dict[str, str] = field(default_factory=dict)
    vectors: dict[str, list[float]] = field(default_factory=dict)
    mapping: dict[tuple[str, int], str] = field(default_factory=dict)
    crashed: bool = False
    model_calls: int = 0


@dataclass(frozen=True)
class QueryData:
    mode: str
    chunk_ids: tuple[str, ...]
    entities: tuple[str, ...]
    relationships: tuple[tuple[str, str], ...]
    generated: bool
    citations: tuple[dict[str, Any], ...]
    support_ids: tuple[str, ...]


@dataclass(frozen=True)
class BenchmarkReport:
    contract: str
    baseline_ids: tuple[str, ...]
    networkx_ids: tuple[str, ...]
    lightrag_ids: tuple[str, ...]
    fused_ids: tuple[str, ...]
    unauthorized: tuple[str, ...]
    recall_at_5: float | None
    promote_graph: bool
    notes: tuple[str, ...]
    model_calls: int
    path_cap: int = MAX_PATHS
    hop_cap: int = MAX_HOPS


class OfflineLightRAG:
    """Stand-in for LightRAG v1.5.8 custom KG insertion, journaled docs and aquery_data."""

    contract = LIGHTRAG_CONTRACT

    def __init__(self) -> None:
        self.workspaces: dict[str, Workspace] = {}
        self.model_offline = False

    def workspace(self, scope_id: str) -> Workspace:
        if scope_id not in self.workspaces:
            self.workspaces[scope_id] = Workspace(scope_id)
        return self.workspaces[scope_id]

    def insert_custom_kg(
        self,
        scope_id: str,
        custom_kg: Mapping[str, Any],
        *,
        crash_after: int | None = None,
    ) -> None:
        """Project validated entities and relations. No second extraction. No crash journal."""
        space = self.workspace(scope_id)
        if space.hidden:
            raise BenchmarkError("workspace is hidden")
        writes = 0
        try:
            for entity in custom_kg.get("entities") or []:
                name = str(entity["entity_name"])
                current = space.entities.get(name, {"entity_name": name, "source_ids": [], "chunks": []})
                source_ids = list(dict.fromkeys([*current.get("source_ids", []), *list(entity.get("source_ids") or [])]))
                chunks = list(dict.fromkeys([*current.get("chunks", []), *list(entity.get("chunks") or [])]))
                space.entities[name] = {
                    "entity_name": name,
                    "entity_type": entity.get("entity_type") or current.get("entity_type") or "card",
                    "description": entity.get("description") or current.get("description") or name,
                    "source_ids": source_ids,
                    "chunks": chunks,
                    "scope_id": scope_id,
                }
                writes += 1
                space.kv[f"entity:{name}"] = json.dumps(space.entities[name], sort_keys=True)
                if crash_after is not None and writes >= crash_after:
                    space.crashed = True
                    raise BenchmarkError("crash halfway through custom KG writes")
            for relation in custom_kg.get("relationships") or []:
                key = f"{relation['src_id']}|{relation['tgt_id']}|{relation.get('keywords') or ''}"
                current = space.relations.get(key, {"source_ids": [], "chunks": []})
                source_ids = list(dict.fromkeys([*current.get("source_ids", []), *list(relation.get("source_ids") or [])]))
                chunks = list(dict.fromkeys([*current.get("chunks", []), *list(relation.get("chunks") or [])]))
                space.relations[key] = {
                    "src_id": relation["src_id"],
                    "tgt_id": relation["tgt_id"],
                    "keywords": relation.get("keywords") or "",
                    "description": relation.get("description") or "",
                    "source_ids": source_ids,
                    "chunks": chunks,
                    "scope_id": scope_id,
                }
                writes += 1
                if crash_after is not None and writes >= crash_after:
                    space.crashed = True
                    raise BenchmarkError("crash halfway through custom KG writes")
        except BenchmarkError:
            self.discard_and_rebuild(scope_id, custom_kg)
            raise

    def insert_document(
        self,
        scope_id: str,
        chunk_id: str,
        revision: int,
        text: str,
        *,
        entities: Sequence[Mapping[str, Any]] = (),
        relations: Sequence[Mapping[str, Any]] = (),
    ) -> DocumentRecord:
        """Journaled insertion of one immutable document per chunk revision."""
        space = self.workspace(scope_id)
        document_id = document_id_for(chunk_id, revision)
        existing = space.documents.get(document_id)
        if existing is not None and existing.journal == "committed":
            return existing
        engine_chunk = hashlib.sha256(f"{document_id}|{text}".encode()).hexdigest()[:16]
        edge_ids = tuple(
            hashlib.sha256(f"{document_id}|{item.get('src_id')}|{item.get('tgt_id')}".encode()).hexdigest()[:16]
            for item in relations
        )
        record = DocumentRecord(
            document_id=document_id,
            chunk_id=chunk_id,
            revision=revision,
            text=text,
            scope_id=scope_id,
            engine_chunk_ids=(engine_chunk,),
            edge_ids=edge_ids,
            journal="pending",
        )
        space.documents[document_id] = record
        space.kv[f"doc:{document_id}"] = text
        space.llm_cache[f"extract:{document_id}"] = json.dumps({"entities": list(entities), "relations": list(relations)})
        self.insert_custom_kg(scope_id, {"entities": list(entities), "relationships": list(relations)})
        record.journal = "committed"
        space.mapping[(chunk_id, revision)] = document_id
        space.vectors[engine_chunk] = [0.0, 1.0]
        return record

    def hide_workspace(self, scope_id: str) -> None:
        self.workspace(scope_id).hidden = True

    def delete_document(self, scope_id: str, document_id: str, *, delete_llm_cache: bool = True) -> None:
        """Erase locally. Native LightRAG deletion may call a model on cache misses; this path never does."""
        space = self.workspace(scope_id)
        record = space.documents.pop(document_id, None)
        space.kv.pop(f"doc:{document_id}", None)
        if delete_llm_cache:
            space.llm_cache.pop(f"extract:{document_id}", None)
        if record is None:
            return
        space.mapping.pop((record.chunk_id, record.revision), None)
        for chunk_id in record.engine_chunk_ids:
            space.vectors.pop(chunk_id, None)
        surviving = {(item.chunk_id, item.revision) for item in space.documents.values()}
        self._drop_unreferenced(space, surviving)

    def purge_caches(self, scope_id: str, *, model_offline: bool = True) -> None:
        """Drop caches and verify remaining references. Never depends on an outbound call."""
        space = self.workspace(scope_id)
        if not model_offline and self.model_offline:
            raise ModelOffline("cache purge cannot call a model")
        space.llm_cache.clear()
        surviving_docs = set(space.documents)
        for key in list(space.kv):
            if key.startswith("doc:") and key[4:] not in surviving_docs:
                space.kv.pop(key, None)
        surviving_chunks = {chunk for record in space.documents.values() for chunk in record.engine_chunk_ids}
        for chunk_id in list(space.vectors):
            if chunk_id not in surviving_chunks:
                space.vectors.pop(chunk_id, None)
        referenced = {source for entity in space.entities.values() for source in entity.get("source_ids") or []}
        live_support = {record.chunk_id for record in space.documents.values()} | {
            source for entity in space.entities.values() for source in entity.get("chunks") or []
        }
        stale = [name for name, entity in space.entities.items() if entity.get("chunks") and not set(entity["chunks"]) & live_support]
        for name in stale:
            space.entities.pop(name, None)
        if referenced and not live_support and space.documents:
            raise BenchmarkError("cache purge left unverifiable references")

    def discard_and_rebuild(self, scope_id: str, custom_kg: Mapping[str, Any] | None = None) -> None:
        hidden = self.workspace(scope_id).hidden
        self.workspaces[scope_id] = Workspace(scope_id, hidden=hidden)
        if custom_kg is not None and not hidden:
            space = self.workspace(scope_id)
            for entity in custom_kg.get("entities") or []:
                name = str(entity["entity_name"])
                space.entities[name] = {
                    "entity_name": name,
                    "entity_type": entity.get("entity_type") or "card",
                    "description": entity.get("description") or name,
                    "source_ids": list(entity.get("source_ids") or []),
                    "chunks": list(entity.get("chunks") or []),
                    "scope_id": scope_id,
                }

    def destroy_workspace(self, scope_id: str) -> None:
        self.workspaces.pop(scope_id, None)

    def query_data(
        self,
        scope_id: str,
        query: str,
        *,
        mode: str = "hybrid",
        allowed_scopes: Sequence[str] | None = None,
        generate: bool = False,
    ) -> QueryData:
        if allowed_scopes is None:
            raise FilterRequired("graph route must enforce filters before retrieval")
        if scope_id not in allowed_scopes:
            return QueryData(mode, (), (), (), False, (), ())
        if mode not in QUERY_MODES:
            raise BenchmarkError(f"unsupported query mode {mode}")
        if generate:
            raise BenchmarkError("benchmark uses aquery_data; it does not generate a second answer")
        space = self.workspace(scope_id)
        if space.hidden or space.crashed:
            return QueryData(mode, (), (), (), False, (), ())
        tokens = {token.lower() for token in query.replace("?", " ").split() if token}
        entities = []
        for name, entity in space.entities.items():
            haystack = f"{name} {entity.get('description') or ''}".lower()
            if any(token in haystack for token in tokens) or mode in {"hybrid", "mix", "local"} and any(
                token in name.lower() for token in tokens
            ):
                entities.append(name)
        relationships = []
        if mode in {"hybrid", "global", "mix"}:
            for relation in space.relations.values():
                blob = f"{relation['src_id']} {relation['tgt_id']} {relation.get('keywords') or ''} {relation.get('description') or ''}".lower()
                if any(token in blob for token in tokens) or relation["src_id"] in entities or relation["tgt_id"] in entities:
                    relationships.append((relation["src_id"], relation["tgt_id"]))
                    if relation["src_id"] not in entities:
                        entities.append(relation["src_id"])
                    if relation["tgt_id"] not in entities:
                        entities.append(relation["tgt_id"])
        chunk_ids: list[str] = []
        citations: list[dict[str, Any]] = []
        support: list[str] = []
        if mode in {"mix", "naive"}:
            for record in space.documents.values():
                if any(token in record.text.lower() for token in tokens):
                    chunk_ids.append(record.chunk_id)
                    citations.append({"chunk_id": record.chunk_id, "revision": record.revision, "scope_id": scope_id})
                    support.append(record.chunk_id)
        for name in entities:
            entity = space.entities.get(name) or {}
            for chunk_id in entity.get("chunks") or []:
                if chunk_id not in chunk_ids:
                    chunk_ids.append(chunk_id)
                    support.append(chunk_id)
        return QueryData(
            mode=mode,
            chunk_ids=tuple(chunk_ids[:BRANCH_LIMIT]),
            entities=tuple(entities[:BRANCH_LIMIT]),
            relationships=tuple(relationships[:BRANCH_LIMIT]),
            generated=False,
            citations=tuple(citations),
            support_ids=tuple(dict.fromkeys(support)),
        )

    def mapping_for(self, scope_id: str, chunk_id: str, revision: int) -> dict[str, Any] | None:
        space = self.workspace(scope_id)
        document_id = space.mapping.get((chunk_id, revision))
        if document_id is None:
            return None
        record = space.documents[document_id]
        return {
            "chunk_id": chunk_id,
            "revision": revision,
            "document_id": document_id,
            "engine_chunk_ids": list(record.engine_chunk_ids),
            "edge_ids": list(record.edge_ids),
        }

    def _drop_unreferenced(self, space: Workspace, surviving: set[tuple[str, int]]) -> None:
        live_chunks = {chunk_id for chunk_id, _revision in surviving}
        for name, entity in list(space.entities.items()):
            chunks = [chunk for chunk in entity.get("chunks") or [] if chunk in live_chunks]
            sources = [source for source in entity.get("source_ids") or [] if source in live_chunks or source in space.documents]
            if not chunks and entity.get("chunks"):
                space.entities.pop(name, None)
            else:
                entity["chunks"] = chunks
                entity["source_ids"] = sources
        for key, relation in list(space.relations.items()):
            chunks = [chunk for chunk in relation.get("chunks") or [] if chunk in live_chunks]
            if not chunks and relation.get("chunks"):
                space.relations.pop(key, None)
            else:
                relation["chunks"] = chunks


def document_id_for(chunk_id: str, revision: int) -> str:
    return hashlib.sha256(f"{chunk_id}|{revision}".encode()).hexdigest()[:20]


def project_custom_kg(claims: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    entities = []
    relationships = []
    for claim in claims:
        chunk_id = str(claim.get("chunk_id") or claim["claim_id"])
        claim_name = f"claim:{claim['claim_id']}"
        entities.append(
            {
                "entity_name": claim_name,
                "entity_type": "claim",
                "description": claim.get("predicate") or claim_name,
                "source_ids": [claim["claim_id"]],
                "chunks": [chunk_id],
            }
        )
        for commander in claim.get("commander_ids") or []:
            entities.append(
                {
                    "entity_name": f"commander:{commander}",
                    "entity_type": "commander",
                    "description": str(commander),
                    "source_ids": [claim["claim_id"]],
                    "chunks": [chunk_id],
                }
            )
            relationships.append(
                {
                    "src_id": claim_name,
                    "tgt_id": f"commander:{commander}",
                    "keywords": "about",
                    "description": claim.get("predicate") or "",
                    "source_ids": [claim["claim_id"]],
                    "chunks": [chunk_id],
                }
            )
        for oracle_id in claim.get("oracle_ids") or []:
            entities.append(
                {
                    "entity_name": f"card:{oracle_id}",
                    "entity_type": "card",
                    "description": str(oracle_id),
                    "source_ids": [claim["claim_id"]],
                    "chunks": [chunk_id],
                }
            )
            relationships.append(
                {
                    "src_id": claim_name,
                    "tgt_id": f"card:{oracle_id}",
                    "keywords": "involves",
                    "description": claim.get("predicate") or "",
                    "source_ids": [claim["claim_id"]],
                    "chunks": [chunk_id],
                }
            )
    return {"entities": entities, "relationships": relationships}


def canonical_support(*groups: Sequence[str]) -> tuple[str, ...]:
    """Collapse graph and text hits to canonical chunk or claim IDs. Never double-count stores."""
    return tuple(dict.fromkeys(item for group in groups for item in group))


def benchmark_retrieval(
    corpus: Corpus,
    query: str,
    scope: SearchScope,
    *,
    encoder: Encoder | None,
    graph: ClaimGraph | None,
    engine: OfflineLightRAG | None,
    graph_start: str | None = None,
    expected_ids: Sequence[str] = (),
    forbidden_scopes: Sequence[str] = (),
    lightrag_mode: str = "hybrid",
) -> BenchmarkReport:
    baseline = search(corpus, query, scope, encoder=encoder)
    baseline_ids = tuple(hit.chunk_id for hit in baseline.hits)
    allowed = tuple(scope.requested_scopes or corpus.authorized_scopes(scope.audience, scope.as_of))
    networkx_ids: tuple[str, ...] = ()
    if graph is not None and graph_start:
        networkx_ids = graph.retrieve(graph_start, allowed_scopes=allowed)
    lightrag_ids: tuple[str, ...] = ()
    model_calls = 0
    if engine is not None:
        space_id = allowed[0] if allowed else ""
        if not space_id:
            raise FilterRequired("graph route must enforce filters before retrieval")
        data = engine.query_data(space_id, query, mode=lightrag_mode, allowed_scopes=allowed, generate=False)
        lightrag_ids = data.chunk_ids
        model_calls = engine.workspace(space_id).model_calls
    fused = reciprocal_rank_fusion({"lexical-semantic": list(baseline_ids), "graph": list(networkx_ids or lightrag_ids)})
    fused_ids = tuple(chunk_id for chunk_id, _score in fused[:5])
    unauthorized = tuple(
        hit.scope_id
        for hit in baseline.hits
        if hit.scope_id in forbidden_scopes or (scope.requested_scopes and hit.scope_id not in scope.requested_scopes)
    )
    recall = None
    if expected_ids:
        top = set(fused_ids or baseline_ids[:5])
        recall = len(top & set(expected_ids)) / len(set(expected_ids))
    notes = [
        "LightRAG hybrid is entity-local plus relationship-global, not BM25 plus vectors",
        "promotion requires ≥10 pp multi-hop lift, unchanged factual accuracy, ≤2 s warm p95 and no unapproved inference",
        "these figures are a fixture benchmark, not a Mac measurement",
    ]
    return BenchmarkReport(
        contract=LIGHTRAG_CONTRACT,
        baseline_ids=baseline_ids,
        networkx_ids=networkx_ids,
        lightrag_ids=lightrag_ids,
        fused_ids=fused_ids,
        unauthorized=unauthorized,
        recall_at_5=recall,
        promote_graph=False,
        notes=tuple(notes),
        model_calls=model_calls,
    )
