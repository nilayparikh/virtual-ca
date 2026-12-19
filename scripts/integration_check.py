"""Live integration check against the configured gateway (embeddings + LLM).

Steps:
1. ``/models`` endpoint + chat / JSON-mode / tool-call / streaming smoke for
   ``qwen3.8-flash-next``.
2. Embeddings dimensionality validation (2,560 dims by default).
3. Mini offline learn on the trimmed hierarchy fixture (live embeddings + LLM)
   → ``query`` and streamed ``ask`` with the live LLM → every ``[uid]`` citation
   resolves to a retrieved context block and deterministic verification passes.
4. Optional full reference-bundle learn report + ``stats``
   (``--real-bundle [PATH]``; expensive — loads/embeds the real 910-page bundle).

Exit code is non-zero when any required step fails. API keys are never printed
and error messages are redacted. Usage::

    .\\.venv\\Scripts\\python.exe scripts\\integration_check.py
    .\\.venv\\Scripts\\python.exe scripts\\integration_check.py --real-bundle --real-bundle-mode off
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import chromadb
import httpx

from virtual_ca.app import collect_stats, stats_summary
from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient, LLMDelta
from virtual_ca.config import Settings
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.models import Answer
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.serving.events import AgentEvent
from virtual_ca.storage.factory import Storage, create_local_storage

DEFAULT_FIXTURE = Path("tests/fixtures/docling_hierarchy.json")
# Directory form: learn_bundle loads the dir (metadata.json-aware), matching CLI behavior.
DEFAULT_REAL_BUNDLE = Path("data/examples/income-tax-bare-2025-india/proprietary")

ECHO_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "echo_value",
        "description": "Echo the provided value back to the caller.",
        "parameters": {
            "type": "object",
            "properties": {"value": {"type": "string", "description": "Value to echo."}},
            "required": ["value"],
            "additionalProperties": False,
        },
    },
}


@dataclass
class StepResult:
    """Outcome of one integration check step."""

    name: str
    status: str  # passed | failed | skipped
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "metrics": self.metrics,
        }


@dataclass
class IntegrationReport:
    generated_at: str
    steps: list[StepResult]

    @property
    def passed(self) -> bool:
        return all(step.status != "failed" for step in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "passed": self.passed,
            "steps": [step.to_dict() for step in self.steps],
        }


def _secrets(settings: Settings) -> list[str]:
    values = [
        settings.embedding_api_key_value,
        settings.llm_api_key.get_secret_value().strip(),
    ]
    return [value for value in values if value]


def _redact(text: str, settings: Settings) -> str:
    redacted = text
    for secret in _secrets(settings):
        redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _safe_exception(exc: BaseException, settings: Settings) -> str:
    return _redact(f"{type(exc).__name__}: {exc}", settings)[:500]


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _make_storage(root: Path, settings: Settings, name: str) -> Storage:
    root.mkdir(parents=True, exist_ok=True)
    return create_local_storage(
        root,
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"integration_{name}_{os.getpid()}",
        embedding_dim=settings.embedding_dim,
        sessions_db_path=root / "sessions.db",
    )


async def check_models_endpoint(
    settings: Settings,
    client: httpx.AsyncClient,
) -> StepResult:
    """Verify ``/models`` lists the configured LLM model."""
    try:
        url = f"{settings.llm_base_url}/models"
        headers: dict[str, str] = {}
        key = settings.llm_api_key_effective
        if key:
            headers["Authorization"] = f"Bearer {key}"
        response = await client.get(url, headers=headers)
        if response.status_code != 200:
            detail = _redact(response.text[:200], settings)
            return StepResult(
                "models_endpoint",
                "failed",
                f"HTTP {response.status_code}: {detail}",
            )
        body = response.json()
        data = body.get("data") if isinstance(body, dict) else None
        model_ids: list[str] = []
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    model_ids.append(entry["id"])
        if not model_ids:
            return StepResult("models_endpoint", "failed", "models endpoint returned no model ids")
        found = any(
            identifier == settings.llm_model or settings.llm_model in identifier
            for identifier in model_ids
        )
        if not found:
            return StepResult(
                "models_endpoint",
                "failed",
                f"configured model {settings.llm_model!r} not listed ({len(model_ids)} models)",
            )
        return StepResult(
            "models_endpoint",
            "passed",
            f"configured model {settings.llm_model} listed ({len(model_ids)} model(s))",
            {"model_count": len(model_ids), "configured_model_found": True},
        )
    except Exception as exc:
        return StepResult("models_endpoint", "failed", _safe_exception(exc, settings))


async def check_llm_smoke(settings: Settings, llm: LLMClient) -> StepResult:
    """Chat + JSON-mode + tool-call smoke against the configured model."""
    metrics: dict[str, Any] = {}
    try:
        json_response = await llm.chat(
            [
                {
                    "role": "system",
                    "content": 'Reply with JSON: {"ok": true, "text": "short answer"}',
                },
                {
                    "role": "user",
                    "content": "Is section 80C of the 2025 Act in force from 1-Apr-2026?",
                },
            ],
            prompt_version="integration_chat_smoke_v1",
            json_mode=True,
            temperature=0.0,
            max_output_tokens=256,
            cache=False,
        )
        content = _strip_json_fences(json_response.content or "")
        parsed: Any = json.loads(content)
        if not isinstance(parsed, dict) or parsed.get("ok") is not True:
            return StepResult(
                "llm_smoke",
                "failed",
                f"JSON-mode response missing ok=true: {content[:200]}",
            )
        metrics["json_mode_ok"] = True
        metrics["json_prompt_tokens"] = json_response.usage.prompt_tokens

        tool_response = await llm.chat(
            [
                {
                    "role": "system",
                    "content": (
                        "You are a tool-use smoke test. You must call the echo_value tool "
                        "with the requested value."
                    ),
                },
                {"role": "user", "content": "Call echo_value with value 'ok'."},
            ],
            prompt_version="integration_tool_smoke_v1",
            tools=[ECHO_TOOL],
            tool_choice={"type": "function", "function": {"name": "echo_value"}},
            temperature=0.0,
            max_output_tokens=256,
            cache=False,
        )
        tool_names = [call.name for call in tool_response.tool_calls]
        metrics["tool_calls"] = tool_names
        echo_call = next(
            (call for call in tool_response.tool_calls if call.name == "echo_value"), None
        )
        if echo_call is None:
            return StepResult(
                "llm_smoke",
                "failed",
                f"tool-call smoke returned no echo_value call (got {tool_names})",
                metrics,
            )
        if "value" not in echo_call.arguments:
            return StepResult(
                "llm_smoke",
                "failed",
                f"echo_value tool arguments missing 'value': {echo_call.arguments}",
                metrics,
            )
        metrics["tool_call_args"] = echo_call.arguments
        return StepResult(
            "llm_smoke",
            "passed",
            f"chat JSON-mode ok; tool call {echo_call.name}({echo_call.arguments})",
            metrics,
        )
    except Exception as exc:
        return StepResult("llm_smoke", "failed", _safe_exception(exc, settings), metrics)


async def check_llm_stream(settings: Settings, llm: LLMClient) -> StepResult:
    """Verify streamed chat: SSE deltas when supported, JSON fallback otherwise."""
    deltas: list[LLMDelta] = []

    async def on_delta(delta: LLMDelta) -> None:
        deltas.append(delta)

    try:
        response = await llm.chat(
            [
                {
                    "role": "system",
                    "content": "Answer in one short sentence.",
                },
                {
                    "role": "user",
                    "content": "What does section 15 of the Income-tax Act, 2025 provide?",
                },
            ],
            prompt_version="integration_stream_smoke_v1",
            temperature=0.0,
            max_output_tokens=128,
            cache=False,
            stream=True,
            on_delta=on_delta,
        )
        content = (response.content or "").strip()
        if not content:
            return StepResult("llm_stream", "failed", "streamed chat returned empty content")
        content_deltas = [delta for delta in deltas if delta.kind == "content"]
        reasoning_deltas = [delta for delta in deltas if delta.kind == "reasoning"]
        resets = [delta for delta in deltas if delta.kind == "reset"]
        metrics: dict[str, Any] = {
            "streaming_used": bool(content_deltas),
            "delta_count": len(deltas),
            "content_delta_count": len(content_deltas),
            "reasoning_delta_count": len(reasoning_deltas),
            "reset_count": len(resets),
            "response_chars": len(content),
            "usage": response.usage.model_dump(mode="json"),
        }
        if content_deltas:
            streamed = "".join(delta.text for delta in content_deltas).strip()
            if streamed != content:
                return StepResult(
                    "llm_stream",
                    "failed",
                    "streamed content deltas did not reconstruct the response content",
                    metrics,
                )
            if reasoning_deltas:
                metrics["reasoning_delta_count"] = len(reasoning_deltas)
            return StepResult(
                "llm_stream",
                "passed",
                (
                    f"streamed {len(content_deltas)} content delta(s) and "
                    f"{len(reasoning_deltas)} reasoning delta(s)"
                ),
                metrics,
            )
        return StepResult(
            "llm_stream",
            "passed",
            "gateway returned a non-streamed response (client fallback path works)",
            metrics,
        )
    except Exception as exc:
        return StepResult("llm_stream", "failed", _safe_exception(exc, settings))


async def check_embeddings(settings: Settings, embeddings: EmbeddingsClient) -> StepResult:
    """Validate embedding dimensionality and query embedding."""
    try:
        started = time.perf_counter()
        vectors = await embeddings.embed_documents(
            [
                "Deduction under section 15 of the Income-tax Act, 2025.",
                "The second proviso limits the deduction to the specified limit.",
            ]
        )
        if len(vectors) != 2:
            return StepResult(
                "embeddings_dim",
                "failed",
                f"expected 2 vectors, got {len(vectors)}",
            )
        for index, vector in enumerate(vectors):
            if len(vector) != settings.embedding_dim:
                return StepResult(
                    "embeddings_dim",
                    "failed",
                    f"vector {index} dimension {len(vector)} != expected {settings.embedding_dim}",
                )
            if not all(isinstance(value, float) for value in vector):
                return StepResult("embeddings_dim", "failed", "vector contains non-float values")
        query_vector = await embeddings.embed_query("deduction under section 15")
        if len(query_vector) != settings.embedding_dim:
            return StepResult(
                "embeddings_dim",
                "failed",
                f"query vector dimension {len(query_vector)} != expected {settings.embedding_dim}",
            )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        return StepResult(
            "embeddings_dim",
            "passed",
            f"document + query embeddings are {len(query_vector)}-dimensional",
            {"dim": len(query_vector), "latency_ms": latency_ms},
        )
    except Exception as exc:
        return StepResult("embeddings_dim", "failed", _safe_exception(exc, settings))


async def check_mini_pipeline(
    settings: Settings,
    llm: LLMClient,
    embeddings: EmbeddingsClient,
    *,
    fixture: Path,
    work_dir: Path,
    learn_mode: str = "auto",
) -> StepResult:
    """Mini learn (trimmed fixture) → query/ask with live LLM → citations valid."""
    metrics: dict[str, Any] = {}
    if not await asyncio.to_thread(fixture.is_file):
        return StepResult("mini_learn_ask", "failed", f"fixture not found: {fixture}")
    storage = _make_storage(work_dir / "mini_kb", settings, "mini")
    try:
        learner = LearningAgent(
            storage,
            settings=settings,
            llm=llm if learn_mode != "off" else None,
            embeddings=embeddings,
        )
        learn_started = time.perf_counter()
        reports = await learner.learn_bundle(
            fixture,
            statute_override="ITA_2025",
            mode=learn_mode,  # type: ignore[arg-type]
            run_id="integration-mini",
        )
        learn_ms = round((time.perf_counter() - learn_started) * 1000.0, 1)
        metrics["learn_ms"] = learn_ms
        if not reports:
            return StepResult("mini_learn_ask", "failed", "mini learn produced no reports", metrics)
        report = reports[0]
        metrics.update(
            {
                "learn_status": report.status,
                "learn_counts": dict(report.counts),
                "learn_llm_calls": report.llm_calls,
                "learn_rejected": len(report.rejected),
            }
        )
        if report.status != "completed":
            return StepResult(
                "mini_learn_ask",
                "failed",
                f"mini learn status {report.status!r} (error={report.error})",
                metrics,
            )
        if report.counts.get("chunks", 0) <= 0:
            return StepResult("mini_learn_ask", "failed", "mini learn committed no chunks", metrics)

        serving = ServingAgent(
            storage,
            settings=settings,
            llm=llm,
            embeddings=embeddings,
        )
        try:
            query_started = time.perf_counter()
            query = await serving.query("What does section 15 say about salaries?")
            query_ms = round((time.perf_counter() - query_started) * 1000.0, 1)
            query_uids = [block.uid for block in query.blocks]
            metrics["query_ms"] = query_ms
            metrics["query_block_count"] = len(query.blocks)
            if not query.blocks:
                return StepResult(
                    "mini_learn_ask", "failed", "query returned no context blocks", metrics
                )
            if "ITA_2025:SEC:15" not in query_uids:
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    "query context did not include ITA_2025:SEC:15",
                    metrics,
                )

            ask_started = time.perf_counter()
            stream_events: list[AgentEvent] = []
            streamed_answer = ""
            async for event in serving.ask_stream(
                "I am an individual under the new regime for AY 2026-27. "
                "What does section 15 say about the second proviso? Cite the UID.",
                session_id="integration-session",
            ):
                stream_events.append(event)
                if event.type == "answer_reset":
                    streamed_answer = ""
                elif event.type == "answer_delta":
                    streamed_answer += str(event.data.get("text", ""))
            ask_ms = round((time.perf_counter() - ask_started) * 1000.0, 1)
            event_types = [event.type for event in stream_events]
            terminal = [event for event in stream_events if event.type in ("done", "error")]
            metrics["stream_event_types"] = sorted(set(event_types))
            metrics["stream_answer_deltas"] = event_types.count("answer_delta")
            metrics["stream_terminal_events"] = len(terminal)
            if len(terminal) != 1 or terminal[0].type != "done":
                if terminal:
                    detail = f"terminal={terminal[0].type}: {terminal[0].data.get('message')}"
                else:
                    detail = "no terminal event"
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    f"ask_stream did not finish with done ({detail})",
                    metrics,
                )
            answer = Answer.model_validate(terminal[0].data["answer"])
            if streamed_answer.strip() != answer.answer:
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    "streamed draft did not match the final verified answer",
                    metrics,
                )
            context_uids = {block.uid for block in answer.blocks}
            unresolved = [
                citation.uid for citation in answer.citations if citation.uid not in context_uids
            ]
            metrics.update(
                {
                    "ask_ms": ask_ms,
                    "answer_verification_passed": answer.verification.passed,
                    "answer_hard_failures": [
                        failure.code for failure in answer.verification.hard_failures
                    ],
                    "citations": [citation.uid for citation in answer.citations],
                    "unresolved_citations": unresolved,
                    "hot_path_llm_calls": answer.llm_calls,
                    "tools": [entry["name"] for entry in answer.trace.get("tools", [])],
                    "repairs": int(answer.trace.get("repairs", 0)),
                }
            )
            if not answer.verification.passed:
                codes = ", ".join(metrics["answer_hard_failures"])
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    f"deterministic verification failed after repair: {codes}",
                    metrics,
                )
            if not answer.citations:
                return StepResult(
                    "mini_learn_ask", "failed", "live answer contained no [uid] citations", metrics
                )
            if unresolved:
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    f"unresolved citations: {unresolved}",
                    metrics,
                )
            if not answer.answer.strip():
                return StepResult("mini_learn_ask", "failed", "live answer was empty", metrics)

            session = storage.sessions.load("integration-session")
            if session is None:
                return StepResult(
                    "mini_learn_ask", "failed", "STM session was not persisted", metrics
                )
            metrics["session_turns"] = len(session.turns)
            metrics["profile"] = {
                slot: getattr(session.profile, slot).value
                for slot in (
                    "assessee_type",
                    "tax_regime",
                    "assessment_year",
                    "residential_status",
                )
                if getattr(session.profile, slot) is not None
            }
            metrics["active_section"] = session.active_context.active_section

            stats = collect_stats(storage)
            metrics["stats"] = dict(stats_summary(stats))
            if stats.get("documents", 0) < 1 or stats.get("chunks", 0) < 1:
                return StepResult(
                    "mini_learn_ask",
                    "failed",
                    "stats report no committed documents/chunks",
                    metrics,
                )
        finally:
            await serving.close()

        return StepResult(
            "mini_learn_ask",
            "passed",
            (
                f"learn {report.status} ({report.counts.get('chunks', 0)} chunks, "
                f"{report.llm_calls} LLM calls); query {len(query.blocks)} blocks; "
                f"answer verified with {len(answer.citations)} citation(s) "
                f"in {answer.llm_calls} hot-path call(s), {metrics.get('repairs', 0)} repair(s), "
                f"{metrics.get('stream_answer_deltas', 0)} streamed delta(s)"
            ),
            metrics,
        )
    except Exception as exc:
        return StepResult("mini_learn_ask", "failed", _safe_exception(exc, settings), metrics)
    finally:
        storage.close()


async def check_real_bundle(
    settings: Settings,
    llm: LLMClient,
    embeddings: EmbeddingsClient,
    *,
    bundle: Path,
    work_dir: Path,
    mode: str = "off",
) -> StepResult:
    """Optional full reference-bundle learn report + stats."""
    metrics: dict[str, Any] = {}
    if not await asyncio.to_thread(bundle.exists):
        return StepResult("real_bundle", "failed", f"reference bundle not found: {bundle}")
    storage = _make_storage(work_dir / "real_kb", settings, "real")
    try:
        learner = LearningAgent(
            storage,
            settings=settings,
            llm=llm if mode != "off" else None,
            embeddings=embeddings,
        )
        started = time.perf_counter()
        reports = await learner.learn_bundle(
            bundle,
            mode=mode,  # type: ignore[arg-type]
            run_id="integration-real-bundle",
        )
        elapsed_s = round(time.perf_counter() - started, 1)
        metrics["elapsed_s"] = elapsed_s
        if not reports:
            return StepResult(
                "real_bundle", "failed", "real-bundle learn produced no reports", metrics
            )
        failed = [report for report in reports if report.status not in ("completed", "unchanged")]
        metrics["report_statuses"] = [report.status for report in reports]
        metrics["reports"] = [
            {
                "doc_id": report.doc_id,
                "status": report.status,
                "counts": dict(report.counts),
                "llm_calls": report.llm_calls,
                "warnings": len(report.warnings),
                "rejected": len(report.rejected),
            }
            for report in reports
        ]
        if failed:
            statuses = ", ".join(report.status for report in failed)
            return StepResult(
                "real_bundle", "failed", f"real-bundle learn failures: {statuses}", metrics
            )
        stats = collect_stats(storage)
        metrics["stats"] = dict(stats_summary(stats))
        if stats.get("documents", 0) < 1 or stats.get("chunks", 0) < 1:
            return StepResult(
                "real_bundle", "failed", "real-bundle stats report no documents/chunks", metrics
            )
        return StepResult(
            "real_bundle",
            "passed",
            (
                f"{len(reports)} report(s) in {elapsed_s}s; "
                f"{stats.get('documents', 0)} document(s), {stats.get('chunks', 0)} chunk(s), "
                f"{stats.get('nodes', 0)} nodes, {stats.get('edges', 0)} edges, "
                f"{stats.get('sections', 0)} sections"
            ),
            metrics,
        )
    except Exception as exc:
        return StepResult("real_bundle", "failed", _safe_exception(exc, settings), metrics)
    finally:
        storage.close()


async def run_integration_check(
    settings: Settings,
    *,
    llm: LLMClient | None = None,
    embeddings: EmbeddingsClient | None = None,
    http_client: httpx.AsyncClient | None = None,
    fixture: Path | None = None,
    real_bundle: Path | None = None,
    real_bundle_mode: str = "off",
    mini_learn_mode: str = "auto",
    work_dir: Path | None = None,
) -> IntegrationReport:
    """Run all required + optional live integration checks."""
    owns_llm = llm is None
    owns_embeddings = embeddings is None
    owns_http = http_client is None
    llm_client = llm if llm is not None else LLMClient(settings, cache=None)
    embeddings_client = embeddings if embeddings is not None else EmbeddingsClient(settings)
    http = (
        http_client
        if http_client is not None
        else httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_seconds))
    )
    temp_context: tempfile.TemporaryDirectory[str] | None = None
    if work_dir is None:
        temp_context = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        effective_work_dir = Path(temp_context.name)
    else:
        effective_work_dir = Path(work_dir)
        await asyncio.to_thread(effective_work_dir.mkdir, parents=True, exist_ok=True)
    steps: list[StepResult] = []
    try:
        steps.append(await check_models_endpoint(settings, http))
        steps.append(await check_llm_smoke(settings, llm_client))
        steps.append(await check_llm_stream(settings, llm_client))
        steps.append(await check_embeddings(settings, embeddings_client))
        steps.append(
            await check_mini_pipeline(
                settings,
                llm_client,
                embeddings_client,
                fixture=fixture if fixture is not None else DEFAULT_FIXTURE,
                work_dir=effective_work_dir,
                learn_mode=mini_learn_mode,
            )
        )
        if real_bundle is None:
            steps.append(
                StepResult(
                    "real_bundle",
                    "skipped",
                    "optional step skipped (pass --real-bundle [PATH] to enable)",
                )
            )
        else:
            steps.append(
                await check_real_bundle(
                    settings,
                    llm_client,
                    embeddings_client,
                    bundle=real_bundle,
                    work_dir=effective_work_dir,
                    mode=real_bundle_mode,
                )
            )
    finally:
        if owns_llm:
            await llm_client.close()
        if owns_embeddings:
            await embeddings_client.close()
        if owns_http:
            await http.aclose()
        if temp_context is not None:
            temp_context.cleanup()
    return IntegrationReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        steps=steps,
    )


def format_report(report: IntegrationReport) -> str:
    """Format the integration report for terminal output (keys already redacted)."""
    lines = ["Virtual CA — Live Integration Check"]
    for step in report.steps:
        marker = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}.get(
            step.status, step.status.upper()
        )
        lines.append(f"[{marker}] {step.name}: {step.detail}")
    lines.append(f"integration: {'PASS' if report.passed else 'FAIL'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Virtual CA live integration check")
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="trimmed fixture bundle for the mini learn/ask step",
    )
    parser.add_argument(
        "--mini-learn-mode",
        choices=["auto", "off"],
        default="auto",
        help="LLM mode for the mini learn step (default auto)",
    )
    parser.add_argument(
        "--real-bundle",
        nargs="?",
        const=str(DEFAULT_REAL_BUNDLE),
        default=None,
        metavar="PATH",
        help="optional full reference-bundle learn report + stats (expensive)",
    )
    parser.add_argument(
        "--real-bundle-mode",
        choices=["off", "auto"],
        default="off",
        help="LLM mode for the optional real-bundle learn (default off)",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="optional directory for temporary KBs (default: an auto-cleaned temp dir)",
    )
    parser.add_argument("--report", type=Path, help="write the JSON report to this path")
    parser.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)
    settings = Settings()
    report = asyncio.run(
        run_integration_check(
            settings,
            fixture=args.fixture,
            real_bundle=Path(args.real_bundle) if args.real_bundle else None,
            real_bundle_mode=args.real_bundle_mode,
            mini_learn_mode=args.mini_learn_mode,
            work_dir=args.work_dir,
        )
    )
    payload = report.to_dict()
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
