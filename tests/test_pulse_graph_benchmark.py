"""PR 7: offline LightRAG adapter, cache purge and graph-versus-baseline benchmark."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.graph import ClaimGraph
from cedh_brain.pulse.graph_benchmark import (
    LIGHTRAG_CONTRACT,
    FilterRequired,
    OfflineLightRAG,
    benchmark_retrieval,
    canonical_support,
    document_id_for,
    project_custom_kg,
)
from cedh_brain.pulse.retrieval import fixture_encoder_from_payload, index_embeddings
from tests.pulse_support import owner_scope

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "pr7" / "m1-m6.json"
AS_OF = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)


def _claim(claim_id="M1", scope="s1-brew", chunk="chunk-m1"):
    return {
        "claim_id": claim_id,
        "chunk_id": chunk,
        "scope_id": scope,
        "commander_ids": ["Kinnan, Bonder Prodigy"],
        "oracle_ids": ["oid-basalt"],
        "predicate": "cut Thran Dynamo for Basalt Monolith",
        "citations": [{"scope_id": scope, "chunk_id": chunk}],
    }


def test_lightrag_contract_is_the_reviewed_stable_release():
    assert LIGHTRAG_CONTRACT == "v1.5.8"
    engine = OfflineLightRAG()
    assert engine.contract == "v1.5.8"


def test_custom_kg_and_journaled_documents_stay_in_isolated_workspaces():
    engine = OfflineLightRAG()
    brew = [_claim()]
    other = [_claim("S2M1", scope="s2-rogsi", chunk="chunk-s2")]
    engine.insert_custom_kg("s1-brew", project_custom_kg(brew))
    engine.insert_custom_kg("s2-rogsi", project_custom_kg(other))
    record = engine.insert_document(
        "s1-brew",
        "chunk-m1",
        1,
        "Kinnan list A: cut Thran Dynamo for Basalt Monolith.",
        entities=project_custom_kg(brew)["entities"],
        relations=project_custom_kg(brew)["relationships"],
    )
    mapped = engine.mapping_for("s1-brew", "chunk-m1", 1)
    assert mapped is not None
    assert mapped["document_id"] == document_id_for("chunk-m1", 1) == record.document_id
    assert mapped["engine_chunk_ids"]
    brew_hit = engine.query_data("s1-brew", "Basalt Monolith", mode="hybrid", allowed_scopes=("s1-brew",))
    other_hit = engine.query_data("s2-rogsi", "Basalt Monolith", mode="hybrid", allowed_scopes=("s1-brew",))
    assert brew_hit.generated is False
    assert "chunk-m1" in brew_hit.chunk_ids or brew_hit.entities
    assert other_hit.chunk_ids == ()
    assert engine.workspace("s1-brew").entities
    assert "claim:S2M1" not in engine.workspace("s1-brew").entities
    support = canonical_support(brew_hit.support_ids, brew_hit.chunk_ids)
    assert len(support) == len(set(support))


def test_graph_route_without_filters_is_rejected():
    engine = OfflineLightRAG()
    engine.insert_custom_kg("s1-brew", project_custom_kg([_claim()]))
    with pytest.raises(FilterRequired):
        engine.query_data("s1-brew", "Basalt", allowed_scopes=None)


def test_cache_purge_succeeds_with_the_model_offline():
    engine = OfflineLightRAG()
    engine.model_offline = True
    kg = project_custom_kg([_claim()])
    engine.insert_document("s1-brew", "chunk-m1", 1, "Basalt Monolith in Kinnan.", entities=kg["entities"], relations=kg["relationships"])
    space = engine.workspace("s1-brew")
    assert space.llm_cache
    engine.purge_caches("s1-brew", model_offline=True)
    assert space.llm_cache == {}
    engine.delete_document("s1-brew", document_id_for("chunk-m1", 1), delete_llm_cache=True)
    engine.purge_caches("s1-brew", model_offline=True)
    assert engine.mapping_for("s1-brew", "chunk-m1", 1) is None
    assert space.model_calls == 0
    engine.destroy_workspace("s1-brew")
    assert "s1-brew" not in engine.workspaces


def test_revision_hides_the_stale_workspace_before_rebuild():
    engine = OfflineLightRAG()
    kg = project_custom_kg([_claim()])
    engine.insert_document("s1-brew", "chunk-m1", 1, "Basalt v1", entities=kg["entities"], relations=kg["relationships"])
    engine.hide_workspace("s1-brew")
    hidden = engine.query_data("s1-brew", "Basalt", allowed_scopes=("s1-brew",))
    assert hidden.chunk_ids == ()
    engine.discard_and_rebuild("s1-brew")
    engine.workspace("s1-brew").hidden = False
    engine.insert_document("s1-brew", "chunk-m1", 2, "Basalt v2", entities=kg["entities"], relations=kg["relationships"])
    assert engine.mapping_for("s1-brew", "chunk-m1", 2) is not None
    assert engine.mapping_for("s1-brew", "chunk-m1", 1) is None


def test_custom_kg_crash_discards_the_disposable_build():
    engine = OfflineLightRAG()
    kg = project_custom_kg([_claim(), _claim("M6", chunk="chunk-m6")])
    with pytest.raises(Exception):
        engine.insert_custom_kg("s1-brew", kg, crash_after=1)
    engine.discard_and_rebuild("s1-brew", kg)
    assert engine.workspace("s1-brew").entities
    assert engine.workspace("s1-brew").crashed is False


def test_benchmark_compares_graph_routes_against_bm25_and_vectors(tmp_path):
    import json

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    corpus = Corpus(tmp_path / "pulse.duckdb")
    corpus.import_fixture(payload)
    corpus.rebuild_fts()
    encoder = fixture_encoder_from_payload(payload)
    index_embeddings(corpus, encoder)
    graph = ClaimGraph()
    graph.rebuild([_claim()])
    engine = OfflineLightRAG()
    engine.insert_custom_kg("s1-brew", project_custom_kg([_claim()]))
    chunk_id = corpus.live_chunks("s1-brew")[0].chunk_id
    engine.insert_document("s1-brew", chunk_id, 1, corpus.chunk_text(chunk_id), entities=project_custom_kg([_claim(chunk=chunk_id)])["entities"])
    report = benchmark_retrieval(
        corpus,
        "Basalt Monolith",
        owner_scope(as_of=AS_OF, requested_scopes=("s1-brew",)),
        encoder=encoder,
        graph=graph,
        engine=engine,
        graph_start="card:Basalt Monolith",
        expected_ids=(chunk_id,),
        forbidden_scopes=("s2-rogsi",),
        lightrag_mode="mix",
    )
    assert report.contract == "v1.5.8"
    assert report.baseline_ids
    assert report.unauthorized == ()
    assert report.promote_graph is False
    assert report.model_calls == 0
    mix = engine.query_data("s1-brew", "Basalt Monolith", mode="mix", allowed_scopes=("s1-brew",))
    hybrid = engine.query_data("s1-brew", "Basalt Monolith", mode="hybrid", allowed_scopes=("s1-brew",))
    assert mix.generated is False and hybrid.generated is False
    corpus.close()
