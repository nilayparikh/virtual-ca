"""MCP resource and prompt tests: listing, payloads, safety and error paths."""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError

from tests.unit.mcp.helpers import REASONING, build_mcp_kb, make_settings, make_vca
from tests.unit.serving.helpers import lexical_vector, make_chunk
from virtual_ca import __version__
from virtual_ca.config import DEFAULT_THINKING_LEVEL
from virtual_ca.mcp import BLOCK_CONTENT_CHARS
from virtual_ca.mcp.prompts import GUIDE_MARKDOWN, PROMPT_NAMES, SERVER_INSTRUCTIONS
from virtual_ca.mcp.resources import RESOURCE_TEMPLATES, RESOURCE_URIS
from virtual_ca.mcp.server import create_mcp_server
from virtual_ca.mcp.tools import TOOL_NAMES
from virtual_ca.models import ChunkMetadata
from virtual_ca.serving.validation import MAX_MESSAGE_CHARS, MAX_TOP_K


def _server(serving_kb: Any, **kwargs: Any) -> tuple[Any, Any]:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage, **kwargs)
    return create_mcp_server(virtual_ca, settings=settings), virtual_ca


async def _read(server: Any, uri: str) -> tuple[str, Any]:
    contents = list(await server.read_resource(uri))
    assert len(contents) == 1
    item = contents[0]
    return item.mime_type, item.content


async def test_resource_listing_and_templates(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        resources = await server.list_resources()
        assert [str(resource.uri) for resource in resources] == list(RESOURCE_URIS)
        by_uri = {str(resource.uri): resource for resource in resources}
        assert by_uri["virtualca://guide"].mime_type == "text/markdown"
        assert by_uri["virtualca://capabilities"].mime_type == "application/json"
        for uri in RESOURCE_URIS[1:]:
            assert by_uri[uri].mime_type == "application/json"
        assert all(resource.name for resource in resources)
        assert all(resource.description for resource in resources)

        templates = await server.list_resource_templates()
        assert [template.uri_template for template in templates] == list(RESOURCE_TEMPLATES)
        by_template = {template.uri_template: template for template in templates}
        for template in RESOURCE_TEMPLATES:
            assert by_template[template].mime_type == "application/json"
            assert by_template[template].name
    finally:
        await virtual_ca.close()


async def test_guide_resource_content_and_safety(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        mime, content = await _read(server, "virtualca://guide")
        assert mime == "text/markdown"
        assert content == GUIDE_MARKDOWN
        assert SERVER_INSTRUCTIONS.strip() in content
        for tool_name in TOOL_NAMES:
            assert f"`{tool_name}`" in content
        for uri in ("virtualca://guide", "virtualca://capabilities", "virtualca://stats"):
            assert uri in content
        for template in RESOURCE_TEMPLATES:
            assert template in content
        for prompt in PROMPT_NAMES:
            assert f"`{prompt}(" in content
        assert str(BLOCK_CONTENT_CHARS) in content
        assert "Serving-only" in content
        assert "not legal or tax advice" in content
        assert "reasoning_content" not in content
        assert REASONING not in content
        assert "sk-" not in content
    finally:
        await virtual_ca.close()


async def test_capabilities_resource(serving_kb: Any) -> None:
    storage, settings = serving_kb
    custom = make_vca(settings, storage)
    server = create_mcp_server(custom, settings=settings)
    try:
        mime, content = await _read(server, "virtualca://capabilities")
        assert mime == "application/json"
        payload = json.loads(content)
        assert payload["name"] == "virtual-ca"
        assert payload["version"] == __version__
        assert payload["llm_enabled"] is True
        assert payload["llm_model"] == settings.llm_model
        assert payload["transport"] == {
            "type": "streamable-http",
            "path": "/mcp",
            "stateless": True,
            "json_response": True,
        }
        assert payload["tools"] == list(TOOL_NAMES)
        assert payload["resources"] == [*RESOURCE_URIS, *RESOURCE_TEMPLATES]
        assert payload["prompts"] == list(PROMPT_NAMES)
        assert payload["defaults"] == {
            "top_k": settings.default_query_top_k,
            "thinking_level": DEFAULT_THINKING_LEVEL,
            "max_tool_calls": settings.serving_max_tool_calls,
        }
        limits = payload["limits"]
        assert limits["block_content_chars"] == BLOCK_CONTENT_CHARS
        assert limits["message_chars"] == MAX_MESSAGE_CHARS
        assert limits["top_k_max"] == MAX_TOP_K
        assert limits["thinking_levels"] == settings.thinking_level_options()
        assert limits["default_thinking_level"] == settings.llm_thinking_level
        assert limits["default_max_tool_calls"] == settings.serving_max_tool_calls
        text = json.dumps(payload)
        assert REASONING not in text
        assert "reasoning_content" not in text
        assert "api_key" not in text.lower()
        assert "your-gateway" not in text
    finally:
        await custom.close()


async def test_capabilities_resource_llm_disabled(serving_kb: Any) -> None:
    storage, _settings = serving_kb
    disabled = make_settings(llm_enabled=False)
    virtual_ca = make_vca(disabled, storage, llm_enabled=False)
    server = create_mcp_server(virtual_ca, settings=disabled)
    try:
        _mime, content = await _read(server, "virtualca://capabilities")
        payload = json.loads(content)
        assert payload["llm_enabled"] is False
        assert payload["llm_model"] == disabled.llm_model
        assert payload["tools"] == list(TOOL_NAMES)
    finally:
        await virtual_ca.close()


async def test_stats_resource_matches_facade(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        mime, content = await _read(server, "virtualca://stats")
        assert mime == "application/json"
        payload = json.loads(content)
        assert payload == virtual_ca.stats()
        assert payload["documents"] == 1
        assert payload["info_packs"] == 1
        assert payload["mandatory_packs"] == 1
    finally:
        await virtual_ca.close()


async def test_documents_resource_omits_sensitive_fields(serving_kb: Any) -> None:
    storage, _settings = serving_kb
    records = storage.registry.list()
    assert records
    record = records[0]
    assert record.sha256
    server, virtual_ca = _server(serving_kb)
    try:
        mime, content = await _read(server, "virtualca://documents")
        assert mime == "application/json"
        payload = json.loads(content)
        assert payload["count"] == len(records) == 1
        assert len(payload["documents"]) == 1
        document = payload["documents"][0]
        assert set(document) == {
            "doc_id",
            "statute_code",
            "filename",
            "effective_date",
            "source_format",
            "ingested_at",
            "learn_run_id",
        }
        assert document["doc_id"] == record.doc_id
        assert document["statute_code"] == record.statute_code
        assert document["filename"] == record.filename
        serialized = json.dumps(payload)
        assert record.sha256 not in serialized
        assert "sha256" not in serialized.lower()
        assert "source_path" not in serialized
        assert "chunk_uids" not in serialized
        assert "node_uids" not in serialized
        assert "metadata" not in serialized
    finally:
        await virtual_ca.close()


async def test_packs_resources_summary_and_detail(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        mime, content = await _read(server, "virtualca://packs")
        assert mime == "application/json"
        payload = json.loads(content)
        assert payload["count"] == 1
        assert len(payload["packs"]) == 1
        summary = payload["packs"][0]
        assert set(summary) == {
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
        assert summary["pack_id"] == "HRA_EXEMPTION"
        assert summary["track"] == "mandatory"
        assert summary["revision"] == "v1"
        assert summary["unit_count"] > 0
        assert summary["fact_count"] > 0
        assert summary["anchor_count"] == 4
        assert "summary" not in summary
        assert "documents" not in summary

        mime, content = await _read(server, "virtualca://packs/HRA_EXEMPTION")
        assert mime == "application/json"
        detail = json.loads(content)
        assert set(detail) == {
            *summary,
            "summary",
            "statute_codes",
            "documents",
            "learn_run_id",
        }
        assert detail["pack_id"] == "HRA_EXEMPTION"
        assert isinstance(detail["summary"], str)
        assert detail["summary"]
        assert isinstance(detail["statute_codes"], list)
        assert detail["statute_codes"]
        assert isinstance(detail["documents"], list)
        assert detail["documents"]
        assert isinstance(detail["learn_run_id"], str)
        assert detail["learn_run_id"]
        for detail_payload in (payload, detail):
            text = json.dumps(detail_payload)
            assert "source_path" not in text
            assert "sha256" not in text.lower()
            assert "chunk_uids" not in text
            assert "node_uids" not in text
            assert "metadata" not in text

        with pytest.raises(ResourceNotFoundError, match="pack not found: NOPE"):
            await server.read_resource("virtualca://packs/NOPE")
        with pytest.raises(ResourceError, match="pack_id must not be blank"):
            await server.read_resource("virtualca://packs/%20")
    finally:
        await virtual_ca.close()


async def test_session_resource_is_read_only_and_errors(serving_kb: Any) -> None:
    server, virtual_ca = _server(serving_kb)
    try:
        with pytest.raises(ResourceNotFoundError, match="session not found: missing-one"):
            await server.read_resource("virtualca://sessions/missing-one")
        with pytest.raises(ResourceError, match="session_id must match"):
            await server.read_resource("virtualca://sessions/bad%20id")

        created = virtual_ca.session("resource-session")
        expected = created.model_dump(mode="json")
        mime, content = await _read(server, "virtualca://sessions/resource-session")
        assert mime == "application/json"
        assert json.loads(content) == expected
        stored = virtual_ca.get_session("resource-session")
        assert stored is not None
        assert stored.model_dump(mode="json") == expected
        assert stored.turns == []
    finally:
        await virtual_ca.close()


async def test_chunk_resource_full_text_and_errors(tmp_path: Any) -> None:
    storage, settings = await build_mcp_kb(tmp_path, name="mcp_res_long", with_pack=False)
    long_text = "Capybara narrative " + ("untruncated statutory text " * 120)
    chunk = make_chunk(
        "ITA_2025:SEC:998",
        markdown_content=long_text,
        title="Long resource provision",
        metadata=ChunkMetadata(context_header="Section 998"),
    )
    storage.fts.index_chunks([chunk])
    storage.vector.upsert(
        [chunk],
        [
            lexical_vector(
                f"{chunk.metadata.context_header}\n{chunk.title}\n{chunk.statute_code}\n"
                f"{chunk.markdown_content}",
                settings.embedding_dim,
            )
        ],
    )
    virtual_ca = make_vca(settings, storage)
    server = create_mcp_server(virtual_ca, settings=settings)
    try:
        mime, content = await _read(server, "virtualca://chunks/ITA_2025:SEC:998")
        assert mime == "application/json"
        payload = json.loads(content)
        assert payload["uid"] == "ITA_2025:SEC:998"
        assert payload["hydrated_uids"] == ["ITA_2025:SEC:998"]
        block = payload["blocks"][0]
        assert block["uid"] == "ITA_2025:SEC:998"
        assert block["content"] == long_text
        assert block["content_truncated"] is False
        assert len(block["content"]) > BLOCK_CONTENT_CHARS
        assert block["track"] == "statutory"
        assert block["pack_id"] is None
        assert block["anchors"] == []

        proviso_mime, proviso_content = await _read(server, "virtualca://chunks/ITA_2025:PROV:15-1")
        assert proviso_mime == "application/json"
        proviso = json.loads(proviso_content)
        assert proviso["uid"] == "ITA_2025:PROV:15-1"
        assert "ITA_2025:SEC:15" in proviso["hydrated_uids"]
        assert proviso["hydrated_uids"] == [block["uid"] for block in proviso["blocks"]]
        assert all(block["content_truncated"] is False for block in proviso["blocks"])

        with pytest.raises(ResourceNotFoundError, match="chunk not found: NOPE"):
            await server.read_resource("virtualca://chunks/NOPE")
        with pytest.raises(ResourceError, match="uid must not be blank"):
            await server.read_resource("virtualca://chunks/%20")
        with pytest.raises(ResourceError, match="at most 128 characters"):
            await server.read_resource("virtualca://chunks/" + "x" * 129)
    finally:
        await virtual_ca.close()
        storage.close()


async def test_prompt_listing_and_definitions(serving_kb: Any) -> None:
    calls: list[dict[str, Any]] = []
    server, virtual_ca = _server(serving_kb, calls=calls)
    try:
        prompts = await server.list_prompts()
        assert [prompt.name for prompt in prompts] == list(PROMPT_NAMES)
        by_name = {prompt.name: prompt for prompt in prompts}
        argument_map = {
            name: [(argument.name, argument.required) for argument in (prompt.arguments or [])]
            for name, prompt in by_name.items()
        }
        assert argument_map == {
            "grounded_answer": [("question", True), ("session_id", False)],
            "research_question": [("question", True), ("statute_code", False)],
            "compare_section_mapping": [
                ("section", True),
                ("from_act", False),
                ("to_act", False),
            ],
        }
        assert all(prompt.description for prompt in prompts)
        assert calls == []
    finally:
        await virtual_ca.close()


async def test_get_prompts_defaults_options_and_no_llm(serving_kb: Any) -> None:
    calls: list[dict[str, Any]] = []
    server, virtual_ca = _server(serving_kb, calls=calls)
    try:
        result = await server.get_prompt("grounded_answer", {"question": "What is section 15?"})
        assert result.description
        assert len(result.messages) == 1
        message = result.messages[0]
        assert message.role == "user"
        assert "What is section 15?" in message.content.text
        assert "`ask`" in message.content.text
        assert "Omit session_id" in message.content.text
        assert "has_full_text=false" in message.content.text
        assert "pack_id" in message.content.text
        assert "query_context" in message.content.text

        with_session = await server.get_prompt(
            "grounded_answer", {"question": "What is section 15?", "session_id": "sess-1"}
        )
        with_session_text = with_session.messages[0].content.text
        assert "session_id='sess-1'" in with_session_text
        assert "Omit session_id" not in with_session_text

        research = await server.get_prompt("research_question", {"question": "HRA rules?"})
        research_text = research.messages[0].content.text
        assert "HRA rules?" in research_text
        assert "`query_context`" in research_text
        assert "statute_code=" not in research_text
        assert "virtualca://chunks/{uid}" in research_text

        filtered = await server.get_prompt(
            "research_question", {"question": "HRA rules?", "statute_code": "ITA_2025"}
        )
        assert "statute_code='ITA_2025'" in filtered.messages[0].content.text

        compare = await server.get_prompt("compare_section_mapping", {"section": "80C"})
        compare_text = compare.messages[0].content.text
        assert "Section: 80C" in compare_text
        assert "Direction: ITA_2025 -> ITA_1961" in compare_text
        assert "from_act='ITA_2025'" in compare_text
        assert "to_act='ITA_1961'" in compare_text
        assert "has_full_text=false" in compare_text

        reverse = await server.get_prompt(
            "compare_section_mapping",
            {"section": "80C", "from_act": "ITA_1961", "to_act": "ITA_2025"},
        )
        reverse_text = reverse.messages[0].content.text
        assert "Direction: ITA_1961 -> ITA_2025" in reverse_text
        assert "from_act='ITA_1961'" in reverse_text
        assert "to_act='ITA_2025'" in reverse_text
        assert calls == []
    finally:
        await virtual_ca.close()
