"""Generic Information Pack learning, replacement, removal and hard reset."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from virtual_ca.clients.embeddings import EmbeddingsClient, EmbeddingsError
from virtual_ca.config import Settings
from virtual_ca.learning.committer import EMBED_SLICE_SIZE, embedding_text, l2_normalize
from virtual_ca.models import (
    Chunk,
    GraphEdge,
    GraphNode,
    InfoPackRecord,
    PackTrack,
    utcnow,
)
from virtual_ca.packs.builder import (
    build_info_pack_record,
    build_pack,
    build_validated_pack,
    build_validation_report,
)
from virtual_ca.packs.loader import load_pack
from virtual_ca.packs.models import (
    PackNotFoundError,
    PackReport,
    PackResetReport,
    PackValidationError,
)
from virtual_ca.storage.factory import Storage

logger = logging.getLogger(__name__)


@dataclass
class _PackSnapshot:
    """In-memory snapshot of the previous pack for best-effort rollback."""

    chunks: list[Chunk] = field(default_factory=list)
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    vectors: dict[str, list[float]] = field(default_factory=dict)


class PackAgent:
    """Learns and manages mandatory/developmental packs over local storage."""

    def __init__(
        self,
        storage: Storage,
        *,
        settings: Settings | None = None,
        embeddings: EmbeddingsClient | None = None,
    ) -> None:
        self._storage = storage
        self._settings = settings
        self._embeddings = embeddings

    # --------------------------------------------------------------- helpers

    def _anchor_exists(self, uid: str) -> bool:
        node = self._storage.graph.get_node(uid)
        if node is None:
            return False
        return node.label not in ("InfoPack", "InfoUnit")

    def _track_conflict(self, existing: InfoPackRecord | None, track: PackTrack) -> str | None:
        if existing is not None and existing.track != track:
            return (
                f"pack {existing.pack_id!r} is already learned as {existing.track!r}; "
                f"remove it before learning it as {track!r}"
            )
        return None

    def _existing_counts(self, existing: InfoPackRecord) -> dict[str, int]:
        return {
            "documents": len(existing.documents),
            "units": existing.unit_count,
            "facts": existing.fact_count,
            "anchors": existing.anchor_count,
            "chunks": len(existing.chunk_uids),
            "nodes": len(existing.node_uids),
            "embeddings": 0,
        }

    async def _embed_chunks(
        self, chunks: list[Chunk]
    ) -> tuple[list[Chunk], list[list[float]], list[str]]:
        """Compute normalized embeddings for pack chunks with graceful degradation."""
        warnings: list[str] = []
        if not chunks:
            return [], [], warnings
        client = self._embeddings
        owned = False
        if client is None:
            if self._settings is None or not self._settings.embedding_api_key_value:
                warnings.append(
                    "no embedding client/credentials configured; vector store was not updated"
                )
                return [], [], warnings
            client = EmbeddingsClient(self._settings)
            owned = True
        embedded_chunks: list[Chunk] = []
        embedded_vectors: list[list[float]] = []
        failed = 0
        first_error: str | None = None
        try:
            for start in range(0, len(chunks), EMBED_SLICE_SIZE):
                batch = chunks[start : start + EMBED_SLICE_SIZE]
                texts = [embedding_text(chunk) for chunk in batch]
                try:
                    vectors = await client.embed_documents(texts)
                except (EmbeddingsError, ValueError) as exc:
                    failed += len(batch)
                    if first_error is None:
                        first_error = str(exc)
                    logger.warning(
                        "pack embedding slice %d:%d failed (%d chunk(s)): %s",
                        start,
                        start + len(batch),
                        len(batch),
                        exc,
                    )
                    continue
                for chunk, vector in zip(batch, vectors, strict=True):
                    embedded_chunks.append(chunk)
                    embedded_vectors.append(l2_normalize(vector))
        finally:
            if owned:
                await client.close()
        if failed:
            warnings.append(
                f"embedding failed ({failed} chunk(s) not vector-indexed): "
                f"{first_error or 'unknown error'}"
            )
        return embedded_chunks, embedded_vectors, warnings

    def _snapshot(self, existing: InfoPackRecord | None) -> _PackSnapshot:
        if existing is None:
            return _PackSnapshot()
        snapshot = _PackSnapshot()
        snapshot.chunks = self._storage.fts.get_many(existing.chunk_uids)
        snapshot.nodes = self._storage.graph.get_nodes(existing.node_uids)
        seen_edges: set[tuple[str, str, str, str]] = set()
        for uid in existing.node_uids:
            for edge in self._storage.graph.edges_of(uid, direction="both"):
                identity = (
                    edge.source_uid,
                    edge.target_uid,
                    edge.edge_type,
                    edge.resolved_key(),
                )
                if identity not in seen_edges:
                    seen_edges.add(identity)
                    snapshot.edges.append(edge)
        getter = getattr(self._storage.vector, "get_embeddings", None)
        if callable(getter):
            raw = getter(list(existing.chunk_uids))
            if isinstance(raw, dict):
                snapshot.vectors = {
                    str(uid): [float(value) for value in vector] for uid, vector in raw.items()
                }
        return snapshot

    def _commit_new(
        self,
        build_nodes: list[GraphNode],
        build_edges: list[GraphEdge],
        build_chunks: list[Chunk],
        embedded_chunks: list[Chunk],
        embedded_vectors: list[list[float]],
        record: InfoPackRecord,
        existing: InfoPackRecord | None,
    ) -> None:
        if existing is not None:
            self._storage.vector.delete(existing.chunk_uids)
            self._storage.fts.delete(existing.chunk_uids)
            self._storage.graph.delete_nodes(existing.node_uids)
        self._storage.fts.index_chunks(build_chunks)
        if embedded_chunks:
            self._storage.vector.upsert(embedded_chunks, embedded_vectors)
        self._storage.graph.upsert_nodes(build_nodes)
        self._storage.graph.upsert_edges(build_edges)
        self._storage.graph.flush()
        self._storage.packs.upsert(record)

    def _rollback(
        self,
        existing: InfoPackRecord | None,
        snapshot: _PackSnapshot,
        build_chunks: list[Chunk],
        build_nodes: list[GraphNode],
        pack_id: str,
    ) -> None:
        new_chunk_uids = [chunk.uid for chunk in build_chunks]
        new_node_uids = [node.uid for node in build_nodes]
        try:
            self._storage.vector.delete(new_chunk_uids)
            self._storage.fts.delete(new_chunk_uids)
            self._storage.graph.delete_nodes(new_node_uids)
            if existing is not None:
                if snapshot.chunks:
                    self._storage.fts.index_chunks(snapshot.chunks)
                chunks_by_uid = {chunk.uid: chunk for chunk in snapshot.chunks}
                vector_chunks = [
                    chunks_by_uid[uid] for uid in snapshot.vectors if uid in chunks_by_uid
                ]
                if vector_chunks:
                    self._storage.vector.upsert(
                        vector_chunks,
                        [snapshot.vectors[chunk.uid] for chunk in vector_chunks],
                    )
                if snapshot.nodes:
                    self._storage.graph.upsert_nodes(snapshot.nodes)
                if snapshot.edges:
                    self._storage.graph.upsert_edges(snapshot.edges)
                self._storage.packs.upsert(existing)
            else:
                self._storage.packs.delete(pack_id)
            self._storage.graph.flush()
        except Exception:  # pragma: no cover - defensive rollback safety net
            logger.exception("pack rollback failed for %s", pack_id)

    def _prune_sessions(self, removed_uids: set[str]) -> None:
        if not removed_uids:
            return
        for session_id in self._storage.sessions.list_session_ids():
            state = self._storage.sessions.load(session_id)
            if state is None:
                continue
            changed = False
            context = state.active_context
            active = [uid for uid in context.active_uids if uid not in removed_uids]
            if active != context.active_uids:
                context.active_uids = active
                changed = True
            if context.active_section in removed_uids:
                context.active_section = None
                changed = True
            provisos = [uid for uid in context.last_provisos if uid not in removed_uids]
            if provisos != context.last_provisos:
                context.last_provisos = provisos
                changed = True
            mapping = context.active_mapping
            if mapping is not None and (
                mapping.new_uid in removed_uids
                or any(old_uid in removed_uids for old_uid in mapping.old_uids)
            ):
                context.active_mapping = None
                changed = True
            if changed:
                state.updated_at = utcnow()
                self._storage.sessions.save(state)

    # ------------------------------------------------------------ public API

    def validate(self, path: Path | str) -> PackReport:
        """Validate a pack without writing anything to storage."""
        loaded = load_pack(path)
        existing = self._storage.packs.get(loaded.manifest.pack_id)
        run_id = uuid.uuid4().hex
        build = build_pack(loaded, run_id=run_id, anchor_exists=self._anchor_exists)
        errors = list(build.errors)
        conflict = self._track_conflict(existing, loaded.manifest.track)
        if conflict:
            errors.append(conflict)
        report = build_validation_report(build, status="valid")
        report.errors = errors
        if errors:
            raise PackValidationError(errors)
        return report

    async def learn(self, path: Path | str, *, dry_run: bool = False) -> PackReport:
        """Validate and learn a pack; same ``pack_id`` replaces the previous pack."""
        loaded = load_pack(path)
        manifest = loaded.manifest
        existing = self._storage.packs.get(manifest.pack_id)
        conflict = self._track_conflict(existing, manifest.track)
        if conflict:
            raise PackValidationError([conflict])
        if existing is not None and existing.fingerprint == loaded.fingerprint:
            return PackReport(
                pack_id=existing.pack_id,
                track=existing.track,
                revision=existing.revision,
                title=existing.title,
                fingerprint=existing.fingerprint,
                status="skipped",
                replaced=False,
                counts=self._existing_counts(existing),
            )
        run_id = uuid.uuid4().hex
        build = build_validated_pack(loaded, run_id=run_id, anchor_exists=self._anchor_exists)
        report = build_validation_report(build, status="dry_run" if dry_run else "learned")
        report.replaced = existing is not None
        report.dry_run = dry_run
        if dry_run:
            report.counts["embeddings"] = 0
            return report

        embedded_chunks, embedded_vectors, embedding_warnings = await self._embed_chunks(
            build.chunks
        )
        build.warnings.extend(embedding_warnings)
        report.warnings = list(build.warnings)
        report.counts["embeddings"] = len(embedded_chunks)
        record = build_info_pack_record(build, run_id=run_id)
        record.metadata = {
            "counts": dict(report.counts),
            "embedded": len(embedded_chunks),
            "embedding_warnings": list(embedding_warnings),
        }
        snapshot = self._snapshot(existing)
        try:
            self._commit_new(
                build.nodes,
                build.edges,
                build.chunks,
                embedded_chunks,
                embedded_vectors,
                record,
                existing,
            )
        except Exception:
            self._rollback(
                existing,
                snapshot,
                build.chunks,
                build.nodes,
                manifest.pack_id,
            )
            raise
        if existing is not None:
            old_uids = set(existing.chunk_uids)
            new_uids = {chunk.uid for chunk in build.chunks}
            self._prune_sessions(old_uids - new_uids)
        return report

    def list_packs(self, *, track: PackTrack | None = None) -> list[InfoPackRecord]:
        return self._storage.packs.list(track=track)

    def get_pack(self, pack_id: str) -> InfoPackRecord | None:
        return self._storage.packs.get(pack_id)

    def remove(self, pack_id: str, *, dry_run: bool = False) -> PackReport:
        """Remove one learned pack (or preview with ``dry_run``)."""
        record = self._storage.packs.get(pack_id)
        if record is None:
            raise PackNotFoundError(f"pack not found: {pack_id}")
        vectors_existing = len(self._storage.vector.get(record.chunk_uids))
        counts = {
            "packs": 1,
            "chunks": len(record.chunk_uids),
            "vectors": vectors_existing,
            "nodes": len(record.node_uids),
        }
        report = PackReport(
            pack_id=record.pack_id,
            track=record.track,
            revision=record.revision,
            title=record.title,
            fingerprint=record.fingerprint,
            status="removed",
            dry_run=dry_run,
            counts=counts,
        )
        if dry_run:
            return report
        self._storage.vector.delete(record.chunk_uids)
        self._storage.fts.delete(record.chunk_uids)
        self._storage.graph.delete_nodes(record.node_uids)
        self._storage.graph.flush()
        self._storage.packs.delete(pack_id)
        self._prune_sessions(set(record.chunk_uids) | set(record.node_uids))
        return report

    def reset(self, *, track: PackTrack | None = None, dry_run: bool = False) -> PackResetReport:
        """Hard reset: forget all packs (or one track), restoring the statutory baseline."""
        records = self._storage.packs.list(track=track)
        chunk_uids: set[str] = set()
        node_uids: set[str] = set()
        for record in records:
            chunk_uids.update(record.chunk_uids)
            node_uids.update(record.node_uids)
        if track is None:
            list_uids = getattr(self._storage.fts, "list_uids", None)
            if callable(list_uids):
                chunk_uids.update(list_uids("info_unit"))
            list_nodes = getattr(self._storage.graph, "list_node_uids", None)
            if callable(list_nodes):
                node_uids.update(list_nodes({"InfoPack", "InfoUnit"}))
        removed_ids = [record.pack_id for record in records]
        if dry_run:
            edge_ids: set[tuple[str, str, str, str]] = set()
            for uid in node_uids:
                for edge in self._storage.graph.edges_of(uid, direction="both"):
                    edge_ids.add(
                        (
                            edge.source_uid,
                            edge.target_uid,
                            edge.edge_type,
                            edge.resolved_key(),
                        )
                    )
            return PackResetReport(
                track=track,
                dry_run=True,
                removed_pack_ids=removed_ids,
                packs_removed=len(records),
                chunks_removed=len(chunk_uids),
                vectors_removed=len(self._storage.vector.get(list(chunk_uids))),
                nodes_removed=len(node_uids),
                edges_removed=len(edge_ids),
            )

        before_graph = self._storage.graph.stats()
        before_chunks = self._storage.fts.count()
        before_vectors = self._storage.vector.count()
        if chunk_uids:
            self._storage.vector.delete(list(chunk_uids))
            self._storage.fts.delete(list(chunk_uids))
        if node_uids:
            self._storage.graph.delete_nodes(list(node_uids))
            self._storage.graph.flush()
        for pack_id in removed_ids:
            self._storage.packs.delete(pack_id)
        self._prune_sessions(chunk_uids | node_uids)
        after_graph = self._storage.graph.stats()
        return PackResetReport(
            track=track,
            dry_run=False,
            removed_pack_ids=removed_ids,
            packs_removed=len(records),
            chunks_removed=max(0, before_chunks - self._storage.fts.count()),
            vectors_removed=max(0, before_vectors - self._storage.vector.count()),
            nodes_removed=max(0, before_graph.get("nodes", 0) - after_graph.get("nodes", 0)),
            edges_removed=max(0, before_graph.get("edges", 0) - after_graph.get("edges", 0)),
        )


__all__ = ["PackAgent"]
