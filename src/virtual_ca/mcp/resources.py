"""MCP resources: read-only KB metadata, packs, sessions and full chunk text.

Static resources describe the server and knowledge base; templates expose one
pack, one STM session and one parent-document-expanded chunk. Nothing here writes to the KB or
creates/renews a session, and no payload contains secrets or local paths.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError

from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.config import Settings
from virtual_ca.mcp import MCP_PATH
from virtual_ca.mcp.prompts import GUIDE_MARKDOWN, PROMPT_NAMES
from virtual_ca.mcp.tools import (
    TOOL_NAMES,
    limits_payload,
    mcp_block,
    pack_summary,
    validate_uid,
)
from virtual_ca.models import DocumentRecord
from virtual_ca.serving.validation import validate_session_id

RESOURCE_URIS: tuple[str, ...] = (
    "virtualca://guide",
    "virtualca://capabilities",
    "virtualca://stats",
    "virtualca://documents",
    "virtualca://packs",
)
RESOURCE_TEMPLATES: tuple[str, ...] = (
    "virtualca://packs/{pack_id}",
    "virtualca://sessions/{session_id}",
    "virtualca://chunks/{uid}",
)


def document_summary(record: DocumentRecord) -> dict[str, Any]:
    """Safe document summary: no SHA-256, local path or free-form metadata."""
    payload = record.model_dump(mode="json")
    return {
        "doc_id": payload["doc_id"],
        "statute_code": payload["statute_code"],
        "filename": payload["filename"],
        "effective_date": payload["effective_date"],
        "source_format": payload["source_format"],
        "ingested_at": payload["ingested_at"],
        "learn_run_id": payload["learn_run_id"],
    }


def capabilities_payload(virtual_ca: VirtualCA, settings: Settings) -> dict[str, Any]:
    """Server capabilities and limits (no secrets, URLs with keys or env values)."""
    return {
        "name": "virtual-ca",
        "version": __version__,
        "llm_enabled": settings.llm_enabled,
        "llm_model": settings.llm_model,
        "transport": {
            "type": "streamable-http",
            "path": MCP_PATH,
            "stateless": True,
            "json_response": True,
        },
        "tools": list(TOOL_NAMES),
        "resources": [*RESOURCE_URIS, *RESOURCE_TEMPLATES],
        "prompts": list(PROMPT_NAMES),
        "limits": limits_payload(settings),
        "defaults": {
            "top_k": settings.default_query_top_k,
            "thinking_level": settings.llm_thinking_level,
            "max_tool_calls": settings.serving_max_tool_calls,
        },
    }


def pack_detail(record: Any) -> dict[str, Any]:
    """One pack summary plus documents/counts (no UID lists, hashes or metadata)."""
    payload = pack_summary(record)
    documents = [
        {
            key: value
            for key, value in entry.items()
            if "sha256" not in key.lower() and key not in {"source_path", "fingerprint"}
        }
        for entry in record.documents
        if isinstance(entry, dict)
    ]
    payload.update(
        {
            "summary": record.summary,
            "statute_codes": list(record.statute_codes),
            "documents": documents,
            "learn_run_id": record.learn_run_id,
        }
    )
    return payload


def register_resources(
    server: MCPServer,
    virtual_ca: VirtualCA,
    *,
    settings: Settings | None = None,
) -> None:
    """Register the 5 static resources and 3 resource templates."""
    effective_settings = settings if settings is not None else virtual_ca.settings

    @server.resource(
        "virtualca://guide",
        name="guide",
        title="Virtual CA MCP guide",
        description=(
            "Usage guide: workflows, citation rules, incomplete-source/mapping/pack semantics, limits."
        ),
        mime_type="text/markdown",
    )
    def guide() -> str:
        return GUIDE_MARKDOWN

    @server.resource(
        "virtualca://capabilities",
        name="capabilities",
        title="Server capabilities",
        description="Version, LLM gate/model, transport mode, limits and exposed names.",
        mime_type="application/json",
    )
    def capabilities() -> dict[str, Any]:
        return capabilities_payload(virtual_ca, effective_settings)

    @server.resource(
        "virtualca://stats",
        name="stats",
        title="Knowledge-base statistics",
        description="Same statistics object as VirtualCA.stats().",
        mime_type="application/json",
    )
    def stats() -> dict[str, Any]:
        return virtual_ca.stats()

    @server.resource(
        "virtualca://documents",
        name="documents",
        title="Learned documents",
        description="Document summaries without local source paths, hashes or metadata.",
        mime_type="application/json",
    )
    def documents() -> dict[str, Any]:
        records = virtual_ca.list_documents()
        return {
            "documents": [document_summary(record) for record in records],
            "count": len(records),
        }

    @server.resource(
        "virtualca://packs",
        name="packs",
        title="Information packs",
        description="Learned mandatory/developmental information pack summaries.",
        mime_type="application/json",
    )
    def packs() -> dict[str, Any]:
        records = virtual_ca.list_packs()
        return {
            "packs": [pack_summary(record) for record in records],
            "count": len(records),
        }

    @server.resource(
        "virtualca://packs/{pack_id}",
        name="pack",
        title="Information pack",
        description="One pack summary with documents, statute codes and counts.",
        mime_type="application/json",
    )
    def pack(pack_id: str) -> dict[str, Any]:
        normalized = pack_id.strip()
        if not normalized:
            raise ResourceError("pack_id must not be blank")
        record = virtual_ca.get_pack(normalized)
        if record is None:
            raise ResourceNotFoundError(f"pack not found: {normalized}")
        return pack_detail(record)

    @server.resource(
        "virtualca://sessions/{session_id}",
        name="session",
        title="Session state",
        description="Read-only serialized STM session; missing/expired sessions are an error.",
        mime_type="application/json",
    )
    def session(session_id: str) -> dict[str, Any]:
        try:
            normalized = validate_session_id(session_id)
        except ValueError as exc:
            raise ResourceError(str(exc)) from exc
        state = virtual_ca.get_session(normalized)
        if state is None:
            raise ResourceNotFoundError(f"session not found: {normalized}")
        return state.model_dump(mode="json")

    @server.resource(
        "virtualca://chunks/{uid}",
        name="chunk",
        title="Full expanded chunk",
        description=(
            "Full untruncated parent-document-expanded blocks for one UID "
            "(same context expansion as get_chunk)."
        ),
        mime_type="application/json",
    )
    def chunk(uid: str) -> dict[str, Any]:
        try:
            normalized = validate_uid(uid)
        except ValueError as exc:
            raise ResourceError(str(exc)) from exc
        blocks = virtual_ca.get_chunk(normalized)
        if not blocks:
            raise ResourceNotFoundError(f"chunk not found: {normalized}")
        return {
            "uid": normalized,
            "hydrated_uids": [block.uid for block in blocks],
            "blocks": [mcp_block(block, max_content=None) for block in blocks],
        }
