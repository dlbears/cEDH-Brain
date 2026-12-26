"""In-memory NetworkX projection of validated claim rows.

The graph is derived, never a second corpus. Traversal is capped at two hops and twenty
candidate paths, with scope filtered at every hop. Person nodes are not created. A path
suggests a connection; it is not a causal proof.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

MAX_HOPS = 2
MAX_PATHS = 20
NODE_KINDS = frozenset({"commander", "variant", "card", "role", "combo", "rules", "claim", "event"})
FORBIDDEN_KINDS = frozenset({"person", "player", "author", "speaker", "user"})
EDGE_TYPES = frozenset({"proposes_cut", "adds", "requires", "disputes", "observed_in", "about", "involves"})


class GraphError(RuntimeError):
    """The derived graph could not be built or queried."""


class GraphWriteCrash(GraphError):
    """A staged graph write stopped before the published revision swapped."""


class GraphUnavailable(GraphError):
    """NetworkX is not installed. Core reports do not need it."""


def _networkx():
    try:
        import networkx as nx
    except ImportError as error:
        raise GraphUnavailable("NetworkX is an optional graph extra") from error
    return nx


@dataclass(frozen=True)
class GraphPath:
    nodes: tuple[str, ...]
    edges: tuple[dict[str, Any], ...]
    citations: tuple[dict[str, Any], ...]
    hops: int
    causal: bool = False


@dataclass(frozen=True)
class GraphSnapshot:
    revision: int
    nodes: int
    edges: int
    kinds: tuple[str, ...]


class ClaimGraph:
    """Directed multigraph rebuilt from surviving validated claims."""

    def __init__(self) -> None:
        nx = _networkx()
        self._nx = nx
        self.graph = nx.MultiDiGraph()
        self.revision = 0
        self._published = nx.MultiDiGraph()

    def snapshot(self) -> GraphSnapshot:
        kinds = tuple(sorted({str(data.get("kind")) for _node, data in self.graph.nodes(data=True)}))
        return GraphSnapshot(self.revision, self.graph.number_of_nodes(), self.graph.number_of_edges(), kinds)

    def rebuild(
        self,
        claims: Sequence[Mapping[str, Any]],
        *,
        field_edges: Sequence[Mapping[str, Any]] = (),
        crash_after: int | None = None,
    ) -> GraphSnapshot:
        staging = self._nx.MultiDiGraph()
        writes = 0
        for claim in claims:
            self._project_claim(staging, claim)
            writes += 1
            if crash_after is not None and writes >= crash_after:
                raise GraphWriteCrash("crash halfway through graph writes")
        for edge in field_edges:
            self._project_field_edge(staging, edge)
            writes += 1
            if crash_after is not None and writes >= crash_after:
                raise GraphWriteCrash("crash halfway through graph writes")
        self._assert_no_person_nodes(staging)
        self.graph = staging
        self._published = staging.copy()
        self.revision += 1
        return self.snapshot()

    def recover(self, claims: Sequence[Mapping[str, Any]], **kwargs: Any) -> GraphSnapshot:
        """Discard a crashed staging graph and rebuild from surviving rows."""
        self.graph = self._published.copy()
        return self.rebuild(claims, **kwargs)

    def withdraw_support(self, support_ids: Iterable[str]) -> GraphSnapshot:
        drop = set(support_ids)
        doomed_edges = []
        for source, target, key, data in list(self.graph.edges(keys=True, data=True)):
            remaining = [item for item in data.get("support_ids") or [] if item not in drop]
            if remaining:
                data["support_ids"] = remaining
            else:
                doomed_edges.append((source, target, key))
        for source, target, key in doomed_edges:
            self.graph.remove_edge(source, target, key)
        doomed_nodes = [
            node
            for node, data in list(self.graph.nodes(data=True))
            if data.get("kind") == "claim" and data.get("claim_id") in drop
        ]
        self.graph.remove_nodes_from(doomed_nodes)
        isolates = [node for node in list(self.graph.nodes()) if self.graph.degree(node) == 0 and self.graph.nodes[node].get("kind") == "claim"]
        self.graph.remove_nodes_from(isolates)
        self._published = self.graph.copy()
        self.revision += 1
        return self.snapshot()

    def traverse(
        self,
        start: str,
        *,
        allowed_scopes: Sequence[str],
        max_hops: int = MAX_HOPS,
        path_cap: int = MAX_PATHS,
    ) -> tuple[GraphPath, ...]:
        if start not in self.graph:
            return ()
        allowed = set(allowed_scopes)
        if not self._node_visible(start, allowed):
            return ()
        hops_limit = min(max_hops, MAX_HOPS)
        cap = min(path_cap, MAX_PATHS)
        found: list[GraphPath] = []
        queue: list[tuple[str, tuple[str, ...], tuple[dict[str, Any], ...]]] = [(start, (start,), ())]
        while queue and len(found) < cap:
            node, node_path, edge_path = queue.pop(0)
            hops = len(edge_path)
            if hops:
                found.append(
                    GraphPath(
                        nodes=node_path,
                        edges=edge_path,
                        citations=tuple(citation for edge in edge_path for citation in edge.get("citations") or ()),
                        hops=hops,
                        causal=False,
                    )
                )
                if len(found) >= cap:
                    break
            if hops >= hops_limit:
                continue
            for neighbor, edge in self._neighbors(node, allowed):
                if neighbor in node_path:
                    continue
                if not self._node_visible(neighbor, allowed):
                    continue
                queue.append((neighbor, node_path + (neighbor,), edge_path + (edge,)))
        return tuple(found[:cap])

    def retrieve(
        self,
        start: str,
        *,
        allowed_scopes: Sequence[str],
    ) -> tuple[str, ...]:
        chunk_ids: list[str] = []
        for path in self.traverse(start, allowed_scopes=allowed_scopes):
            for node in path.nodes:
                data = self.graph.nodes[node]
                chunk_id = data.get("chunk_id")
                if chunk_id and chunk_id not in chunk_ids:
                    chunk_ids.append(str(chunk_id))
        return tuple(chunk_ids)

    def edge_support(self, source: str, target: str, edge_type: str) -> tuple[str, ...]:
        found: list[str] = []
        if not self.graph.has_edge(source, target):
            return ()
        for _key, data in self.graph[source][target].items():
            if data.get("type") == edge_type:
                found.extend(data.get("support_ids") or [])
        return tuple(found)

    def person_nodes(self) -> tuple[str, ...]:
        return tuple(
            node
            for node, data in self.graph.nodes(data=True)
            if str(data.get("kind")) in FORBIDDEN_KINDS or str(node).startswith("person:")
        )

    def _project_claim(self, graph: Any, claim: Mapping[str, Any]) -> None:
        claim_id = str(claim["claim_id"])
        scope_id = str(claim.get("scope_id") or "")
        citations = tuple(claim.get("citations") or ())
        support_id = claim_id
        claim_node = f"claim:{claim_id}"
        self._add_node(
            graph,
            claim_node,
            kind="claim",
            scope_id=scope_id,
            claim_id=claim_id,
            chunk_id=claim.get("chunk_id") or "",
            stance=claim.get("stance"),
            public=False,
        )
        commanders = [str(item) for item in claim.get("commander_ids") or ()]
        for commander in commanders:
            node = f"commander:{commander}"
            self._add_node(graph, node, kind="commander", public=True)
            self._add_edge(
                graph,
                claim_node,
                node,
                edge_type="about",
                scope_id=scope_id,
                support_id=support_id,
                citations=citations,
                revision=claim.get("revision") or 1,
            )
        if claim.get("variant"):
            variant = f"variant:{claim['variant']}"
            self._add_node(graph, variant, kind="variant", public=True)
            self._add_edge(graph, claim_node, variant, edge_type="about", scope_id=scope_id, support_id=support_id, citations=citations)
        if claim.get("cut_card"):
            card = f"card:{claim['cut_card']}"
            self._add_node(graph, card, kind="card", public=True, oracle_id=claim.get("cut_oracle_id"))
            self._add_edge(
                graph,
                claim_node,
                card,
                edge_type="proposes_cut",
                scope_id=scope_id,
                support_id=support_id,
                citations=citations,
                condition=claim.get("condition"),
            )
        add_card = claim.get("add_card")
        oracle_ids = [str(item) for item in claim.get("oracle_ids") or ()]
        cards = []
        if add_card:
            cards.append(str(add_card))
        for oracle_id in oracle_ids:
            cards.append(oracle_id)
        for card_name in dict.fromkeys(cards):
            card = f"card:{card_name}"
            self._add_node(graph, card, kind="card", public=True)
            edge_type = "adds" if add_card and card_name in {add_card, "oid-basalt", "Basalt Monolith"} else "involves"
            self._add_edge(
                graph,
                claim_node,
                card,
                edge_type=edge_type,
                scope_id=scope_id,
                support_id=support_id,
                citations=citations,
                condition=claim.get("condition"),
            )
            for commander in commanders:
                shared_source = f"commander:{commander}"
                self._add_edge(
                    graph,
                    shared_source,
                    card,
                    edge_type="involves",
                    scope_id=scope_id,
                    support_id=support_id,
                    citations=citations,
                    shared=True,
                )
        if claim.get("role"):
            role = f"role:{claim['role']}"
            self._add_node(graph, role, kind="role", public=True)
            self._add_edge(graph, claim_node, role, edge_type="involves", scope_id=scope_id, support_id=support_id, citations=citations)
        if claim.get("combo"):
            combo = f"combo:{claim['combo']}"
            self._add_node(graph, combo, kind="combo", public=True)
            self._add_edge(graph, claim_node, combo, edge_type="requires", scope_id=scope_id, support_id=support_id, citations=citations)
            for card_name in cards:
                self._add_edge(
                    graph,
                    combo,
                    f"card:{card_name}",
                    edge_type="requires",
                    scope_id=scope_id,
                    support_id=support_id,
                    citations=citations,
                )
        if claim.get("rules_revision"):
            rules = f"rules:{claim['rules_revision']}"
            self._add_node(graph, rules, kind="rules", public=True)
            self._add_edge(graph, claim_node, rules, edge_type="about", scope_id=scope_id, support_id=support_id, citations=citations)
        if claim.get("disputes"):
            other = f"claim:{claim['disputes']}"
            self._add_edge(graph, claim_node, other, edge_type="disputes", scope_id=scope_id, support_id=support_id, citations=citations)
        elif claim.get("relation") == "disputes" or claim.get("stance") == "oppose":
            target = f"card:{claim.get('add_card') or (claim.get('oracle_ids') or ['unknown'])[0]}"
            self._add_node(graph, target, kind="card", public=True)
            self._add_edge(graph, claim_node, target, edge_type="disputes", scope_id=scope_id, support_id=support_id, citations=citations)

    def _project_field_edge(self, graph: Any, edge: Mapping[str, Any]) -> None:
        source = str(edge["source"])
        target = str(edge["target"])
        source_kind = str(edge.get("source_kind") or source.split(":", 1)[0])
        target_kind = str(edge.get("target_kind") or target.split(":", 1)[0])
        if source_kind in FORBIDDEN_KINDS or target_kind in FORBIDDEN_KINDS:
            raise GraphError("person nodes are not allowed")
        self._add_node(graph, source, kind=source_kind if source_kind in NODE_KINDS else "card", public=True)
        self._add_node(graph, target, kind=target_kind if target_kind in NODE_KINDS else "event", public=True)
        self._add_edge(
            graph,
            source,
            target,
            edge_type=str(edge.get("type") or "observed_in"),
            scope_id=str(edge.get("scope_id") or "public"),
            support_id=str(edge.get("support_id") or edge.get("source")),
            citations=tuple(edge.get("citations") or ()),
            public=True,
        )

    def _add_node(self, graph: Any, node: str, **attrs: Any) -> None:
        kind = str(attrs.get("kind") or "")
        if kind in FORBIDDEN_KINDS or node.startswith("person:"):
            raise GraphError("person nodes are not allowed")
        if kind and kind not in NODE_KINDS and not node.startswith("topic:"):
            raise GraphError(f"unsupported node kind {kind}")
        if node not in graph:
            graph.add_node(node, **attrs)
        else:
            graph.nodes[node].update({key: value for key, value in attrs.items() if value is not None})

    def _add_edge(
        self,
        graph: Any,
        source: str,
        target: str,
        *,
        edge_type: str,
        scope_id: str,
        support_id: str,
        citations: Sequence[Mapping[str, Any]] = (),
        revision: int = 1,
        condition: Any = None,
        shared: bool = False,
        public: bool = False,
    ) -> None:
        if source not in graph:
            self._add_node(graph, source, kind="claim", public=False, scope_id=scope_id)
        if target not in graph:
            kind = target.split(":", 1)[0]
            self._add_node(graph, target, kind=kind if kind in NODE_KINDS else "claim", public=kind != "claim")
        for _key, data in graph.get_edge_data(source, target, default={}).items():
            if data.get("type") == edge_type and data.get("scope_id") == scope_id:
                support = list(data.get("support_ids") or [])
                if support_id not in support:
                    support.append(support_id)
                data["support_ids"] = support
                cites = list(data.get("citations") or [])
                for citation in citations:
                    if citation not in cites:
                        cites.append(dict(citation) if isinstance(citation, Mapping) else citation)
                data["citations"] = cites
                scopes = set(data.get("scopes") or [data.get("scope_id")])
                scopes.add(scope_id)
                data["scopes"] = tuple(sorted(item for item in scopes if item))
                return
        graph.add_edge(
            source,
            target,
            type=edge_type,
            scope_id=scope_id,
            scopes=(scope_id,) if scope_id else (),
            source_revision=revision,
            condition=condition,
            validity="current",
            support_ids=[support_id],
            citations=[dict(item) if isinstance(item, Mapping) else item for item in citations],
            public=public,
        )

    def _neighbors(self, node: str, allowed: set[str]) -> list[tuple[str, dict[str, Any]]]:
        found: list[tuple[str, dict[str, Any]]] = []
        for _source, target, _key, data in self.graph.out_edges(node, keys=True, data=True):
            if self._edge_visible(data, allowed):
                found.append((target, dict(data)))
        for source, _target, _key, data in self.graph.in_edges(node, keys=True, data=True):
            if self._edge_visible(data, allowed):
                found.append((source, dict(data)))
        found.sort(key=lambda item: (item[0], str(item[1].get("type"))))
        return found

    def _edge_visible(self, data: Mapping[str, Any], allowed: set[str]) -> bool:
        if data.get("public") or data.get("scope_id") == "public":
            return True
        scope_id = data.get("scope_id")
        if not scope_id:
            return False
        return str(scope_id) in allowed

    def _node_visible(self, node: str, allowed: set[str]) -> bool:
        data = self.graph.nodes[node]
        if data.get("kind") in FORBIDDEN_KINDS:
            return False
        if data.get("public"):
            return True
        scope_id = data.get("scope_id")
        if not scope_id:
            return data.get("kind") != "claim"
        return str(scope_id) in allowed

    def _assert_no_person_nodes(self, graph: Any) -> None:
        for node, data in graph.nodes(data=True):
            if str(data.get("kind")) in FORBIDDEN_KINDS or str(node).startswith("person:"):
                raise GraphError("person nodes are not allowed")
