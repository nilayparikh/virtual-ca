"""Shared offline serving helpers: synthetic KB, lexical embedder, scripted LLM."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import chromadb
import httpx

from tests.unit.learning.helpers import make_document, table_block, text_block
from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient
from virtual_ca.config import Settings
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.models import (
    Applicability,
    Chunk,
    ChunkMetadata,
    GraphEdge,
    GraphNode,
    MemoryNote,
    SourceDocument,
)
from virtual_ca.storage.factory import Storage, create_local_storage
from virtual_ca.storage.protocols import LLMCache

DIM = 8


def lexical_vector(text: str, dim: int) -> list[float]:
    """Deterministic bag-of-words hashed embedding (semantic-ish, offline)."""
    lowered = text.casefold()
    if "\nquery: " in lowered:
        lowered = lowered.split("\nquery: ", 1)[1]
    tokens = [token for token in lowered.replace("_", " ").split() if len(token) > 1]
    if not tokens:
        tokens = ["empty"]
    vector = [0.0] * dim
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        bucket = digest[0] % dim
        sign = 1.0 if digest[1] % 2 == 0 else -1.0
        weight = 1.0 + min(len(token), 12) / 12.0
        vector[bucket] += sign * weight
    norm = sum(value * value for value in vector) ** 0.5
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


def make_lexical_embeddings(
    settings: Settings,
    *,
    calls: list[list[str]] | None = None,
    fail: bool = False,
) -> EmbeddingsClient:
    """EmbeddingsClient backed by MockTransport using lexical hashed vectors."""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        inputs = list(payload["input"])
        if calls is not None:
            calls.append(inputs)
        if fail:
            return httpx.Response(500, json={"error": {"message": "embed down"}})
        data = [{"embedding": lexical_vector(text, settings.embedding_dim)} for text in inputs]
        return httpx.Response(200, json={"data": data, "model": payload["model"]})

    return EmbeddingsClient(
        settings,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        backoff_base=0.0,
    )


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"_env_file": None, "embedding_dim": DIM}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def make_storage(tmp_path: Path, name: str = "serving") -> Storage:
    return create_local_storage(
        tmp_path / f"kb_{name}",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"{name}_{abs(hash(str(tmp_path))) % 10**9}",
        embedding_dim=DIM,
    )


def identify_serving_prompt(payload: dict[str, Any]) -> str:
    system = str(payload["messages"][0]["content"])
    if "Serving Agent" in system:
        return "serving_agent_system_v1"
    if "update the session memory" in system:
        return "session_updater_v1"
    if "repair a draft legal answer" in system:
        return "answer_repair_v1"
    return "unknown"


def last_user_data(payload: dict[str, Any]) -> dict[str, Any]:
    messages = payload.get("messages", [])
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content", "")
            if isinstance(content, str):
                try:
                    parsed: Any = json.loads(content)
                except json.JSONDecodeError:
                    return {"question": content}
                if isinstance(parsed, dict):
                    return parsed
    return {}


ServingResponse = httpx.Response | str | dict[str, Any] | list[Any] | None
ServingHandler = Callable[[dict[str, Any], str, dict[str, Any]], ServingResponse]


def make_serving_llm(
    settings: Settings,
    handler: ServingHandler,
    *,
    cache: LLMCache | None = None,
    calls: list[dict[str, Any]] | None = None,
    reasoning: str = "internal reasoning that must not leak",
) -> LLMClient:
    """LLMClient with MockTransport; handler gets (payload, prompt_name, user_data).

    A handler may return a dict with ``tool_calls`` to simulate a tool-calling
    assistant message: ``{"tool_calls": [{"id": "c1", "name": "get_chunk",
    "arguments": {...}}], "content": null}``.
    """

    def transport_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if calls is not None:
            calls.append(payload)
        prompt = identify_serving_prompt(payload)
        data = last_user_data(payload)
        result = handler(payload, prompt, data)
        if isinstance(result, httpx.Response):
            return result
        message: dict[str, Any] = {
            "role": "assistant",
            "content": None,
            "reasoning_content": reasoning,
        }
        finish_reason = "stop"
        if (
            isinstance(result, dict)
            and "tool_calls" in result
            and prompt == "serving_agent_system_v1"
        ):
            tool_calls = []
            for index, entry in enumerate(result["tool_calls"]):
                arguments = entry.get("arguments", {})
                tool_calls.append(
                    {
                        "id": str(entry.get("id") or f"call_{index}"),
                        "type": "function",
                        "function": {
                            "name": str(entry["name"]),
                            "arguments": json.dumps(arguments),
                        },
                    }
                )
            message["tool_calls"] = tool_calls
            message["content"] = result.get("content")
            finish_reason = "tool_calls"
        else:
            if result is None:
                content = ""
            elif isinstance(result, str):
                content = result
            else:
                content = json.dumps(result)
            message["content"] = content
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [{"message": message, "finish_reason": finish_reason}],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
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


class _SSEStream(httpx.AsyncByteStream):
    """Async byte stream for scripted SSE responses, with an optional gate."""

    def __init__(
        self,
        frames: list[bytes],
        *,
        pause_after: int | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self._frames = frames
        self._pause_after = pause_after
        self._gate = gate

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, frame in enumerate(self._frames):
            if (
                self._gate is not None
                and self._pause_after is not None
                and index >= self._pause_after
            ):
                await self._gate.wait()
            yield frame


def _sse_frame(payload: dict[str, Any] | str) -> bytes:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    return f"data: {data}\n\n".encode()


def _text_chunks(text: str, size: int) -> list[str]:
    if not text:
        return []
    return [text[index : index + size] for index in range(0, len(text), size)]


def make_streaming_serving_llm(
    settings: Settings,
    handler: ServingHandler,
    *,
    cache: LLMCache | None = None,
    calls: list[dict[str, Any]] | None = None,
    reasoning: str = "internal reasoning that must not leak",
    chunk_size: int = 12,
    pause_after: int | None = None,
    gate: asyncio.Event | None = None,
) -> LLMClient:
    """Like :func:`make_serving_llm`, but answers ``stream=true`` with SSE.

    Reasoning and content are split into small chunks; tool calls are emitted
    as fragmented argument deltas. ``pause_after``/``gate`` suspend the SSE
    byte stream after a frame count (used for cancellation tests).
    """

    def transport_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if calls is not None:
            calls.append(payload)
        prompt = identify_serving_prompt(payload)
        data = last_user_data(payload)
        result = handler(payload, prompt, data)
        if isinstance(result, httpx.Response):
            return result
        tool_mode = (
            isinstance(result, dict)
            and "tool_calls" in result
            and prompt == "serving_agent_system_v1"
        )
        if tool_mode:
            raw_calls = list(result["tool_calls"])
            content = result.get("content")
            message: dict[str, Any] = {
                "role": "assistant",
                "content": content,
                "reasoning_content": reasoning,
                "tool_calls": [
                    {
                        "id": str(entry.get("id") or f"call_{index}"),
                        "type": "function",
                        "function": {
                            "name": str(entry["name"]),
                            "arguments": json.dumps(entry.get("arguments", {})),
                        },
                    }
                    for index, entry in enumerate(raw_calls)
                ],
            }
            finish_reason = "tool_calls"
        else:
            raw_calls = []
            if result is None:
                content = ""
            elif isinstance(result, str):
                content = result
            else:
                content = json.dumps(result)
            message = {
                "role": "assistant",
                "content": content,
                "reasoning_content": reasoning,
            }
            finish_reason = "stop"
        usage = {
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
        if not payload.get("stream"):
            return httpx.Response(
                200,
                json={
                    "model": payload["model"],
                    "choices": [{"message": message, "finish_reason": finish_reason}],
                    "usage": usage,
                },
            )
        model = payload["model"]
        frames: list[bytes] = []

        def delta_frame(delta: dict[str, Any], finish: str | None = None) -> bytes:
            return _sse_frame(
                {
                    "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
            )

        for piece in _text_chunks(reasoning, chunk_size):
            frames.append(delta_frame({"reasoning_content": piece}))
        for piece in _text_chunks(str(content or ""), chunk_size):
            frames.append(delta_frame({"content": piece}))
        for index, entry in enumerate(raw_calls):
            arguments = json.dumps(entry.get("arguments", {}))
            split_at = max(1, len(arguments) // 2)
            frames.append(
                delta_frame(
                    {
                        "tool_calls": [
                            {
                                "index": index,
                                "id": str(entry.get("id") or f"call_{index}"),
                                "type": "function",
                                "function": {
                                    "name": str(entry["name"]),
                                    "arguments": arguments[:split_at],
                                },
                            }
                        ]
                    }
                )
            )
            frames.append(
                delta_frame(
                    {
                        "tool_calls": [
                            {
                                "index": index,
                                "function": {"arguments": arguments[split_at:]},
                            }
                        ]
                    }
                )
            )
        frames.append(
            _sse_frame(
                {
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                    "usage": usage,
                }
            )
        )
        frames.append(_sse_frame("[DONE]"))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_SSEStream(frames, pause_after=pause_after, gate=gate),
        )

    return LLMClient(
        settings,
        cache=cache,
        client=httpx.AsyncClient(transport=httpx.MockTransport(transport_handler)),
        backoff_base=0.0,
    )


MAPPING_GRID = [
    [
        "Chapters & Sections of the Income-tax Act, 2025",
        "Chapters & Sections of the Income-tax Act, 2025",
        "Page",
        "Parallel",
    ],
    [
        "Section No.",
        "Chapter No., Chapter heading and Section heading",
        "No.",
        "Section(s) of Income-tax Act, 1961",
    ],
    ["[10-30]", "CHAPTER XI TEST CHAPTER", "84", ""],
    ["10", "Incomes not included in total income.", "84", "10"],
    ["15", "Deductions.", "86", "15"],
    ["20", "Special deduction.", "88", "20 21"],
    ["25", "Consolidated provision A.", "90", "44"],
    ["26", "Consolidated provision B.", "91", "44"],
    ["30", "New levy.", "92", ""],
]

SECTION_10_TEXT = (
    "Incomes not included in total income. 10. (1) Agricultural income shall be exempt from "
    "total income for an Individual or HUF. (2) The exemption applies to specified agricultural "
    "income only. Provided that the exemption is limited to specified agricultural income. "
    "Provided further that nothing in this section applies to business income. "
    "Explanation.-Agricultural income includes income from farming."
)
SECTION_15_TEXT = (
    "Deductions. 15. (1) An assessee shall be allowed a deduction in respect of payments made "
    "under the new regime. (2) The deduction shall be claimed in the prescribed form. "
    "Provided that no deduction shall be allowed unless the return is furnished within the "
    "prescribed time. Provided further that the deduction shall not exceed the specified limit. "
    'Explanation.-The term "assessee" means a person liable to pay tax.'
)
SECTION_20_TEXT = (
    "Special deduction. 20. (1) A Company shall be allowed a special deduction for the "
    "specified business. (2) The deduction is subject to section 15 and the audit report shall "
    "be in Form 3CD. (3) The deduction shall be computed in the prescribed manner."
)
SECTION_25_TEXT = (
    "Consolidated provision A. 25. (1) A firm shall be allowed a deduction for capital "
    "expenditure. (2) The allowance shall be claimed in the prescribed manner."
)
SECTION_26_TEXT = (
    "Consolidated provision B. 26. (1) A company shall be allowed a deduction for capital "
    "expenditure. (2) The allowance shall be claimed in the prescribed manner."
)
SECTION_30_TEXT = (
    "New levy. 30. (1) A new levy applies to specified transactions carried out by a Company. "
    "(2) The levy shall be paid within the prescribed time."
)


def build_serving_doc() -> SourceDocument:
    blocks = [
        text_block("#/texts/0", "Comparative mapping table", page=12, label="caption"),
        table_block("#/tables/0", MAPPING_GRID, page=12),
        text_block("#/texts/1", "CHAPTER XI TEST CHAPTER", page=84),
        text_block("#/texts/2", SECTION_10_TEXT, page=84),
        text_block("#/texts/3", SECTION_15_TEXT, page=86),
        text_block("#/texts/4", "15 Rule 163, Income Tax Rules, 2026.", page=86, label="list_item"),
        text_block("#/texts/5", SECTION_20_TEXT, page=88),
        text_block("#/texts/6", SECTION_25_TEXT, page=90),
        text_block("#/texts/7", SECTION_26_TEXT, page=91),
        text_block("#/texts/8", SECTION_30_TEXT, page=92),
    ]
    return make_document(blocks, doc_id="doc-serving")


def add_note(
    storage: Storage,
    settings: Settings,
    *,
    uid: str,
    kind: str,
    title: str,
    content: str,
    statute_code: str = "ITA_2025",
    section_number: str | None = "10",
    source_uid: str = "ITA_2025:SEC:10",
    applicability: Applicability | None = None,
    embed: bool = True,
) -> None:
    """Add a MemoryNote node + chunk + SUMMARIZES edge to a learned KB."""
    note = MemoryNote(
        uid=uid,
        kind=kind,  # type: ignore[arg-type]
        statute_code=statute_code,
        title=title,
        markdown_content=content,
        source_uids=[source_uid],
        doc_id="doc-serving",
        section_number=section_number,
        applicability=applicability,
        method="llm",
        confidence=0.9,
    )
    chunk = note.to_chunk()
    storage.fts.index_chunks([chunk])
    if embed:
        vector = lexical_vector(
            f"{chunk.metadata.context_header}\n{chunk.title}\n{chunk.statute_code}\n"
            f"{chunk.markdown_content}",
            settings.embedding_dim,
        )
        storage.vector.upsert([chunk], [vector])
    storage.graph.upsert_node(
        GraphNode(
            uid=uid,
            label="MemoryNote",
            properties={
                "kind": kind,
                "title": title,
                "method": "llm",
                "confidence": 0.9,
                "source_doc_id": "doc-serving",
                "has_full_text": True,
                "stub": False,
            },
        )
    )
    storage.graph.upsert_edge(
        GraphEdge(
            source_uid=uid,
            target_uid=source_uid,
            edge_type="SUMMARIZES",
            key=f"summarizes:{uid}",
            properties={"kind": kind, "method": "llm"},
        )
    )


async def build_serving_kb(
    tmp_path: Path,
    *,
    settings: Settings | None = None,
    name: str = "serving",
) -> tuple[Storage, Settings, SourceDocument]:
    """Learn the synthetic serving document offline + add notes/concepts."""
    effective_settings = settings if settings is not None else make_settings()
    storage = make_storage(tmp_path, name)
    agent = LearningAgent(
        storage,
        settings=effective_settings,
        embeddings=make_lexical_embeddings(effective_settings),
    )
    doc = build_serving_doc()
    report = await agent.learn_document(doc, run_id="serving-learn", mode="off")
    assert report.status == "completed", report
    # Memory notes + applicability (soft boost) + concept graph extras.
    add_note(
        storage,
        effective_settings,
        uid="ITA_2025:MEM:SEC-10-summary",
        kind="summary",
        title="Section 10 summary",
        content="Section 10 exempts specified agricultural income for Individuals and HUFs.",
        applicability=Applicability(
            statute_year="2025",
            assessment_year="AY 2026-27",
            taxpayer_categories=["Individual", "HUF"],
            regime="new",
        ),
        section_number="10",
        source_uid="ITA_2025:SEC:10",
    )
    add_note(
        storage,
        effective_settings,
        uid="ITA_2025:MEM:TBL-0001-fact-01",
        kind="table_fact",
        title="Agricultural exemption limit",
        content="The agricultural exemption is limited to specified agricultural income.",
        applicability=Applicability(
            statute_year="2025",
            assessment_year="AY 2026-27",
            taxpayer_categories=["Individual"],
            regime="new",
        ),
        section_number="10",
        source_uid="ITA_2025:SEC:10",
    )
    storage.graph.upsert_node(
        GraphNode(
            uid="CONCEPT:exempt-income",
            label="Concept",
            properties={"name": "Exempt income", "slug": "exempt-income", "facet": False},
        )
    )
    storage.graph.upsert_edge(
        GraphEdge(
            source_uid="ITA_2025:SEC:10",
            target_uid="CONCEPT:exempt-income",
            edge_type="TAGGED_WITH",
            properties={"confidence": 0.9, "evidence": "agricultural income exempt"},
        )
    )
    # A rule stub implementing Form 3CD for neighborhood/form tests.
    rule_node = storage.graph.get_node("ITR_2026:RULE:163")
    if rule_node is None:
        storage.graph.upsert_node(
            GraphNode(
                uid="ITR_2026:RULE:163",
                label="Rule",
                properties={
                    "title": "Rule 163",
                    "method": "deterministic",
                    "stub": True,
                    "has_full_text": False,
                },
            )
        )
    storage.graph.upsert_node(
        GraphNode(
            uid="ITR_2026:FORM:3CD",
            label="Form",
            properties={
                "title": "Form 3CD",
                "method": "deterministic",
                "stub": True,
                "has_full_text": False,
            },
        )
    )
    storage.graph.upsert_edge(
        GraphEdge(
            source_uid="ITR_2026:RULE:163",
            target_uid="ITR_2026:FORM:3CD",
            edge_type="PRESCRIBES",
            properties={"reference_text": "Form 3CD"},
        )
    )
    return storage, effective_settings, doc


def make_chunk(
    uid: str,
    *,
    markdown_content: str,
    statute_code: str = "ITA_2025",
    entity_type: str = "section",
    title: str = "",
    metadata: ChunkMetadata | None = None,
) -> Chunk:
    return Chunk(
        uid=uid,
        doc_id="doc-chunk-test",
        statute_code=statute_code,
        entity_type=entity_type,  # type: ignore[arg-type]
        title=title,
        markdown_content=markdown_content,
        metadata=metadata or ChunkMetadata(),
    )
