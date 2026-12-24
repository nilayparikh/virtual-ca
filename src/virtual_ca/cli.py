"""Console entry point for the ``virtual-ca`` command.

Subcommands:
- ``learn`` — deterministic + validated LLM enrichment (auto/off/full, budget,
  dry-run, report).
- ``query`` — context blocks only, no LLM (RRF + graph + parent-document context expansion).
- ``ask`` — grounded cited answer + verification (+ STM session).
- ``chat`` — interactive persistent session (``--session-id``,
  ``--new-session``, ``--reset-session``).
- ``stats`` — local KB counts (docs, sections, rules, forms, edges, chunks,
  notes/concepts).
- ``review`` — pending rejected/low-confidence proposals.
- ``export-kb`` — export the local KB as a portable directory or ``.zip``.
- ``import-kb`` — validate and atomically import an exported KB package.
- ``ui`` — serve the optional local web UI on a chosen host/port.
- ``mcp`` — serve the optional MCP Streamable HTTP endpoint (default port 8001).
- ``version``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from virtual_ca import __version__
from virtual_ca.app import collect_stats, stats_summary
from virtual_ca.clients.embeddings import EmbeddingsClient
from virtual_ca.clients.llm import LLMClient, LLMError
from virtual_ca.config import Settings, get_settings
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.mcp import McpOptions
from virtual_ca.models import Answer, ContextBlock, InfoPackRecord, QueryResult
from virtual_ca.net import is_loopback_host
from virtual_ca.packs.agent import PackAgent
from virtual_ca.packs.models import (
    PackLoadError,
    PackNotFoundError,
    PackReport,
    PackResetReport,
    PackValidationError,
)
from virtual_ca.serving.agent import ServingAgent
from virtual_ca.serving.stm import STMService
from virtual_ca.storage.factory import Storage, create_storage
from virtual_ca.storage.local.transfer import (
    KBTransferError,
    export_kb,
    import_kb,
)
from virtual_ca.web import UiOptions

logger = logging.getLogger(__name__)

_LEARNED_STATUSES = ("completed", "dry_run", "partial", "budget_exhausted")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``virtual-ca`` CLI."""
    parser = build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.version or args.command == "version":
        print(f"virtual-ca {__version__}")
        return 0
    if args.command == "learn":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return asyncio.run(run_learn_command(args, settings, storage))
        finally:
            storage.close()
    if args.command == "review":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return run_review_command(args, storage)
        finally:
            storage.close()
    if args.command == "query":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return asyncio.run(run_query_command(args, settings, storage))
        finally:
            storage.close()
    if args.command == "ask":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return asyncio.run(run_ask_command(args, settings, storage))
        finally:
            storage.close()
    if args.command == "chat":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return asyncio.run(run_chat_command(args, settings, storage))
        finally:
            storage.close()
    if args.command == "stats":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return run_stats_command(args, storage)
        finally:
            storage.close()
    if args.command == "pack":
        settings = get_settings()
        storage = create_storage(settings)
        try:
            return asyncio.run(run_pack_command(args, settings, storage))
        finally:
            storage.close()
    if args.command == "export-kb":
        return run_export_kb_command(args, get_settings())
    if args.command == "import-kb":
        return run_import_kb_command(args, get_settings())
    if args.command == "ui":
        return run_ui_command(args, get_settings())
    if args.command == "mcp":
        return run_mcp_command(args, get_settings())
    parser.print_help(sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="virtual-ca", description="Virtual CA — Income Tax GraphRAG"
    )
    parser.add_argument("--version", action="store_true", help="print the package version")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("version", help="print the package version")

    learn = subparsers.add_parser(
        "learn", help="load an offline bundle and commit knowledge (deterministic + LLM)"
    )
    learn.add_argument("bundle", type=Path, help="bundle directory or single .json/.md file")
    learn.add_argument("--statute", help="override the inferred statute code (e.g. ITA_2025)")
    learn.add_argument(
        "--llm",
        choices=["off", "auto", "full"],
        default=None,
        help="LLM enrichment mode (default: LEARN_LLM_MODE, i.e. auto)",
    )
    learn.add_argument("--force", action="store_true", help="re-learn even when unchanged")
    learn.add_argument(
        "--dry-run", action="store_true", help="compute and validate without committing"
    )
    learn.add_argument(
        "--limit-sections",
        type=int,
        default=None,
        help="cap the number of enriched sections in this run (cost/debug control)",
    )
    learn.add_argument(
        "--report",
        type=Path,
        default=None,
        help="write the JSON learning report(s) to this path",
    )

    query = subparsers.add_parser("query", help="retrieve provenance-rich context blocks (no LLM)")
    query.add_argument("question", help="question or search text")
    query.add_argument("--top-k", type=int, default=None, help="number of hits to retrieve")
    query.add_argument("--json", action="store_true", help="emit JSON")
    query.add_argument("--statute", help="hard-filter retrieval to a statute code (e.g. ITA_2025)")
    query.add_argument("--session-id", help="session id for STM working memory")

    ask = subparsers.add_parser("ask", help="ask a grounded, cited question (LLM)")
    ask.add_argument("question", help="question to answer")
    ask.add_argument("--top-k", type=int, default=None, help="number of hits to retrieve")
    ask.add_argument("--json", action="store_true", help="emit JSON")
    ask.add_argument("--session-id", help="persistent session id for STM")
    ask.add_argument("--show-trace", action="store_true", help="print retrieval/tool/STM trace")
    ask.add_argument("--statute", help="hard-filter retrieval to a statute code")
    ask.add_argument(
        "--max-tool-calls",
        type=int,
        default=None,
        help="max tool calls in the reasoning loop (0 disables tools; default SERVING_MAX_TOOL_CALLS)",
    )

    chat = subparsers.add_parser("chat", help="interactive grounded chat with STM session")
    chat.add_argument("--session-id", help="session id to use (default: 'default')")
    chat.add_argument(
        "--new-session", action="store_true", help="start a new random persistent session"
    )
    chat.add_argument(
        "--reset-session", action="store_true", help="delete the selected session before chatting"
    )
    chat.add_argument(
        "--max-tool-calls",
        type=int,
        default=None,
        help="max tool calls per turn in the reasoning loop (0 disables tools; default SERVING_MAX_TOOL_CALLS)",
    )

    stats = subparsers.add_parser("stats", help="show local KB statistics")
    stats.add_argument("--json", action="store_true", help="emit JSON")

    review = subparsers.add_parser(
        "review", help="list pending rejected/low-confidence proposals in the review queue"
    )
    review.add_argument("--json", action="store_true", help="emit JSON")

    export_kb_parser = subparsers.add_parser(
        "export-kb",
        help="export the local KB as a portable directory or .zip (close other processes first)",
    )
    export_kb_parser.add_argument(
        "destination", type=Path, help="output directory or .zip archive path"
    )
    sessions_group = export_kb_parser.add_mutually_exclusive_group()
    sessions_group.add_argument(
        "--sessions",
        dest="sessions",
        action="store_true",
        default=False,
        help="include STM sessions.db in the package",
    )
    sessions_group.add_argument(
        "--no-sessions",
        dest="sessions",
        action="store_false",
        help="exclude STM sessions (default; recommended for privacy)",
    )
    export_kb_parser.add_argument("--json", action="store_true", help="emit JSON")

    import_kb_parser = subparsers.add_parser(
        "import-kb",
        help="validate and atomically import a KB export directory or .zip",
    )
    import_kb_parser.add_argument("source", type=Path, help="exported KB directory or .zip archive")
    import_kb_parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing non-empty target KB",
    )
    import_kb_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the package and report target state without importing",
    )
    import_kb_parser.add_argument("--json", action="store_true", help="emit JSON")

    pack = subparsers.add_parser(
        "pack",
        help="learn and manage mandatory/developmental information packs (supplementary to statute)",
    )
    pack_sub = pack.add_subparsers(dest="pack_command")

    pack_validate = pack_sub.add_parser(
        "validate", help="validate a pack directory/.zip without writing to the KB"
    )
    pack_validate.add_argument("path", type=Path, help="pack directory or .zip archive")
    pack_validate.add_argument("--json", action="store_true", help="emit JSON")

    pack_learn = pack_sub.add_parser(
        "learn", help="learn a pack; same pack_id replaces the previous pack"
    )
    pack_learn.add_argument("path", type=Path, help="pack directory or .zip archive")
    pack_learn.add_argument(
        "--dry-run", action="store_true", help="validate and report planned changes without writing"
    )
    pack_learn.add_argument(
        "--report", type=Path, default=None, help="write the JSON learning report to this path"
    )
    pack_learn.add_argument("--json", action="store_true", help="emit JSON")

    pack_list = pack_sub.add_parser("list", help="list learned information packs")
    pack_list.add_argument(
        "--track",
        choices=["mandatory", "developmental"],
        default=None,
        help="filter packs by learning track",
    )
    pack_list.add_argument("--json", action="store_true", help="emit JSON")

    pack_show = pack_sub.add_parser("show", help="show one learned information pack")
    pack_show.add_argument("pack_id", help="pack identifier, e.g. HRA_EXEMPTION")
    pack_show.add_argument("--json", action="store_true", help="emit JSON")

    pack_remove = pack_sub.add_parser("remove", help="remove one learned information pack")
    pack_remove.add_argument("pack_id", help="pack identifier to remove")
    pack_remove.add_argument("--yes", action="store_true", help="confirm removal")
    pack_remove.add_argument(
        "--dry-run", action="store_true", help="report what would be removed without writing"
    )
    pack_remove.add_argument("--json", action="store_true", help="emit JSON")

    pack_reset = pack_sub.add_parser(
        "reset", help="hard reset: forget all mandatory/developmental packs (or one track)"
    )
    pack_reset.add_argument(
        "--track",
        choices=["mandatory", "developmental"],
        default=None,
        help="reset only this track (default: both tracks)",
    )
    pack_reset.add_argument("--yes", action="store_true", help="confirm hard reset")
    pack_reset.add_argument(
        "--dry-run", action="store_true", help="report what would be removed without writing"
    )
    pack_reset.add_argument("--json", action="store_true", help="emit JSON")

    ui = subparsers.add_parser("ui", help="serve the local web UI (requires the [web] extra)")
    ui.add_argument(
        "--host",
        default=None,
        help="bind address (default: WEB_HOST, i.e. 127.0.0.1; non-loopback needs --allow-remote)",
    )
    ui.add_argument(
        "--port",
        type=_ui_port,
        default=None,
        help="port to listen on (default: WEB_PORT, i.e. 8000)",
    )
    ui.add_argument(
        "--open",
        action="store_true",
        help="open the UI in the default browser once the server is ready",
    )
    ui.add_argument(
        "--allow-thinking",
        action="store_true",
        help="allow ephemeral model reasoning diagnostics in the UI (or set WEB_ALLOW_THINKING=true)",
    )
    ui.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow binding to a non-loopback host (no authentication is provided)",
    )

    mcp = subparsers.add_parser(
        "mcp", help="serve the MCP Streamable HTTP endpoint (requires the [mcp] extra)"
    )
    mcp.add_argument(
        "--host",
        default=None,
        help="bind address (default: MCP_HOST, i.e. 127.0.0.1; non-loopback needs --allow-remote)",
    )
    mcp.add_argument(
        "--port",
        type=_ui_port,
        default=None,
        help="port to listen on (default: MCP_PORT, i.e. 8001)",
    )
    mcp.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow binding to a non-loopback host (no authentication is provided)",
    )
    return parser


def _ui_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


# --------------------------------------------------------------------- learn


async def run_learn_command(
    args: argparse.Namespace,
    settings: Settings,
    storage: Storage,
    *,
    llm: LLMClient | None = None,
    embeddings: EmbeddingsClient | None = None,
) -> int:
    """Execute the ``learn`` subcommand against injected settings/storage."""
    mode = args.llm or settings.learn_llm_mode
    agent = LearningAgent(storage, settings=settings, llm=llm, embeddings=embeddings)
    try:
        reports = await agent.learn_bundle(
            args.bundle,
            statute_override=args.statute,
            mode=mode,
            force=args.force,
            dry_run=args.dry_run,
            limit_sections=args.limit_sections,
        )
    except (NotImplementedError, ValueError) as exc:
        print(f"virtual-ca learn: error: {exc}", file=sys.stderr)
        return 2
    report_path = getattr(args, "report", None)
    if report_path is not None:
        path = Path(report_path)
        payload = [report.model_dump(mode="json") for report in reports]
        await asyncio.to_thread(_write_report, path, payload)
        print(f"report written to {path}")
    for report in reports:
        if report.status in _LEARNED_STATUSES:
            print(
                f"learned {report.doc_id} (run {report.run_id}, status {report.status}, "
                f"llm mode {report.model or 'off'})"
            )
            for key, value in sorted(report.counts.items()):
                print(f"  {key}: {value}")
            if report.llm_calls or report.llm_cache_hits:
                print(
                    f"  llm: {report.llm_calls} call(s), {report.llm_cache_hits} cache hit(s), "
                    f"{report.token_usage.prompt_tokens} prompt / "
                    f"{report.token_usage.completion_tokens} completion tokens, "
                    f"~${report.estimated_cost_usd:.4f}"
                )
            if report.budget_limit is not None:
                print(f"  budget: {report.budget_used}/{report.budget_limit} LLM call(s)")
        else:
            print(f"skipped/failed {report.doc_id}: {report.status}")
        for warning in report.warnings:
            print(f"  warning: {warning}")
        for rejected in report.rejected:
            print(f"  rejected: {rejected}", file=sys.stderr)
    return 0 if all(report.status != "failed" for report in reports) else 1


def _write_report(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# -------------------------------------------------------------------- review


def run_review_command(args: argparse.Namespace, storage: Storage) -> int:
    """Execute the ``review`` subcommand (list pending review-queue items)."""
    items = storage.ledger.list_review_items(status="pending")
    if getattr(args, "json", False):
        payload = [item.model_dump(mode="json") for item in items]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("no pending review items")
        return 0
    for item in items:
        print(
            f"#{item.id} [{item.stage}] {item.item_id} (run {item.run_id}): "
            f"{item.reason or item.status}"
        )
    return 0


# --------------------------------------------------------------- query / ask


def _format_block(block: ContextBlock) -> str:
    tier = block.authority_tier or "unknown"
    header = (
        f"[{block.uid}] ({tier}, {block.statute_code}, {block.entity_type}, "
        f"has_full_text={str(block.has_full_text).lower()})"
    )
    if block.title:
        header += f" {block.title}"
    lines = [header]
    if block.context_header:
        lines.append(f"  context: {block.context_header}")
    if block.mapping_type:
        lines.append(f"  mapping_type: {block.mapping_type}")
    if block.mapping_remarks:
        lines.append(f"  mapping_remarks: {block.mapping_remarks}")
    if block.page_range:
        lines.append(f"  pages: {block.page_range[0]}-{block.page_range[1]}")
    lines.append(block.markdown_content.strip())
    return "\n".join(lines)


async def run_query_command(
    args: argparse.Namespace,
    settings: Settings,
    storage: Storage,
    *,
    embeddings: EmbeddingsClient | None = None,
) -> int:
    """Execute the ``query`` subcommand (context blocks only, no LLM)."""
    agent = ServingAgent(storage, settings=settings, embeddings=embeddings)
    try:
        result: QueryResult = await agent.query(
            args.question,
            top_k=args.top_k,
            statute_code=getattr(args, "statute", None),
            session_id=args.session_id,
        )
    except ValueError as exc:
        print(f"virtual-ca query: error: {exc}", file=sys.stderr)
        return 2
    finally:
        await agent.close()
    if getattr(args, "json", False):
        print(result.model_dump_json(indent=2))
        return 0
    if not result.blocks:
        print("no matching context blocks found")
        return 0
    for index, block in enumerate(result.blocks):
        if index:
            print("")
        print(_format_block(block))
    return 0


def _format_answer(answer: Answer, *, show_trace: bool = False) -> str:
    lines = [answer.answer]
    if answer.citations:
        lines.append("")
        lines.append("citations: " + ", ".join(citation.uid for citation in answer.citations))
    if answer.session_id:
        lines.append(f"session: {answer.session_id}")
    verification = answer.verification
    if verification.passed:
        lines.append("verification: passed")
    else:
        lines.append("verification: FAILED")
        for failure in verification.hard_failures:
            detail = f" ({failure.detail})" if failure.detail else ""
            lines.append(f"  - {failure.code}: {failure.message}{detail}")
    for warning in answer.warnings:
        lines.append(f"warning: {warning}")
    if show_trace:
        lines.append("")
        lines.append("trace:")
        lines.append(json.dumps(answer.trace, ensure_ascii=False, indent=2))
    return "\n".join(lines)


async def run_ask_command(
    args: argparse.Namespace,
    settings: Settings,
    storage: Storage,
    *,
    llm: LLMClient | None = None,
    embeddings: EmbeddingsClient | None = None,
) -> int:
    """Execute the ``ask`` subcommand against injected settings/storage."""
    agent = ServingAgent(storage, settings=settings, llm=llm, embeddings=embeddings)
    try:
        answer = await agent.ask(
            args.question,
            top_k=args.top_k,
            statute_code=getattr(args, "statute", None),
            session_id=args.session_id,
            max_tool_calls=getattr(args, "max_tool_calls", None),
        )
    except (LLMError, ValueError) as exc:
        print(f"virtual-ca ask: error: {exc}", file=sys.stderr)
        return 2
    finally:
        await agent.close()
    if getattr(args, "json", False):
        print(answer.model_dump_json(indent=2))
        return 0
    print(_format_answer(answer, show_trace=getattr(args, "show_trace", False)))
    return 0


# ---------------------------------------------------------------------- chat


async def run_chat_command(
    args: argparse.Namespace,
    settings: Settings,
    storage: Storage,
    *,
    llm: LLMClient | None = None,
    embeddings: EmbeddingsClient | None = None,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> int:
    """Execute the interactive ``chat`` subcommand (persistent STM session)."""
    read = input_fn if input_fn is not None else input
    write = output_fn if output_fn is not None else print
    stm = STMService(storage.sessions, settings)
    base_session_id = getattr(args, "session_id", None) or "default"
    if getattr(args, "reset_session", False):
        removed = storage.sessions.delete(base_session_id)
        write(f"session {base_session_id} reset" if removed else f"session {base_session_id} empty")
    if getattr(args, "new_session", False):
        session_id = stm.new_session_id()
        write(f"session: {session_id}")
    else:
        session_id = base_session_id
    write(f"chatting in session {session_id} (type 'exit' to quit)")

    agent = ServingAgent(storage, settings=settings, llm=llm, embeddings=embeddings)
    try:
        while True:
            try:
                line = read("you> ")
            except (EOFError, KeyboardInterrupt):
                break
            question = line.strip()
            if not question:
                continue
            if question.lower() in {"exit", "quit", ":q", "/exit", "/quit"}:
                break
            if question.lower() in {"reset", "/reset"}:
                storage.sessions.delete(session_id)
                write("session reset")
                continue
            try:
                answer = await agent.ask(
                    question,
                    session_id=session_id,
                    max_tool_calls=getattr(args, "max_tool_calls", None),
                )
            except (LLMError, ValueError) as exc:
                write(f"error: {exc}")
                continue
            write(_format_answer(answer))
    finally:
        await agent.close()
    return 0


# --------------------------------------------------------------------- stats


def run_stats_command(
    args: argparse.Namespace,
    storage: Storage,
    *,
    out: TextIO | None = None,
) -> int:
    """Execute the ``stats`` subcommand."""
    stream = out if out is not None else sys.stdout
    stats = collect_stats(storage)
    if getattr(args, "json", False):
        stream.write(json.dumps(stats, ensure_ascii=False, indent=2) + "\n")
        return 0
    for key, value in stats_summary(stats):
        stream.write(f"{key}: {value}\n")
    return 0


# ---------------------------------------------------------------------- pack


def _pack_error(subcommand: str, exc: Exception, err: TextIO) -> int:
    errors = exc.errors if isinstance(exc, PackValidationError) else [str(exc)]
    first = errors[0] if errors else "invalid information pack"
    err.write(f"virtual-ca pack {subcommand}: error: {first}\n")
    for extra in errors[1:]:
        err.write(f"  - {extra}\n")
    return 2


def _pack_heading(report: PackReport) -> str:
    revision = f" rev {report.revision}" if report.revision else ""
    track = f" [{report.track}]" if report.track else ""
    return f"{report.pack_id}{track}{revision}"


def _write_pack_report_text(report: PackReport, stream: TextIO) -> None:
    heading = _pack_heading(report)
    if report.status == "valid":
        stream.write(f"valid pack {heading}: {report.title or ''}\n")
    elif report.status == "skipped":
        stream.write(f"skipped pack {heading}: unchanged fingerprint {report.fingerprint}\n")
    elif report.status == "dry_run":
        action = "replace existing pack" if report.replaced else "add new pack"
        stream.write(f"dry-run: would learn pack {heading} ({action}): {report.title or ''}\n")
    else:
        replaced = " (replaced previous pack)" if report.replaced else ""
        stream.write(f"learned pack {heading}{replaced}: {report.title or ''}\n")
    for key in (
        "documents",
        "units",
        "tables",
        "facts",
        "links",
        "anchors",
        "chunks",
        "nodes",
        "edges",
        "embeddings",
    ):
        if key in report.counts:
            stream.write(f"  {key}: {report.counts[key]}\n")
    for warning in report.warnings:
        stream.write(f"  warning: {warning}\n")


def _write_reset_report_text(report: PackResetReport, stream: TextIO) -> None:
    scope = report.track or "all tracks"
    prefix = "dry-run: would remove" if report.dry_run else "reset"
    stream.write(f"{prefix} information packs ({scope})\n")
    stream.write(f"  packs: {report.packs_removed}\n")
    stream.write(f"  chunks: {report.chunks_removed}\n")
    stream.write(f"  vectors: {report.vectors_removed}\n")
    stream.write(f"  nodes: {report.nodes_removed}\n")
    stream.write(f"  edges: {report.edges_removed}\n")
    if report.removed_pack_ids:
        stream.write("  pack_ids: " + ", ".join(report.removed_pack_ids) + "\n")
    for warning in report.warnings:
        stream.write(f"  warning: {warning}\n")


async def run_pack_command(
    args: argparse.Namespace,
    settings: Settings,
    storage: Storage,
    *,
    embeddings: EmbeddingsClient | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Execute the ``pack`` subcommands (validate/learn/list/show/remove/reset)."""
    stream = out if out is not None else sys.stdout
    err_stream = err if err is not None else sys.stderr
    subcommand = getattr(args, "pack_command", None)
    if subcommand is None:
        err_stream.write("virtual-ca pack: error: a subcommand is required\n")
        return 2
    agent = PackAgent(storage, settings=settings, embeddings=embeddings)

    if subcommand == "validate":
        try:
            report = agent.validate(args.path)
        except (PackLoadError, PackValidationError) as exc:
            return _pack_error("validate", exc, err_stream)
        if getattr(args, "json", False):
            stream.write(report.model_dump_json(indent=2) + "\n")
        else:
            _write_pack_report_text(report, stream)
        return 0

    if subcommand == "learn":
        try:
            report = await agent.learn(args.path, dry_run=bool(getattr(args, "dry_run", False)))
        except (PackLoadError, PackValidationError) as exc:
            return _pack_error("learn", exc, err_stream)
        report_path = getattr(args, "report", None)
        if report_path is not None:
            path = Path(report_path)
            await asyncio.to_thread(_write_report, path, report.model_dump(mode="json"))
            stream.write(f"report written to {path}\n")
        if getattr(args, "json", False):
            stream.write(report.model_dump_json(indent=2) + "\n")
        else:
            _write_pack_report_text(report, stream)
        return 0

    if subcommand == "list":
        records = agent.list_packs(track=getattr(args, "track", None))
        if getattr(args, "json", False):
            payload = [record.model_dump(mode="json") for record in records]
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            return 0
        if not records:
            stream.write("no learned information packs\n")
            return 0
        for record in records:
            revision = record.revision or "-"
            stream.write(
                f"{record.pack_id} [{record.track}] rev {revision} - {record.title} "
                f"({record.unit_count} units, {record.fact_count} facts, "
                f"{record.anchor_count} anchors, {len(record.chunk_uids)} chunks)\n"
            )
        return 0

    if subcommand == "show":
        pack_record: InfoPackRecord | None = agent.get_pack(args.pack_id)
        if pack_record is None:
            err_stream.write(f"virtual-ca pack show: error: pack not found: {args.pack_id}\n")
            return 1
        if getattr(args, "json", False):
            stream.write(pack_record.model_dump_json(indent=2) + "\n")
            return 0
        stream.write(f"pack_id: {pack_record.pack_id}\n")
        stream.write(f"track: {pack_record.track}\n")
        stream.write(f"title: {pack_record.title}\n")
        stream.write(f"revision: {pack_record.revision or '-'}\n")
        stream.write(f"issuer: {pack_record.issuer or '-'}\n")
        if pack_record.summary:
            stream.write(f"summary: {pack_record.summary}\n")
        stream.write(f"fingerprint: {pack_record.fingerprint}\n")
        stream.write(f"learned_at: {pack_record.learned_at.isoformat()}\n")
        stream.write(f"documents: {len(pack_record.documents)}\n")
        for document in pack_record.documents:
            stream.write(
                f"  - {document.get('document_id')}: {document.get('title')} "
                f"(doc_id {document.get('doc_id')}, units {document.get('unit_count')}, "
                f"facts {document.get('fact_count')})\n"
            )
        chunks = storage.fts.get_many(pack_record.chunk_uids)
        facts = [chunk for chunk in chunks if chunk.metadata.unit_kind == "fact"]
        if facts:
            stream.write("facts:\n")
            for chunk in facts:
                value = chunk.metadata.fact_value
                unit = chunk.metadata.fact_unit or ""
                anchors = ", ".join(chunk.metadata.anchors) or "(none)"
                stream.write(
                    f"  - {chunk.metadata.fact_key} = {value} {unit}".rstrip()
                    + f" (anchors: {anchors}) [{chunk.uid}]\n"
                )
        return 0

    if subcommand == "remove":
        dry_run = bool(getattr(args, "dry_run", False))
        if not dry_run and not getattr(args, "yes", False):
            err_stream.write(
                "virtual-ca pack remove: error: refusing to remove without --yes "
                "(use --dry-run to preview)\n"
            )
            return 2
        try:
            report = agent.remove(args.pack_id, dry_run=dry_run)
        except PackNotFoundError as exc:
            err_stream.write(f"virtual-ca pack remove: error: {exc}\n")
            return 1
        if getattr(args, "json", False):
            stream.write(report.model_dump_json(indent=2) + "\n")
        else:
            prefix = "dry-run: would remove" if dry_run else "removed"
            stream.write(f"{prefix} pack {_pack_heading(report)}: {report.title or ''}\n")
            for key in ("packs", "chunks", "vectors", "nodes"):
                if key in report.counts:
                    stream.write(f"  {key}: {report.counts[key]}\n")
            for warning in report.warnings:
                stream.write(f"  warning: {warning}\n")
        return 0

    if subcommand == "reset":
        dry_run = bool(getattr(args, "dry_run", False))
        if not dry_run and not getattr(args, "yes", False):
            err_stream.write(
                "virtual-ca pack reset: error: refusing hard reset without --yes "
                "(use --dry-run to preview)\n"
            )
            return 2
        reset_report = agent.reset(track=getattr(args, "track", None), dry_run=dry_run)
        if getattr(args, "json", False):
            stream.write(reset_report.model_dump_json(indent=2) + "\n")
        else:
            _write_reset_report_text(reset_report, stream)
        return 0

    err_stream.write(f"virtual-ca pack: error: unknown subcommand {subcommand!r}\n")
    return 2


# ----------------------------------------------------------- export-kb / import-kb


def _print_counts(stream: TextIO, counts: dict[str, int]) -> None:
    for key in (
        "documents",
        "chunks",
        "vectors",
        "nodes",
        "edges",
        "learning_runs",
        "llm_cache",
        "sessions",
    ):
        if key in counts:
            stream.write(f"  {key}: {counts[key]}\n")


def run_export_kb_command(
    args: argparse.Namespace,
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Execute the ``export-kb`` subcommand."""
    stream = out if out is not None else sys.stdout
    err_stream = err if err is not None else sys.stderr
    try:
        report = export_kb(
            settings,
            args.destination,
            include_sessions=bool(getattr(args, "sessions", False)),
        )
    except KBTransferError as exc:
        err_stream.write(f"virtual-ca export-kb: error: {exc}\n")
        return 2
    if getattr(args, "json", False):
        stream.write(report.model_dump_json(indent=2) + "\n")
        return 0
    stream.write(
        f"exported KB from {report.source} to {report.destination} "
        f"({report.format}, {report.size_bytes} bytes, "
        f"sessions={'included' if report.includes_sessions else 'excluded'})\n"
    )
    _print_counts(stream, report.meta.counts)
    for warning in report.warnings:
        stream.write(f"warning: {warning}\n")
    return 0


def run_import_kb_command(
    args: argparse.Namespace,
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Execute the ``import-kb`` subcommand."""
    stream = out if out is not None else sys.stdout
    err_stream = err if err is not None else sys.stderr
    try:
        report = import_kb(
            settings,
            args.source,
            force=bool(getattr(args, "force", False)),
            dry_run=bool(getattr(args, "dry_run", False)),
        )
    except KBTransferError as exc:
        err_stream.write(f"virtual-ca import-kb: error: {exc}\n")
        return 2
    if getattr(args, "json", False):
        stream.write(report.model_dump_json(indent=2) + "\n")
        return 0
    if report.dry_run:
        stream.write(
            f"dry-run: package {report.source} ({report.format}) is valid for {report.target}\n"
        )
        if report.requires_force:
            stream.write("target KB is non-empty; pass --force to replace it\n")
    else:
        action = "replaced" if report.replaced_existing else "imported"
        stream.write(
            f"{action} KB at {report.target} from {report.source} "
            f"({report.format}, "
            f"sessions={'included' if report.includes_sessions else 'excluded'})\n"
        )
    _print_counts(stream, report.counts)
    for warning in report.warnings:
        stream.write(f"warning: {warning}\n")
    return 0


# ------------------------------------------------------------------------- ui


def run_ui_command(
    args: argparse.Namespace,
    settings: Settings,
    *,
    server_runner: Callable[[Settings, UiOptions], int] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Validate ``ui`` options and start the local web server (lazy extra import)."""
    err_stream = err if err is not None else sys.stderr
    host = (getattr(args, "host", None) or settings.web_host or "").strip()
    port = getattr(args, "port", None)
    if port is None:
        port = settings.web_port
    if not host:
        err_stream.write("virtual-ca ui: error: host must not be empty\n")
        return 2
    options = UiOptions(
        host=host,
        port=int(port),
        open_browser=bool(getattr(args, "open", False)),
        allow_remote=bool(getattr(args, "allow_remote", False)),
        allow_thinking=bool(getattr(args, "allow_thinking", False)) or settings.web_allow_thinking,
    )
    if not is_loopback_host(options.host) and not options.allow_remote:
        err_stream.write(
            f"virtual-ca ui: error: refusing to bind non-loopback host {options.host!r} "
            "without --allow-remote (the UI has no authentication)\n"
        )
        return 2
    runner: Callable[[Settings, UiOptions], int] | None = server_runner
    if runner is None:
        try:
            from virtual_ca.web.runner import run_ui_server as imported_runner
        except ImportError as exc:
            err_stream.write(
                "virtual-ca ui: error: web UI dependencies are not installed "
                f'({exc}). Install them with: pip install -e ".[web]"\n'
            )
            return 2
        runner = imported_runner
    try:
        return int(runner(settings, options))
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        return 0


def run_mcp_command(
    args: argparse.Namespace,
    settings: Settings,
    *,
    server_runner: Callable[[Settings, McpOptions], int] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Validate ``mcp`` options and start the MCP server (lazy extra import)."""
    err_stream = err if err is not None else sys.stderr
    host = (getattr(args, "host", None) or settings.mcp_host or "").strip()
    port = getattr(args, "port", None)
    if port is None:
        port = settings.mcp_port
    if not host:
        err_stream.write("virtual-ca mcp: error: host must not be empty\n")
        return 2
    options = McpOptions(
        host=host,
        port=int(port),
        allow_remote=bool(getattr(args, "allow_remote", False)),
    )
    if not is_loopback_host(options.host) and not options.allow_remote:
        err_stream.write(
            f"virtual-ca mcp: error: refusing to bind non-loopback host {options.host!r} "
            "without --allow-remote (the MCP server has no authentication)\n"
        )
        return 2
    runner: Callable[[Settings, McpOptions], int] | None = server_runner
    if runner is None:
        try:
            from virtual_ca.mcp.runner import run_mcp_server as imported_runner
        except ImportError as exc:
            err_stream.write(
                "virtual-ca mcp: error: MCP dependencies are not installed "
                f'({exc}). Install them with: pip install -e ".[mcp]"\n'
            )
            return 2
        runner = imported_runner
    try:
        return int(runner(settings, options))
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
