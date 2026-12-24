"""Hybrid retrieval, graph traversal, 1-hop expansion, and small-to-big parent-document expansion.

Pipeline (deterministic, no LLM in Python):
1. Hybrid vector (Qwen3 instruction query) + FTS5 search with deterministic
   hard filters only (``statute_code`` / ``entity_type`` / ``doc_id``),
   fused with RRF (k=60) and a ranking-only applicability boost.
2. Deterministic citation seeds from the analyzer (and working-memory cues).
3. 1-hop graph expansion of the top hits (mapped prior-law stubs, rules,
   forms, cross-references, memory notes, children).
4. Small-to-big (parent-document) context expansion: every retrieved/expanded
   unit expands its hierarchy
   through ``CONTAINS`` edges — child units add their parent chain and
   siblings, while parent containers (Section/Rule/etc.) automatically add
   their recursive descendants (sub-sections, clauses, provisos, explanations)
   before context reaches the agent. Huge containers are capped while
   prioritising direct children first.
5. Source-precedence-ordered context assembly within ``CONTEXT_MAX_CHARS``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from virtual_ca.clients.embeddings import EmbeddingsClient, EmbeddingsError
from virtual_ca.config import Settings
from virtual_ca.documents.normalize import make_uid, normalize_section_id, parse_uid
from virtual_ca.models import (
    Chunk,
    ContextBlock,
    GraphEdge,
    GraphNode,
    HardFilters,
    SessionState,
    TaxpayerProfile,
)
from virtual_ca.serving.analyzer import (
    CitationExtraction,
    StatutoryMention,
    extract_citations,
)
from virtual_ca.serving.context import (
    assemble_context,
    chunk_to_block,
    stub_block_from_node,
)
from virtual_ca.serving.rrf import FusedCandidate, rrf_fuse, soft_boost_candidates
from virtual_ca.storage.factory import Storage
from virtual_ca.storage.protocols import FTSHit, VectorHit

logger = logging.getLogger(__name__)

_KNOWN_ACTS = ("ITA_2025", "ITA_1961", "ITR_2026", "ITR_1962")
_NEW_ACTS = frozenset({"ITA_2025", "ITR_2026"})
_OLD_ACTS = frozenset({"ITA_1961", "ITR_1962"})
_OLD_FOR_NEW = {"ITA_2025": "ITA_1961", "ITR_2026": "ITR_1962"}
_NEW_FOR_OLD = {"ITA_1961": "ITA_2025", "ITR_1962": "ITR_2026"}

_STUB_LABELS = frozenset(
    {"Section", "Rule", "Form", "Schedule", "CircularOrNotification", "SubSection"}
)
_EXPANSION_EDGE_PRIORITY = {
    "MAPS_FROM": 0,
    "SUMMARIZES": 1,
    "IMPLEMENTED_BY": 2,
    "PRESCRIBES": 3,
    "SUPPLEMENTS": 4,
    "CONTAINS": 5,
    "CROSS_REFERENCES": 6,
}
_EXPANSION_EDGE_DECAY = {
    "MAPS_FROM": 0.8,
    "SUMMARIZES": 0.75,
    "IMPLEMENTED_BY": 0.65,
    "PRESCRIBES": 0.65,
    "SUPPLEMENTS": 0.85,
    "CONTAINS": 0.6,
    "CROSS_REFERENCES": 0.45,
}
_MAX_EXPANSION_BLOCKS = 40
_MAX_EXPANSION_PER_SOURCE = 15
_MAX_SIBLING_BLOCKS = 30
_MAX_HYDRATION_DEPTH = 8
_MAX_HYDRATION_DESCENDANTS = 60
_MAX_HYDRATION_BLOCKS = 80
# Retrieval-context hydration caps (explicit get_chunk keeps the full defaults):
# keep a directly matched section's/child's local context, but prevent one huge
# graph-expanded container from filling the context budget.
_MAX_RETRIEVAL_HYDRATION_HYBRID = 6
_MAX_RETRIEVAL_HYDRATION_HYBRID_LARGE = 4
_MAX_RETRIEVAL_HYDRATION_EXPANDED = 6
_TITLE_ONLY_MAX_CHARS = 200
_HYDRATION_SCORE_DECAY = 0.8
_HYDRATION_TITLE_ONLY_FACTOR = 1.01
_TITLE_BOOST_PER_TOKEN = 0.5
_TITLE_BOOST_CAP = 1.5
_QUERY_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "under",
        "about",
        "into",
        "that",
        "this",
        "what",
        "which",
        "does",
        "do",
        "how",
        "who",
        "when",
        "where",
        "why",
        "are",
        "is",
        "was",
        "were",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "or",
        "as",
        "an",
        "a",
        "be",
        "it",
        "its",
        "any",
        "all",
        "income",
        "tax",
        "act",
        "section",
        "sections",
        "sec",
        "rule",
        "rules",
        "form",
        "forms",
        "schedule",
        "schedules",
        "2025",
        "2026",
        "1961",
        "1962",
        "new",
        "old",
    }
)
_QUERY_SYNONYMS = {
    "define": ("definition", "definitions"),
    "defined": ("definition", "definitions"),
    "definition": ("definitions",),
    "definitions": ("definition",),
    "meaning": ("definition", "definitions"),
    "means": ("meaning", "definition"),
    "repeal": ("repealed",),
    "penalty": ("penalties",),
}

_NEIGHBORHOOD_INCLUDES = frozenset(
    {"provisos", "subsections", "rules", "forms", "xrefs", "notes", "mapping", "supplements"}
)


@dataclass
class ScoredChunk:
    """One hybrid-search result with its canonical chunk."""

    uid: str
    chunk: Chunk
    score: float
    rrf_score: float = 0.0
    boost: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)


@dataclass
class RetrievalResult:
    """Final retrieval output: source-precedence-ordered blocks, scores and trace."""

    question: str
    blocks: list[ContextBlock]
    scores: dict[str, float]
    extraction: CitationExtraction
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass
class MappingResolution:
    """Result of deterministic ``resolve_mapping`` (payload + context blocks)."""

    payload: dict[str, Any]
    blocks: list[ContextBlock]


class RetrievalEngine:
    """Hybrid retrieval + graph expansion + small-to-big (parent-document) context expansion engine."""

    def __init__(
        self,
        storage: Storage,
        settings: Settings,
        *,
        embeddings: EmbeddingsClient | None = None,
    ) -> None:
        self._storage = storage
        self._settings = settings
        self._embeddings = embeddings
        self._owns_embeddings = False

    async def close(self) -> None:
        if self._owns_embeddings and self._embeddings is not None:
            await self._embeddings.close()
            self._embeddings = None
            self._owns_embeddings = False

    def _embeddings_client(self) -> EmbeddingsClient:
        if self._embeddings is None:
            self._embeddings = EmbeddingsClient(self._settings)
            self._owns_embeddings = True
        return self._embeddings

    # ----------------------------------------------------------- hybrid search

    async def _embed_query(self, query: str) -> list[float] | None:
        if self._storage.vector.count() == 0:
            return None
        try:
            return await self._embeddings_client().embed_query(query)
        except EmbeddingsError as exc:
            logger.warning("query embedding failed; continuing with lexical search: %s", exc)
            return None

    async def _hybrid_candidates(
        self,
        query: str,
        *,
        filters: HardFilters | None,
        profile: TaxpayerProfile | None,
    ) -> tuple[list[ScoredChunk], dict[str, Any]]:
        trace: dict[str, Any] = {
            "vector_hits": 0,
            "fts_hits": 0,
            "fused_candidates": 0,
            "embedding_degraded": False,
        }
        vector_hits: list[VectorHit] = []
        embedding = await self._embed_query(query)
        if embedding is not None:
            vector_hits = self._storage.vector.search(
                embedding, top_k=self._settings.vector_top_n, filters=filters
            )
        elif self._storage.vector.count() > 0:
            trace["embedding_degraded"] = True
        fts_hits: list[FTSHit] = self._storage.fts.search(
            query, top_k=self._settings.fts_top_n, filters=filters
        )
        trace["vector_hits"] = len(vector_hits)
        trace["fts_hits"] = len(fts_hits)

        ranking_map: dict[str, list[str]] = {
            "vector": [hit.uid for hit in vector_hits],
            "fts": [hit.uid for hit in fts_hits],
        }
        fused = rrf_fuse(ranking_map, k=self._settings.rrf_k)
        rank_by_source: dict[str, dict[str, int]] = {}
        for source, uids in ranking_map.items():
            rank_by_source[source] = {uid: rank for rank, uid in enumerate(uids, start=1)}
        chunks = {chunk.uid: chunk for chunk in self._storage.fts.get_many(list(fused))}
        candidates: list[FusedCandidate] = []
        for uid, score in fused.items():
            if uid not in chunks:
                continue
            ranks = {source: ranks[uid] for source, ranks in rank_by_source.items() if uid in ranks}
            candidates.append(FusedCandidate(uid=uid, score=score, rrf_score=score, ranks=ranks))
        metadata_by_uid = {uid: chunk.metadata for uid, chunk in chunks.items()}
        query_tokens = _query_content_tokens(query)
        if query_tokens:
            title_boosted: list[FusedCandidate] = []
            for candidate in candidates:
                chunk = chunks.get(candidate.uid)
                title_boost = _title_boost(chunk, query_tokens) if chunk is not None else 0.0
                if title_boost > 0.0:
                    adjusted = candidate.rrf_score * (1.0 + title_boost)
                    title_boosted.append(
                        FusedCandidate(
                            uid=candidate.uid,
                            score=adjusted,
                            rrf_score=adjusted,
                            ranks=dict(candidate.ranks),
                        )
                    )
                else:
                    title_boosted.append(candidate)
            candidates = title_boosted
        boosted = soft_boost_candidates(candidates, metadata_by_uid, profile)
        results = [
            ScoredChunk(
                uid=candidate.uid,
                chunk=chunks[candidate.uid],
                score=candidate.score,
                rrf_score=candidate.rrf_score,
                boost=candidate.boost,
                ranks=candidate.ranks,
            )
            for candidate in boosted
        ]
        trace["fused_candidates"] = len(results)
        return results, trace

    async def hybrid_search(
        self,
        query: str,
        *,
        top_k: int | None = None,
        filters: HardFilters | None = None,
        profile: TaxpayerProfile | None = None,
    ) -> tuple[list[ContextBlock], dict[str, Any]]:
        """Public hybrid search returning context blocks and trace."""
        limit = top_k or self._settings.default_query_top_k
        candidates, trace = await self._hybrid_candidates(query, filters=filters, profile=profile)
        selected = candidates[:limit]
        blocks = [self._block_from_chunk(candidate.chunk) for candidate in selected]
        scores = {candidate.uid: candidate.score for candidate in selected}
        trace["returned"] = len(blocks)
        trace["scores"] = scores
        return blocks, trace

    # -------------------------------------------------------- context / stubs

    def _effective_date(self, doc_id: str) -> date | None:
        """Resolve a chunk/document effective date from the registry."""
        if not doc_id:
            return None
        record = self._storage.registry.get(doc_id)
        return record.effective_date if record is not None else None

    def _block_from_chunk(
        self,
        chunk: Chunk,
        *,
        mapping_type: str | None = None,
        mapping_remarks: str | None = None,
    ) -> ContextBlock:
        block = chunk_to_block(chunk, effective_date=self._effective_date(chunk.doc_id))
        updates: dict[str, Any] = {}
        if mapping_type is not None and block.mapping_type is None:
            updates["mapping_type"] = mapping_type
        if mapping_remarks is not None and block.mapping_remarks is None:
            updates["mapping_remarks"] = mapping_remarks
        if updates:
            block = block.model_copy(update=updates)
        return block

    def _chunk_block(
        self,
        uid: str,
        *,
        mapping_type: str | None = None,
        mapping_remarks: str | None = None,
    ) -> ContextBlock | None:
        chunk = self._storage.fts.get(uid)
        if chunk is not None:
            return self._block_from_chunk(
                chunk, mapping_type=mapping_type, mapping_remarks=mapping_remarks
            )
        node = self._storage.graph.get_node(uid)
        if node is None:
            return None
        if node.label in _STUB_LABELS:
            return stub_block_from_node(
                node, mapping_type=mapping_type, mapping_remarks=mapping_remarks
            )
        return None

    def _graph_node_block(
        self,
        node: GraphNode,
        *,
        mapping_type: str | None = None,
        mapping_remarks: str | None = None,
    ) -> ContextBlock | None:
        chunk = self._storage.fts.get(node.uid)
        if chunk is not None:
            return self._block_from_chunk(
                chunk, mapping_type=mapping_type, mapping_remarks=mapping_remarks
            )
        if node.label in _STUB_LABELS:
            return stub_block_from_node(
                node, mapping_type=mapping_type, mapping_remarks=mapping_remarks
            )
        return None

    # ------------------------------------------------- Small-to-big (parent-document) context expansion

    def _children_of(self, parent_uid: str) -> list[str]:
        edges = self._storage.graph.edges_of(parent_uid, direction="out", edge_types={"CONTAINS"})
        children = [edge.target_uid for edge in edges]
        return self._sort_child_uids(children)

    def _sort_child_uids(self, uids: list[str]) -> list[str]:
        kind_rank = {"SUB": 0, "PROV": 1, "EXPL": 2}

        def key(uid: str) -> tuple[int, int, str, str]:
            parsed = parse_uid(uid)
            if parsed is None:
                return (9, 0, uid, uid)
            _, kind, norm = parsed
            anchor = norm.partition("-")[2] if "-" in norm else norm
            digits = re.match(r"\d+", anchor)
            number = int(digits.group()) if digits else 0
            return (kind_rank.get(kind, 3), number, anchor, uid)

        return sorted(dict.fromkeys(uids), key=key)

    def _ancestor_blocks(self, chunk: Chunk) -> list[ContextBlock]:
        """Return ancestor blocks for ``chunk`` (immediate parent first, root last)."""
        blocks: list[ContextBlock] = []
        seen: set[str] = {chunk.uid}
        parent_uid = chunk.metadata.parent_uid
        while parent_uid is not None and len(blocks) < _MAX_HYDRATION_DEPTH:
            if parent_uid in seen:
                break
            seen.add(parent_uid)
            parent_chunk = self._storage.fts.get(parent_uid)
            if parent_chunk is not None:
                blocks.append(self._block_from_chunk(parent_chunk))
                parent_uid = parent_chunk.metadata.parent_uid
                continue
            parent_block = self._chunk_block(parent_uid)
            if parent_block is not None:
                blocks.append(parent_block)
            break
        return blocks

    def _descendant_entries(self, root_uid: str) -> list[tuple[str, int]]:
        """All recursive ``CONTAINS`` descendants in depth-first document order."""
        descendants: list[tuple[str, int]] = []
        visited: set[str] = {root_uid}

        def visit(parent_uid: str, depth: int) -> None:
            if depth > _MAX_HYDRATION_DEPTH:
                return
            for child_uid in self._children_of(parent_uid):
                if child_uid in visited:
                    continue
                visited.add(child_uid)
                descendants.append((child_uid, depth))
                visit(child_uid, depth + 1)

        visit(root_uid, 1)
        return descendants

    def _select_descendants(
        self,
        root_uid: str,
        *,
        max_blocks: int = _MAX_HYDRATION_DESCENDANTS,
    ) -> list[str]:
        """Return descendant UIDs in document order, bounded for huge containers.

        When a container has more descendants than ``max_blocks``, all direct
        children are kept first up to the cap (so the body of a title-only
        section is not dropped) and the remaining budget goes to shallower
        descendants first.
        """
        entries = self._descendant_entries(root_uid)
        if len(entries) <= max_blocks:
            return [uid for uid, _depth in entries]
        direct = [uid for uid, depth in entries if depth == 1]
        if len(direct) >= max_blocks:
            return direct[:max_blocks]
        keep = set(direct)
        remaining = max_blocks - len(keep)
        indexed = list(enumerate(entries))
        deeper = sorted(
            ((index, uid, depth) for index, (uid, depth) in indexed if depth > 1),
            key=lambda item: (item[2], item[0]),
        )
        for _index, uid, _depth in deeper[:remaining]:
            keep.add(uid)
        return [uid for uid, _depth in entries if uid in keep]

    def hydrate(
        self,
        uid: str,
        *,
        max_blocks: int = _MAX_HYDRATION_BLOCKS,
        max_descendants: int = _MAX_HYDRATION_DESCENDANTS,
    ) -> list[ContextBlock]:
        """Return requested unit + ancestors + siblings + descendants (small-to-big).

        A child unit (sub-section / proviso / explanation / clause) resolves
        its parent chain, siblings and nested descendants through graph
        ``CONTAINS`` edges. A parent container (Section/Rule/etc.) also adds
        its recursive descendants so a heading-only container chunk never
        reaches the agent without its statutory body text.
        """
        chunk = self._storage.fts.get(uid)
        if chunk is None:
            block = self._chunk_block(uid)
            return [block] if block is not None else []

        blocks: list[ContextBlock] = []
        seen: set[str] = set()
        budget = max_blocks

        def add(block: ContextBlock | None) -> bool:
            nonlocal budget
            if block is None or block.uid in seen or budget <= 0:
                return False
            blocks.append(block)
            seen.add(block.uid)
            budget -= 1
            return True

        ancestors = self._ancestor_blocks(chunk)
        for ancestor in reversed(ancestors):
            add(ancestor)
        add(self._block_from_chunk(chunk))
        root_uid = ancestors[-1].uid if ancestors else uid

        def add_children(parent_uid: str, *, recursive: bool, limit: int) -> None:
            if recursive:
                child_uids = self._select_descendants(parent_uid, max_blocks=limit)
            else:
                child_uids = self._children_of(parent_uid)[:limit]
            for child_uid in child_uids:
                if budget <= 0:
                    return
                if child_uid in seen:
                    continue
                child_chunk = self._storage.fts.get(child_uid)
                if child_chunk is not None:
                    add(self._block_from_chunk(child_chunk))

        if ancestors:
            # Descendants nested under the requested unit itself.
            add_children(uid, recursive=True, limit=max_descendants)
            # Siblings under each ancestor (immediate parent first, root last).
            sibling_budget = _MAX_SIBLING_BLOCKS
            for ancestor in ancestors:
                if budget <= 0 or sibling_budget <= 0:
                    break
                for child_uid in self._children_of(ancestor.uid):
                    if budget <= 0 or sibling_budget <= 0:
                        break
                    if child_uid in seen:
                        continue
                    child_chunk = self._storage.fts.get(child_uid)
                    if child_chunk is not None and add(self._block_from_chunk(child_chunk)):
                        sibling_budget -= 1
            # Complete recursive descendants of the root container (nested clauses).
            add_children(root_uid, recursive=True, limit=max_descendants)
        else:
            # Requested unit is itself a container (Section/Rule/...).
            add_children(uid, recursive=True, limit=max_descendants)
        return blocks

    def get_chunk(self, uid: str) -> list[ContextBlock]:
        """Tool-facing alias for :meth:`hydrate`."""
        return self.hydrate(uid)

    # ------------------------------------------------------ citation seeding

    def _default_statute(self, statute_code: str | None) -> str:
        if statute_code:
            return statute_code
        records = self._storage.registry.list()
        codes = [record.statute_code for record in records]
        if "ITA_2025" in codes:
            return "ITA_2025"
        if codes:
            return codes[0]
        return "ITA_2025"

    def _uid_exists(self, uid: str) -> bool:
        if self._storage.fts.get(uid) is not None:
            return True
        return self._storage.graph.get_node(uid) is not None

    def _seed_mentions(
        self,
        extraction: CitationExtraction,
        *,
        statute_code: str | None,
    ) -> list[tuple[str, str]]:
        """Resolve extracted mentions to graph/chunk UIDs (ordered)."""
        default_statute = self._default_statute(statute_code)
        explicit_prior = "ITA_1961" in extraction.acts and "ITA_2025" not in extraction.acts
        mapping_context = bool(
            re.search(
                r"\b(?:map|maps|mapped|mapping|correspond\w*|parallel|equivalent|"
                r"compare|comparison|translat\w*)\b",
                extraction.text,
                re.IGNORECASE,
            )
        )
        if explicit_prior:
            section_statutes = [default_statute, "ITA_1961"] if mapping_context else ["ITA_1961"]
        else:
            section_statutes = [default_statute]
            if mapping_context and "ITA_1961" not in section_statutes:
                section_statutes.append("ITA_1961")
        section_statutes = list(dict.fromkeys(section_statutes))
        seeds: list[tuple[str, str]] = []

        def add(uid: str, reason: str) -> None:
            if self._uid_exists(uid) and all(existing != uid for existing, _ in seeds):
                seeds.append((uid, reason))

        for mention in extraction.mentions:
            if mention.kind == "section":
                found_any = False
                for statute in section_statutes:
                    if mention.sub_reference:
                        sub_uid = make_uid(
                            statute, "SUB", f"{mention.identifier}-{mention.sub_reference}"
                        )
                        if self._uid_exists(sub_uid):
                            add(sub_uid, "citation_section")
                            found_any = True
                    section_uid = make_uid(statute, "SEC", mention.identifier)
                    if self._uid_exists(section_uid):
                        add(section_uid, "citation_section")
                        found_any = True
                    if found_any and not mapping_context:
                        break
                if not found_any and "ITA_1961" not in section_statutes:
                    old_uid = make_uid("ITA_1961", "SEC", mention.identifier)
                    if self._uid_exists(old_uid):
                        add(old_uid, "citation_section_prior")
            elif mention.kind == "rule":
                rule_statute = "ITR_1962" if "ITR_1962" in extraction.acts else "ITR_2026"
                for statute in (
                    rule_statute,
                    "ITR_1962" if rule_statute == "ITR_2026" else "ITR_2026",
                ):
                    uid = make_uid(statute, "RULE", mention.identifier)
                    if self._uid_exists(uid):
                        add(uid, "citation_rule")
                        break
            elif mention.kind == "form":
                form_statute = "ITR_1962" if "ITR_1962" in extraction.acts else "ITR_2026"
                for statute in (form_statute, "ITR_2026"):
                    uid = make_uid(statute, "FORM", mention.identifier)
                    if self._uid_exists(uid):
                        add(uid, "citation_form")
                        break
            elif mention.kind == "schedule":
                uid = make_uid(section_statutes[0], "SCH", mention.identifier)
                if self._uid_exists(uid):
                    add(uid, "citation_schedule")
            elif mention.kind == "circular":
                uid = make_uid(default_statute, "CIRC", mention.identifier)
                if self._uid_exists(uid):
                    add(uid, "citation_circular")
            elif mention.kind == "notification":
                uid = make_uid(default_statute, "NOTIF", mention.identifier)
                if self._uid_exists(uid):
                    add(uid, "citation_notification")
        return seeds

    def _working_memory_seeds(
        self,
        extraction: CitationExtraction,
        session: SessionState | None,
    ) -> list[tuple[str, str]]:
        if session is None:
            return []
        context = session.active_context
        seeds: list[tuple[str, str]] = []
        if extraction.ordinal_proviso is not None:
            provisos = list(context.last_provisos)
            if not provisos and context.active_section is not None:
                edges = self._storage.graph.edges_of(
                    context.active_section, direction="out", edge_types={"CONTAINS"}
                )
                proviso_uids: list[str] = []
                for edge in edges:
                    parsed_target = parse_uid(edge.target_uid)
                    if parsed_target is not None and parsed_target[1] == "PROV":
                        proviso_uids.append(edge.target_uid)
                provisos = self._sort_child_uids(proviso_uids)
            index = extraction.ordinal_proviso
            if provisos:
                chosen: str | None = None
                if index == -1:
                    chosen = provisos[-1]
                elif 1 <= index <= len(provisos):
                    chosen = provisos[index - 1]
                if chosen is not None and self._uid_exists(chosen):
                    seeds.append((chosen, "working_memory_proviso"))
                    # Also seed the active section itself for context expansion.
                    if context.active_section and self._uid_exists(context.active_section):
                        seeds.append((context.active_section, "working_memory_section"))
        if (
            extraction.references_working_memory
            and context.active_section
            and self._uid_exists(context.active_section)
            and all(uid != context.active_section for uid, _ in seeds)
        ):
            seeds.append((context.active_section, "working_memory_section"))
        if (
            extraction.ordinal_proviso is None
            and not extraction.mentions
            and context.active_section
            and self._uid_exists(context.active_section)
        ):
            seeds.append((context.active_section, "working_memory_section"))
        return seeds

    # --------------------------------------------------- expansion & assembly

    def _expand_top_hits(
        self,
        scores: dict[str, float],
        blocks_by_uid: dict[str, ContextBlock],
    ) -> tuple[list[str], dict[str, float]]:
        top_uids = [
            uid
            for uid in sorted(scores, key=lambda item: (-scores[item], item))[
                : self._settings.expansion_top_k
            ]
            if uid in blocks_by_uid or self._storage.graph.get_node(uid) is not None
        ]
        added_scores: dict[str, float] = {}
        expanded: list[str] = []
        added = 0
        seen: set[str] = set(blocks_by_uid)
        for source_uid in top_uids:
            edges = self._storage.graph.edges_of(source_uid, direction="both")
            if not edges:
                continue
            ordered_edges = sorted(
                edges,
                key=lambda edge: (
                    _EXPANSION_EDGE_PRIORITY.get(edge.edge_type, 9),
                    edge.source_uid,
                    edge.target_uid,
                ),
            )
            per_source = 0
            for edge in ordered_edges:
                other = edge.target_uid if edge.source_uid == source_uid else edge.source_uid
                if other in seen:
                    continue
                node = self._storage.graph.get_node(other)
                if node is None:
                    continue
                mapping_type, mapping_remarks = _mapping_props_for(edge, source_uid, other)
                block = self._graph_node_block(
                    node, mapping_type=mapping_type, mapping_remarks=mapping_remarks
                )
                if block is None:
                    continue
                blocks_by_uid[other] = block
                decay = _EXPANSION_EDGE_DECAY.get(edge.edge_type, 0.4)
                added_scores[other] = scores.get(source_uid, 0.0) * decay
                if other not in expanded:
                    expanded.append(other)
                seen.add(other)
                added += 1
                per_source += 1
                if added >= _MAX_EXPANSION_BLOCKS:
                    return expanded, added_scores
                if per_source >= _MAX_EXPANSION_PER_SOURCE:
                    break
        return expanded, added_scores

    # ----------------------------------------------------------- main retrieve

    async def retrieve(
        self,
        question: str,
        *,
        top_k: int | None = None,
        statute_code: str | None = None,
        profile: TaxpayerProfile | None = None,
        extracted: CitationExtraction | None = None,
        session: SessionState | None = None,
    ) -> RetrievalResult:
        """Run the full serving retrieval pipeline and return ordered context."""
        limit = top_k or self._settings.default_query_top_k
        extraction = extracted if extracted is not None else extract_citations(question)

        filters = HardFilters(statute_code=statute_code) if statute_code else None
        candidates, hybrid_trace = await self._hybrid_candidates(
            question, filters=filters, profile=profile
        )

        scores: dict[str, float] = {}
        blocks_by_uid: dict[str, ContextBlock] = {}

        seed_list: list[tuple[str, str]] = []
        seed_list.extend(self._seed_mentions(extraction, statute_code=statute_code))
        seed_list.extend(self._working_memory_seeds(extraction, session))
        max_candidate_score = max((candidate.score for candidate in candidates), default=0.0)
        seed_uids: list[str] = []
        for index, (uid, _reason) in enumerate(seed_list):
            if uid in scores:
                continue
            block = self._chunk_block(uid)
            if block is None:
                continue
            blocks_by_uid[uid] = block
            scores[uid] = max_candidate_score + 10.0 - (index * 0.01)
            seed_uids.append(uid)

        hybrid_selected: list[str] = []
        for candidate in candidates[: max(limit, 1)]:
            uid = candidate.uid
            if uid not in blocks_by_uid:
                blocks_by_uid[uid] = self._block_from_chunk(candidate.chunk)
                scores[uid] = candidate.score
                hybrid_selected.append(uid)
            elif scores.get(uid, 0.0) < candidate.score:
                scores[uid] = candidate.score

        # 1-hop expansion of the top hits.
        expanded_uids, expanded_scores = self._expand_top_hits(scores, blocks_by_uid)
        for uid, value in expanded_scores.items():
            if uid not in scores or scores[uid] < value:
                scores[uid] = value

        # Small-to-big (parent-document) context expansion: every unit pulls parents/siblings
        # (child units) and recursive descendants (Section/Rule containers). Direct
        # matches (seeds + hybrid hits) are preferred during context selection;
        # supporting expansion is capped per source, and a heading-only
        # Section/Rule keeps its pulled body with it so graph-expanded blocks
        # cannot crowd out operative text.
        primary_uids = set(blocks_by_uid)
        seed_set = set(seed_uids)
        hybrid_set = set(hybrid_selected)
        preferred_uids = seed_set | hybrid_set
        hydrated_uids: list[str] = []
        hydration_cache: dict[str, list[ContextBlock]] = {}
        for source_rank, uid in enumerate(list(blocks_by_uid)):
            if self._storage.fts.get(uid) is None:
                continue
            source_block = blocks_by_uid.get(uid)
            is_seed = uid in seed_set
            is_hybrid = uid in hybrid_set
            title_only = _is_title_only_container(source_block)
            if not (is_seed or is_hybrid or title_only):
                continue
            source_score = scores.get(uid, 0.0)
            hydrated = hydration_cache.get(uid)
            if hydrated is None:
                if is_seed:
                    hydrated = self.hydrate(uid)
                elif is_hybrid:
                    hydrated = self.hydrate(
                        uid,
                        max_blocks=(
                            _MAX_RETRIEVAL_HYDRATION_HYBRID
                            if title_only
                            else _MAX_RETRIEVAL_HYDRATION_HYBRID_LARGE
                        ),
                    )
                else:
                    hydrated = self.hydrate(uid, max_blocks=_MAX_RETRIEVAL_HYDRATION_EXPANDED)
                hydration_cache[uid] = hydrated
            # A heading-only Section/Rule carries no operative text by itself:
            # keep its pulled body with it instead of letting unrelated 1-hop
            # graph expansions crowd the body out of the context budget.
            if title_only and not is_seed:
                hydration_factor = _HYDRATION_TITLE_ONLY_FACTOR
            else:
                hydration_factor = _HYDRATION_SCORE_DECAY
            hydrated_score = source_score * hydration_factor - (source_rank + 1) * 1e-9
            if title_only and not is_seed and scores.get(uid, 0.0) < hydrated_score:
                scores[uid] = hydrated_score
            for block in hydrated:
                if block.uid == uid:
                    continue
                if block.uid in blocks_by_uid:
                    if block.uid not in primary_uids and hydrated_score > scores.get(
                        block.uid, 0.0
                    ):
                        scores[block.uid] = hydrated_score
                    continue
                blocks_by_uid[block.uid] = block
                scores[block.uid] = hydrated_score
                hydrated_uids.append(block.uid)

        ordered_blocks = assemble_context(
            list(blocks_by_uid.values()),
            scores,
            max_chars=self._settings.context_max_chars,
            preferred_uids=preferred_uids,
        )
        final_uids = [block.uid for block in ordered_blocks]
        # Relevance ranking lists primary hits (seeds, hybrid hits, graph
        # expansions) before blocks added only as parent-document expansion context, so a large
        # section's descendant chain cannot crowd out other retrieved units.
        hydrated_only = set(hydrated_uids)
        ranked_uids = sorted(
            final_uids,
            key=lambda uid: (uid in hydrated_only, -scores.get(uid, 0.0), uid),
        )
        trace = {
            "extraction": extraction.to_dict(),
            "filters": filters.items() if filters is not None else {},
            "hybrid": hybrid_trace,
            "seed_uids": seed_uids,
            "hybrid_uids": hybrid_selected,
            "expanded_uids": expanded_uids,
            "hydrated_uids": hydrated_uids,
            "final_uids": final_uids,
            "ranked_uids": ranked_uids,
            "candidate_count": len(blocks_by_uid),
            "block_count": len(ordered_blocks),
            "active_packs": [
                {
                    "pack_id": record.pack_id,
                    "track": record.track,
                    "revision": record.revision,
                }
                for record in self._storage.packs.list()
            ],
        }
        return RetrievalResult(
            question=question,
            blocks=ordered_blocks,
            scores=scores,
            extraction=extraction,
            trace=trace,
        )

    # ------------------------------------------------------- mapping resolver

    def resolve_mapping(self, section: str, from_act: str, to_act: str) -> MappingResolution:
        """Deterministic bidirectional mapping lookup via ``MAPS_FROM`` edges."""
        from_act_code = _normalize_act(from_act)
        to_act_code = _normalize_act(to_act)
        raw_section = section.strip()
        parsed_input = parse_uid(raw_section) if ":" in raw_section else None
        if parsed_input is None and ":" in raw_section:
            # Tolerate clause/subsection suffixes after a UID (``ITA_1961:SEC:202(1)``).
            parsed_input = parse_uid(re.sub(r"(?:\([^()]*\))+\s*$", "", raw_section))
        if parsed_input is not None:
            statute_from_input, kind_from_input, norm = parsed_input
            if from_act_code is None:
                from_act_code = statute_from_input
            if to_act_code is None:
                to_act_code = _OLD_FOR_NEW.get(statute_from_input) or _NEW_FOR_OLD.get(
                    statute_from_input
                )
            # Child unit UIDs map via their parent section/rule
            # (e.g. ``ITA_2025:SUB:20-1`` -> section ``20``).
            if kind_from_input in ("SUB", "PROV", "EXPL") and "-" in norm:
                identifier = norm.split("-", 1)[0]
            else:
                identifier = norm
        else:
            kind_from_input = "SEC"
            # Bare citations may carry clause/subsection suffixes
            # (e.g. ``202(1)`` or ``10(10D)``); mappings are at base section level.
            identifier = normalize_section_id(raw_section).split("(", 1)[0]

        base_payload: dict[str, Any] = {
            "found": False,
            "section": identifier,
            "from_act": from_act_code or from_act,
            "to_act": to_act_code or to_act,
            "source_uid": None,
            "source_has_full_text": False,
            "mapping_statuses": [],
            "status": None,
            "mappings": [],
        }
        if from_act_code is None or to_act_code is None:
            base_payload["error"] = (
                f"unsupported act pair {from_act!r} -> {to_act!r}; expected one of "
                f"{', '.join(_KNOWN_ACTS)}"
            )
            return MappingResolution(payload=base_payload, blocks=[])
        if not identifier:
            base_payload["error"] = "empty section identifier"
            return MappingResolution(payload=base_payload, blocks=[])

        forward = from_act_code in _NEW_ACTS and to_act_code in _OLD_ACTS
        reverse = from_act_code in _OLD_ACTS and to_act_code in _NEW_ACTS
        if not forward and not reverse:
            base_payload["error"] = (
                f"mapping direction must be between current and prior Acts "
                f"(got {from_act_code} -> {to_act_code})"
            )
            return MappingResolution(payload=base_payload, blocks=[])

        kind = "SEC"
        if parsed_input is not None and kind_from_input in ("SEC", "RULE"):
            kind = kind_from_input
        elif "ITR" in from_act_code and "ITR" in to_act_code:
            kind = "RULE"
        source_uid = make_uid(from_act_code, kind, identifier)
        expected_new = from_act_code if forward else to_act_code
        expected_old = to_act_code if forward else from_act_code
        expected_kind = "SEC" if kind == "SEC" else "RULE"
        expected_new_prefix = f"{expected_new}:{expected_kind}:"
        expected_old_prefix = f"{expected_old}:{expected_kind}:"

        source_chunk = self._storage.fts.get(source_uid)
        source_block = self._chunk_block(source_uid)
        source_has_full = source_chunk is not None
        base_payload["source_uid"] = source_uid
        base_payload["source_has_full_text"] = source_has_full

        mappings: list[dict[str, Any]] = []
        blocks: list[ContextBlock] = []

        def add_block(block: ContextBlock | None) -> None:
            if block is not None and all(existing.uid != block.uid for existing in blocks):
                blocks.append(block)

        def add_hydrated_blocks(
            uid: str,
            *,
            mapping_type: str | None = None,
            mapping_remarks: str | None = None,
        ) -> None:
            base = self._chunk_block(
                uid, mapping_type=mapping_type, mapping_remarks=mapping_remarks
            )
            if base is None:
                return
            add_block(base)
            for hydrated_block in self.hydrate(uid):
                if hydrated_block.uid != base.uid:
                    add_block(hydrated_block)

        if forward:
            edges = self._storage.graph.edges_of(
                source_uid, direction="out", edge_types={"MAPS_FROM"}
            )
            for edge in edges:
                if not edge.target_uid.startswith(expected_old_prefix):
                    continue
                mapping_type, remarks, raw_reference = _mapping_payload_from_edge(edge)
                target_uid = edge.target_uid
                target_chunk = self._storage.fts.get(target_uid)
                add_hydrated_blocks(target_uid, mapping_type=mapping_type, mapping_remarks=remarks)
                mappings.append(
                    {
                        "new_uid": source_uid,
                        "old_uid": target_uid,
                        "mapping_type": mapping_type,
                        "remarks": remarks,
                        "raw_reference": raw_reference,
                        "has_full_text": target_chunk is not None,
                    }
                )
        else:
            edges = self._storage.graph.edges_of(
                source_uid, direction="in", edge_types={"MAPS_FROM"}
            )
            for edge in edges:
                if not edge.source_uid.startswith(expected_new_prefix):
                    continue
                mapping_type, remarks, raw_reference = _mapping_payload_from_edge(edge)
                new_uid = edge.source_uid
                new_chunk = self._storage.fts.get(new_uid)
                add_hydrated_blocks(new_uid, mapping_type=mapping_type, mapping_remarks=remarks)
                mappings.append(
                    {
                        "new_uid": new_uid,
                        "old_uid": source_uid,
                        "mapping_type": mapping_type,
                        "remarks": remarks,
                        "raw_reference": raw_reference,
                        "has_full_text": new_chunk is not None,
                    }
                )

        statuses: list[str] = []
        if (
            source_chunk is not None
            and source_chunk.metadata.mapping_type is not None
            and source_chunk.metadata.mapping_type not in statuses
        ):
            statuses.append(source_chunk.metadata.mapping_type)
        for entry in mappings:
            if entry["mapping_type"] and entry["mapping_type"] not in statuses:
                statuses.append(entry["mapping_type"])

        if source_block is not None:
            add_block(source_block)
        found = bool(mappings) or (source_chunk is not None and bool(statuses))
        base_payload.update(
            {
                "found": found,
                "mapping_statuses": statuses,
                "status": statuses[0] if len(statuses) == 1 else (statuses or None),
                "mappings": mappings,
            }
        )
        # A valid lookup for a section/rule absent from the KB (no node or chunk,
        # e.g. an unmapped prior-Act section) returns ``found=false`` normally;
        # only unsupported pairs/directions or empty identifiers set ``error``.
        # Order blocks: source first, then mapped targets; hydrate the source
        # container (and mapped targets) so heading-only chunks never stand alone.
        ordered: list[ContextBlock] = []
        ordered_seen: set[str] = set()
        source_blocks = self.hydrate(source_uid) if source_block is not None else []
        if source_block is not None and all(
            block.uid != source_block.uid for block in source_blocks
        ):
            source_blocks = [source_block, *source_blocks]
        for block in [*source_blocks, *blocks]:
            if block.uid in ordered_seen:
                continue
            ordered_seen.add(block.uid)
            ordered.append(block)
        return MappingResolution(payload=base_payload, blocks=ordered)

    # ------------------------------------------------------------- neighborhood

    def section_neighborhood(
        self,
        uid: str,
        *,
        hops: int = 1,
        include: list[str] | None = None,
    ) -> tuple[list[ContextBlock], dict[str, list[dict[str, Any]]]]:
        """Return expanded parent/children/siblings + related entities + relations."""
        categories = set(include) if include else set(_NEIGHBORHOOD_INCLUDES)
        unknown = categories - _NEIGHBORHOOD_INCLUDES
        if unknown:
            raise ValueError(f"unknown include categories: {', '.join(sorted(unknown))}")
        target = self._chunk_block(uid)
        if target is None:
            return [], {}
        blocks: list[ContextBlock] = [target]
        relations: dict[str, list[dict[str, Any]]] = {}
        seen: set[str] = {uid}

        def add_block(block: ContextBlock | None, relation: dict[str, Any] | None = None) -> None:
            if block is None:
                return
            if block.uid not in seen:
                blocks.append(block)
                seen.add(block.uid)
            if relation is not None:
                relations.setdefault(block.uid, []).append(relation)

        def kind_included(kind: str) -> bool:
            if kind in ("PROV", "EXPL"):
                return "provisos" in categories
            if kind == "SUB":
                return "subsections" in categories
            return True

        # Hydrate parent + siblings/descendants for the requested unit. Ancestors
        # and the target itself are always kept; hierarchy children obey include.
        target_chunk = self._storage.fts.get(uid)
        ancestor_uids = (
            {block.uid for block in self._ancestor_blocks(target_chunk)}
            if target_chunk is not None
            else set()
        )
        for block in self.hydrate(uid):
            if block.uid == uid or block.uid in ancestor_uids:
                add_block(block)
                continue
            parsed_block = parse_uid(block.uid)
            block_kind = parsed_block[1] if parsed_block is not None else ""
            if kind_included(block_kind):
                add_block(block)

        want_children = bool(categories & {"provisos", "subsections"})
        if want_children:
            for child_uid in self._select_descendants(uid):
                parsed = parse_uid(child_uid)
                kind = parsed[1] if parsed is not None else ""
                if not kind_included(kind):
                    continue
                add_block(self._chunk_block(child_uid), {"relation": "contains"})

        # Direct edges (and optional multi-hop expansion).
        edge_categories = {
            "MAPS_FROM": "mapping",
            "IMPLEMENTED_BY": "rules",
            "PRESCRIBES": "forms",
            "CROSS_REFERENCES": "xrefs",
            "SUMMARIZES": "notes",
            "SUPPLEMENTS": "supplements",
        }
        wanted_edges: set[str] = {
            edge_type for edge_type, category in edge_categories.items() if category in categories
        }
        if wanted_edges:
            for edge in self._storage.graph.edges_of(uid, direction="both"):
                if edge.edge_type not in wanted_edges:
                    continue
                other = edge.target_uid if edge.source_uid == uid else edge.source_uid
                relation_payload: dict[str, Any] = {
                    "relation": edge.edge_type.lower(),
                    "edge_type": edge.edge_type,
                }
                if edge.edge_type == "SUPPLEMENTS":
                    raw_relation = edge.properties.get("relation")
                    if isinstance(raw_relation, str):
                        relation_payload["relation"] = raw_relation
                    pack_id = edge.properties.get("pack_id")
                    if isinstance(pack_id, str):
                        relation_payload["pack_id"] = pack_id
                if edge.edge_type == "MAPS_FROM":
                    mapping_type, remarks, raw_reference = _mapping_payload_from_edge(edge)
                    relation_payload.update(
                        {
                            "mapping_type": mapping_type,
                            "remarks": remarks,
                            "raw_reference": raw_reference,
                        }
                    )
                    other_block = self._chunk_block(
                        other, mapping_type=mapping_type, mapping_remarks=remarks
                    )
                else:
                    other_block = self._chunk_block(other)
                add_block(other_block, relation_payload)
            if hops >= 2:
                edge_types_typed: set[Any] = set(wanted_edges)
                subgraph = self._storage.graph.neighbors(
                    uid, hops=hops, direction="both", edge_types=edge_types_typed
                )
                for node in subgraph.nodes:
                    if node.uid in seen:
                        continue
                    add_block(self._graph_node_block(node), {"relation": "multi_hop"})
        return blocks, relations


def _is_title_only_container(block: ContextBlock | None) -> bool:
    """Return True when a Section/Rule chunk is only a heading/lead fragment."""
    if block is None or not block.has_full_text:
        return False
    if block.entity_type not in ("section", "rule"):
        return False
    return len(block.markdown_content.strip()) <= _TITLE_ONLY_MAX_CHARS


def _mapping_props_for(
    edge: GraphEdge, source_uid: str, other_uid: str
) -> tuple[str | None, str | None]:
    if edge.edge_type != "MAPS_FROM":
        return None, None
    props = edge.properties
    mapping_type = props.get("mapping_type")
    remarks = props.get("remarks") or props.get("raw_reference")
    return (
        str(mapping_type) if isinstance(mapping_type, str) else None,
        str(remarks) if isinstance(remarks, str) else None,
    )


def _tokenize(text: str) -> list[str]:
    return [token for token in re.findall(r"[a-z0-9]+", text.casefold()) if token]


def _query_content_tokens(query: str) -> set[str]:
    tokens: set[str] = set()
    for token in _tokenize(query):
        if len(token) < 3 or token in _QUERY_STOPWORDS:
            continue
        tokens.add(token)
        for synonym in _QUERY_SYNONYMS.get(token, ()):
            tokens.add(synonym)
    return tokens


def _title_boost(chunk: Chunk, query_tokens: set[str]) -> float:
    """Deterministic title-overlap boost for direct lookup questions."""
    if not query_tokens:
        return 0.0
    title_tokens = set(_tokenize(f"{chunk.title} {chunk.metadata.context_header.split('—')[0]}"))
    if not title_tokens:
        return 0.0
    matched = len(query_tokens & title_tokens)
    if matched == 0:
        return 0.0
    return min(_TITLE_BOOST_CAP, _TITLE_BOOST_PER_TOKEN * matched)


def _mapping_payload_from_edge(edge: GraphEdge) -> tuple[str | None, str | None, str | None]:
    props = edge.properties
    mapping_type = props.get("mapping_type")
    remarks = props.get("remarks")
    raw_reference = props.get("raw_reference")
    return (
        str(mapping_type) if isinstance(mapping_type, str) else None,
        str(remarks) if isinstance(remarks, str) else None,
        str(raw_reference) if isinstance(raw_reference, str) else None,
    )


def _normalize_act(value: str) -> str | None:
    raw = value.strip()
    upper = raw.upper()
    if upper in _KNOWN_ACTS:
        return upper
    lowered = raw.casefold()
    if "1961" in lowered:
        return "ITA_1961"
    if "1962" in lowered:
        return "ITR_1962"
    if "2025" in lowered:
        return "ITA_2025"
    if "2026" in lowered:
        return "ITR_2026"
    if lowered in ("new", "current", "new act", "current act"):
        return "ITA_2025"
    if lowered in ("old", "prior", "old act", "prior act"):
        return "ITA_1961"
    return None


def mention_sort_key(mention: StatutoryMention) -> tuple[str, str, str | None]:
    return (mention.kind, mention.identifier, mention.sub_reference)
