"""Shared offline test helpers: MockTransport embeddings + scripted LLM gateway."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient
from virtual_ca.config import Settings
from virtual_ca.documents.formats import load_metadata_json
from virtual_ca.documents.loader import SourceBundleLoader
from virtual_ca.models import (
    BundleMetadata,
    SourceBlock,
    SourceDocument,
    TableData,
)
from virtual_ca.storage.protocols import LLMCache

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def raw_vector(text: str, dim: int) -> list[float]:
    """Deterministic non-normalized vector for text (exercises L2 normalization)."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [float(((digest[index % len(digest)] + index) % 17) + 1) for index in range(dim)]


def make_embeddings(
    settings: Settings,
    *,
    calls: list[list[str]] | None = None,
    fail: bool = False,
) -> EmbeddingsClient:
    """EmbeddingsClient backed by MockTransport (no network)."""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        inputs = list(payload["input"])
        if calls is not None:
            calls.append(inputs)
        if fail:
            return httpx.Response(500, json={"error": {"message": "embed down"}})
        data = [{"embedding": raw_vector(text, settings.embedding_dim)} for text in inputs]
        return httpx.Response(200, json={"data": data, "model": payload["model"]})

    return EmbeddingsClient(
        settings,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        backoff_base=0.0,
    )


def identify_prompt(payload: dict[str, Any]) -> str:
    system = str(payload["messages"][0]["content"])
    if "precise table classifier" in system:
        return "table_classifier_v1"
    if "extract self-contained structured facts" in system:
        return "table_facts_v1"
    if "enrich one Indian income-tax statutory unit" in system:
        return "section_enricher_v1"
    return "unknown"


def user_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return json.loads(payload["messages"][1]["content"])


ResponseLike = httpx.Response | str | dict[str, Any] | list[Any] | None
Handler = Callable[[dict[str, Any], str, dict[str, Any]], ResponseLike]


def make_llm(
    settings: Settings,
    handler: Handler,
    *,
    cache: LLMCache | None = None,
    calls: list[dict[str, Any]] | None = None,
) -> LLMClient:
    """LLMClient backed by MockTransport; handler gets (payload, prompt, user_data)."""

    def transport_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if calls is not None:
            calls.append(payload)
        prompt = identify_prompt(payload)
        data = user_payload(payload)
        result = handler(payload, prompt, data)
        if isinstance(result, httpx.Response):
            return result
        if result is None:
            content = ""
        elif isinstance(result, str):
            content = result
        else:
            content = json.dumps(result)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": content,
                            "reasoning_content": "internal reasoning that must not leak",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 6,
                    "prompt_tokens_details": {"cached_tokens": 0},
                },
            },
        )

    return LLMClient(
        settings,
        cache=cache,
        client=httpx.AsyncClient(transport=httpx.MockTransport(transport_handler)),
        backoff_base=0.0,
    )


def load_fixture_doc(name: str) -> SourceDocument:
    metadata = load_metadata_json(FIXTURES / "metadata.json")
    return SourceBundleLoader().load_file(FIXTURES / name, metadata=metadata)


def text_block(
    block_id: str, text: str, *, page: int | None = 1, label: str = "text"
) -> SourceBlock:
    return SourceBlock(block_id=block_id, kind="text", label=label, text=text, page_no=page)


def table_block(block_id: str, grid: list[list[str]], *, page: int | None = 1) -> SourceBlock:
    return SourceBlock(
        block_id=block_id, kind="table", label="table", table=TableData(grid=grid), page_no=page
    )


def make_document(
    blocks: list[SourceBlock],
    *,
    doc_id: str = "doc-synthetic",
    statute_code: str = "ITA_2025",
    statute_name: str = "Income-tax Act, 2025",
    year: int = 2025,
) -> SourceDocument:
    return SourceDocument(
        doc_id=doc_id,
        sha256=hashlib.sha256(doc_id.encode("utf-8")).hexdigest(),
        filename=f"{doc_id}.json",
        source_format="docling_json_raw",
        metadata=BundleMetadata(
            statute_code=statute_code,
            statute_name=statute_name,
            year=year,
            effective_from=date(2026, 4, 1),
        ),
        title=statute_name,
        blocks=blocks,
    )
