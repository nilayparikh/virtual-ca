"""Backend-agnostic GraphStore contract tests (every adapter must pass this suite)."""

from __future__ import annotations

import pytest

from virtual_ca.models import GraphEdge, GraphNode
from virtual_ca.storage.protocols import GraphStore


def _node(
    uid: str, label: str = "Section", properties: dict[str, object] | None = None, **extra: object
) -> GraphNode:
    props = dict(properties) if properties is not None else {}
    props.update(extra)
    return GraphNode(uid=uid, label=label, properties=props)  # type: ignore[arg-type]


def _edge(
    source: str,
    target: str,
    edge_type: str = "MAPS_FROM",
    *,
    key: str | None = None,
    properties: dict[str, object] | None = None,
    **extra: object,
) -> GraphEdge:
    props = dict(properties) if properties is not None else {}
    props.update(extra)
    return GraphEdge(
        source_uid=source,
        target_uid=target,
        edge_type=edge_type,
        key=key,
        properties=props,  # type: ignore[arg-type]
    )


class GraphStoreContract:
    """Subclasses must provide :meth:`make_store` returning a fresh store."""

    def make_store(self) -> GraphStore:
        raise NotImplementedError

    def test_node_upsert_idempotent_and_replaces(self) -> None:
        store = self.make_store()
        store.upsert_node(_node("n1", properties={"stub": True}))
        store.upsert_node(_node("n1", properties={"stub": False, "has_full_text": True}))
        node = store.get_node("n1")
        assert node is not None
        assert node.properties == {"stub": False, "has_full_text": True}
        assert store.stats() == {"nodes": 1, "edges": 0}
        assert store.get_node("missing") is None

    def test_edge_upsert_idempotent_and_replaces(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b")])
        store.upsert_edge(_edge("a", "b", properties={"mapping_type": "direct"}))
        store.upsert_edge(_edge("a", "b", properties={"mapping_type": "split", "remarks": "x"}))
        edges = store.edges_of("a", direction="out")
        assert len(edges) == 1
        assert edges[0].properties == {"mapping_type": "split", "remarks": "x"}
        assert store.stats() == {"nodes": 2, "edges": 1}

    def test_multi_edges_same_pair_coexist(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b")])
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="r1", reference_text="section 1"))
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="r2", reference_text="section 2"))
        assert len(store.edges_of("a", direction="out")) == 2
        # Re-upsert of the same identity must stay idempotent.
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="r1", reference_text="section 1"))
        assert len(store.edges_of("a", direction="out")) == 2

    def test_explicit_edge_key_identity(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b")])
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="k1", reference_text="1"))
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="k2", reference_text="2"))
        assert len(store.edges_of("a", direction="out")) == 2
        store.upsert_edge(_edge("a", "b", "CROSS_REFERENCES", key="k1", reference_text="new"))
        assert len(store.edges_of("a", direction="out")) == 2

    def test_missing_endpoint_raises(self) -> None:
        store = self.make_store()
        store.upsert_node(_node("a"))
        with pytest.raises(KeyError):
            store.upsert_edge(_edge("a", "ghost"))

    def test_neighbors_direction_and_edge_types(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b"), _node("c")])
        store.upsert_edge(_edge("a", "b"))  # MAPS_FROM out
        store.upsert_edge(_edge("c", "a", "CROSS_REFERENCES"))
        out = store.neighbors("a", direction="out")
        assert {n.uid for n in out.nodes} == {"a", "b"}
        incoming = store.neighbors("a", direction="in")
        assert {n.uid for n in incoming.nodes} == {"a", "c"}
        both = store.neighbors("a")
        assert {n.uid for n in both.nodes} == {"a", "b", "c"}
        filtered = store.neighbors("a", edge_types=["CROSS_REFERENCES"])
        assert {n.uid for n in filtered.nodes} == {"a", "c"}
        assert len(filtered.edges) == 1
        assert filtered.edges[0].edge_type == "CROSS_REFERENCES"

    def test_neighbors_two_hops_and_validation(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b"), _node("c")])
        store.upsert_edge(_edge("a", "b", "CONTAINS"))
        store.upsert_edge(_edge("b", "c", "CONTAINS"))
        two_hop = store.neighbors("a", hops=2, direction="out")
        assert {n.uid for n in two_hop.nodes} == {"a", "b", "c"}
        assert len(two_hop.edges) == 2
        with pytest.raises(ValueError, match="hops"):
            store.neighbors("a", hops=3)
        with pytest.raises(ValueError, match="hops"):
            store.neighbors("a", hops=0)

    def test_neighbors_unknown_start_is_empty(self) -> None:
        store = self.make_store()
        subgraph = store.neighbors("nope")
        assert subgraph.nodes == []
        assert subgraph.edges == []

    def test_stub_nodes_survive_traversal(self) -> None:
        store = self.make_store()
        store.upsert_nodes(
            [
                _node("new"),
                _node("old", properties={"stub": True, "has_full_text": False}),
            ]
        )
        store.upsert_edge(_edge("new", "old", properties={"mapping_type": "direct"}))
        subgraph = store.neighbors("new")
        by_uid = {n.uid: n for n in subgraph.nodes}
        assert by_uid["old"].properties["stub"] is True
        assert by_uid["old"].properties["has_full_text"] is False

    def test_delete_nodes_cascades_edges(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b"), _node("c")])
        store.upsert_edge(_edge("a", "b"))
        store.upsert_edge(_edge("b", "c"))
        removed = store.delete_nodes(["b", "missing"])
        assert removed == 1
        assert store.edges_of("a") == []
        assert store.stats() == {"nodes": 2, "edges": 0}

    def test_delete_by_doc(self) -> None:
        store = self.make_store()
        store.upsert_nodes(
            [
                _node("a", properties={"source_doc_id": "d1"}),
                _node("b", properties={"source_doc_id": "d1"}),
                _node("c", properties={"source_doc_id": "d2"}),
            ]
        )
        store.upsert_edge(_edge("a", "b", properties={"source_doc_id": "d1"}))
        store.upsert_edge(_edge("b", "c", properties={"source_doc_id": "d1"}))
        removed = store.delete_by_doc("d1")
        assert removed == 2
        assert store.stats() == {"nodes": 1, "edges": 0}
        assert store.get_node("c") is not None

    def test_edges_of_unknown_uid_is_empty(self) -> None:
        store = self.make_store()
        assert store.edges_of("nope") == []

    def test_clear_and_stats(self) -> None:
        store = self.make_store()
        store.upsert_nodes([_node("a"), _node("b")])
        store.upsert_edge(_edge("a", "b"))
        store.clear()
        assert store.stats() == {"nodes": 0, "edges": 0}

    def test_label_and_edge_type_counts(self) -> None:
        store = self.make_store()
        store.upsert_nodes(
            [
                _node("sec-15", "Section", title="Deductions"),
                _node("sec-150", "Section", title="Other"),
                _node("sub-15-1", "SubSection", title="Sub-section (1)"),
                _node("concept", "Concept", name="Deduction", aliases=["deduct"]),
            ]
        )
        store.upsert_edge(_edge("sec-15", "sec-150", "CROSS_REFERENCES", key="r1"))
        store.upsert_edge(_edge("sec-15", "sec-150", "CROSS_REFERENCES", key="r2"))
        store.upsert_edge(_edge("sub-15-1", "sec-15", "CONTAINS"))
        assert store.label_counts() == {"Section": 2, "SubSection": 1, "Concept": 1}
        assert store.edge_type_counts() == {"CROSS_REFERENCES": 2, "CONTAINS": 1}

    def test_search_nodes_ranking_filters_and_limit(self) -> None:
        store = self.make_store()
        store.upsert_nodes(
            [
                _node("ITA_2025:SEC:15", "Section", title="Deductions.", has_full_text=True),
                _node("ITA_2025:SEC:150", "Section", title="Other deduction."),
                _node("ITA_2025:SUB:15-1", "SubSection", title="Sub-section (1) of 15"),
                _node("ITA_2025:RULE:5", "Rule", title="Rule 5"),
                _node("CONCEPT:deduction", "Concept", name="Deduction", aliases=["deduct"]),
            ]
        )
        # Exact identifier match ranks first, then prefix/substring matches by UID.
        results, total = store.search_nodes("15")
        assert total == 3
        assert [node.uid for node in results] == [
            "ITA_2025:SEC:15",
            "ITA_2025:SEC:150",
            "ITA_2025:SUB:15-1",
        ]
        limited, limited_total = store.search_nodes("15", limit=1)
        assert [node.uid for node in limited] == ["ITA_2025:SEC:15"]
        assert limited_total == total
        # Empty query lists nodes filtered by label ordered by UID.
        rules, rule_total = store.search_nodes("", labels=["Rule"])
        assert [node.uid for node in rules] == ["ITA_2025:RULE:5"]
        assert rule_total == 1
        # Title/name/alias matching is case-insensitive.
        found, found_total = store.search_nodes("deduct")
        assert found_total == 3
        assert {node.uid for node in found} >= {
            "CONCEPT:deduction",
            "ITA_2025:SEC:15",
            "ITA_2025:SEC:150",
        }
        with pytest.raises(ValueError, match="limit"):
            store.search_nodes("x", limit=0)
        assert store.search_nodes("no-such-node") == ([], 0)

    def test_search_nodes_prefers_non_stub_exact_matches(self) -> None:
        store = self.make_store()
        store.upsert_nodes(
            [
                _node("ITA_1961:SEC:15", "Section", stub=True, has_full_text=False),
                _node("ITA_2025:SEC:15", "Section", stub=False, has_full_text=True),
            ]
        )
        results, total = store.search_nodes("15")
        assert total == 2
        assert [node.uid for node in results] == ["ITA_2025:SEC:15", "ITA_1961:SEC:15"]
