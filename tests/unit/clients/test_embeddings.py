"""Unit tests for the embeddings client."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from virtual_ca.clients.embeddings import (
    EMBEDDING_CHARS_PER_TOKEN,
    EMBEDDING_MAX_REQUEST_TOKENS,
    EmbeddingsClient,
    EmbeddingsHTTPStatusError,
    EmbeddingsResponseError,
    EmbeddingsTransportError,
    estimate_embedding_tokens,
    plan_embedding_batches,
)
from virtual_ca.config import Settings

BASIS = [0.5, 0.5, 0.5, 0.5]


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"_env_file": None}
    values.update(overrides)
    return Settings(**values)


def make_client(settings: Settings, handler: Any, *, backoff_base: float = 0.0) -> EmbeddingsClient:
    transport = httpx.MockTransport(handler)
    return EmbeddingsClient(
        settings, client=httpx.AsyncClient(transport=transport), backoff_base=backoff_base
    )


def ok_handler(dim: int = 4) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        inputs = payload["input"]
        data = [{"embedding": [float(i + 1) for i in range(dim)]} for _ in inputs]
        return httpx.Response(200, json={"data": data, "model": payload["model"]})

    return handler


async def test_embed_documents_success_dimensions_and_auth() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer secret-key"
        payload = json.loads(request.content)
        assert payload == {"model": "qwen3-embedding-4b", "input": ["a", "b"]}
        data = [{"embedding": BASIS} for _ in range(2)]
        return httpx.Response(200, json={"data": data})

    settings = make_settings(embedding_dim=4, embedding_api_key="secret-key")
    client = make_client(settings, handler)
    vectors = await client.embed_documents(["a", "b"])
    assert vectors == [BASIS, BASIS]


async def test_embed_documents_batches_and_preserves_order() -> None:
    calls: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload["input"])
        data = [{"embedding": BASIS} for _ in payload["input"]]
        return httpx.Response(200, json={"data": data})

    settings = make_settings(embedding_dim=4, embedding_batch_size=2)
    client = make_client(settings, handler)
    vectors = await client.embed_documents(["1", "2", "3", "4", "5"])
    assert calls == [["1", "2"], ["3", "4"], ["5"]]
    assert len(vectors) == 5


async def test_embed_query_uses_instruction_format() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["input"] = json.loads(request.content)["input"]
        return httpx.Response(200, json={"data": [{"embedding": BASIS}]})

    settings = make_settings(embedding_dim=4)
    client = make_client(settings, handler)
    await client.embed_query("80C deduction")
    assert captured["input"] == [
        f"Instruct: {settings.embedding_query_instruction}\nQuery: 80C deduction"
    ]


async def test_retry_on_retryable_status_then_success() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": {"message": "boom"}})
        return httpx.Response(200, json={"data": [{"embedding": BASIS}]})

    client = make_client(make_settings(embedding_dim=4, embedding_max_retries=2), handler)
    vectors = await client.embed_documents(["a"])
    assert vectors == [BASIS]
    assert calls == 2


async def test_retry_exhausted_raises_http_status_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": {"message": "down"}})

    client = make_client(make_settings(embedding_dim=4, embedding_max_retries=2), handler)
    with pytest.raises(EmbeddingsHTTPStatusError, match="HTTP 503"):
        await client.embed_documents(["a"])
    assert calls == 3


async def test_transport_error_after_retries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = make_client(make_settings(embedding_dim=4, embedding_max_retries=1), handler)
    with pytest.raises(EmbeddingsTransportError, match="2 attempt"):
        await client.embed_documents(["a"])


async def test_non_retryable_status_raises_immediately() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": {"message": "bad input"}})

    client = make_client(make_settings(embedding_dim=4, embedding_max_retries=3), handler)
    with pytest.raises(EmbeddingsHTTPStatusError, match="bad input"):
        await client.embed_documents(["a"])
    assert calls == 1


async def test_dimension_mismatch_raises() -> None:
    client = make_client(make_settings(embedding_dim=4), ok_handler(dim=3))
    with pytest.raises(EmbeddingsResponseError, match="dimension 3"):
        await client.embed_documents(["a"])


async def test_count_mismatch_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": BASIS}]})

    client = make_client(make_settings(embedding_dim=4), handler)
    with pytest.raises(EmbeddingsResponseError, match="expected 2"):
        await client.embed_documents(["a", "b"])


async def test_non_numeric_embedding_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [0.1, "x", 0.3, 0.4]}]})

    client = make_client(make_settings(embedding_dim=4), handler)
    with pytest.raises(EmbeddingsResponseError, match="non-numeric"):
        await client.embed_documents(["a"])


async def test_empty_input_returns_empty() -> None:
    client = make_client(make_settings(), ok_handler())
    assert await client.embed_documents([]) == []


async def test_blank_text_raises_value_error() -> None:
    client = make_client(make_settings(), ok_handler())
    with pytest.raises(ValueError, match="non-empty"):
        await client.embed_documents([""])


async def test_close_only_closes_owned_client() -> None:
    settings = make_settings()
    injected = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler()))
    injected_client = EmbeddingsClient(settings, client=injected, backoff_base=0.0)
    await injected_client.close()
    assert not injected.is_closed

    owned = EmbeddingsClient(settings, backoff_base=0.0)
    async with owned as client:
        assert client.dim == 2560
    assert owned._client.is_closed
    await injected.aclose()


def test_estimate_embedding_tokens_is_conservative() -> None:
    assert estimate_embedding_tokens("") == 1
    assert estimate_embedding_tokens("a") == 1
    assert estimate_embedding_tokens("a" * (EMBEDDING_CHARS_PER_TOKEN * 5)) == 5


def test_plan_embedding_batches_respects_count_budget_and_order() -> None:
    texts = ["one", "two", "three", "four", "five"]
    batches = plan_embedding_batches(
        texts, batch_size=2, max_request_tokens=EMBEDDING_MAX_REQUEST_TOKENS
    )
    assert batches == [["one", "two"], ["three", "four"], ["five"]]


def test_plan_embedding_batches_splits_on_token_budget() -> None:
    # 6 chars -> 2 tokens each; budget 4 tokens fits exactly two inputs per request.
    batches = plan_embedding_batches(
        ["aaaaaa", "bbbbbb", "cccccc", "dddddd"], batch_size=10, max_request_tokens=4
    )
    assert batches == [["aaaaaa", "bbbbbb"], ["cccccc", "dddddd"]]


def test_plan_embedding_batches_truncates_oversized_texts() -> None:
    max_tokens = 5
    oversized = "x" * (max_tokens * EMBEDDING_CHARS_PER_TOKEN + 7)
    batches = plan_embedding_batches(
        ["small", oversized], batch_size=10, max_request_tokens=max_tokens
    )
    assert len(batches) == 2
    assert batches[0] == ["small"]
    assert batches[1][0] == oversized[: max_tokens * EMBEDDING_CHARS_PER_TOKEN]
    assert len(batches[1][0]) == 15


def test_plan_embedding_batches_rejects_nonpositive_batch_size() -> None:
    with pytest.raises(ValueError, match="batch_size must be positive"):
        plan_embedding_batches(["a"], batch_size=0)
    with pytest.raises(ValueError, match="batch_size must be positive"):
        plan_embedding_batches(["a"], batch_size=-1)


async def test_embed_documents_splits_requests_by_token_budget() -> None:
    # Each 48,000-char input estimates ~16k tokens: two together exceed 30k.
    first = "a" * 48_000
    second = "b" * 48_000
    calls: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        inputs = payload["input"]
        calls.append(inputs)
        data = [
            {"embedding": [1.0, 0.0, 0.0, 0.0] if text.startswith("a") else [0.0, 1.0, 0.0, 0.0]}
            for text in inputs
        ]
        return httpx.Response(200, json={"data": data})

    settings = make_settings(embedding_dim=4, embedding_batch_size=64)
    client = make_client(settings, handler)
    vectors = await client.embed_documents([first, second])
    assert [len(call) for call in calls] == [1, 1]
    assert calls == [[first], [second]]
    assert vectors == [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]]
