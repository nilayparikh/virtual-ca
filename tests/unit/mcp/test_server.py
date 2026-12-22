"""MCP Streamable HTTP app tests: SDK client round-trip, security and lifecycle."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.transport_security import TransportSecuritySettings

from tests.unit.mcp.helpers import (
    GOOD_ANSWER,
    REASONING,
    build_mcp_kb,
    make_settings,
    make_vca,
)
from virtual_ca import __version__
from virtual_ca.config import DEFAULT_THINKING_EFFORTS, DEFAULT_THINKING_LEVEL
from virtual_ca.mcp import MAX_REQUEST_BODY_BYTES, MCP_PATH
from virtual_ca.mcp.prompts import PROMPT_NAMES, SERVER_INSTRUCTIONS
from virtual_ca.mcp.resources import RESOURCE_TEMPLATES, RESOURCE_URIS
from virtual_ca.mcp.server import (
    McpGuardMiddleware,
    build_transport_security,
    create_mcp_app,
    create_mcp_server,
)
from virtual_ca.mcp.tools import TOOL_NAMES

BASE_URL = "http://127.0.0.1:8001"
INIT_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0.1"},
    },
}
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "MCP-Protocol-Version": "2025-06-18",
}
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}


def _assert_security_headers(response: httpx2.Response) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get(name) == value


@asynccontextmanager
async def _running(app: Any) -> AsyncIterator[httpx2.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx2.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            yield client


@asynccontextmanager
async def _mcp_client(client: httpx2.AsyncClient) -> AsyncIterator[ClientSession]:
    async with streamable_http_client(f"{BASE_URL}{MCP_PATH}", http_client=client) as streams:
        assert len(streams) == 2
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            yield session


def test_build_transport_security_loopback_defaults() -> None:
    settings = make_settings()
    security = build_transport_security(settings, "127.0.0.1")
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts == [
        "127.0.0.1",
        "127.0.0.1:*",
        "localhost",
        "localhost:*",
        "[::1]",
        "[::1]:*",
    ]
    assert security.allowed_origins == [
        "http://127.0.0.1",
        "http://127.0.0.1:*",
        "http://localhost",
        "http://localhost:*",
        "http://[::1]",
        "http://[::1]:*",
    ]
    for host in ("localhost", "::1", "[::1]"):
        loopback = build_transport_security(settings, host)
        assert loopback.enable_dns_rebinding_protection is True
        assert loopback.allowed_hosts == security.allowed_hosts
        assert loopback.allowed_origins == security.allowed_origins


def test_build_transport_security_remote_host_and_allowlists() -> None:
    settings = make_settings(
        mcp_allowed_hosts="kb.internal, kb2.internal:8443",
        mcp_allowed_origins="https://kb.internal, http://kb2.internal:8080",
    )
    security = build_transport_security(settings, "192.168.1.5")
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts is not None
    assert security.allowed_origins is not None
    assert "192.168.1.5" in security.allowed_hosts
    assert "192.168.1.5:*" in security.allowed_hosts
    assert "kb.internal" in security.allowed_hosts
    assert "kb2.internal:8443" in security.allowed_hosts
    assert "http://192.168.1.5" in security.allowed_origins
    assert "http://192.168.1.5:*" in security.allowed_origins
    assert "https://kb.internal" in security.allowed_origins
    assert "http://kb2.internal:8080" in security.allowed_origins

    ipv6 = build_transport_security(make_settings(), "2001:db8::1")
    assert ipv6.allowed_hosts is not None
    assert ipv6.allowed_origins is not None
    assert "[2001:db8::1]" in ipv6.allowed_hosts
    assert "[2001:db8::1]:*" in ipv6.allowed_hosts
    assert "http://[2001:db8::1]" in ipv6.allowed_origins
    assert "http://[2001:db8::1]:*" in ipv6.allowed_origins


def test_build_transport_security_wildcard_binds() -> None:
    for wildcard in ("0.0.0.0", "::", "[::]"):
        disabled = build_transport_security(make_settings(), wildcard)
        assert disabled.enable_dns_rebinding_protection is False

    enabled = build_transport_security(
        make_settings(mcp_allowed_hosts="kb.internal", mcp_allowed_origins="https://kb.internal"),
        "0.0.0.0",
    )
    assert enabled.enable_dns_rebinding_protection is True
    assert enabled.allowed_hosts is not None
    assert enabled.allowed_origins is not None
    assert "kb.internal" in enabled.allowed_hosts
    assert "0.0.0.0" not in enabled.allowed_hosts
    assert "0.0.0.0:*" not in enabled.allowed_hosts
    assert "https://kb.internal" in enabled.allowed_origins
    assert "http://0.0.0.0" not in enabled.allowed_origins


async def test_sdk_client_roundtrip_tools_resources_prompts(serving_kb: Any) -> None:
    storage, settings = serving_kb
    calls: list[dict[str, Any]] = []
    virtual_ca = make_vca(settings, storage, calls=calls)
    app = create_mcp_app(virtual_ca, settings=settings, host="127.0.0.1")
    try:
        async with _running(app) as http_client, _mcp_client(http_client) as session:
            # The helper already performed initialize(); exercise the exposed
            # surface through the SDK client session.
            tools = await session.list_tools()
            assert [tool.name for tool in tools.tools] == list(TOOL_NAMES)
            by_name = {tool.name: tool for tool in tools.tools}
            assert by_name["ask"].annotations.read_only_hint is False
            assert by_name["query_context"].annotations.read_only_hint is True
            assert by_name["reset_session"].annotations.destructive_hint is True
            assert by_name["get_stats"].annotations.read_only_hint is True

            stats_result = await session.call_tool("get_stats", {})
            assert stats_result.is_error is False
            stats = stats_result.structured_content
            assert isinstance(stats, dict)
            assert stats["version"] == __version__
            assert stats["llm_enabled"] is True
            assert stats["llm_model"] == settings.llm_model
            assert stats["transport"] == {
                "type": "streamable-http",
                "path": MCP_PATH,
                "stateless": True,
                "json_response": True,
            }
            assert stats["stats"] == virtual_ca.stats()
            assert stats["packs"][0]["pack_id"] == "HRA_EXEMPTION"
            assert len(stats_result.content) == 1
            assert json.loads(stats_result.content[0].text) == stats

            query_result = await session.call_tool(
                "query_context", {"question": "deduction under section 15", "top_k": 5}
            )
            assert query_result.is_error is False
            query_payload = query_result.structured_content
            assert isinstance(query_payload, dict)
            assert query_payload["blocks"]
            assert all("content_truncated" in block for block in query_payload["blocks"])

            created = await session.call_tool("create_session", {})
            assert created.is_error is False
            session_id = created.structured_content["session_id"]
            ask_result = await session.call_tool(
                "ask",
                {
                    "question": "What deduction is allowed under section 15?",
                    "session_id": session_id,
                },
            )
            assert ask_result.is_error is False
            answer = ask_result.structured_content
            assert isinstance(answer, dict)
            assert answer["answer"] == GOOD_ANSWER
            assert answer["session_id"] == session_id
            assert answer["session_updated"] is True
            assert answer["citations"] == ["ITA_2025:SEC:15"]
            assert answer["verification"]["passed"] is True
            assert "trace" not in answer
            assert "blocks" not in answer
            serialized_answer = json.dumps(answer)
            assert REASONING not in serialized_answer
            assert "reasoning_content" not in serialized_answer.lower()
            assert len(calls) == 2
            assert "reasoning_budget_tokens" not in calls[0]
            assert calls[0]["reasoning_effort"] == DEFAULT_THINKING_EFFORTS[DEFAULT_THINKING_LEVEL]

            fetched = await session.call_tool("get_session", {"session_id": session_id})
            assert fetched.is_error is False
            assert fetched.structured_content["found"] is True
            assert len(fetched.structured_content["session"]["turns"]) >= 2

            bad_chunk = await session.call_tool("get_chunk", {"uid": "NOPE"})
            assert bad_chunk.is_error is True
            assert "chunk not found: NOPE" in bad_chunk.content[0].text
            bad_extra = await session.call_tool("get_stats", {"bogus": 1})
            assert bad_extra.is_error is True
            assert "extra_forbidden" in bad_extra.content[0].text

            resources = await session.list_resources()
            assert [str(resource.uri) for resource in resources.resources] == list(RESOURCE_URIS)
            templates = await session.list_resource_templates()
            assert [template.uri_template for template in templates.resource_templates] == (
                list(RESOURCE_TEMPLATES)
            )
            read_caps = await session.read_resource("virtualca://capabilities")
            assert len(read_caps.contents) == 1
            assert read_caps.contents[0].mime_type == "application/json"
            caps = json.loads(read_caps.contents[0].text)
            assert caps["tools"] == list(TOOL_NAMES)
            assert caps["prompts"] == list(PROMPT_NAMES)
            read_guide = await session.read_resource("virtualca://guide")
            assert read_guide.contents[0].mime_type == "text/markdown"
            assert "Virtual CA MCP guide" in read_guide.contents[0].text
            read_chunk = await session.read_resource("virtualca://chunks/ITA_2025:SEC:15")
            chunk_payload = json.loads(read_chunk.contents[0].text)
            assert chunk_payload["uid"] == "ITA_2025:SEC:15"
            assert chunk_payload["blocks"][0]["content_truncated"] is False

            prompts = await session.list_prompts()
            assert [prompt.name for prompt in prompts.prompts] == list(PROMPT_NAMES)
            prompt = await session.get_prompt(
                "grounded_answer", {"question": "What is section 15?"}
            )
            assert len(prompt.messages) == 1
            assert prompt.messages[0].role == "user"
            assert "What is section 15?" in prompt.messages[0].content.text
            assert "`ask`" in prompt.messages[0].content.text
            assert len(calls) == 2
    finally:
        await virtual_ca.close()


async def test_sdk_client_initialize_metadata(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    app = create_mcp_app(virtual_ca, settings=settings, host="127.0.0.1")
    try:
        async with (
            _running(app) as http_client,
            streamable_http_client(f"{BASE_URL}{MCP_PATH}", http_client=http_client) as streams,
        ):
            assert len(streams) == 2
            async with ClientSession(streams[0], streams[1]) as session:
                init = await session.initialize()
                assert init.server_info.name == "virtual-ca"
                assert init.server_info.title == "Virtual CA"
                assert init.server_info.version == __version__
                assert init.instructions is not None
                assert "Tool workflow:" in init.instructions
                assert init.instructions.strip() == SERVER_INSTRUCTIONS.strip()
                assert init.capabilities.tools is not None
                assert init.capabilities.resources is not None
                assert init.capabilities.prompts is not None
    finally:
        await virtual_ca.close()


async def test_http_index_headers_stateless_and_security(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    app = create_mcp_app(virtual_ca, settings=settings, host="127.0.0.1")
    try:
        async with _running(app) as client:
            index = await client.get("/")
            assert index.status_code == 200
            assert index.json() == {
                "name": "virtual-ca",
                "version": __version__,
                "endpoint": MCP_PATH,
            }
            _assert_security_headers(index)

            missing = await client.get("/nope")
            assert missing.status_code == 404
            _assert_security_headers(missing)

            first = await client.post("/mcp", json=INIT_BODY, headers=MCP_HEADERS)
            assert first.status_code == 200
            assert first.headers["content-type"].startswith("application/json")
            assert "mcp-session-id" not in {name.lower() for name in first.headers}
            _assert_security_headers(first)
            body = first.json()
            assert body["result"]["serverInfo"]["name"] == "virtual-ca"
            assert body["result"]["serverInfo"]["version"] == __version__

            # Stateless: a second initialize works independently and still has no
            # session id, and a loopback Origin header is accepted.
            second = await client.post(
                "/mcp",
                json={**INIT_BODY, "id": 2},
                headers={**MCP_HEADERS, "Origin": "http://127.0.0.1:8001"},
            )
            assert second.status_code == 200
            assert "mcp-session-id" not in {name.lower() for name in second.headers}
            _assert_security_headers(second)

            bad_host = await client.post(
                "/mcp", json=INIT_BODY, headers={**MCP_HEADERS, "Host": "evil.example"}
            )
            assert bad_host.status_code == 421
            _assert_security_headers(bad_host)

            bad_origin = await client.post(
                "/mcp",
                json=INIT_BODY,
                headers={**MCP_HEADERS, "Origin": "http://evil.example"},
            )
            assert bad_origin.status_code == 403
            _assert_security_headers(bad_origin)

            too_large = await client.post(
                "/mcp",
                content=b"x" * (MAX_REQUEST_BODY_BYTES + 10),
                headers=MCP_HEADERS,
            )
            assert too_large.status_code == 413
            _assert_security_headers(too_large)

            preflight = await client.request(
                "OPTIONS",
                "/mcp",
                headers={
                    "Origin": "http://evil.example",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert preflight.status_code == 403
            assert "access-control-allow-origin" not in {name.lower() for name in preflight.headers}
            _assert_security_headers(preflight)
    finally:
        await virtual_ca.close()


async def test_explicit_transport_security_overrides_host(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    custom = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["custom.test"],
        allowed_origins=["http://custom.test"],
    )
    app = create_mcp_app(
        virtual_ca,
        settings=settings,
        host="127.0.0.1",
        transport_security=custom,
    )
    try:
        async with _running(app) as client:
            accepted = await client.post(
                "/mcp", json=INIT_BODY, headers={**MCP_HEADERS, "Host": "custom.test"}
            )
            assert accepted.status_code == 200
            rejected = await client.post(
                "/mcp", json=INIT_BODY, headers={**MCP_HEADERS, "Host": "127.0.0.1"}
            )
            assert rejected.status_code == 421
    finally:
        await virtual_ca.close()


async def test_default_settings_and_app_state(serving_kb: Any) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    server = create_mcp_server(virtual_ca)
    app = create_mcp_app(virtual_ca)
    try:
        assert app.state.virtual_ca is virtual_ca
        assert app.state.mcp_server is not None
        assert app.state.mcp_server is not server
        assert app.state.session_locks is app.state.mcp_server.__dict__["session_locks"]
        assert isinstance(app.state.session_locks, dict)
        stats = (await server.call_tool("get_stats", {})).structured_content
        assert stats["llm_model"] == settings.llm_model
        async with _running(app) as client:
            # create_mcp_app defaults host to settings.mcp_host (loopback).
            accepted = await client.post("/mcp", json=INIT_BODY, headers=MCP_HEADERS)
            assert accepted.status_code == 200
            rejected = await client.post(
                "/mcp", json=INIT_BODY, headers={**MCP_HEADERS, "Host": "evil.example"}
            )
            assert rejected.status_code == 421
    finally:
        await virtual_ca.close()


async def test_lifespan_closes_virtual_ca_once(
    serving_kb: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, settings = serving_kb
    virtual_ca = make_vca(settings, storage)
    original_close = virtual_ca.close
    closed = 0

    async def tracked_close() -> None:
        nonlocal closed
        closed += 1
        await original_close()

    monkeypatch.setattr(virtual_ca, "close", tracked_close)
    app = create_mcp_app(virtual_ca, settings=settings, host="127.0.0.1")
    async with _running(app) as client:
        assert closed == 0
        response = await client.get("/")
        assert response.status_code == 200
    assert closed == 1


async def test_domain_session_persists_across_app_restart(serving_kb: Any) -> None:
    storage, settings = serving_kb
    first_ca = make_vca(settings, storage)
    first_app = create_mcp_app(first_ca, settings=settings, host="127.0.0.1")
    session_id = ""
    async with _running(first_app) as client, _mcp_client(client) as session:
        created = await session.call_tool("create_session", {})
        assert created.is_error is False
        session_id = created.structured_content["session_id"]
        asked = await session.call_tool(
            "ask",
            {
                "question": "What deduction is allowed under section 15?",
                "session_id": session_id,
            },
        )
        assert asked.is_error is False
        assert asked.structured_content["session_updated"] is True
    # The lifespan exit closed first_ca; a new VirtualCA over the same storage
    # sees the persisted STM session (sessions.db).
    second_ca = make_vca(settings, storage)
    second_app = create_mcp_app(second_ca, settings=settings, host="127.0.0.1")
    try:
        async with _running(second_app) as client, _mcp_client(client) as session:
            fetched = await session.call_tool("get_session", {"session_id": session_id})
            assert fetched.is_error is False
            payload = fetched.structured_content
            assert payload["found"] is True
            assert payload["session"]["session_id"] == session_id
            assert len(payload["session"]["turns"]) >= 2

            resource = await session.read_resource(f"virtualca://sessions/{session_id}")
            resource_payload = json.loads(resource.contents[0].text)
            assert resource_payload["session_id"] == session_id
            assert len(resource_payload["turns"]) == len(payload["session"]["turns"])

            reset = await session.call_tool("reset_session", {"session_id": session_id})
            assert reset.is_error is False
            assert reset.structured_content == {
                "session_id": session_id,
                "deleted": True,
            }
            gone = await session.call_tool("get_session", {"session_id": session_id})
            assert gone.structured_content["found"] is False
    finally:
        await second_ca.close()


async def test_guard_middleware_generic_500_and_partial_response(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def boom_app(scope: Any, receive_fn: Any, send: Any) -> None:
        raise RuntimeError("secret internal detail sk-live-123")

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    middleware = McpGuardMiddleware(boom_app)
    with caplog.at_level(logging.ERROR, logger="virtual_ca.mcp.server"):
        await middleware(
            {"type": "http", "method": "GET", "path": "/mcp", "headers": []}, receive, send
        )
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 500
    headers = {key.decode().lower(): value.decode() for key, value in sent[0]["headers"]}
    assert headers["content-type"] == "application/json"
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    body = json.loads(sent[1]["body"])
    assert body == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32603, "message": "internal server error"},
    }
    assert "sk-live-123" not in sent[1]["body"].decode()
    assert "secret internal detail" not in sent[1]["body"].decode()
    assert any("unhandled MCP server error" in record.message for record in caplog.records)
    assert any(
        record.exc_info is not None and "secret internal detail" in str(record.exc_info[1])
        for record in caplog.records
    )

    async def partial_app(scope: Any, receive_fn: Any, send_fn: Any) -> None:
        await send_fn({"type": "http.response.start", "status": 200, "headers": []})
        await send_fn({"type": "http.response.body", "body": b"partial", "more_body": False})
        raise RuntimeError("late failure")

    sent.clear()
    partial_middleware = McpGuardMiddleware(partial_app)
    await partial_middleware(
        {"type": "http", "method": "GET", "path": "/x", "headers": []}, receive, send
    )
    assert [message["type"] for message in sent] == [
        "http.response.start",
        "http.response.body",
    ]
    assert sent[0]["status"] == 200
    assert sent[1]["body"] == b"partial"

    seen: list[str] = []

    async def lifespan_app(scope: Any, receive_fn: Any, send_fn: Any) -> None:
        seen.append(scope["type"])

    await McpGuardMiddleware(lifespan_app)({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]


async def test_lifespan_closes_serving_agent(tmp_path: Any) -> None:
    storage, settings = await build_mcp_kb(tmp_path, name="mcp_close", with_pack=False)
    virtual_ca = make_vca(settings, storage)
    app = create_mcp_app(virtual_ca, settings=settings, host="127.0.0.1")
    try:
        async with _running(app) as client:
            response = await client.post("/mcp", json=INIT_BODY, headers=MCP_HEADERS)
            assert response.status_code == 200
        assert virtual_ca._serving is None
    finally:
        await virtual_ca.close()
        storage.close()
