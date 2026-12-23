"""MCP tool tests: schemas, strict args, payload shapes, sessions, locks, LLM gate."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tests.unit.mcp.helpers import (
    GOOD_ANSWER,
    REASONING,
    build_mcp_kb,
    default_handler,
    identify_serving_prompt,
    make_settings,
    make_vca,
)
from tests.unit.serving.helpers import (
    lexical_vector,
    make_chunk,
    make_lexical_embeddings,
    make_serving_llm,
)
from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.config import DEFAULT_THINKING_LEVEL, THINKING_LEVELS
from virtual_ca.mcp import BLOCK_CONTENT_CHARS, MAX_UID_CHARS
from virtual_ca.mcp.server import create_mcp_server
from virtual_ca.mcp.tools import (
    FILTERS_ERROR_MESSAGE,
    LLM_DISABLED_MESSAGE,
    SESSION_BUSY_MESSAGE,
    TOOL_NAMES,
    mcp_block,
    usage_payload,
)
from virtual_ca.models import ChunkMetadata
from virtual_ca.serving.retrieval import RetrievalEngine
from virtual_ca.serving.tools import ServingTools
from virtual_ca.serving.validation import MAX_MESSAGE_CHARS, MAX_TOP_K


def _server(serving_kb: Any, **kwargs: Any) -> tuple[Any, VirtualCA]:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage, **kwargs)
    return create_mcp_server(virtual_ca, settings=settings), virtual_ca


async def test_tool_list_schemas_and_annotations(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        tools = await server.list_tools()
        assert [tool.name for tool in tools] == list(TOOL_NAMES)
        assert len(tools) == 10
        by_name = {tool.name: tool for tool in tools}

        assert by_name["ask"].annotations.read_only_hint is False
        assert by_name["ask"].annotations.destructive_hint is False
        assert by_name["query_context"].annotations.read_only_hint is True
        assert by_name["get_stats"].annotations.read_only_hint is True
        assert by_name["reset_session"].annotations.destructive_hint is True

        ask_schema = by_name["ask"].input_schema
        assert ask_schema["additionalProperties"] is False
        assert ask_schema["required"] == ["question"]
        assert set(ask_schema["properties"]) == {
            "question",
            "session_id",
            "top_k",
            "statute_code",
            "thinking_level",
            "max_tool_calls",
            "include_trace",
        }
        assert "minimum" in json.dumps(ask_schema["properties"]["max_tool_calls"])
        assert ask_schema["properties"]["question"]["maxLength"] == MAX_MESSAGE_CHARS
        top_k = ask_schema["properties"]["top_k"]
        assert top_k["minimum"] == 1
        assert top_k["maximum"] == MAX_TOP_K
        assert top_k["default"] == 8
        level_enum = ask_schema["properties"]["thinking_level"]["enum"]
        assert None in level_enum
        assert [item for item in level_enum if item is not None] == list(THINKING_LEVELS)

        stats_schema = by_name["get_stats"].input_schema
        assert stats_schema.get("properties", {}) == {}
        assert stats_schema["additionalProperties"] is False

        filters = by_name["hybrid_search"].input_schema["properties"]["filters"]
        assert filters["additionalProperties"] is False
        assert set(filters["properties"]) == {
            "statute_code",
            "entity_type",
            "doc_id",
            "track",
            "pack_id",
        }

        neighborhood = by_name["get_section_neighborhood"].input_schema
        assert "supplements" in json.dumps(neighborhood)
        assert neighborhood["additionalProperties"] is False
    finally:
        await virtual_ca.close()


@pytest.mark.parametrize(
    ("name", "arguments", "fragment"),
    [
        ("get_stats", {"bogus": 1}, "extra_forbidden"),
        ("create_session", {"extra": 1}, "extra_forbidden"),
        ("ask", {"question": "   "}, "question must not be blank"),
        ("ask", {"question": "x" * (MAX_MESSAGE_CHARS + 1)}, "at most 8000 characters"),
        ("ask", {"question": "x", "top_k": 0}, "greater than or equal to 1"),
        ("ask", {"question": "x", "top_k": MAX_TOP_K + 1}, "less than or equal to 50"),
        ("ask", {"question": "x", "session_id": "bad id"}, "session_id must match"),
        ("ask", {"question": "x", "statute_code": "bad code!"}, "statute_code must be"),
        ("ask", {"question": "x", "thinking_level": "extreme"}, "must be one of"),
        ("ask", {"question": "x", "max_tool_calls": -1}, "greater than or equal to 0"),
        ("ask", {"question": "x", "max_tool_calls": "many"}, "valid integer"),
        ("ask", {"question": "x", "include_trace": "maybe"}, "valid boolean"),
        ("query_context", {"question": ""}, "string_too_short"),
        ("hybrid_search", {"query": "   "}, "query must not be blank"),
        ("get_chunk", {"uid": "   "}, "uid must not be blank"),
        ("get_chunk", {"uid": "x" * (MAX_UID_CHARS + 1)}, "at most 128 characters"),
        (
            "get_section_neighborhood",
            {"uid": "ITA_2025:SEC:10", "hops": 0},
            "greater than or equal to 1",
        ),
        (
            "get_section_neighborhood",
            {"uid": "ITA_2025:SEC:10", "hops": 3},
            "less than or equal to 2",
        ),
        (
            "get_section_neighborhood",
            {"uid": "ITA_2025:SEC:10", "include": ["bogus"]},
            "Input should be",
        ),
        (
            "resolve_mapping",
            {"section": "  ", "from_act": "ITA_2025", "to_act": "ITA_1961"},
            "section must not be blank",
        ),
        (
            "resolve_mapping",
            {"section": "10", "from_act": "  ", "to_act": "ITA_1961"},
            "from_act must not be blank",
        ),
        (
            "resolve_mapping",
            {"section": "10", "from_act": "ITA_2025", "to_act": "  "},
            "to_act must not be blank",
        ),
        ("get_session", {"session_id": "bad id"}, "session_id must match"),
        ("reset_session", {"session_id": ""}, "string_too_short"),
    ],
)
async def test_tool_argument_validation(
    serving_kb: Any, name: str, arguments: dict[str, Any], fragment: str
) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        with pytest.raises(ToolError) as excinfo:
            await server.call_tool(name, arguments)
        assert fragment in str(excinfo.value)
    finally:
        await virtual_ca.close()


async def test_resolve_mapping_split_merged_new_and_parity(serving_kb: Any) -> None:
    storage, settings = serving_kb
    server, virtual_ca = _server(serving_kb)
    try:
        split = (
            await server.call_tool(
                "resolve_mapping",
                {"section": "20", "from_act": "ITA_2025", "to_act": "ITA_1961"},
            )
        ).structured_content
        assert split["found"] is True
        assert split["status"] == "split"
        assert split["mapping_statuses"] == ["split"]
        assert split["section"] == "20"
        assert split["from_act"] == "ITA_2025"
        assert split["to_act"] == "ITA_1961"
        assert split["source_uid"] == "ITA_2025:SEC:20"
        assert split["source_has_full_text"] is True
        assert [
            (
                mapping["new_uid"],
                mapping["old_uid"],
                mapping["mapping_type"],
                mapping["raw_reference"],
                mapping["has_full_text"],
            )
            for mapping in split["mappings"]
        ] == [
            ("ITA_2025:SEC:20", "ITA_1961:SEC:20", "split", "20", False),
            ("ITA_2025:SEC:20", "ITA_1961:SEC:21", "split", "21", False),
        ]
        assert all("remarks" in mapping for mapping in split["mappings"])
        blocks = {block["uid"]: block for block in split["blocks"]}
        assert set(blocks) == {
            "ITA_2025:SEC:20",
            "ITA_2025:SUB:20-1",
            "ITA_2025:SUB:20-2",
            "ITA_2025:SUB:20-3",
            "ITA_1961:SEC:20",
            "ITA_1961:SEC:21",
        }
        assert blocks["ITA_2025:SEC:20"]["has_full_text"] is True
        assert blocks["ITA_2025:SEC:20"]["stub"] is False
        assert blocks["ITA_2025:SEC:20"]["content_truncated"] is False
        for old_uid in ("ITA_1961:SEC:20", "ITA_1961:SEC:21"):
            assert blocks[old_uid]["stub"] is True
            assert blocks[old_uid]["has_full_text"] is False

        # Payload parity with the internal ServingTools resolve_mapping result.
        engine = RetrievalEngine(storage, settings, embeddings=make_lexical_embeddings(settings))
        internal = ServingTools(engine, settings)
        result = await internal.execute(
            "resolve_mapping",
            {"section": "20", "from_act": "ITA_2025", "to_act": "ITA_1961"},
        )
        assert result.payload is not None
        assert split["mappings"] == result.payload["mappings"]
        assert split["status"] == result.payload["status"]
        assert [block["uid"] for block in split["blocks"]] == [
            block["uid"] for block in result.payload["blocks"]
        ]
        for mcp_entry, internal_entry in zip(
            split["blocks"], result.payload["blocks"], strict=True
        ):
            assert mcp_entry["uid"] == internal_entry["uid"]
            assert "content_truncated" in mcp_entry
            assert "content_truncated" not in internal_entry

        merged = (
            await server.call_tool(
                "resolve_mapping",
                {"section": "44", "from_act": "ITA_1961", "to_act": "ITA_2025"},
            )
        ).structured_content
        assert merged["found"] is True
        assert merged["status"] == "merged"
        assert merged["source_uid"] == "ITA_1961:SEC:44"
        assert merged["source_has_full_text"] is False
        assert [
            (
                mapping["new_uid"],
                mapping["old_uid"],
                mapping["mapping_type"],
                mapping["has_full_text"],
            )
            for mapping in merged["mappings"]
        ] == [
            ("ITA_2025:SEC:25", "ITA_1961:SEC:44", "merged", True),
            ("ITA_2025:SEC:26", "ITA_1961:SEC:44", "merged", True),
        ]

        new_mapping = (
            await server.call_tool(
                "resolve_mapping",
                {"section": "30", "from_act": "ITA_2025", "to_act": "ITA_1961"},
            )
        ).structured_content
        assert new_mapping["found"] is True
        assert new_mapping["status"] == "new"
        assert new_mapping["mappings"] == []
        assert [block["uid"] for block in new_mapping["blocks"]] == [
            "ITA_2025:SEC:30",
            "ITA_2025:SUB:30-1",
            "ITA_2025:SUB:30-2",
        ]

        # Child/subsection references resolve via their base section.
        subsection = (
            await server.call_tool(
                "resolve_mapping",
                {"section": "20(1)", "from_act": "ITA_2025", "to_act": "ITA_1961"},
            )
        ).structured_content
        assert subsection["found"] is True
        assert subsection["status"] == "split"
        assert subsection["source_uid"] == "ITA_2025:SEC:20"

        # Valid lookup for a section absent from the KB returns found=false (no ToolError).
        absent = (
            await server.call_tool(
                "resolve_mapping",
                {"section": "202", "from_act": "ITA_1961", "to_act": "ITA_2025"},
            )
        ).structured_content
        assert absent["found"] is False
        assert absent["source_uid"] == "ITA_1961:SEC:202"
        assert absent["mappings"] == []
        assert absent["blocks"] == []
        assert "error" not in absent

        with pytest.raises(ToolError, match="mapping direction must be between current and prior"):
            await server.call_tool(
                "resolve_mapping",
                {"section": "10", "from_act": "ITA_2025", "to_act": "ITA_2025"},
            )
    finally:
        await virtual_ca.close()


async def test_get_chunk_hydrates_proviso_and_missing(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        payload = (
            await server.call_tool("get_chunk", {"uid": "ITA_2025:PROV:15-1"})
        ).structured_content
        assert payload["uid"] == "ITA_2025:PROV:15-1"
        hydrated = payload["hydrated_uids"]
        assert "ITA_2025:SEC:15" in hydrated
        assert "ITA_2025:PROV:15-1" in hydrated
        assert "ITA_2025:PROV:15-2" in hydrated
        assert hydrated == [block["uid"] for block in payload["blocks"]]
        block = next(entry for entry in payload["blocks"] if entry["uid"] == "ITA_2025:PROV:15-1")
        assert block["entity_type"] == "proviso"
        assert block["has_full_text"] is True
        assert block["stub"] is False
        assert block["content_truncated"] is False
        assert block["track"] == "statutory"
        assert block["pack_id"] is None
        assert block["anchors"] == []

        with pytest.raises(ToolError, match="chunk not found: NOPE"):
            await server.call_tool("get_chunk", {"uid": "NOPE"})
    finally:
        await virtual_ca.close()


async def test_section_neighborhood_relations_categories_and_supplements(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        payload = (
            await server.call_tool(
                "get_section_neighborhood",
                {"uid": "ITA_2025:SEC:10", "include": ["provisos", "notes"]},
            )
        ).structured_content
        assert payload["uid"] == "ITA_2025:SEC:10"
        assert payload["hops"] == 1
        uids = [block["uid"] for block in payload["blocks"]]
        assert "ITA_2025:SEC:10" in uids
        assert any(uid.startswith("ITA_2025:PROV:10-") for uid in uids)
        assert "ITA_2025:MEM:SEC-10-summary" in uids
        assert all(isinstance(block["relations"], list) for block in payload["blocks"])
        assert not any(block["track"] != "statutory" for block in payload["blocks"])
        note = next(
            block for block in payload["blocks"] if block["uid"] == "ITA_2025:MEM:SEC-10-summary"
        )
        assert any(relation.get("relation") == "summarizes" for relation in note["relations"])
        assert all("content_truncated" in block for block in payload["blocks"])

        supplements = (
            await server.call_tool(
                "get_section_neighborhood",
                {"uid": "ITA_2025:SEC:19", "include": ["supplements"]},
            )
        ).structured_content
        pack_blocks = [block for block in supplements["blocks"] if block["track"] == "mandatory"]
        assert pack_blocks
        assert all(block["pack_id"] == "HRA_EXEMPTION" for block in pack_blocks)
        assert all(
            any(relation.get("relation") == "supplements" for relation in block["relations"])
            for block in pack_blocks
        )
        assert any(block["unit_kind"] == "fact" and block["fact_key"] for block in pack_blocks)
        assert any(block["unit_kind"] == "text" for block in pack_blocks)
        assert all(isinstance(block["anchors"], list) for block in pack_blocks)

        with pytest.raises(ToolError, match="no chunk or node found for NOPE"):
            await server.call_tool("get_section_neighborhood", {"uid": "NOPE"})
    finally:
        await virtual_ca.close()


async def test_hybrid_search_filters_pack_fields_and_errors(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        payload = (
            await server.call_tool(
                "hybrid_search",
                {"query": "deduction", "top_k": 5, "filters": {"entity_type": "section"}},
            )
        ).structured_content
        assert payload["query"] == "deduction"
        assert payload["filters"] == {"entity_type": "section"}
        assert payload["embedding_degraded"] is False
        results = payload["results"]
        assert 0 < len(results) <= 5
        assert all(result["entity_type"] == "section" for result in results)
        assert all(isinstance(result["score"], (int, float)) for result in results)
        assert all(result["content_truncated"] is False for result in results)
        assert "relations" not in results[0]
        assert "hydrated_uids" not in payload

        pack_payload = (
            await server.call_tool(
                "hybrid_search",
                {
                    "query": "house rent allowance",
                    "top_k": 10,
                    "filters": {"track": "mandatory", "pack_id": "HRA_EXEMPTION"},
                },
            )
        ).structured_content
        assert pack_payload["filters"] == {"track": "mandatory", "pack_id": "HRA_EXEMPTION"}
        assert pack_payload["results"]
        assert all(
            result["track"] == "mandatory"
            and result["pack_id"] == "HRA_EXEMPTION"
            and result["entity_type"] == "info_unit"
            for result in pack_payload["results"]
        )
        assert all(
            isinstance(result["unit_kind"], str) and result["unit_kind"]
            for result in pack_payload["results"]
        )

        statute = (
            await server.call_tool(
                "hybrid_search",
                {
                    "query": "deduction",
                    "top_k": 3,
                    "filters": {"statute_code": "ITA_2025", "entity_type": "section"},
                },
            )
        ).structured_content
        assert statute["results"]
        assert all(result["statute_code"] == "ITA_2025" for result in statute["results"])

        for bad_filters in (
            {"bogus": "x"},
            {"entity_type": "bogus"},
            {"track": "other"},
        ):
            with pytest.raises(ToolError) as excinfo:
                await server.call_tool(
                    "hybrid_search", {"query": "deduction", "filters": bad_filters}
                )
            assert FILTERS_ERROR_MESSAGE in str(excinfo.value)
    finally:
        await virtual_ca.close()


async def test_hybrid_search_embedding_degraded(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(
        settings, storage, embeddings=make_lexical_embeddings(settings, fail=True)
    )
    server = create_mcp_server(virtual_ca, settings=settings)
    try:
        payload = (
            await server.call_tool("hybrid_search", {"query": "deduction"})
        ).structured_content
        assert payload["embedding_degraded"] is True
        assert payload["results"]
    finally:
        await virtual_ca.close()


async def test_query_context_blocks_trace_and_read_only_session(serving_kb: Any) -> None:
    calls: list[dict[str, Any]] = []
    server, virtual_ca = _server(serving_kb, calls=calls)
    try:
        payload = (
            await server.call_tool(
                "query_context", {"question": "deduction under section 15", "top_k": 5}
            )
        ).structured_content
        assert payload["question"] == "deduction under section 15"
        assert "trace" not in payload
        blocks = payload["blocks"]
        assert blocks
        expected_keys = {
            "uid",
            "statute_code",
            "entity_type",
            "title",
            "section_number",
            "authority_tier",
            "has_full_text",
            "stub",
            "mapping_type",
            "mapping_remarks",
            "context_header",
            "content",
            "track",
            "pack_id",
            "revision",
            "issuer",
            "unit_kind",
            "fact_key",
            "anchors",
            "content_truncated",
        }
        assert expected_keys <= set(blocks[0])
        assert all("content_truncated" in block for block in blocks)
        assert all(isinstance(block["authority_tier"], str) for block in blocks)

        traced = (
            await server.call_tool(
                "query_context",
                {"question": "deduction under section 15", "include_trace": True},
            )
        ).structured_content
        trace = traced["trace"]
        assert isinstance(trace, dict)
        assert "final_uids" in trace
        assert "ranked_uids" in trace
        assert REASONING not in json.dumps(traced)

        created = (await server.call_tool("create_session", {})).structured_content
        session_id = created["session_id"]
        before = (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content["session"]
        await server.call_tool(
            "query_context",
            {"question": "deduction under section 15", "session_id": session_id},
        )
        after = (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content["session"]
        assert after == before
        await server.call_tool(
            "query_context", {"question": "deduction", "session_id": "never-created"}
        )
        unknown = (
            await server.call_tool("get_session", {"session_id": "never-created"})
        ).structured_content
        assert unknown["found"] is False

        pack_payload = (
            await server.call_tool(
                "query_context", {"question": "house rent allowance exemption", "top_k": 5}
            )
        ).structured_content
        pack_blocks = [block for block in pack_payload["blocks"] if block["track"] == "mandatory"]
        assert pack_blocks
        assert all(block["pack_id"] == "HRA_EXEMPTION" for block in pack_blocks)
        for block in pack_blocks:
            assert {"revision", "issuer", "unit_kind", "fact_key", "anchors"} <= set(block)
        assert calls == []
    finally:
        await virtual_ca.close()


async def test_query_context_and_chunk_resource_truncation(tmp_path: Path) -> None:
    storage, settings = await build_mcp_kb(tmp_path, name="mcp_long", with_pack=False)
    long_text = "Zebra quokka " + ("long provision text " * 150)
    chunk = make_chunk(
        "ITA_2025:SEC:999",
        markdown_content=long_text,
        title="Long provision",
        metadata=ChunkMetadata(context_header="Section 999"),
    )
    storage.fts.index_chunks([chunk])
    vector = lexical_vector(
        f"{chunk.metadata.context_header}\n{chunk.title}\n{chunk.statute_code}\n"
        f"{chunk.markdown_content}",
        settings.embedding_dim,
    )
    storage.vector.upsert([chunk], [vector])
    virtual_ca = make_vca(settings, storage)
    server = create_mcp_server(virtual_ca, settings=settings)
    try:
        payload = (
            await server.call_tool(
                "query_context", {"question": "zebra quokka long provision", "top_k": 3}
            )
        ).structured_content
        long_block = next(
            block for block in payload["blocks"] if block["uid"] == "ITA_2025:SEC:999"
        )
        assert long_block["content_truncated"] is True
        assert len(long_block["content"]) <= BLOCK_CONTENT_CHARS
        assert long_block["content"].endswith("...")

        chunk_payload = (
            await server.call_tool("get_chunk", {"uid": "ITA_2025:SEC:999"})
        ).structured_content
        tool_block = next(
            block for block in chunk_payload["blocks"] if block["uid"] == "ITA_2025:SEC:999"
        )
        assert tool_block["content_truncated"] is True
        assert len(tool_block["content"]) <= BLOCK_CONTENT_CHARS

        resource = (await server.read_resource("virtualca://chunks/ITA_2025:SEC:999"))[0]
        data = json.loads(resource.content)
        resource_block = next(
            block for block in data["blocks"] if block["uid"] == "ITA_2025:SEC:999"
        )
        assert resource_block["content_truncated"] is False
        assert resource_block["content"] == long_text
    finally:
        await virtual_ca.close()
        storage.close()


async def test_ask_compact_shape_budget_and_no_reasoning(serving_kb: Any) -> None:
    storage, settings = serving_kb
    calls: list[dict[str, Any]] = []
    virtual_ca = make_vca(settings, storage, calls=calls)
    server = create_mcp_server(virtual_ca, settings=settings)
    try:
        payload = (
            await server.call_tool(
                "ask", {"question": "What deduction is allowed under section 15?"}
            )
        ).structured_content
        assert set(payload) == {
            "answer",
            "session_id",
            "citations",
            "sources",
            "verification",
            "warnings",
            "llm_calls",
            "model",
            "usage",
            "session_updated",
            "stm_delta",
        }
        assert payload["answer"] == GOOD_ANSWER
        assert payload["citations"] == ["ITA_2025:SEC:15"]
        assert [source["uid"] for source in payload["sources"]] == ["ITA_2025:SEC:15"]
        source = payload["sources"][0]
        assert source["has_full_text"] is True
        assert source["stub"] is False
        assert source["effective_date"] == "2026-04-01"
        assert source["track"] == "statutory"
        assert "content" not in source
        assert payload["verification"]["passed"] is True
        assert payload["verification"]["hard_failures"] == []
        assert payload["warnings"] == []
        assert payload["session_id"] is None
        assert payload["session_updated"] is False
        assert payload["llm_calls"] == 2
        assert payload["model"] == settings.llm_model
        assert payload["usage"] == {
            "prompt_tokens": 40,
            "completion_tokens": 20,
            "cached_tokens": 0,
            "total_tokens": 60,
            "llm_calls": 2,
            "hot_path_llm_calls": 1,
            "updater_llm_calls": 1,
        }
        assert "trace" not in payload
        assert "blocks" not in payload
        serialized = json.dumps(payload)
        assert REASONING not in serialized
        assert "reasoning_content" not in serialized.lower()

        default_effort = settings.thinking_reasoning_effort(DEFAULT_THINKING_LEVEL)
        assert len(calls) == 2
        assert identify_serving_prompt(calls[0]) == "serving_agent_system_v1"
        assert "reasoning_budget_tokens" not in calls[0]
        assert calls[0]["reasoning_effort"] == default_effort
        assert calls[0]["max_tokens"] == settings.llm_max_output_tokens
        assert identify_serving_prompt(calls[1]) == "session_updater_v1"
        assert "reasoning_budget_tokens" not in calls[1]

        calls.clear()
        traced = (
            await server.call_tool(
                "ask",
                {
                    "question": "What deduction is allowed under section 15?",
                    "thinking_level": "high",
                    "include_trace": True,
                },
            )
        ).structured_content
        assert isinstance(traced["trace"], dict)
        high_effort = settings.thinking_reasoning_effort("high")
        assert traced["trace"]["thinking_level"] == "high"
        assert "thinking_budget_tokens" not in traced["trace"]
        assert traced["trace"]["reasoning_effort"] == high_effort
        assert traced["trace"]["usage"]["total_tokens"] == 60
        traced_text = json.dumps(traced)
        assert REASONING not in traced_text
        assert "reasoning_content" not in traced_text.lower()
        assert identify_serving_prompt(calls[0]) == "serving_agent_system_v1"
        assert "reasoning_budget_tokens" not in calls[0]
        assert calls[0]["reasoning_effort"] == high_effort
        assert calls[0]["max_tokens"] == settings.llm_max_output_tokens
        assert identify_serving_prompt(calls[1]) == "session_updater_v1"
        assert "reasoning_budget_tokens" not in calls[1]

        calls.clear()
        defaulted = (
            await server.call_tool(
                "ask",
                {
                    "question": "What deduction is allowed under section 15?",
                    "thinking_level": None,
                },
            )
        ).structured_content
        assert defaulted["answer"] == GOOD_ANSWER
        assert "reasoning_budget_tokens" not in calls[0]
        assert calls[0]["reasoning_effort"] == default_effort

        calls.clear()
        custom = (
            await server.call_tool(
                "ask",
                {
                    "question": "What deduction is allowed under section 15?",
                    "max_tool_calls": 0,
                    "include_trace": True,
                },
            )
        ).structured_content
        assert custom["trace"]["max_tool_calls"] == 0
        serving = next(
            payload
            for payload in calls
            if identify_serving_prompt(payload) == "serving_agent_system_v1"
        )
        assert "at most 0 tool calls" in serving["messages"][0]["content"]
        assert "tools" not in serving
    finally:
        await virtual_ca.close()


async def test_ask_session_persistence_and_ephemeral(serving_kb: Any) -> None:
    storage, settings = serving_kb
    calls: list[dict[str, Any]] = []
    virtual_ca = make_vca(settings, storage, calls=calls)
    server = create_mcp_server(virtual_ca, settings=settings)
    try:
        created = (await server.call_tool("create_session", {})).structured_content
        session_id = created["session_id"]
        assert created["session"]["session_id"] == session_id
        assert created["session"]["turns"] == []

        question = "What deduction is allowed under section 15?"
        first = (
            await server.call_tool("ask", {"question": question, "session_id": session_id})
        ).structured_content
        assert first["session_id"] == session_id
        assert first["session_updated"] is True
        assert first["stm_delta"]["working_memory"]["active_section"] == "ITA_2025:SEC:15"
        stored = (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content
        assert stored["found"] is True
        assert stored["session"]["session_id"] == session_id
        assert len(stored["session"]["turns"]) >= 2

        second = (
            await server.call_tool("ask", {"question": question, "session_id": session_id})
        ).structured_content
        assert second["session_id"] == session_id
        stored2 = (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content["session"]
        assert len(stored2["turns"]) > len(stored["session"]["turns"])
        updater_calls = [
            payload for payload in calls if identify_serving_prompt(payload) == "session_updater_v1"
        ]
        assert len(updater_calls) == 2

        ephemeral = (await server.call_tool("ask", {"question": question})).structured_content
        assert ephemeral["session_id"] is None
        assert ephemeral["session_updated"] is False
        after = (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content["session"]
        assert len(after["turns"]) == len(stored2["turns"])

        reset = (
            await server.call_tool("reset_session", {"session_id": session_id})
        ).structured_content
        assert reset == {"session_id": session_id, "deleted": True}
        assert (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content == {"session_id": session_id, "found": False, "session": None}
        assert (
            await server.call_tool("reset_session", {"session_id": session_id})
        ).structured_content == {"session_id": session_id, "deleted": False}
    finally:
        await virtual_ca.close()


async def test_ask_llm_disabled_and_gateway_error(serving_kb: Any) -> None:
    storage, _base_settings = serving_kb
    disabled = make_settings(llm_enabled=False)
    virtual_ca = make_vca(disabled, storage, llm_enabled=False)
    server = create_mcp_server(virtual_ca, settings=disabled)
    try:
        with pytest.raises(ToolError) as excinfo:
            await server.call_tool(
                "ask", {"question": "What deduction is allowed under section 15?"}
            )
        assert LLM_DISABLED_MESSAGE in str(excinfo.value)
        assert "LLM_ENABLED=false" in str(excinfo.value)
        retrieval = (
            await server.call_tool("query_context", {"question": "deduction under section 15"})
        ).structured_content
        assert retrieval["blocks"]
    finally:
        await virtual_ca.close()

    fail_settings = make_settings(llm_max_retries=0)

    def failing_handler(payload: dict[str, Any], prompt: str, data: dict[str, Any]) -> Any:
        return httpx.Response(500, json={"error": {"message": "upstream secret detail sk-abc123"}})

    failing_ca = VirtualCA(
        fail_settings,
        storage=storage,
        llm=make_serving_llm(fail_settings, failing_handler),
        embeddings=make_lexical_embeddings(fail_settings),
    )
    failing_server = create_mcp_server(failing_ca, settings=fail_settings)
    try:
        with pytest.raises(ToolError) as excinfo:
            await failing_server.call_tool(
                "ask", {"question": "What deduction is allowed under section 15?"}
            )
        message = str(excinfo.value)
        assert "LLM request failed" in message
        assert "sk-abc123" not in message
        assert "upstream secret detail" not in message
    finally:
        await failing_ca.close()


async def test_session_lifecycle_and_busy_lock(
    serving_kb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    server = create_mcp_server(virtual_ca, settings=settings)
    first_task: asyncio.Task[Any] | None = None
    release = asyncio.Event()
    try:
        created = (await server.call_tool("create_session", {})).structured_content
        session_id = created["session_id"]
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", session_id)
        assert created["session"]["turns"] == []
        got = (await server.call_tool("get_session", {"session_id": session_id})).structured_content
        assert got["found"] is True
        assert got["session"]["session_id"] == session_id
        assert (
            await server.call_tool("reset_session", {"session_id": session_id})
        ).structured_content == {"session_id": session_id, "deleted": True}
        assert (
            await server.call_tool("get_session", {"session_id": session_id})
        ).structured_content["found"] is False
        assert (
            await server.call_tool("reset_session", {"session_id": session_id})
        ).structured_content == {"session_id": session_id, "deleted": False}

        busy_session = (await server.call_tool("create_session", {})).structured_content[
            "session_id"
        ]
        other_session = (await server.call_tool("create_session", {})).structured_content[
            "session_id"
        ]
        entered = asyncio.Event()
        original_ask = virtual_ca.ask

        async def gated_ask(
            question: str,
            *,
            top_k: int | None = None,
            statute_code: str | None = None,
            session_id: str | None = None,
            thinking_level: str | None = None,
            max_tool_calls: int | None = None,
        ) -> Any:
            if session_id == busy_session and not entered.is_set():
                entered.set()
                await release.wait()
            return await original_ask(
                question,
                top_k=top_k,
                statute_code=statute_code,
                session_id=session_id,
                thinking_level=thinking_level,  # type: ignore[arg-type]
                max_tool_calls=max_tool_calls,
            )

        monkeypatch.setattr(virtual_ca, "ask", gated_ask)
        question = "What deduction is allowed under section 15?"
        first_task = asyncio.create_task(
            server.call_tool("ask", {"question": question, "session_id": busy_session})
        )
        await asyncio.wait_for(entered.wait(), timeout=5)

        with pytest.raises(ToolError) as excinfo:
            await server.call_tool("ask", {"question": question, "session_id": busy_session})
        assert SESSION_BUSY_MESSAGE in str(excinfo.value)
        with pytest.raises(ToolError) as excinfo:
            await server.call_tool("reset_session", {"session_id": busy_session})
        assert SESSION_BUSY_MESSAGE in str(excinfo.value)

        other = (
            await server.call_tool("ask", {"question": question, "session_id": other_session})
        ).structured_content
        assert other["session_id"] == other_session

        release.set()
        first = await asyncio.wait_for(first_task, timeout=5)
        assert first.structured_content["session_id"] == busy_session
        first_task = None
        assert server.__dict__["session_locks"] == {}
        assert (
            await server.call_tool("reset_session", {"session_id": busy_session})
        ).structured_content["deleted"] is True
    finally:
        release.set()
        if first_task is not None:
            first_task.cancel()
        await virtual_ca.close()


async def test_get_stats_shape_packs_and_no_secrets(serving_kb: Any) -> None:
    storage, _settings = serving_kb
    secret_settings = make_settings(
        llm_api_key="sk-super-secret-key", embedding_api_key="sk-embed-secret"
    )
    virtual_ca = make_vca(secret_settings, storage)
    server = create_mcp_server(virtual_ca, settings=secret_settings)
    try:
        payload = (await server.call_tool("get_stats", {})).structured_content
        assert payload["version"] == __version__
        assert payload["llm_enabled"] is True
        assert payload["llm_model"] == secret_settings.llm_model
        assert payload["transport"] == {
            "type": "streamable-http",
            "path": "/mcp",
            "stateless": True,
            "json_response": True,
        }
        assert payload["stats"] == virtual_ca.stats()
        assert [pack["pack_id"] for pack in payload["packs"]] == ["HRA_EXEMPTION"]
        pack = payload["packs"][0]
        assert set(pack) == {
            "pack_id",
            "track",
            "title",
            "revision",
            "issuer",
            "unit_count",
            "fact_count",
            "anchor_count",
            "learned_at",
        }
        assert pack["track"] == "mandatory"
        assert pack["unit_count"] > 0
        assert pack["fact_count"] > 0
        assert pack["anchor_count"] == 4
        limits = payload["limits"]
        assert limits["block_content_chars"] == BLOCK_CONTENT_CHARS
        assert limits["top_k_max"] == MAX_TOP_K
        assert limits["message_chars"] == MAX_MESSAGE_CHARS
        assert limits["thinking_levels"] == secret_settings.thinking_level_options()
        assert limits["default_thinking_level"] == secret_settings.llm_thinking_level
        assert limits["default_max_tool_calls"] == secret_settings.serving_max_tool_calls
        text = json.dumps(payload)
        assert "sk-super-secret-key" not in text
        assert "sk-embed-secret" not in text
        assert REASONING not in text
        assert "reasoning_content" not in text
    finally:
        await virtual_ca.close()


async def test_mcp_block_truncation_and_usage_payload(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    try:
        blocks = virtual_ca.get_chunk("ITA_2025:SEC:10")
        assert blocks
        block = blocks[0]
        assert len(block.markdown_content) > 20
        capped = mcp_block(block, max_content=20)
        assert capped["content_truncated"] is True
        assert len(capped["content"]) == 20
        full = mcp_block(block, max_content=None)
        assert full["content_truncated"] is False
        assert full["content"] == block.markdown_content
        default = mcp_block(block)
        assert default["content_truncated"] is False
        assert default["effective_date"] == "2026-04-01"
        assert {
            "track",
            "pack_id",
            "revision",
            "issuer",
            "unit_kind",
            "fact_key",
            "anchors",
        } <= set(default)
    finally:
        await virtual_ca.close()

    zeros = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "total_tokens": 0,
        "llm_calls": 0,
        "hot_path_llm_calls": 0,
        "updater_llm_calls": 0,
    }
    assert usage_payload({}) == zeros
    assert usage_payload({"usage": "bad"}) == zeros
    assert usage_payload(
        {
            "usage": {
                "prompt_tokens": 3,
                "completion_tokens": 2,
                "total_tokens": 5,
                "llm_calls": 1,
                "hot_path_llm_calls": 1,
                "updater_llm_calls": 0,
                "cached_tokens": 0,
                "bogus": 99,
            }
        }
    ) == {
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "cached_tokens": 0,
        "total_tokens": 5,
        "llm_calls": 1,
        "hot_path_llm_calls": 1,
        "updater_llm_calls": 0,
    }
    assert usage_payload({"usage": {"prompt_tokens": True, "llm_calls": 2}}) == {
        **zeros,
        "llm_calls": 2,
    }
    assert default_handler({}, "serving_agent_system_v1", {}) == GOOD_ANSWER
