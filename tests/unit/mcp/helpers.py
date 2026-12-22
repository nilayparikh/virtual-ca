"""Shared helpers for MCP unit tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.unit.packs.helpers import (
    HRA_V1,
    add_anchor_nodes,
    make_pack_agent,
    pack_anchor_uids,
)
from tests.unit.serving.helpers import (
    build_serving_kb,
    identify_serving_prompt,
    make_lexical_embeddings,
    make_serving_llm,
    make_settings,
)
from virtual_ca.app import VirtualCA
from virtual_ca.storage.factory import Storage

GOOD_ANSWER = "Section 15 allows a deduction under the new regime [ITA_2025:SEC:15]."
REASONING = "internal reasoning that must not leak"


def default_handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
    """Scripted Serving Agent handler: verified answer + empty session update."""
    if prompt == "serving_agent_system_v1":
        return GOOD_ANSWER
    if prompt == "session_updater_v1":
        return {}
    raise AssertionError(prompt)


def make_vca(
    settings: Any,
    storage: Storage,
    *,
    handler: Any = default_handler,
    calls: list[dict[str, Any]] | None = None,
    llm_enabled: bool | None = None,
    embeddings: Any = None,
) -> VirtualCA:
    """Build a VirtualCA over shared storage with scripted LLM + lexical embeddings."""
    enabled = settings.llm_enabled if llm_enabled is None else llm_enabled
    llm = make_serving_llm(settings, handler, calls=calls, reasoning=REASONING) if enabled else None
    effective_embeddings = (
        embeddings if embeddings is not None else make_lexical_embeddings(settings)
    )
    return VirtualCA(settings, storage=storage, llm=llm, embeddings=effective_embeddings)


async def build_mcp_kb(
    tmp_path: Path,
    *,
    name: str = "mcpkb",
    with_pack: bool = True,
) -> tuple[Storage, Any]:
    """Build the synthetic serving KB, optionally with the HRA example pack learned."""
    storage, settings, _doc = await build_serving_kb(tmp_path, name=name)
    if with_pack:
        add_anchor_nodes(storage, pack_anchor_uids(HRA_V1))
        report = await make_pack_agent(storage, settings).learn(HRA_V1)
        assert report.pack_id == "HRA_EXEMPTION"
    return storage, settings


__all__ = [
    "GOOD_ANSWER",
    "REASONING",
    "build_mcp_kb",
    "default_handler",
    "identify_serving_prompt",
    "make_settings",
    "make_vca",
]
