"""High-level library facade: ``VirtualCA(config)``.

Wraps the local embedded storage, the Learning Agent, and the Serving Agent
for programmatic use: ``.learn()``, ``.query()``, ``.ask()``, ``.session()``,
``.export_kb()``, ``.import_kb()``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient
from virtual_ca.config import ReasoningEffort, Settings, ThinkingLevel
from virtual_ca.learning.agent import LearningAgent, LearningReport
from virtual_ca.models import (
    Answer,
    Attachment,
    ContextBlock,
    DocumentRecord,
    HardFilters,
    InfoPackRecord,
    PackTrack,
    QueryResult,
    SessionState,
    TaxpayerProfile,
)
from virtual_ca.packs.agent import PackAgent
from virtual_ca.packs.models import PackReport, PackResetReport
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.serving.events import AgentEvent
from virtual_ca.serving.retrieval import MappingResolution
from virtual_ca.serving.stm import STMService
from virtual_ca.serving.validation import validate_reasoning_effort
from virtual_ca.storage.factory import Storage, create_storage
from virtual_ca.storage.local.transfer import KBExportReport, KBImportReport, KBTransferError
from virtual_ca.storage.local.transfer import export_kb as export_kb_package
from virtual_ca.storage.local.transfer import import_kb as import_kb_package


class VirtualCA:
    """Facade combining Learning + Serving agents over one local KB directory."""

    def __init__(
        self,
        config: Settings | None = None,
        *,
        storage: Storage | None = None,
        llm: LLMClient | None = None,
        embeddings: EmbeddingsClient | None = None,
    ) -> None:
        self.settings = config if config is not None else Settings()
        self._owns_storage = storage is None
        self.storage = storage if storage is not None else create_storage(self.settings)
        self._llm = llm
        self._embeddings = embeddings
        self._serving: ServingAgent | None = None
        self._stm = STMService(self.storage.sessions, self.settings)

    def _serving_agent(self) -> ServingAgent:
        if self._serving is None:
            self._serving = ServingAgent(
                self.storage,
                settings=self.settings,
                llm=self._llm,
                embeddings=self._embeddings,
            )
        return self._serving

    async def learn(
        self,
        bundle: Path | str,
        *,
        statute_override: str | None = None,
        mode: str | None = None,
        force: bool = False,
        dry_run: bool = False,
        limit_sections: int | None = None,
        run_id: str | None = None,
    ) -> list[LearningReport]:
        """Learn an offline bundle into long-term memory."""
        learning = LearningAgent(
            self.storage,
            settings=self.settings,
            llm=self._llm,
            embeddings=self._embeddings,
        )
        effective_mode = mode if mode is not None else self.settings.learn_llm_mode
        return await learning.learn_bundle(
            bundle,
            statute_override=statute_override,
            run_id=run_id,
            mode=effective_mode,  # type: ignore[arg-type]
            force=force,
            dry_run=dry_run,
            limit_sections=limit_sections,
        )

    def _pack_agent(self) -> PackAgent:
        return PackAgent(
            self.storage,
            settings=self.settings,
            embeddings=self._embeddings,
        )

    def validate_pack(self, path: Path | str) -> PackReport:
        """Validate a mandatory/developmental information pack without writing."""
        return self._pack_agent().validate(path)

    async def learn_pack(self, path: Path | str, *, dry_run: bool = False) -> PackReport:
        """Learn a mandatory/developmental information pack; same pack_id replaces old."""
        return await self._pack_agent().learn(path, dry_run=dry_run)

    def list_packs(self, *, track: PackTrack | None = None) -> list[InfoPackRecord]:
        """List learned mandatory/developmental information packs."""
        return self._pack_agent().list_packs(track=track)

    def get_pack(self, pack_id: str) -> InfoPackRecord | None:
        """Return one learned pack record or ``None``."""
        return self._pack_agent().get_pack(pack_id)

    def remove_pack(self, pack_id: str, *, dry_run: bool = False) -> PackReport:
        """Remove one learned pack; statutory content is untouched."""
        return self._pack_agent().remove(pack_id, dry_run=dry_run)

    def reset_packs(
        self, *, track: PackTrack | None = None, dry_run: bool = False
    ) -> PackResetReport:
        """Forget all mandatory/developmental packs (or one track)."""
        return self._pack_agent().reset(track=track, dry_run=dry_run)

    async def query(
        self,
        question: str,
        *,
        top_k: int | None = None,
        statute_code: str | None = None,
        session_id: str | None = None,
    ) -> QueryResult:
        """Deterministic context retrieval (no LLM)."""
        return await self._serving_agent().query(
            question,
            top_k=top_k,
            statute_code=statute_code,
            session_id=session_id,
        )

    def _resolve_thinking(
        self,
        *,
        thinking_level: ThinkingLevel | None,
        reasoning_effort: ReasoningEffort | None,
    ) -> tuple[ThinkingLevel | None, ReasoningEffort | None]:
        if thinking_level is not None:
            if reasoning_effort is not None:
                raise ValueError("thinking_level cannot be combined with reasoning_effort")
            return self.settings.resolve_thinking_level(thinking_level)
        if reasoning_effort is not None:
            return None, validate_reasoning_effort(reasoning_effort)
        return self.settings.resolve_thinking_level(None)

    async def ask(
        self,
        question: str,
        *,
        top_k: int | None = None,
        statute_code: str | None = None,
        session_id: str | None = None,
        thinking_level: ThinkingLevel | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        max_tool_calls: int | None = None,
        attachments: Sequence[Attachment] | None = None,
    ) -> Answer:
        """Grounded answer with citations, verification and STM update.

        ``thinking_level`` resolves the configured Low/Mid/High gateway
        ``reasoning_effort`` (no hard token cap); explicit ``reasoning_effort``
        remains available for low-level callers. ``max_tool_calls`` overrides
        ``SERVING_MAX_TOOL_CALLS`` for this turn (0 disables tools).
        """
        level, effort = self._resolve_thinking(
            thinking_level=thinking_level,
            reasoning_effort=reasoning_effort,
        )
        return await self._serving_agent().ask(
            question,
            top_k=top_k,
            statute_code=statute_code,
            session_id=session_id,
            thinking_level=level,
            reasoning_effort=effort,
            max_tool_calls=max_tool_calls,
            attachments=attachments,
        )

    async def ask_stream(
        self,
        question: str,
        *,
        top_k: int | None = None,
        statute_code: str | None = None,
        session_id: str | None = None,
        thinking: bool = False,
        stream: bool = True,
        thinking_level: ThinkingLevel | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        max_tool_calls: int | None = None,
        attachments: Sequence[Attachment] | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Stream typed pipeline events for one grounded turn."""
        level, effort = self._resolve_thinking(
            thinking_level=thinking_level,
            reasoning_effort=reasoning_effort,
        )
        async for event in self._serving_agent().ask_stream(
            question,
            top_k=top_k,
            statute_code=statute_code,
            session_id=session_id,
            thinking=thinking,
            stream=stream,
            thinking_level=level,
            reasoning_effort=effort,
            max_tool_calls=max_tool_calls,
            attachments=attachments,
        ):
            yield event

    async def hybrid_search(
        self,
        query: str,
        *,
        top_k: int | None = None,
        filters: HardFilters | None = None,
        profile: TaxpayerProfile | None = None,
    ) -> tuple[list[ContextBlock], dict[str, Any]]:
        """Direct hybrid search (no answer LLM); context blocks + trace."""
        return await self._serving_agent().hybrid_search(
            query, top_k=top_k, filters=filters, profile=profile
        )

    def get_chunk(self, uid: str) -> list[ContextBlock]:
        """Fetch one chunk UID with small-to-big (parent-document) context expansion."""
        return self._serving_agent().get_chunk(uid)

    def section_neighborhood(
        self,
        uid: str,
        *,
        hops: int = 1,
        include: list[str] | None = None,
    ) -> tuple[list[ContextBlock], dict[str, list[dict[str, Any]]]]:
        """Parent-document-expanded neighborhood blocks plus relation payloads."""
        return self._serving_agent().section_neighborhood(uid, hops=hops, include=include)

    def resolve_mapping(self, section: str, from_act: str, to_act: str) -> MappingResolution:
        """Deterministic bidirectional mapping lookup via ``MAPS_FROM``."""
        return self._serving_agent().resolve_mapping(section, from_act, to_act)

    def new_session_id(self) -> str:
        """Return a fresh session identifier without creating the session."""
        return self._stm.new_session_id()

    def session(self, session_id: str | None = None) -> SessionState:
        """Return the persisted session state (creating a new empty one if absent)."""
        state, created = self._stm.load_or_create(session_id)
        if created:
            self._stm.save(state)
        return state

    def get_session(self, session_id: str) -> SessionState | None:
        """Read-only STM lookup; missing/expired sessions return ``None``."""
        return self._stm.load(session_id)

    def reset_session(self, session_id: str) -> bool:
        return self._stm.reset(session_id)

    def list_documents(self) -> list[DocumentRecord]:
        """Return all learned document registry records."""
        return list(self.storage.registry.list())

    def stats(self) -> dict[str, Any]:
        return collect_stats(self.storage)

    def _require_owned_storage(self, operation: str) -> None:
        if not self._owns_storage:
            raise KBTransferError(
                f"{operation} requires VirtualCA to own its storage; construct "
                "VirtualCA(config) without storage= or call "
                "virtual_ca.storage.local.transfer directly"
            )

    async def _close_for_transfer(self) -> None:
        if self._serving is not None:
            await self._serving.close()
            self._serving = None
        self.storage.close()

    def _reopen_owned_storage(self) -> None:
        self.storage = create_storage(self.settings)
        self._serving = None
        self._stm = STMService(self.storage.sessions, self.settings)

    async def export_kb(
        self, destination: Path | str, *, include_sessions: bool = False
    ) -> KBExportReport:
        """Export the local KB as a portable directory or ``.zip`` package.

        Owned storage and any Serving Agent are closed first so Chroma/SQLite
        files are consistent, then reopened after the export.
        """
        self._require_owned_storage("export_kb")
        await self._close_for_transfer()
        try:
            return await asyncio.to_thread(
                export_kb_package,
                self.settings,
                destination,
                include_sessions=include_sessions,
            )
        finally:
            self._reopen_owned_storage()

    async def import_kb(
        self, source: Path | str, *, force: bool = False, dry_run: bool = False
    ) -> KBImportReport:
        """Validate and import a KB package into this owned local KB directory.

        The owned storage is closed before replacement and reopened afterwards.
        """
        self._require_owned_storage("import_kb")
        await self._close_for_transfer()
        try:
            return await asyncio.to_thread(
                import_kb_package,
                self.settings,
                source,
                force=force,
                dry_run=dry_run,
            )
        finally:
            self._reopen_owned_storage()

    async def close(self) -> None:
        if self._serving is not None:
            await self._serving.close()
            self._serving = None
        if self._owns_storage:
            self.storage.close()

    async def __aenter__(self) -> VirtualCA:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()


def collect_stats(storage: Storage) -> dict[str, Any]:
    """Collect local KB statistics from the storage Protocols/adapters."""
    graph_stats = storage.graph.stats()
    entity_counts: dict[str, int] = {}
    count_entities = getattr(storage.fts, "entity_type_counts", None)
    if callable(count_entities):
        entity_counts = {str(key): int(value) for key, value in count_entities().items()}
    label_counts: dict[str, int] = {}
    count_labels = getattr(storage.graph, "label_counts", None)
    if callable(count_labels):
        label_counts = {str(key): int(value) for key, value in count_labels().items()}
    memory_notes = entity_counts.get("memory_note", 0) + entity_counts.get("table_fact", 0)
    pack_records = storage.packs.list()
    mandatory_packs = sum(1 for record in pack_records if record.track == "mandatory")
    developmental_packs = sum(1 for record in pack_records if record.track == "developmental")
    return {
        "documents": storage.registry.count(),
        "chunks": storage.fts.count(),
        "vectors": storage.vector.count(),
        "nodes": graph_stats.get("nodes", 0),
        "edges": graph_stats.get("edges", 0),
        "sections": entity_counts.get("section", label_counts.get("Section", 0)),
        "subsections": entity_counts.get("subsection", 0),
        "provisos": entity_counts.get("proviso", 0),
        "explanations": entity_counts.get("explanation", 0),
        "rules": entity_counts.get("rule", label_counts.get("Rule", 0)),
        "forms": entity_counts.get("form", label_counts.get("Form", 0)),
        "schedules": entity_counts.get("schedule", label_counts.get("Schedule", 0)),
        "circulars": entity_counts.get("circular", 0),
        "notifications": entity_counts.get("notification", 0),
        "table_facts": entity_counts.get("table_fact", 0),
        "memory_notes": memory_notes,
        "concepts": label_counts.get("Concept", 0),
        "info_packs": len(pack_records),
        "mandatory_packs": mandatory_packs,
        "developmental_packs": developmental_packs,
        "info_pack_units": sum(record.unit_count for record in pack_records),
        "info_pack_facts": sum(record.fact_count for record in pack_records),
        "info_units": entity_counts.get("info_unit", 0),
        "entity_counts": entity_counts,
        "node_labels": label_counts,
    }


def stats_summary(stats: dict[str, Any]) -> list[tuple[str, int]]:
    """Ordered summary rows for CLI display."""
    keys: Sequence[str] = (
        "documents",
        "chunks",
        "vectors",
        "sections",
        "subsections",
        "provisos",
        "explanations",
        "rules",
        "forms",
        "schedules",
        "circulars",
        "notifications",
        "table_facts",
        "memory_notes",
        "concepts",
        "info_packs",
        "mandatory_packs",
        "developmental_packs",
        "info_pack_units",
        "info_pack_facts",
        "info_units",
        "nodes",
        "edges",
    )
    return [(key, int(stats.get(key, 0))) for key in keys]
