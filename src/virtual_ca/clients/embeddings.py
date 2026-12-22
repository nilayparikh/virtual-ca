"""OpenAI-compatible embeddings client (``local-embeddings`` = Qwen3 Embedding 4B, 2,560 dims).

Documents are embedded raw; queries use the Qwen3 instruction-aware format
(``Instruct: <EMBEDDING_QUERY_INSTRUCTION>\\nQuery: <query>``). Responses are
strictly validated: entry count and vector dimensionality must match config.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from types import TracebackType
from typing import Any

import httpx

from virtual_ca.clients._http import (
    RetryExhaustedError,
    error_detail,
    post_json_with_retry,
)
from virtual_ca.config import Settings

logger = logging.getLogger(__name__)

# Gateway-hosted embedding models reject a request whose combined inputs exceed
# the model context window (32,768 tokens for the Qwen3 Embedding 4B backend). The token
# estimator is deliberately conservative (3 characters per token) and the
# request budget leaves headroom for protocol overhead.
EMBEDDING_CHARS_PER_TOKEN = 3
EMBEDDING_MAX_REQUEST_TOKENS = 30_000


def estimate_embedding_tokens(text: str) -> int:
    """Conservative token estimate for embedding request budgeting."""
    return max(1, len(text) // EMBEDDING_CHARS_PER_TOKEN)


def plan_embedding_batches(
    texts: Sequence[str],
    *,
    batch_size: int,
    max_request_tokens: int = EMBEDDING_MAX_REQUEST_TOKENS,
) -> list[list[str]]:
    """Group texts into requests under both the count and token budgets.

    Oversized single texts are truncated to the per-request character budget
    (embedding vectors are contextualized summaries; the full text remains in
    the FTS/graph stores). Order of texts is preserved.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    max_chars = max(1, max_request_tokens * EMBEDDING_CHARS_PER_TOKEN)
    batches: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0
    for raw in texts:
        text = raw if len(raw) <= max_chars else raw[:max_chars]
        tokens = min(estimate_embedding_tokens(text), max_request_tokens)
        if current and (len(current) >= batch_size or current_tokens + tokens > max_request_tokens):
            batches.append(current)
            current = []
            current_tokens = 0
        current.append(text)
        current_tokens += tokens
        if len(current) >= batch_size:
            batches.append(current)
            current = []
            current_tokens = 0
    if current:
        batches.append(current)
    return batches


class EmbeddingsError(RuntimeError):
    """Base class for embedding client failures."""


class EmbeddingsHTTPStatusError(EmbeddingsError):
    """Non-retryable (or retry-exhausted) HTTP error from the gateway."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"embeddings request failed with HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class EmbeddingsTransportError(EmbeddingsError):
    """Network-level failure after retries were exhausted."""

    def __init__(self, attempts: int, cause: BaseException) -> None:
        super().__init__(f"embeddings request failed after {attempts} attempt(s): {cause}")
        self.attempts = attempts
        self.cause = cause


class EmbeddingsResponseError(EmbeddingsError):
    """Malformed embeddings response (bad shape, count, or dimensionality)."""


class EmbeddingsClient:
    """Batched embeddings client with retry/backoff and strict validation."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        backoff_base: float = 1.0,
    ) -> None:
        self._settings = settings
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(settings.embedding_timeout_seconds)
            )
            self._owns_client = True
        self._backoff_base = backoff_base

    @property
    def dim(self) -> int:
        """Configured embedding dimensionality (2,560 for local-embeddings)."""
        return self._settings.embedding_dim

    def _headers(self) -> dict[str, str]:
        key = self._settings.embedding_api_key_value
        if not key:
            return {}
        return {"Authorization": f"Bearer {key}"}

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed documents in budgeted batches; order of results matches ``texts``."""
        texts_list = self._validate_texts(texts)
        batches = plan_embedding_batches(
            texts_list,
            batch_size=self._settings.embedding_batch_size,
            max_request_tokens=EMBEDDING_MAX_REQUEST_TOKENS,
        )
        results: list[list[float]] = []
        for batch in batches:
            results.extend(await self._embed_batch(batch))
        return results

    async def embed_query(self, text: str) -> list[float]:
        """Embed one query using the instruction-aware Qwen3 query format."""
        if not text.strip():
            raise ValueError("query text must not be empty")
        instruction = self._settings.embedding_query_instruction
        formatted = f"Instruct: {instruction}\nQuery: {text}"
        vectors = await self.embed_documents([formatted])
        return vectors[0]

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload: dict[str, Any] = {"model": self._settings.embedding_model, "input": texts}
        try:
            response, _ = await post_json_with_retry(
                client=self._client,
                url=self._settings.embedding_api_url,
                payload=payload,
                headers=self._headers(),
                max_retries=self._settings.embedding_max_retries,
                backoff_base=self._backoff_base,
                logger=logger,
                label="embeddings",
            )
        except RetryExhaustedError as exc:
            raise EmbeddingsTransportError(exc.attempts, exc.last_error) from exc
        if response.status_code != 200:
            raise EmbeddingsHTTPStatusError(response.status_code, error_detail(response))
        try:
            body: Any = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise EmbeddingsResponseError("gateway returned a non-JSON body") from exc
        if not isinstance(body, dict):
            raise EmbeddingsResponseError("gateway response is not a JSON object")
        data = body.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            got = len(data) if isinstance(data, list) else "none"
            raise EmbeddingsResponseError(f"expected {len(texts)} embedding(s), got {got}")
        vectors: list[list[float]] = []
        for entry in data:
            if not isinstance(entry, dict) or not isinstance(entry.get("embedding"), list):
                raise EmbeddingsResponseError("embedding entry missing its 'embedding' vector")
            values = entry["embedding"]
            if len(values) != self._settings.embedding_dim:
                raise EmbeddingsResponseError(
                    f"embedding dimension {len(values)} != expected {self._settings.embedding_dim}"
                )
            try:
                vectors.append([float(value) for value in values])
            except (TypeError, ValueError) as exc:
                raise EmbeddingsResponseError("embedding contains non-numeric values") from exc
        return vectors

    @staticmethod
    def _validate_texts(texts: Sequence[str]) -> list[str]:
        result = list(texts)
        if any(not text.strip() for text in result):
            raise ValueError("all texts must be non-empty strings")
        return result

    async def close(self) -> None:
        """Close the underlying HTTP client (only when owned by this client)."""
        if self._owns_client and not self._client.is_closed:
            await self._client.aclose()

    async def __aenter__(self) -> EmbeddingsClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()
