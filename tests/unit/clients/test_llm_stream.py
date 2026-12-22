"""Unit tests for the streaming chat-completions path."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from virtual_ca.clients.llm import (
    LLMClient,
    LLMDelta,
    LLMEmptyContentError,
    LLMTransportError,
    ToolCall,
)
from virtual_ca.config import Settings


class FakeLLMCache:
    def __init__(self) -> None:
        self.entries: dict[str, Any] = {}

    def get(self, cache_key: str) -> Any:
        return self.entries.get(cache_key)

    def set(self, entry: Any) -> None:
        self.entries[entry.cache_key] = entry

    def delete(self, cache_key: str) -> bool:
        return self.entries.pop(cache_key, None) is not None

    def count(self) -> int:
        return len(self.entries)

    def clear(self) -> None:
        self.entries.clear()


class MockAsyncStream(httpx.AsyncByteStream):
    """Byte stream that yields prepared chunks and optionally raises at the end."""

    def __init__(self, chunks: list[bytes], *, error: Exception | None = None) -> None:
        self._chunks = chunks
        self._error = error

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk
        if self._error is not None:
            raise self._error


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"_env_file": None}
    values.update(overrides)
    return Settings(**values)


def sse_frame(payload: dict[str, Any] | str) -> bytes:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {data}\n\n".encode()


def delta_frame(
    *,
    content: str | None = None,
    reasoning: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
    model: str | None = None,
) -> bytes:
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    body: dict[str, Any] = {
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    if usage is not None:
        body["usage"] = usage
    if model is not None:
        body["model"] = model
    return sse_frame(body)


def make_stream_client(
    handler: Any,
    *,
    cache: FakeLLMCache | None = None,
    settings: Settings | None = None,
) -> LLMClient:
    transport = httpx.MockTransport(handler)
    return LLMClient(
        settings or make_settings(),
        cache=cache,
        client=httpx.AsyncClient(transport=transport),
        backoff_base=0.0,
    )


MESSAGES = [{"role": "user", "content": "What is section 80C?"}]


async def test_stream_forwards_reasoning_and_content_deltas() -> None:
    deltas: list[LLMDelta] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [
                    delta_frame(reasoning="thinking "),
                    delta_frame(reasoning="hard"),
                    delta_frame(content="Section "),
                    delta_frame(content="80C answer"),
                    delta_frame(finish_reason="stop"),
                    sse_frame("[DONE]"),
                ]
            ),
        )

    async def on_delta(delta: LLMDelta) -> None:
        deltas.append(delta)

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True, on_delta=on_delta)
    assert response.content == "Section 80C answer"
    assert response.reasoning == "thinking hard"
    assert response.finish_reason == "stop"
    assert [delta.kind for delta in deltas] == [
        "reasoning",
        "reasoning",
        "content",
        "content",
    ]
    assert "".join(delta.text for delta in deltas if delta.kind == "reasoning") == "thinking hard"
    assert client.stats_calls == 1


async def test_stream_assembles_fragmented_tool_calls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [
                    delta_frame(
                        tool_calls=[
                            {
                                "index": 0,
                                "id": "call-1",
                                "type": "function",
                                "function": {"name": "get_chunk", "arguments": '{"uid":'},
                            }
                        ]
                    ),
                    delta_frame(
                        tool_calls=[
                            {
                                "index": 0,
                                "function": {"arguments": ' "ITA_2025:SEC:80C"}'},
                            }
                        ]
                    ),
                    delta_frame(finish_reason="tool_calls"),
                    sse_frame("[DONE]"),
                ]
            ),
        )

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert response.content is None
    assert response.tool_calls == [
        ToolCall(id="call-1", name="get_chunk", arguments={"uid": "ITA_2025:SEC:80C"})
    ]
    assert response.finish_reason == "tool_calls"


async def test_stream_usage_and_model_from_final_chunk() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [
                    delta_frame(content="ok", model="stream-model"),
                    sse_frame(
                        {
                            "model": "stream-model",
                            "choices": [],
                            "usage": {
                                "prompt_tokens": 11,
                                "completion_tokens": 4,
                                "prompt_tokens_details": {"cached_tokens": 2},
                            },
                        }
                    ),
                    sse_frame("[DONE]"),
                ]
            ),
        )

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert response.model == "stream-model"
    assert response.usage.prompt_tokens == 11
    assert response.usage.completion_tokens == 4
    assert response.usage.cached_tokens == 2


async def test_stream_and_non_stream_share_cache() -> None:
    calls = 0
    cache = FakeLLMCache()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content)
        if payload.get("stream"):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=MockAsyncStream(
                    [
                        delta_frame(reasoning="cached reasoning"),
                        delta_frame(content="cached answer"),
                        sse_frame("[DONE]"),
                    ]
                ),
            )
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "cached answer",
                            "reasoning_content": "cached reasoning",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = make_stream_client(handler, cache=cache)
    first = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    second = await client.chat(MESSAGES, prompt_version="test_v1")
    assert calls == 1
    assert first.cached is False
    assert second.cached is True
    assert second.content == "cached answer"
    assert cache.count() == 1
    assert client.stats_cache_hits == 1


async def test_stream_falls_back_when_gateway_rejects_streaming() -> None:
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        payloads.append(payload)
        if payload.get("stream"):
            return httpx.Response(400, json={"error": {"message": "stream unsupported"}})
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "fallback answer"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert response.content == "fallback answer"
    assert payloads[0]["stream"] is True
    assert "stream" not in payloads[1]


async def test_stream_empty_content_retries_and_emits_reset() -> None:
    calls = 0
    deltas: list[LLMDelta] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            chunks = [delta_frame(reasoning="thinking only"), sse_frame("[DONE]")]
        else:
            chunks = [delta_frame(content="final answer"), sse_frame("[DONE]")]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(chunks),
        )

    async def on_delta(delta: LLMDelta) -> None:
        deltas.append(delta)

    client = make_stream_client(handler, settings=make_settings(llm_max_retries=1))
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True, on_delta=on_delta)
    assert response.content == "final answer"
    assert response.attempts == 2
    assert [delta.kind for delta in deltas] == ["reasoning", "reset", "content"]
    assert client.stats_retries == 1


async def test_stream_empty_content_exhausted_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream([delta_frame(reasoning="only thinking"), sse_frame("[DONE]")]),
        )

    client = make_stream_client(handler, settings=make_settings(llm_max_retries=0))
    with pytest.raises(LLMEmptyContentError, match="empty content") as exc_info:
        await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert exc_info.value.reasoning == "only thinking"


async def test_stream_midstream_error_does_not_retry_after_delta() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [delta_frame(content="partial")],
                error=httpx.ReadError("connection dropped"),
            ),
        )

    client = make_stream_client(handler, settings=make_settings(llm_max_retries=3))
    with pytest.raises(LLMTransportError):
        await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert calls == 1


async def test_stream_ignores_malformed_frames_and_comments() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [
                    b": keep-alive\n\n",
                    sse_frame("not-json"),
                    delta_frame(content="still works"),
                    sse_frame("[DONE]"),
                ]
            ),
        )

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert response.content == "still works"


async def test_stream_payload_carries_reasoning_effort_without_hard_cap() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=MockAsyncStream(
                [
                    delta_frame(content="effort-only"),
                    delta_frame(finish_reason="stop"),
                    sse_frame("[DONE]"),
                ]
            ),
        )

    settings = make_settings(llm_max_output_tokens=256)
    client = make_stream_client(handler, settings=settings)
    response = await client.chat(
        MESSAGES,
        prompt_version="test_v1",
        reasoning_effort="max",
        stream=True,
    )
    assert response.content == "effort-only"
    payload = captured["payload"]
    assert payload["stream"] is True
    assert payload["reasoning_effort"] == "max"
    assert "reasoning_budget_tokens" not in payload
    assert payload["max_tokens"] == 256


async def test_stream_accepts_json_response_when_gateway_ignores_stream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "plain json"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = make_stream_client(handler)
    response = await client.chat(MESSAGES, prompt_version="test_v1", stream=True)
    assert response.content == "plain json"
