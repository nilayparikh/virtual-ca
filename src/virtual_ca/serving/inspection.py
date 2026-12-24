"""Read-only knowledge-graph inspection for the local Graph Explorer UI.

Every method is bounded, deterministic and side-effect free: no LLM calls, no
writes, and no direct access to backend files. Views go through the storage
Protocols so tests and future adapters stay backend-agnostic. Response payloads
carry sanitized/truncated property values and reveal no secrets or source paths.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import date
from typing import Any, Literal, cast

from pydantic import Field

from virtual_ca.models import (
    EDGE_LABELS,
    NODE_LABELS,
    ContextBlock,
    EdgeLabel,
    GraphEdge,
    GraphNode,
    NodeLabel,
    _Model,
)
from virtual_ca.serving.tools import compact_block
from virtual_ca.storage.factory import Storage

Direction = Literal["out", "in", "both"]

MAX_UID_CHARS = 256
MAX_QUERY_CHARS = 200
MAX_SEARCH_LIMIT = 50
DEFAULT_SEARCH_LIMIT = 20
MAX_NEIGHBORHOOD_NODES = 250
DEFAULT_NEIGHBORHOOD_NODES = 80
MAX_NEIGHBORHOOD_EDGES = 600
DEFAULT_CHUNK_BLOCKS = 12
MAX_CHUNK_CONTENT_CHARS = 4000
MAX_PROPERTY_STRING_CHARS = 2000

_NON_STATUTE_PREFIXES = frozenset({"CONCEPT", "PACK"})


class GraphNodeView(_Model):
    """Sanitized graph node with display summary + bounded properties."""

    uid: str = Field(min_length=1)
    label: NodeLabel
    title: str = ""
    statute_code: str | None = None
    stub: bool = False
    has_full_text: bool = False
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdgeView(_Model):
    """Sanitized directed graph edge with display summary + bounded properties."""

    source_uid: str = Field(min_length=1)
    target_uid: str = Field(min_length=1)
    edge_type: EdgeLabel
    key: str | None = None
    mapping_type: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphDocumentView(_Model):
    """Registry summary shown in the explorer (no source_path or hashes)."""

    doc_id: str
    statute_code: str
    filename: str = ""
    effective_date: date | None = None


class GraphOverview(_Model):
    """Graph totals, label/edge-type counts and learned document summaries."""

    nodes: int = Field(ge=0)
    edges: int = Field(ge=0)
    node_labels: dict[str, int] = Field(default_factory=dict)
    edge_types: dict[str, int] = Field(default_factory=dict)
    documents: list[GraphDocumentView] = Field(default_factory=list)
    limits: dict[str, int] = Field(default_factory=dict)


class GraphSearchResult(_Model):
    """Bounded node search result with total match count."""

    query: str = ""
    label: NodeLabel | None = None
    results: list[GraphNodeView] = Field(default_factory=list)
    total: int = Field(default=0, ge=0)
    truncated: bool = False


class GraphNeighborhood(_Model):
    """Bounded neighborhood subgraph (always coherent: every edge has both nodes)."""

    uid: str = Field(min_length=1)
    hops: int = Field(ge=1, le=2)
    direction: Direction = "both"
    nodes: list[GraphNodeView] = Field(default_factory=list)
    edges: list[GraphEdgeView] = Field(default_factory=list)
    truncated: bool = False


class GraphChunkBlock(_Model):
    """One parent-document-expanded context block (content capped, provenance preserved)."""

    uid: str = Field(min_length=1)
    statute_code: str | None = None
    entity_type: str
    title: str = ""
    section_number: str | None = None
    authority_tier: str | None = None
    has_full_text: bool = True
    stub: bool = False
    mapping_type: str | None = None
    mapping_remarks: str | None = None
    context_header: str = ""
    effective_date: str | None = None
    content: str
    content_truncated: bool = False
    track: str | None = None
    pack_id: str | None = None
    revision: str | None = None
    issuer: str | None = None
    unit_kind: str | None = None
    fact_key: str | None = None
    anchors: list[str] = Field(default_factory=list)


class GraphChunk(_Model):
    """Expanded chunk preview: requested UID plus parent/sibling/descendant blocks."""

    uid: str = Field(min_length=1)
    blocks: list[GraphChunkBlock] = Field(default_factory=list)
    total_blocks: int = Field(default=0, ge=0)
    blocks_truncated: bool = False


# --------------------------------------------------------------------- helpers


def _validate_uid(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("uid must not be blank")
    if len(normalized) > MAX_UID_CHARS:
        raise ValueError(f"uid must be at most {MAX_UID_CHARS} characters")
    return normalized


def _validate_label(value: str | None) -> NodeLabel | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if normalized not in NODE_LABELS:
        raise ValueError(f"unknown node label: {normalized}")
    return cast(NodeLabel, normalized)


def _validate_labels(values: Collection[str] | None) -> set[NodeLabel] | None:
    if values is None:
        return None
    cleaned: set[NodeLabel] = set()
    for raw in values:
        normalized = raw.strip()
        if not normalized:
            continue
        if normalized not in NODE_LABELS:
            raise ValueError(f"unknown node label: {normalized}")
        cleaned.add(cast(NodeLabel, normalized))
    return cleaned or None


def _validate_edge_types(values: Collection[str] | None) -> set[EdgeLabel] | None:
    if values is None:
        return None
    cleaned: set[EdgeLabel] = set()
    for raw in values:
        normalized = raw.strip()
        if not normalized:
            continue
        if normalized not in EDGE_LABELS:
            raise ValueError(f"unknown edge type: {normalized}")
        cleaned.add(cast(EdgeLabel, normalized))
    return cleaned or None


def _clean_value(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        if len(value) <= MAX_PROPERTY_STRING_CHARS:
            return value
        return value[: MAX_PROPERTY_STRING_CHARS - 1] + "…"
    if isinstance(value, dict):
        if depth >= 4:
            return "…"
        return {
            str(key): _clean_value(item, depth + 1)
            for key, item in value.items()
            if str(key) != "source_path"
        }
    if isinstance(value, (list, tuple)):
        if depth >= 4:
            return "…"
        return [_clean_value(item, depth + 1) for item in value[:100]]
    return value


def _sanitize_properties(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): _clean_value(value)
        for key, value in properties.items()
        if str(key) != "source_path"
    }


def _node_title(properties: dict[str, Any]) -> str:
    for key in ("title", "name"):
        value = properties.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _node_statute(uid: str, properties: dict[str, Any]) -> str | None:
    raw = properties.get("statute_code")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if ":" not in uid:
        return None
    prefix = uid.split(":", 1)[0]
    if not prefix or prefix in _NON_STATUTE_PREFIXES:
        return None
    return prefix


def _is_stub(properties: dict[str, Any]) -> bool:
    return properties.get("stub") is True or properties.get("has_full_text") is False


def _node_view(node: GraphNode) -> GraphNodeView:
    properties = node.properties
    return GraphNodeView(
        uid=node.uid,
        label=node.label,
        title=_node_title(properties),
        statute_code=_node_statute(node.uid, properties),
        stub=_is_stub(properties),
        has_full_text=properties.get("has_full_text") is True,
        properties=_sanitize_properties(properties),
    )


def _edge_view(edge: GraphEdge) -> GraphEdgeView:
    properties = _sanitize_properties(edge.properties)
    raw_mapping = properties.get("mapping_type")
    mapping_type = raw_mapping if isinstance(raw_mapping, str) else None
    return GraphEdgeView(
        source_uid=edge.source_uid,
        target_uid=edge.target_uid,
        edge_type=edge.edge_type,
        key=edge.key,
        mapping_type=mapping_type,
        properties=properties,
    )


def _edge_identity(edge: GraphEdge) -> tuple[str, str, str, str]:
    return (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())


def _edge_sort_key(edge: GraphEdge) -> tuple[str, str, str, str]:
    return (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())


# -------------------------------------------------------------------- inspector


class GraphInspector:
    """Bounded, read-only graph views over one local storage stack."""

    def __init__(self, storage: Storage) -> None:
        self._storage = storage
        self._graph = storage.graph

    def overview(self) -> GraphOverview:
        stats = self._graph.stats()
        node_labels = {
            label: int(count)
            for label, count in sorted(self._graph.label_counts().items())
            if count
        }
        edge_types = {
            edge_type: int(count)
            for edge_type, count in sorted(self._graph.edge_type_counts().items())
            if count
        }
        documents = [
            GraphDocumentView(
                doc_id=record.doc_id,
                statute_code=record.statute_code,
                filename=record.filename,
                effective_date=record.effective_date,
            )
            for record in self._storage.registry.list()
        ]
        return GraphOverview(
            nodes=int(stats.get("nodes", 0)),
            edges=int(stats.get("edges", 0)),
            node_labels=node_labels,
            edge_types=edge_types,
            documents=documents,
            limits={
                "default_search_limit": DEFAULT_SEARCH_LIMIT,
                "max_search_limit": MAX_SEARCH_LIMIT,
                "default_neighborhood_nodes": DEFAULT_NEIGHBORHOOD_NODES,
                "max_neighborhood_nodes": MAX_NEIGHBORHOOD_NODES,
                "max_neighborhood_edges": MAX_NEIGHBORHOOD_EDGES,
                "chunk_blocks": DEFAULT_CHUNK_BLOCKS,
                "chunk_content_chars": MAX_CHUNK_CONTENT_CHARS,
                "property_string_chars": MAX_PROPERTY_STRING_CHARS,
            },
        )

    def search(
        self,
        query: str = "",
        *,
        label: str | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> GraphSearchResult:
        cleaned = query.strip()
        if len(cleaned) > MAX_QUERY_CHARS:
            raise ValueError(f"query must be at most {MAX_QUERY_CHARS} characters")
        if isinstance(limit, bool) or limit < 1 or limit > MAX_SEARCH_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
        selected_label = _validate_label(label)
        nodes, total = self._graph.search_nodes(
            cleaned,
            labels=[selected_label] if selected_label is not None else None,
            limit=limit,
        )
        results = [_node_view(node) for node in nodes]
        return GraphSearchResult(
            query=cleaned,
            label=selected_label,
            results=results,
            total=total,
            truncated=total > len(results),
        )

    def neighborhood(
        self,
        uid: str,
        *,
        hops: int = 1,
        direction: Direction = "both",
        labels: Collection[str] | None = None,
        edge_types: Collection[str] | None = None,
        limit: int = DEFAULT_NEIGHBORHOOD_NODES,
    ) -> GraphNeighborhood | None:
        normalized_uid = _validate_uid(uid)
        if hops not in (1, 2):
            raise ValueError("hops must be 1 or 2")
        if direction not in ("out", "in", "both"):
            raise ValueError("direction must be one of: out, in, both")
        if isinstance(limit, bool) or limit < 1 or limit > MAX_NEIGHBORHOOD_NODES:
            raise ValueError(f"limit must be between 1 and {MAX_NEIGHBORHOOD_NODES}")
        allowed_labels = _validate_labels(labels)
        wanted_edges = _validate_edge_types(edge_types)
        start = self._graph.get_node(normalized_uid)
        if start is None:
            return None

        max_edges = min(MAX_NEIGHBORHOOD_EDGES, limit * 2)
        included: dict[str, GraphNode] = {start.uid: start}
        edges: list[GraphEdge] = []
        seen_edges: set[tuple[str, str, str, str]] = set()
        frontier: list[str] = [start.uid]
        truncated = False
        stop = False

        for _hop in range(hops):
            if stop:
                break
            next_frontier: list[str] = []
            for current in frontier:
                if stop:
                    break
                incident = self._graph.edges_of(
                    current, direction=direction, edge_types=wanted_edges
                )
                for edge in incident:
                    identity = _edge_identity(edge)
                    if identity in seen_edges:
                        continue
                    if len(edges) >= max_edges:
                        truncated = True
                        stop = True
                        break
                    other = edge.target_uid if edge.source_uid == current else edge.source_uid
                    if other not in included:
                        fetched = self._graph.get_node(other)
                        if fetched is None:
                            continue
                        if (
                            allowed_labels is not None
                            and fetched.label not in allowed_labels
                            and fetched.uid != start.uid
                        ):
                            continue
                        if len(included) >= limit:
                            truncated = True
                            stop = True
                            break
                        included[other] = fetched
                    seen_edges.add(identity)
                    edges.append(edge)
                    if other != current and other not in next_frontier:
                        next_frontier.append(other)
            frontier = next_frontier

        ordered_nodes = [_node_view(included[start.uid])] + [
            _node_view(included[other]) for other in sorted(included) if other != start.uid
        ]
        ordered_edges = [_edge_view(edge) for edge in sorted(edges, key=_edge_sort_key)]
        return GraphNeighborhood(
            uid=start.uid,
            hops=hops,
            direction=direction,
            nodes=ordered_nodes,
            edges=ordered_edges,
            truncated=truncated,
        )


def build_graph_chunk(uid: str, blocks: Sequence[ContextBlock]) -> GraphChunk:
    """Shape expanded blocks into a bounded Graph Explorer chunk preview."""
    normalized_uid = _validate_uid(uid)
    total = len(blocks)
    shown = list(blocks[:DEFAULT_CHUNK_BLOCKS])
    views: list[GraphChunkBlock] = []
    for block in shown:
        truncated = len(block.markdown_content) > MAX_CHUNK_CONTENT_CHARS
        payload = compact_block(block, max_content=MAX_CHUNK_CONTENT_CHARS)
        payload["content_truncated"] = truncated
        views.append(GraphChunkBlock.model_validate(payload))
    return GraphChunk(
        uid=normalized_uid,
        blocks=views,
        total_blocks=total,
        blocks_truncated=total > len(shown),
    )
