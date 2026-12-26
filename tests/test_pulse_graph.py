"""PR 7: scoped NetworkX claim graph, hop filters, shared edges and crash recovery."""
from __future__ import annotations

import networkx as nx
import pytest

from cedh_brain.pulse.graph import MAX_HOPS, MAX_PATHS, ClaimGraph, GraphWriteCrash


def claim_row(claim_id, *, scope="s1-brew", add="Basalt Monolith", cut="Thran Dynamo", chunk=None, stance="support"):
    return {
        "claim_id": claim_id,
        "chunk_id": chunk or f"chunk-{claim_id}",
        "scope_id": scope,
        "commander_ids": ["Kinnan, Bonder Prodigy"] if scope == "s1-brew" else ["Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept"],
        "oracle_ids": ["oid-basalt"] if add else ["oid-brass"],
        "cut_card": cut,
        "add_card": add,
        "predicate": f"cut {cut} for {add}" if cut and add else "mention",
        "stance": stance,
        "relation": "supports" if stance == "support" else "disputes",
        "citations": [{"scope_id": scope, "message_id": claim_id, "span": claim_id, "revision": 1}],
        "variant": "list-a",
        "role": "ramp",
        "combo": "kinnan-basalt",
        "rules_revision": "cr-2026-12",
    }


def test_projection_builds_a_directed_multigraph_without_person_nodes():
    graph = ClaimGraph()
    graph.rebuild([claim_row("M1"), claim_row("M6", stance="oppose")])
    assert isinstance(graph.graph, nx.MultiDiGraph)
    kinds = {data["kind"] for _node, data in graph.graph.nodes(data=True)}
    assert {"commander", "variant", "card", "role", "combo", "rules", "claim"} <= kinds
    assert graph.person_nodes() == ()
    assert graph.graph.has_edge("claim:M1", "card:Basalt Monolith")
    types = {data["type"] for _u, _v, data in graph.graph.edges(data=True)}
    assert {"proposes_cut", "adds", "requires", "disputes"} <= types


def test_person_nodes_are_rejected():
    graph = ClaimGraph()
    with pytest.raises(Exception):
        graph.rebuild(
            [claim_row("M1")],
            field_edges=[{"source": "person:pilot-a", "target": "card:Basalt Monolith", "source_kind": "person", "target_kind": "card"}],
        )


def test_traversal_caps_two_hops_and_twenty_paths_and_filters_every_hop():
    graph = ClaimGraph()
    rows = [claim_row(f"C{i}") for i in range(30)]
    graph.rebuild(rows)
    paths = graph.traverse("commander:Kinnan, Bonder Prodigy", allowed_scopes=("s1-brew",), max_hops=9, path_cap=50)
    assert paths
    assert all(path.hops <= MAX_HOPS for path in paths)
    assert len(paths) <= MAX_PATHS
    assert all(path.causal is False for path in paths)
    assert all(path.citations or path.hops == 1 for path in paths)


def test_cross_scope_denial_at_every_hop():
    graph = ClaimGraph()
    graph.rebuild(
        [
            claim_row("M1", scope="s1-brew"),
            claim_row("S2M1", scope="s2-rogsi", add=None, cut=None),
        ],
        field_edges=[
            {
                "source": "card:Basalt Monolith",
                "target": "event:open-1",
                "source_kind": "card",
                "target_kind": "event",
                "type": "observed_in",
                "scope_id": "public",
                "support_id": "event:open-1",
            }
        ],
    )
    brew = graph.traverse("card:Basalt Monolith", allowed_scopes=("s1-brew",))
    assert brew
    reached = {node for path in brew for node in path.nodes}
    assert "claim:M1" in reached
    assert "claim:S2M1" not in reached
    assert all("s2-rogsi" not in str(edge.get("scope_id")) for path in brew for edge in path.edges)
    hop_nodes = {path.nodes[1] for path in brew if len(path.nodes) > 1}
    assert "claim:S2M1" not in hop_nodes
    two_hop = {path.nodes[2] for path in brew if len(path.nodes) > 2}
    assert "claim:S2M1" not in two_hop
    denied = graph.traverse("claim:S2M1", allowed_scopes=("s1-brew",))
    assert denied == ()
    public = graph.traverse("card:Basalt Monolith", allowed_scopes=("s1-brew",))
    assert any("event:open-1" in path.nodes for path in public)


def test_shared_edge_survives_one_lost_source_then_drops_when_none_remain():
    graph = ClaimGraph()
    graph.rebuild([claim_row("A"), claim_row("B")])
    support = graph.edge_support("commander:Kinnan, Bonder Prodigy", "card:Basalt Monolith", "involves")
    assert set(support) >= {"A", "B"}
    graph.withdraw_support(["A"])
    remaining = graph.edge_support("commander:Kinnan, Bonder Prodigy", "card:Basalt Monolith", "involves")
    assert remaining == ("B",)
    assert "claim:A" not in graph.graph
    graph.withdraw_support(["B"])
    assert graph.edge_support("commander:Kinnan, Bonder Prodigy", "card:Basalt Monolith", "involves") == ()
    assert not graph.graph.has_edge("commander:Kinnan, Bonder Prodigy", "card:Basalt Monolith")


def test_crash_halfway_through_graph_writes_keeps_the_previous_revision():
    graph = ClaimGraph()
    first = graph.rebuild([claim_row("A")])
    published_nodes = set(graph.graph.nodes())
    with pytest.raises(GraphWriteCrash):
        graph.rebuild([claim_row("A"), claim_row("B"), claim_row("C")], crash_after=2)
    assert graph.revision == first.revision
    assert set(graph.graph.nodes()) == published_nodes
    recovered = graph.recover([claim_row("A"), claim_row("B")])
    assert recovered.revision == first.revision + 1
    assert "claim:B" in graph.graph
