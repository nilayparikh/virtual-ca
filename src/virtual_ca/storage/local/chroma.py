"""ChromaDB vector store adapter (local embedded backend).

Chroma is used with precomputed embeddings only — its default embedding
function is never invoked. Metadata is flattened to Chroma scalar values
(str/int/float/bool) so deterministic hard filters and applicability boolean
flags are queryable; search scores are cosine similarity (``1 - distance``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from virtual_ca.models import Chunk, HardFilters
from virtual_ca.storage.protocols import VectorHit

_Scalar = str | int | float | bool


class ChromaVectorStore:
    """Dense vector index over unified retrieval units (2560-dim)."""

    def __init__(self, client: Any, collection_name: str, expected_dim: int = 2560) -> None:
        self._client = client
        self._collection_name = collection_name
        self._expected_dim = expected_dim
        self._collection = client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )

    # ------------------------------------------------------------------ utils

    @staticmethod
    def _flatten_metadata(chunk: Chunk) -> dict[str, _Scalar]:
        metadata = chunk.metadata
        result: dict[str, _Scalar] = {
            "doc_id": chunk.doc_id,
            "entity_type": chunk.entity_type,
            "has_full_text": metadata.has_full_text,
            "method": metadata.method,
            "track": metadata.track,
        }
        if chunk.statute_code is not None:
            result["statute_code"] = chunk.statute_code
        result.update(dict(metadata.applicability.flags.items()))
        if chunk.section_number is not None:
            result["section_number"] = chunk.section_number
        if metadata.mapping_type is not None:
            result["mapping_type"] = metadata.mapping_type
        if metadata.memory_kind is not None:
            result["memory_kind"] = metadata.memory_kind
        if metadata.parent_uid is not None:
            result["parent_uid"] = metadata.parent_uid
        if metadata.confidence is not None:
            result["confidence"] = metadata.confidence
        if chunk.page_range is not None:
            result["page_start"] = chunk.page_range[0]
            result["page_end"] = chunk.page_range[1]
        if metadata.pack_id is not None:
            result["pack_id"] = metadata.pack_id
        if metadata.revision is not None:
            result["revision"] = metadata.revision
        if metadata.unit_kind is not None:
            result["unit_kind"] = metadata.unit_kind
        if metadata.fact_key is not None:
            result["fact_key"] = metadata.fact_key
        return result

    def _where(self, filters: HardFilters | None) -> dict[str, Any] | None:
        if filters is None or filters.is_empty:
            return None
        items = filters.items()
        if len(items) == 1:
            key, value = next(iter(items.items()))
            return {key: value}
        return {"$and": [{key: value} for key, value in items.items()]}

    @staticmethod
    def _coerce_vector(embedding: Sequence[float], expected_dim: int) -> list[float]:
        vector = [float(value) for value in embedding]
        if len(vector) != expected_dim:
            raise ValueError(
                f"embedding dimension {len(vector)} does not match expected {expected_dim}"
            )
        return vector

    # -------------------------------------------------------------- protocol

    def upsert(self, chunks: Sequence[Chunk], embeddings: Sequence[Sequence[float]]) -> None:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length")
        if not chunks:
            return
        by_uid: dict[str, tuple[Chunk, list[float]]] = {}
        for chunk, embedding in zip(chunks, embeddings, strict=True):
            by_uid[chunk.uid] = (chunk, self._coerce_vector(embedding, self._expected_dim))
        uids = list(by_uid)
        self._collection.upsert(
            ids=uids,
            embeddings=[by_uid[uid][1] for uid in uids],
            documents=[by_uid[uid][0].markdown_content for uid in uids],
            metadatas=[self._flatten_metadata(by_uid[uid][0]) for uid in uids],
        )

    def get(self, uids: Sequence[str]) -> list[str]:
        if not uids:
            return []
        requested = list(dict.fromkeys(uids))
        result = self._collection.get(ids=requested)
        found = set(result["ids"])
        return [uid for uid in requested if uid in found]

    def get_embeddings(self, uids: Sequence[str]) -> dict[str, list[float]]:
        """Return stored vectors for existing UIDs (snapshot/rollback helper)."""
        if not uids:
            return {}
        requested = list(dict.fromkeys(uids))
        result = self._collection.get(ids=requested, include=["embeddings"])
        ids = list(result.get("ids") or [])
        raw_embeddings = result.get("embeddings")
        if raw_embeddings is None:
            return {}
        embeddings: dict[str, list[float]] = {}
        for uid, embedding in zip(ids, raw_embeddings, strict=True):
            values = embedding.tolist() if hasattr(embedding, "tolist") else list(embedding)
            embeddings[str(uid)] = [float(value) for value in values]
        return embeddings

    def delete(self, uids: Sequence[str]) -> None:
        if not uids:
            return
        self._collection.delete(ids=list(dict.fromkeys(uids)))

    def delete_by_doc(self, doc_id: str) -> None:
        self._collection.delete(where={"doc_id": doc_id})

    def search(
        self,
        query_embedding: Sequence[float],
        top_k: int = 30,
        filters: HardFilters | None = None,
    ) -> list[VectorHit]:
        if top_k <= 0:
            return []
        vector = self._coerce_vector(query_embedding, self._expected_dim)
        if self.count() == 0:
            return []
        result = self._collection.query(
            query_embeddings=[vector],
            n_results=top_k,
            where=self._where(filters),
            include=["distances"],
        )
        ids = result["ids"][0]
        distances = result["distances"][0]
        hits = [
            VectorHit(uid=str(uid), score=1.0 - float(distance))
            for uid, distance in zip(ids, distances, strict=True)
        ]
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits

    def count(self) -> int:
        return int(self._collection.count())

    def clear(self) -> None:
        result = self._collection.get(include=[])
        ids = list(result["ids"])
        if ids:
            self._collection.delete(ids=ids)

    def close(self) -> None:
        """Close the underlying client (best-effort; EphemeralClient has none)."""
        closer = getattr(self._client, "close", None)
        if closer is not None:
            closer()
