"""NetworkX ``MultiDiGraph`` adapter persisted atomically to ``graph.json``."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from collections.abc import Collection, Iterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import networkx as nx

from virtual_ca.models import EDGE_LABELS, EdgeLabel, GraphEdge, GraphNode, GraphSubgraph
from virtual_ca.storage.protocols import Direction


class GraphPersistenceError(RuntimeError):
    """Raised when the persisted graph file cannot be read or written."""


def _validate_properties(properties: dict[str, Any]) -> None:
    # Raises TypeError for values that could never round-trip through graph.json.
    json.dumps(properties, ensure_ascii=False)


class NetworkXGraphStore:
    """In-memory directed multigraph with optional atomic ``graph.json`` persistence."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._graph: nx.MultiDiGraph = nx.MultiDiGraph()
        self._dirty = False
        if self._path is not None and self._path.exists():
            self._load()

    # ------------------------------------------------------------- internals

    def _load(self) -> None:
        assert self._path is not None
        try:
            text = self._path.read_text(encoding="utf-8")
            data = json.loads(text)
            graph = nx.node_link_graph(data, edges="edges", directed=True, multigraph=True)
        except (OSError, ValueError, TypeError, nx.NetworkXError) as exc:
            raise GraphPersistenceError(f"cannot load graph from {self._path}: {exc}") from exc
        if not isinstance(graph, nx.MultiDiGraph) or not graph.is_directed():
            raise GraphPersistenceError(
                f"graph file {self._path} does not contain a directed multigraph"
            )
        self._graph = graph

    def flush(self) -> None:
        with self._lock:
            if self._path is None or not self._dirty:
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = nx.node_link_data(self._graph, edges="edges")
            payload = json.dumps(data, ensure_ascii=False)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self._path.parent), prefix=self._path.name + ".", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self._path)
            except BaseException:
                with suppress(OSError):
                    os.unlink(tmp_name)
                raise
            self._dirty = False

    def _node_from_graph(self, uid: str) -> GraphNode:
        attrs = self._graph.nodes[uid]
        return GraphNode(
            uid=uid,
            label=attrs.get("label"),
            properties=copy.deepcopy(attrs.get("properties", {})),
        )

    @staticmethod
    def _edge_from_graph(
        source: str, target: str, key: Any, data: dict[str, Any]
    ) -> GraphEdge | None:
        edge_type = data.get("edge_type")
        if edge_type not in EDGE_LABELS:
            return None
        return GraphEdge(
            source_uid=source,
            target_uid=target,
            edge_type=edge_type,
            key=str(key),
            properties=copy.deepcopy(data.get("properties", {})),
        )

    def _iter_edges(
        self, uid: str, direction: Direction
    ) -> Iterator[tuple[str, str, Any, dict[str, Any]]]:
        seen: set[tuple[str, str, Any]] = set()
        if direction in ("out", "both"):
            for target, keydict in self._graph[uid].items():
                for key, data in keydict.items():
                    identity = (uid, target, key)
                    if identity not in seen:
                        seen.add(identity)
                        yield uid, target, key, data
        if direction in ("in", "both"):
            for source, keydict in self._graph.pred[uid].items():
                for key, data in keydict.items():
                    identity = (source, uid, key)
                    if identity not in seen:
                        seen.add(identity)
                        yield source, uid, key, data

    @staticmethod
    def _edge_sort_key(edge: GraphEdge) -> tuple[str, str, str, str]:
        return (edge.source_uid, edge.target_uid, edge.edge_type, edge.resolved_key())

    # -------------------------------------------------------------- protocol

    def upsert_node(self, node: GraphNode) -> None:
        _validate_properties(node.properties)
        with self._lock:
            existing = self._graph.nodes.get(node.uid)
            if existing is not None:
                node = self._merge_node(existing, node)
            self._graph.add_node(
                node.uid, label=node.label, properties=copy.deepcopy(node.properties)
            )
            self._dirty = True

    @staticmethod
    def _is_shared_concept(uid: str, label: object) -> bool:
        return uid.startswith("CONCEPT:") or label == "Concept"

    @staticmethod
    def _merge_node(existing: dict[str, Any], incoming: GraphNode) -> GraphNode:
        """Merge an incoming node over an existing one without downgrading.

        Cross-document re-learns re-create stub nodes (``stub=true``,
        ``has_full_text=false``) for referenced targets. When the same UID was
        later learned with full text, the stub must never overwrite it and
        must never take ownership of it: full-text nodes keep their
        properties, provenance (``source_doc_id``/``learn_run_id``), label and
        title unchanged, so deleting the stub's document cannot remove them.

        Global ``Concept`` nodes (``CONCEPT:<slug>``) are shared across
        documents. An incoming concept keeps the existing properties and
        provenance (so another document's LLM enrichment is never rewritten),
        unions aliases, and only fills fields that are missing or empty.
        """
        old_props = dict(existing.get("properties") or {})
        incoming_props = dict(incoming.properties)
        if NetworkXGraphStore._is_shared_concept(
            incoming.uid, existing.get("label")
        ) or NetworkXGraphStore._is_shared_concept(incoming.uid, incoming.label):
            merged_props = copy.deepcopy(old_props)
            if "aliases" in old_props or "aliases" in incoming_props:
                aliases: list[Any] = list(merged_props.get("aliases") or [])
                for alias in incoming_props.get("aliases") or []:
                    if alias not in aliases:
                        aliases.append(copy.deepcopy(alias))
                merged_props["aliases"] = aliases
            for key, value in incoming_props.items():
                if key == "aliases":
                    continue
                if key not in merged_props or merged_props[key] is None or merged_props[key] == "":
                    merged_props[key] = copy.deepcopy(value)
            return GraphNode(
                uid=incoming.uid,
                label=existing.get("label") or incoming.label,
                properties=merged_props,
            )
        was_full = old_props.get("has_full_text") is True and old_props.get("stub") is not True
        is_stub = incoming_props.get("has_full_text") is False or incoming_props.get("stub") is True
        if was_full and is_stub:
            return GraphNode(
                uid=incoming.uid,
                label=existing.get("label") or incoming.label,
                properties=copy.deepcopy(old_props),
            )
        if not incoming_props.get("title") and old_props.get("title"):
            incoming_props["title"] = old_props["title"]
        label = incoming.label
        if label in ("Section", "SubSection") and existing.get("label") in ("Rule", "Form"):
            label = existing["label"]
        return GraphNode(uid=incoming.uid, label=label, properties=incoming_props)

    def upsert_nodes(self, nodes: Sequence[GraphNode]) -> None:
        for node in nodes:
            _validate_properties(node.properties)
        for node in nodes:
            self.upsert_node(node)

    def upsert_edge(self, edge: GraphEdge) -> None:
        _validate_properties(edge.properties)
        with self._lock:
            missing = [uid for uid in (edge.source_uid, edge.target_uid) if uid not in self._graph]
            if missing:
                raise KeyError(f"edge endpoint(s) not found: {', '.join(missing)}")
            key = edge.resolved_key()
            self._graph.add_edge(edge.source_uid, edge.target_uid, key=key)
            payload = self._graph[edge.source_uid][edge.target_uid][key]
            payload["edge_type"] = edge.edge_type
            payload["properties"] = copy.deepcopy(edge.properties)
            self._dirty = True

    def upsert_edges(self, edges: Sequence[GraphEdge]) -> None:
        batch = list(edges)
        with self._lock:
            missing: list[str] = []
            for edge in batch:
                _validate_properties(edge.properties)
                for uid in (edge.source_uid, edge.target_uid):
                    if uid not in self._graph and uid not in missing:
                        missing.append(uid)
            if missing:
                raise KeyError(f"edge endpoint(s) not found: {', '.join(missing)}")
            for edge in batch:
                self.upsert_edge(edge)

    def get_node(self, uid: str) -> GraphNode | None:
        with self._lock:
            if uid not in self._graph:
                return None
            return self._node_from_graph(uid)

    def get_nodes(self, uids: Sequence[str]) -> list[GraphNode]:
        with self._lock:
            return [self._node_from_graph(uid) for uid in dict.fromkeys(uids) if uid in self._graph]

    def edges_of(
        self,
        uid: str,
        *,
        direction: Direction = "both",
        edge_types: Collection[EdgeLabel] | None = None,
    ) -> list[GraphEdge]:
        wanted = set(edge_types) if edge_types is not None else None
        with self._lock:
            if uid not in self._graph:
                return []
            edges: list[GraphEdge] = []
            for source, target, key, data in self._iter_edges(uid, direction):
                edge_type = data.get("edge_type")
                if wanted is not None and edge_type not in wanted:
                    continue
                edge = self._edge_from_graph(source, target, key, data)
                if edge is not None:
                    edges.append(edge)
        edges.sort(key=self._edge_sort_key)
        return edges

    def neighbors(
        self,
        uid: str,
        hops: int = 1,
        *,
        direction: Direction = "both",
        edge_types: Collection[EdgeLabel] | None = None,
    ) -> GraphSubgraph:
        if hops not in (1, 2):
            raise ValueError("hops must be 1 or 2")
        wanted = set(edge_types) if edge_types is not None else None
        with self._lock:
            if uid not in self._graph:
                return GraphSubgraph()
            visited: set[str] = {uid}
            frontier = {uid}
            nodes: dict[str, GraphNode] = {uid: self._node_from_graph(uid)}
            edges: list[GraphEdge] = []
            seen_edges: set[tuple[str, str, str, str]] = set()
            for _ in range(hops):
                next_frontier: set[str] = set()
                for current in sorted(frontier):
                    for source, target, key, data in self._iter_edges(current, direction):
                        edge_type = data.get("edge_type")
                        if wanted is not None and edge_type not in wanted:
                            continue
                        edge = self._edge_from_graph(source, target, key, data)
                        if edge is None:
                            continue
                        identity = (source, target, edge.edge_type, edge.resolved_key())
                        if identity not in seen_edges:
                            seen_edges.add(identity)
                            edges.append(edge)
                        other = target if source == current else source
                        if other not in nodes:
                            nodes[other] = self._node_from_graph(other)
                        next_frontier.add(other)
                frontier = next_frontier - visited
                visited |= next_frontier
        edges.sort(key=self._edge_sort_key)
        ordered_nodes = [nodes[uid]] + [nodes[other] for other in sorted(nodes) if other != uid]
        return GraphSubgraph(nodes=ordered_nodes, edges=edges)

    def delete_nodes(self, uids: Sequence[str]) -> int:
        removed = 0
        with self._lock:
            for uid in dict.fromkeys(uids):
                if uid in self._graph:
                    self._graph.remove_node(uid)
                    removed += 1
            if removed:
                self._dirty = True
        return removed

    def _reassign_shared_owner(self, uid: str) -> None:
        """Point a retained shared concept at a remaining referencing document."""
        candidates: list[tuple[tuple[str, str, str], dict[str, Any]]] = []
        for source, _, key, data in self._graph.in_edges(uid, keys=True, data=True):
            edge_props = data.get("properties") or {}
            if edge_props.get("source_doc_id"):
                candidates.append(((str(source), uid, str(key)), edge_props))
        for _, target, key, data in self._graph.out_edges(uid, keys=True, data=True):
            edge_props = data.get("properties") or {}
            if edge_props.get("source_doc_id"):
                candidates.append(((uid, str(target), str(key)), edge_props))
        if not candidates:
            return
        candidates.sort(key=lambda item: item[0])
        owner = candidates[0][1]
        attrs = self._graph.nodes[uid]
        props = copy.deepcopy(attrs.get("properties") or {})
        for field in ("source_doc_id", "learn_run_id", "model", "prompt_version", "confidence"):
            value = owner.get(field)
            if value is not None:
                props[field] = copy.deepcopy(value)
        attrs["properties"] = props

    def delete_by_doc(self, doc_id: str) -> int:
        with self._lock:
            node_uids = [
                uid
                for uid, attrs in self._graph.nodes(data=True)
                if (attrs.get("properties") or {}).get("source_doc_id") == doc_id
            ]
            edge_keys = [
                (source, target, key)
                for source, target, key, data in self._graph.edges(keys=True, data=True)
                if (data.get("properties") or {}).get("source_doc_id") == doc_id
            ]
            for source, target, key in edge_keys:
                if self._graph.has_edge(source, target, key):
                    self._graph.remove_edge(source, target, key)
            removed = 0
            for uid in node_uids:
                if uid not in self._graph:
                    continue
                if self._graph.degree(uid) > 0:
                    # Another document still references this node (e.g. a
                    # shared section UID or global Concept): keep it so that
                    # doc-scoped re-learning never cascades into another
                    # document's edges, and hand provenance to a remaining ref.
                    self._reassign_shared_owner(uid)
                    continue
                self._graph.remove_node(uid)
                removed += 1
            if node_uids or edge_keys:
                self._dirty = True
            return removed

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "nodes": int(self._graph.number_of_nodes()),
                "edges": int(self._graph.number_of_edges()),
            }

    def label_counts(self) -> dict[str, int]:
        """Count graph nodes per whitelisted label (stats/reporting helper)."""
        counts: dict[str, int] = {}
        with self._lock:
            for _, attrs in self._graph.nodes(data=True):
                label = str(attrs.get("label", "unknown"))
                counts[label] = counts.get(label, 0) + 1
        return counts

    def edge_type_counts(self) -> dict[str, int]:
        """Count graph edges per whitelisted edge type (inspection helper)."""
        counts: dict[str, int] = {}
        with self._lock:
            for _, _, data in self._graph.edges(data=True):
                edge_type = str(data.get("edge_type", "unknown"))
                counts[edge_type] = counts.get(edge_type, 0) + 1
        return counts

    @staticmethod
    def _node_search_rank(uid: str, properties: dict[str, Any], needle: str) -> int | None:
        if not needle:
            return 0
        uid_cf = uid.casefold()
        segment = uid_cf.rsplit(":", 1)[-1]
        title = properties.get("title")
        title_cf = title.casefold() if isinstance(title, str) else ""
        name = properties.get("name")
        name_cf = name.casefold() if isinstance(name, str) else ""
        aliases: list[str] = []
        raw_aliases = properties.get("aliases")
        if isinstance(raw_aliases, list):
            aliases = [
                str(item).casefold()
                for item in raw_aliases
                if isinstance(item, (str, int, float)) and not isinstance(item, bool)
            ]
        other: list[str] = []
        for key in ("section_number", "rule_no", "form_no", "roman"):
            value = properties.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                text = str(value).casefold()
                if text:
                    other.append(text)
        fields = [field for field in (*[title_cf, name_cf], *aliases, *other) if field]
        if uid_cf == needle or segment == needle:
            return 0
        if uid_cf.startswith(needle) or segment.startswith(needle):
            return 1
        if any(field == needle for field in fields):
            return 1
        if needle in uid_cf:
            return 2
        if any(field.startswith(needle) for field in fields):
            return 2
        if any(needle in field for field in fields):
            return 3
        return None

    def search_nodes(
        self,
        query: str = "",
        *,
        labels: Collection[str] | None = None,
        limit: int = 25,
    ) -> tuple[list[GraphNode], int]:
        if limit < 1:
            raise ValueError("limit must be a positive integer")
        wanted = set(labels) if labels is not None else None
        needle = query.strip().casefold()
        with self._lock:
            ranked: list[tuple[int, int, str]] = []
            for uid, attrs in self._graph.nodes(data=True):
                if wanted is not None and attrs.get("label") not in wanted:
                    continue
                props = attrs.get("properties") or {}
                rank = self._node_search_rank(str(uid), props, needle)
                if rank is None:
                    continue
                is_stub = props.get("stub") is True or props.get("has_full_text") is False
                ranked.append((rank, 1 if is_stub else 0, str(uid)))
            ranked.sort(key=lambda item: (item[0], item[1], item[2]))
            total = len(ranked)
            nodes = [self._node_from_graph(uid) for _rank, _stub, uid in ranked[:limit]]
        return nodes, total

    def list_node_uids(self, labels: Collection[str] | None = None) -> list[str]:
        """List node UIDs, optionally filtered by label (cleanup helper)."""
        wanted = set(labels) if labels is not None else None
        with self._lock:
            result: list[str] = []
            for uid, attrs in self._graph.nodes(data=True):
                if wanted is not None and attrs.get("label") not in wanted:
                    continue
                result.append(str(uid))
        return sorted(result)

    def clear(self) -> None:
        with self._lock:
            self._graph = nx.MultiDiGraph()
            self._dirty = True

    def close(self) -> None:
        self.flush()

    def __enter__(self) -> NetworkXGraphStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
