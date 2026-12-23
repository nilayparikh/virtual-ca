"""Storage Protocols shared by the Learning and Serving layers.

Protocols are synchronous and speak the Pydantic contract models from
:mod:`virtual_ca.models`; backend adapters convert to/from native formats
internally.

Search score contract: all hit ``score`` values are **higher-is-better**
(vector = cosine similarity, FTS = negated BM25). This keeps rank fusion
backend-agnostic.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from virtual_ca.models import (
    Chunk,
    DocumentRecord,
    EdgeLabel,
    GraphEdge,
    GraphNode,
    GraphSubgraph,
    HardFilters,
    InfoPackRecord,
    LearningItem,
    LearningItemStatus,
    LearningRun,
    LearningRunStatus,
    LLMCacheEntry,
    PackTrack,
    ReviewItem,
    ReviewStatus,
    SessionState,
    TokenUsage,
    _Model,
)

Direction = Literal["out", "in", "both"]


class DuplicateDocumentError(ValueError):
    """Raised when registering a document whose SHA-256 belongs to another doc_id."""


class VectorHit(_Model):
    """Vector search hit; ``score`` is cosine similarity (higher is better)."""

    uid: str = Field(min_length=1)
    score: float


class FTSHit(_Model):
    """Lexical search hit; ``score`` is negated BM25 (higher is better)."""

    uid: str = Field(min_length=1)
    score: float


@runtime_checkable
class VectorStore(Protocol):
    """Dense vector index over unified retrieval units (2560-dim embeddings)."""

    def upsert(self, chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]]) -> None:
        """Insert or replace chunks with their precomputed embeddings.

        ``len(chunks) == len(embeddings)`` and each embedding must have the
        configured dimensionality (2,560) or ``ValueError`` is raised. If the
        same ``uid`` appears twice in a batch, the last occurrence wins.
        """
        ...

    def get(self, uids: Sequence[str]) -> list[str]:
        """Return existing UIDs in requested order (unknown UIDs are skipped)."""
        ...

    def delete(self, uids: Sequence[str]) -> None:
        """Delete the given UIDs (unknown UIDs are ignored)."""
        ...

    def delete_by_doc(self, doc_id: str) -> None:
        """Delete all chunks belonging to ``doc_id``."""
        ...

    def search(
        self,
        query_embedding: Sequence[float],
        top_k: int = 30,
        filters: HardFilters | None = None,
    ) -> list[VectorHit]:
        """Cosine-similarity nearest-neighbour search with deterministic hard filters."""
        ...

    def count(self) -> int:
        """Number of stored chunks."""
        ...

    def clear(self) -> None:
        """Remove all stored chunks."""
        ...


@runtime_checkable
class GraphStore(Protocol):
    """Directed multi-graph of statutory entities and memory links."""

    def upsert_node(self, node: GraphNode) -> None:
        """Insert or replace a node (idempotent by UID)."""
        ...

    def upsert_nodes(self, nodes: Sequence[GraphNode]) -> None:
        """Insert or replace several nodes in one batch."""
        ...

    def upsert_edge(self, edge: GraphEdge) -> None:
        """Insert or replace an edge.

        Edge identity is ``(source_uid, target_uid, edge_type,
        edge.resolved_key())`` where an explicit ``key`` discriminates parallel
        edges of the same type; edges without a key share one identity per
        ``(source, target, edge_type)`` and are replaced on re-upsert.
        Endpoints must already exist or ``KeyError`` is raised.
        """
        ...

    def upsert_edges(self, edges: Sequence[GraphEdge]) -> None:
        """Insert or replace several edges in one batch."""
        ...

    def get_node(self, uid: str) -> GraphNode | None:
        """Return the node or ``None`` when absent."""
        ...

    def get_nodes(self, uids: Sequence[str]) -> list[GraphNode]:
        """Return existing nodes in requested order (unknown UIDs are skipped)."""
        ...

    def edges_of(
        self,
        uid: str,
        *,
        direction: Direction = "both",
        edge_types: Collection[EdgeLabel] | None = None,
    ) -> list[GraphEdge]:
        """Return edges incident to ``uid`` filtered by direction and edge type."""
        ...

    def neighbors(
        self,
        uid: str,
        hops: int = 1,
        *,
        direction: Direction = "both",
        edge_types: Collection[EdgeLabel] | None = None,
    ) -> GraphSubgraph:
        """Bounded neighborhood traversal (``hops`` must be 1 or 2).

        Returns the deduped traversed nodes (including stubs with
        ``has_full_text=false``) and edges. An unknown start node yields an
        empty subgraph.
        """
        ...

    def delete_nodes(self, uids: Sequence[str]) -> int:
        """Delete nodes and their incident edges; returns the number of nodes removed."""
        ...

    def delete_by_doc(self, doc_id: str) -> int:
        """Delete nodes/edges whose ``source_doc_id`` property equals ``doc_id``.

        Any node still referenced by another document's edge (including shared
        global ``Concept`` nodes and shared section UIDs) is kept with its
        ownership reassigned from a remaining referencing edge until the last
        reference is removed.
        """
        ...

    def flush(self) -> None:
        """Persist the graph if the backend is file-backed (atomic replace)."""
        ...

    def stats(self) -> dict[str, int]:
        """Return ``{"nodes": int, "edges": int}``."""
        ...

    def label_counts(self) -> dict[str, int]:
        """Count nodes per node label (read-only inspection helper)."""
        ...

    def edge_type_counts(self) -> dict[str, int]:
        """Count edges per edge type (read-only inspection helper)."""
        ...

    def search_nodes(
        self,
        query: str = "",
        *,
        labels: Collection[str] | None = None,
        limit: int = 25,
    ) -> tuple[list[GraphNode], int]:
        """Search nodes by UID/title/name/aliases, returning ``(nodes, total_matches)``.

        Matching is case-insensitive and deterministic (exact UID/identifier
        matches rank first, then prefixes, then substring matches). An empty
        query lists nodes filtered by ``labels`` ordered by UID. At most
        ``limit`` nodes are returned while ``total_matches`` reports the full
        match count so callers can flag truncation. Raises ``ValueError`` when
        ``limit`` is not positive.
        """
        ...

    def clear(self) -> None:
        """Remove all nodes and edges."""
        ...


@runtime_checkable
class FTSStore(Protocol):
    """Lexical index (SQLite FTS5 locally) and canonical chunk payload store."""

    def index_chunks(self, chunks: Sequence[Chunk]) -> None:
        """Insert or replace chunks in the lexical index (idempotent by UID)."""
        ...

    def get(self, uid: str) -> Chunk | None:
        """Return the full canonical chunk or ``None``."""
        ...

    def get_many(self, uids: Sequence[str]) -> list[Chunk]:
        """Return existing full chunks in requested order (unknown UIDs skipped)."""
        ...

    def delete(self, uids: Sequence[str]) -> None:
        """Delete chunks by UID (unknown UIDs are ignored)."""
        ...

    def delete_by_doc(self, doc_id: str) -> None:
        """Delete all chunks belonging to ``doc_id``."""
        ...

    def search(
        self,
        query: str,
        top_k: int = 30,
        filters: HardFilters | None = None,
    ) -> list[FTSHit]:
        """BM25 search over sanitized query tokens with deterministic hard filters."""
        ...

    def count(self) -> int:
        """Number of indexed chunks."""
        ...

    def clear(self) -> None:
        """Remove all indexed chunks."""
        ...


@runtime_checkable
class DocumentRegistry(Protocol):
    """Document registry for incremental skip / dedup (SQLite ``documents`` table)."""

    def upsert(self, record: DocumentRecord) -> None:
        """Insert or replace a document record.

        Raises:
            DuplicateDocumentError: if its SHA-256 belongs to a different doc_id.
        """
        ...

    def get(self, doc_id: str) -> DocumentRecord | None:
        """Return a record by doc_id or ``None``."""
        ...

    def get_by_sha256(self, sha256: str) -> DocumentRecord | None:
        """Return a record by content SHA-256 or ``None``."""
        ...

    def list(self, statute_code: str | None = None) -> list[DocumentRecord]:
        """List records ordered by doc_id, optionally filtered by statute."""
        ...

    def delete(self, doc_id: str) -> bool:
        """Delete a record; returns True when a row was removed."""
        ...

    def count(self) -> int:
        """Number of registered documents."""
        ...


@runtime_checkable
class LearningLedger(Protocol):
    """Learning run/item audit ledger and human review queue."""

    def create_run(self, run: LearningRun) -> LearningRun:
        """Create a new run header (raises ``ValueError`` on duplicate run_id)."""
        ...

    def finish_run(
        self,
        run_id: str,
        *,
        status: LearningRunStatus,
        counts: dict[str, int] | None = None,
        token_usage: TokenUsage | None = None,
        estimated_cost_usd: float | None = None,
        error: str | None = None,
        finished_at: datetime | None = None,
    ) -> LearningRun:
        """Update and finalize a run; raises ``KeyError`` for unknown run_id."""
        ...

    def get_run(self, run_id: str) -> LearningRun | None:
        """Return a run or ``None``."""
        ...

    def list_runs(self, doc_id: str | None = None, limit: int | None = None) -> list[LearningRun]:
        """List runs ordered by ``(started_at, run_id)``."""
        ...

    def record_item(self, item: LearningItem) -> None:
        """Append an audit item (accepted / rejected / review)."""
        ...

    def list_items(
        self,
        run_id: str | None = None,
        status: LearningItemStatus | None = None,
    ) -> list[LearningItem]:
        """List audit items in insertion order, optionally filtered."""
        ...

    def add_review_item(self, item: ReviewItem) -> ReviewItem:
        """Queue a review item; returns the stored item with its assigned id."""
        ...

    def get_review_item(self, review_id: int) -> ReviewItem | None:
        """Return a review item by id or ``None``."""
        ...

    def list_review_items(self, status: ReviewStatus | None = None) -> list[ReviewItem]:
        """List review items in insertion order, optionally filtered by status."""
        ...

    def resolve_review_item(
        self,
        review_id: int,
        *,
        resolution: str,
        status: ReviewStatus = "resolved",
    ) -> ReviewItem:
        """Mark a review item resolved/dismissed; raises ``KeyError`` if unknown."""
        ...


@runtime_checkable
class LLMCache(Protocol):
    """Content-hash LLM response cache persisted alongside the ledger."""

    def get(self, cache_key: str) -> LLMCacheEntry | None:
        """Return a cached entry or ``None``."""
        ...

    def set(self, entry: LLMCacheEntry) -> None:
        """Insert or replace a cache entry by ``cache_key``."""
        ...

    def delete(self, cache_key: str) -> bool:
        """Delete one entry; returns True when removed."""
        ...

    def count(self) -> int:
        """Number of cached entries."""
        ...

    def clear(self) -> None:
        """Remove all cached entries."""
        ...


@runtime_checkable
class PackRegistry(Protocol):
    """Registry of learned mandatory/developmental information packs."""

    def upsert(self, record: InfoPackRecord) -> None:
        """Insert or replace the current record for ``record.pack_id``."""
        ...

    def get(self, pack_id: str) -> InfoPackRecord | None:
        """Return the active pack record or ``None``."""
        ...

    def list(self, track: PackTrack | None = None) -> list[InfoPackRecord]:
        """List learned packs ordered by ``pack_id``, optionally filtered by track."""
        ...

    def delete(self, pack_id: str) -> bool:
        """Delete one pack record; returns True when a row was removed."""
        ...

    def count(self) -> int:
        """Number of learned packs."""
        ...

    def clear(self) -> None:
        """Remove all pack records."""
        ...


@runtime_checkable
class SessionStore(Protocol):
    """Short-Term Memory session persistence (``sessions.db`` locally)."""

    def load(self, session_id: str, now: datetime | None = None) -> SessionState | None:
        """Load a session; returns ``None`` when missing or expired at ``now``."""
        ...

    def save(self, state: SessionState) -> None:
        """Insert or replace a session state."""
        ...

    def delete(self, session_id: str) -> bool:
        """Delete a session; returns True when removed."""
        ...

    def list_session_ids(self) -> list[str]:
        """List stored session ids (sorted)."""
        ...

    def prune_expired(self, now: datetime | None = None) -> int:
        """Delete sessions whose ``expires_at <= now``; returns removed count."""
        ...

    def clear(self) -> None:
        """Remove all sessions."""
        ...
