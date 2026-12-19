"""Unit tests for the LLM chat-completions client."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from virtual_ca.clients.llm import (
    LLMClient,
    LLMDisabledError,
    LLMEmptyContentError,
    LLMHTTPStatusError,
    LLMInvalidResponseError,
    LLMTransportError,
    ToolCall,
)
from virtual_ca.config import Settings
from virtual_ca.models import LLMCacheEntry, TokenUsage


class FakeLLMCache:
    """Minimal in-memory LLMCache protocol implementation."""

    def __init__(self) -> None:
        self.entries: dict[str, LLMCacheEntry] = {}

    def get(self, cache_key: str) -> LLMCacheEntry | None:
        return self.entries.get(cache_key)

    def set(self, entry: LLMCacheEntry) -> None:
        self.entries[entry.cache_key] = entry

    def delete(self, cache_key: str) -> bool:
        return self.entries.pop(cache_key, None) is not None

    def count(self) -> int:
        return len(self.entries)

    def clear(self) -> None:
        self.entries.clear()


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"_env_file": None}
    values.update(overrides)
    return Settings(**values)


def make_client(
    settings: Settings,
    handler: Any,
    *,
    cache: FakeLLMCache | None = None,
    backoff_base: float = 0.0,
) -> LLMClient:
    transport = httpx.MockTransport(handler)
    return LLMClient(
        settings,
        cache=cache,
        client=httpx.AsyncClient(transport=transport),
        backoff_base=backoff_base,
    )


def chat_response(
    content: str | None,
    *,
    reasoning: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    model: str = "test-model",
    finish_reason: str = "stop",
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    body: dict[str, Any] = {
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "model": model,
    }
    if usage is not None:
        body["usage"] = usage
    return body


def static_handler(body: dict[str, Any], status: int = 200) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    return handler


MESSAGES = [{"role": "user", "content": "What is section 80C?"}]


async def test_content_and_reasoning_kept_separate() -> None:
    client = make_client(
        make_settings(),
        static_handler(chat_response("answer", reasoning="private chain-of-thought")),
    )
    response = await client.chat(MESSAGES, prompt_version="test_v1")
    assert response.content == "answer"
    assert response.reasoning == "private chain-of-thought"
    assert "chain-of-thought" not in (response.content or "")
    assert response.finish_reason == "stop"
    assert response.model == "test-model"
    assert response.cached is False


async def test_request_payload_and_auth() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=chat_response("ok"))

    settings = make_settings(llm_api_key="llm-key", llm_temperature=0.0, llm_max_output_tokens=256)
    client = make_client(settings, handler)
    await client.chat(MESSAGES, prompt_version="test_v1")
    payload = captured["payload"]
    assert captured["auth"] == "Bearer llm-key"
    assert payload["model"] == "qwen3.8-flash-next"
    assert payload["messages"] == MESSAGES
    assert payload["temperature"] == 0.0
    assert payload["max_tokens"] == 256


async def test_json_mode_and_json_schema_payloads() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=chat_response('{"ok": true}'))

    client = make_client(make_settings(), handler)
    await client.chat(MESSAGES, prompt_version="test_v1", json_mode=True)
    assert captured[0]["response_format"] == {"type": "json_object"}

    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    await client.chat(
        MESSAGES,
        prompt_version="test_v1",
        json_schema=schema,
        json_schema_name="answer_v1",
        strict_json=True,
    )
    assert captured[1]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "answer_v1", "schema": schema, "strict": True},
    }


async def test_tools_roundtrip_and_payload() -> None:
    captured: dict[str, Any] = {}
    tools = [
        {
            "type": "function",
            "function": {
                "name": "hybrid_search",
                "description": "search",
                "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
            },
        }
    ]
    tool_calls = [
        {
            "id": "call-1",
            "type": "function",
            "function": {"name": "hybrid_search", "arguments": '{"q": "80C deduction"}'},
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json=chat_response(None, tool_calls=tool_calls))

    client = make_client(make_settings(), handler)
    response = await client.chat(
        MESSAGES,
        prompt_version="test_v1",
        tools=tools,
        tool_choice="auto",
    )
    assert captured["payload"]["tools"] == tools
    assert captured["payload"]["tool_choice"] == "auto"
    assert response.content is None
    assert response.tool_calls == [
        ToolCall(id="call-1", name="hybrid_search", arguments={"q": "80C deduction"})
    ]


async def test_tool_call_invalid_arguments_raises() -> None:
    tool_calls = [
        {
            "id": "call-1",
            "function": {"name": "hybrid_search", "arguments": "not json"},
        }
    ]
    client = make_client(
        make_settings(), static_handler(chat_response(None, tool_calls=tool_calls))
    )
    with pytest.raises(LLMInvalidResponseError, match="not valid JSON"):
        await client.chat(MESSAGES, prompt_version="test_v1")


async def test_empty_content_retries_then_succeeds() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        content = "" if calls == 1 else "final answer"
        return httpx.Response(200, json=chat_response(content))

    client = make_client(make_settings(llm_max_retries=2), handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1")
    assert response.content == "final answer"
    assert response.attempts == 2
    assert client.stats_calls == 1
    assert client.stats_retries == 1


async def test_empty_content_exhausted_raises_with_reasoning() -> None:
    client = make_client(
        make_settings(llm_max_retries=1),
        static_handler(chat_response("", reasoning="thinking hard")),
    )
    with pytest.raises(LLMEmptyContentError, match="empty content") as exc_info:
        await client.chat(MESSAGES, prompt_version="test_v1")
    assert exc_info.value.reasoning == "thinking hard"


async def test_cache_hit_avoids_network_call() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("cached answer"))

    client = make_client(make_settings(), handler, cache=cache)
    first = await client.chat(MESSAGES, prompt_version="test_v1")
    second = await client.chat(MESSAGES, prompt_version="test_v1")
    assert calls == 1
    assert first.content == second.content == "cached answer"
    assert first.cached is False
    assert second.cached is True
    assert client.stats_cache_hits == 1
    assert cache.count() == 1
    entry = cache.entries.popitem()[1]
    assert entry.model == "qwen3.8-flash-next"
    assert entry.prompt_version == "test_v1"


async def test_cache_key_includes_prompt_version() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("answer"))

    client = make_client(make_settings(), handler, cache=cache)
    await client.chat(MESSAGES, prompt_version="v1")
    await client.chat(MESSAGES, prompt_version="v2")
    assert calls == 2
    assert cache.count() == 2


async def test_nonzero_temperature_not_cached() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("answer"))

    client = make_client(make_settings(), handler, cache=cache)
    await client.chat(MESSAGES, prompt_version="test_v1", temperature=0.7)
    await client.chat(MESSAGES, prompt_version="test_v1", temperature=0.7)
    assert calls == 2
    assert cache.count() == 0


async def test_truncated_response_not_cached() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("partial", finish_reason="length"))

    client = make_client(make_settings(), handler, cache=cache)
    first = await client.chat(MESSAGES, prompt_version="test_v1")
    second = await client.chat(MESSAGES, prompt_version="test_v1")
    assert calls == 2
    assert cache.count() == 0
    assert first.finish_reason == second.finish_reason == "length"
    assert client.stats_cache_hits == 0


async def test_cached_truncated_response_is_discarded() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        content = "cached answer" if calls == 1 else "fresh answer"
        return httpx.Response(200, json=chat_response(content))

    client = make_client(make_settings(), handler, cache=cache)
    first = await client.chat(MESSAGES, prompt_version="test_v1")
    assert first.content == "cached answer"
    assert cache.count() == 1
    stale = next(iter(cache.entries.values()))
    stale.response["finish_reason"] = "length"
    cache.set(stale)
    second = await client.chat(MESSAGES, prompt_version="test_v1")
    assert calls == 2
    assert second.content == "fresh answer"
    assert second.cached is False
    assert client.stats_cache_hits == 0
    assert next(iter(cache.entries.values())).response["finish_reason"] == "stop"


async def test_cache_can_be_disabled_per_call() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("answer"))

    client = make_client(make_settings(), handler, cache=cache)
    await client.chat(MESSAGES, prompt_version="test_v1", cache=False)
    await client.chat(MESSAGES, prompt_version="test_v1", cache=False)
    assert calls == 2
    assert cache.count() == 0


async def test_retry_on_429_with_retry_after() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": "busy"})
        return httpx.Response(200, json=chat_response("ok"))

    client = make_client(make_settings(llm_max_retries=2), handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1")
    assert response.content == "ok"
    assert calls == 2


async def test_http_error_raises_with_gateway_detail() -> None:
    client = make_client(
        make_settings(llm_max_retries=2),
        static_handler({"error": {"message": "unknown model"}}, status=400),
    )
    with pytest.raises(LLMHTTPStatusError, match="unknown model"):
        await client.chat(MESSAGES, prompt_version="test_v1")


async def test_transport_error_after_retries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = make_client(make_settings(llm_max_retries=1), handler)
    with pytest.raises(LLMTransportError):
        await client.chat(MESSAGES, prompt_version="test_v1")


async def test_malformed_bodies_raise_invalid_response() -> None:
    client = make_client(make_settings(), static_handler({"choices": []}))
    with pytest.raises(LLMInvalidResponseError, match="no choices"):
        await client.chat(MESSAGES, prompt_version="test_v1")

    def text_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"plain text, not json")

    client = make_client(make_settings(), text_handler)
    with pytest.raises(LLMInvalidResponseError, match="non-JSON"):
        await client.chat(MESSAGES, prompt_version="test_v1")


async def test_usage_mapping_includes_cached_tokens() -> None:
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "prompt_tokens_details": {"cached_tokens": 2},
    }
    client = make_client(make_settings(), static_handler(chat_response("ok", usage=usage)))
    response = await client.chat(MESSAGES, prompt_version="test_v1")
    assert response.usage == TokenUsage(
        prompt_tokens=10, completion_tokens=3, cached_tokens=2, llm_calls=1
    )


async def test_disabled_client_raises() -> None:
    client = make_client(make_settings(llm_enabled=False), static_handler(chat_response("ok")))
    with pytest.raises(LLMDisabledError, match="disabled"):
        await client.chat(MESSAGES, prompt_version="test_v1")


async def test_argument_validation() -> None:
    client = make_client(make_settings(), static_handler(chat_response("ok")))
    with pytest.raises(ValueError, match="prompt_version"):
        await client.chat(MESSAGES, prompt_version=" ")
    with pytest.raises(ValueError, match="messages"):
        await client.chat([], prompt_version="test_v1")
    with pytest.raises(ValueError, match="reasoning_budget_tokens"):
        await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=0)
    with pytest.raises(ValueError, match="reasoning_budget_tokens"):
        await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=-5)


async def test_reasoning_budget_payload_raises_max_tokens() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json=chat_response("ok"))

    settings = make_settings(llm_max_output_tokens=256)
    client = make_client(settings, handler)
    await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=65536)
    payload = captured["payload"]
    assert payload["reasoning_budget_tokens"] == 65536
    # Budget + output reserve fits comfortably inside the default 262,144 window.
    assert payload["max_tokens"] == 65536 + 256

    await client.chat(MESSAGES, prompt_version="test_v1")
    assert "reasoning_budget_tokens" not in captured["payload"]
    assert captured["payload"]["max_tokens"] == 256


async def test_reasoning_budget_clamps_max_tokens_to_context_window() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json=chat_response("ok"))

    settings = make_settings(llm_max_output_tokens=256, llm_context_window_tokens=12000)
    client = make_client(settings, handler)
    await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=65536)
    payload = captured["payload"]
    assert payload["reasoning_budget_tokens"] == 65536
    assert 256 < payload["max_tokens"] < 65536 + 256
    # Leaves the safety margin inside the configured context window.
    assert payload["max_tokens"] <= 12000 - 4096


async def test_reasoning_budget_participates_in_cache_key() -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=chat_response("ok"))

    cache = FakeLLMCache()
    client = make_client(make_settings(), handler, cache=cache)
    await client.chat(MESSAGES, prompt_version="test_v1")
    await client.chat(MESSAGES, prompt_version="test_v1")
    assert len(calls) == 1
    await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=65536)
    await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=65536)
    assert len(calls) == 2
    await client.chat(MESSAGES, prompt_version="test_v1", reasoning_budget_tokens=131072)
    assert len(calls) == 3


async def test_concurrency_semaphore_limits_in_flight() -> None:
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.01)
        finally:
            in_flight -= 1
        return httpx.Response(200, json=chat_response("ok"))

    client = make_client(make_settings(llm_concurrency=2), handler)
    await asyncio.gather(
        *(client.chat(MESSAGES, prompt_version="test_v1", cache=False) for _ in range(5))
    )
    assert max_in_flight <= 2


async def test_stats_reset() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response("ok"))

    client = make_client(make_settings(), handler)
    await client.chat(MESSAGES, prompt_version="test_v1")
    assert client.stats_calls == 1
    client.reset_stats()
    assert client.stats_calls == 0
    assert client.stats_cache_hits == 0
    assert client.stats_retries == 0


async def test_close_only_closes_owned_client() -> None:
    settings = make_settings()
    injected = httpx.AsyncClient(transport=httpx.MockTransport(static_handler(chat_response("ok"))))
    injected_client = LLMClient(settings, client=injected, backoff_base=0.0)
    await injected_client.close()
    assert not injected.is_closed
    await injected.aclose()

    owned = LLMClient(settings, backoff_base=0.0)
    async with owned as client:
        assert client.stats_calls == 0
    assert owned._client.is_closed
