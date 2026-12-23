"""FastAPI application factory for the local Virtual CA web UI.

The server is a single-process bridge over one shared :class:`VirtualCA`
instance (embedded Chroma/SQLite are not safe for multiple workers). It has no
authentication and binds loopback by default: mutating API requests reject
cross-origin ``Origin`` headers, body size and message lengths are bounded,
and all responses carry a strict same-origin Content-Security-Policy.

Endpoints:
- ``GET /``, ``GET /graph``, ``GET /static/*`` — zero-build static frontend
- ``GET /api/capabilities`` — feature gates and defaults (no secrets)
- ``GET /api/stats`` — knowledge-base statistics
- ``GET /api/graph/overview``, ``/api/graph/search``, ``/api/graph/neighborhood``,
  ``/api/graph/chunk`` — bounded read-only graph explorer views
- ``POST /api/sessions``, ``GET /api/sessions/{id}``, ``DELETE /api/sessions/{id}``
- ``POST /api/chat/stream`` — SSE bridge for ``ask`` and context-only ``query``
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.serving.attachments import MAX_CHAT_BODY_BYTES
from virtual_ca.serving.events import AgentEvent
from virtual_ca.serving.inspection import (
    DEFAULT_NEIGHBORHOOD_NODES,
    DEFAULT_SEARCH_LIMIT,
    MAX_NEIGHBORHOOD_NODES,
    MAX_QUERY_CHARS,
    MAX_SEARCH_LIMIT,
    MAX_UID_CHARS,
    Direction,
    GraphChunk,
    GraphInspector,
    GraphNeighborhood,
    GraphOverview,
    GraphSearchResult,
    build_graph_chunk,
)
from virtual_ca.web.schemas import (
    MAX_MESSAGE_CHARS,
    MAX_TOP_K,
    CapabilitiesResponse,
    ChatRequest,
    SessionDeletedResponse,
    SessionResponse,
    StatsResponse,
    ThinkingLevelOption,
    validate_session_id,
)
from virtual_ca.web.streaming import iter_sse_frames

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    ),
)
_TOGGLE_NAMES = ["streaming", "thinking", "trace", "sources", "session", "raw_events"]


def _origin_matches_host(origin: str, host: str) -> bool:
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return False
    return parts.netloc.lower() == host.strip().lower()


class WebGuardMiddleware:
    """Same-origin guard, body limit and security headers for the web app."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", ""))
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                raw_headers = list(message.get("headers", []))
                existing = {key.decode("latin-1").lower() for key, _ in raw_headers}
                for name, value in _SECURITY_HEADERS:
                    if name.lower() not in existing:
                        raw_headers.append((name.encode("latin-1"), value.encode("latin-1")))
                if "cache-control" not in existing:
                    if path.startswith("/api/"):
                        raw_headers.append((b"cache-control", b"no-store"))
                    elif path.startswith("/static/"):
                        # Revalidate bundled assets so UI updates are not masked by a
                        # heuristically cached app.js/styles.css (ETag still yields 304).
                        raw_headers.append((b"cache-control", b"no-cache"))
                message["headers"] = raw_headers
            await send(message)

        if method in _MUTATING_METHODS and path.startswith("/api/"):
            origin = headers.get("origin")
            if origin is not None and not _origin_matches_host(origin, headers.get("host", "")):
                response = JSONResponse(
                    {"detail": "cross-origin requests are not allowed"}, status_code=403
                )
                await response(scope, receive, send_with_headers)
                return

        raw_length = headers.get("content-length")
        if raw_length is not None:
            try:
                length = int(raw_length)
            except ValueError:
                length = 0
            if length > self.max_body_bytes:
                response = JSONResponse(
                    {"detail": f"request body exceeds {self.max_body_bytes} bytes"},
                    status_code=413,
                )
                await response(scope, receive, send_with_headers)
                return

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Catch unhandled route errors inside Starlette's outer error
            # middleware so the generic 500 still carries the security headers
            # and no-store cache policy. Responses that already started (e.g. a
            # broken SSE stream) cannot be replaced, so re-raise those.
            if response_started:
                raise
            logger.exception("unhandled web error")
            response = JSONResponse({"detail": "internal server error"}, status_code=500)
            await response(scope, receive, send_with_headers)


def _invalid_session_id(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _session_or_400(session_id: str) -> str:
    try:
        return validate_session_id(session_id)
    except ValueError as exc:
        raise _invalid_session_id(exc) from exc


def _split_csv(value: str | None) -> list[str] | None:
    """Split a comma-separated query filter into trimmed items (blank → None)."""
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


async def _query_event_source(
    virtual_ca: VirtualCA, payload: ChatRequest, session_id: str
) -> AsyncIterator[AgentEvent]:
    """Synthesize the standard event contract for context-only ``query`` mode."""
    yield AgentEvent(
        type="turn_started",
        data={
            "question": payload.message,
            "session_id": session_id,
            "mode": "query",
            "streaming": False,
            "thinking": False,
        },
    )
    yield AgentEvent(type="stage", data={"name": "retrieval", "status": "start"})
    started = time.perf_counter()
    try:
        result = await virtual_ca.query(
            payload.message,
            top_k=payload.top_k,
            statute_code=payload.statute_code,
            session_id=session_id,
        )
    except Exception as exc:
        yield AgentEvent(
            type="error",
            data={"message": str(exc) or "query failed", "kind": type(exc).__name__},
        )
        return
    duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
    yield AgentEvent(
        type="stage",
        data={
            "name": "retrieval",
            "status": "done",
            "blocks": len(result.blocks),
            "duration_ms": duration_ms,
        },
    )
    yield AgentEvent(
        type="done",
        data={"mode": "query", "result": result.model_dump(mode="json")},
    )


def create_app(
    virtual_ca: VirtualCA,
    *,
    allow_thinking: bool | None = None,
    heartbeat_seconds: float = 15.0,
    max_body_bytes: int = MAX_CHAT_BODY_BYTES,
) -> FastAPI:
    """Build the FastAPI app for one :class:`VirtualCA` instance.

    ``allow_thinking`` defaults to ``settings.web_allow_thinking`` and gates the
    ephemeral ``thinking`` event channel in addition to the per-request toggle.
    ``max_body_bytes`` defaults to the Ask-mode attachment body cap
    (:data:`~virtual_ca.serving.attachments.MAX_CHAT_BODY_BYTES`).
    """
    settings = virtual_ca.settings
    thinking_allowed = settings.web_allow_thinking if allow_thinking is None else allow_thinking
    session_locks: dict[str, asyncio.Lock] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await virtual_ca.close()

    app = FastAPI(
        title="Virtual CA",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.virtual_ca = virtual_ca
    app.state.allow_thinking = thinking_allowed
    app.state.heartbeat_seconds = heartbeat_seconds
    app.state.session_locks = session_locks
    app.add_middleware(WebGuardMiddleware, max_body_bytes=max_body_bytes)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Never echo request values (attachment text/base64 could be sensitive
        # or huge); return only location/type/message.
        errors = [
            {
                "loc": list(error.get("loc", ())),
                "msg": str(error.get("msg", "invalid value")),
                "type": str(error.get("type", "value_error")),
            }
            for error in exc.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    # ------------------------------------------------------------ static UI

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        index_path = STATIC_DIR / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=500, detail="web UI assets are missing")
        return FileResponse(
            index_path,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/graph", include_in_schema=False)
    async def graph_page() -> FileResponse:
        graph_path = STATIC_DIR / "graph.html"
        if not graph_path.is_file():
            raise HTTPException(status_code=500, detail="graph UI assets are missing")
        return FileResponse(
            graph_path,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # -------------------------------------------------------- capabilities

    @app.get("/api/capabilities", response_model=CapabilitiesResponse)
    async def capabilities() -> CapabilitiesResponse:
        return CapabilitiesResponse(
            version=__version__,
            llm_enabled=settings.llm_enabled,
            llm_model=settings.llm_model,
            thinking_allowed=thinking_allowed,
            thinking_levels=[
                ThinkingLevelOption(**option) for option in settings.thinking_level_options()
            ],
            defaults={
                "mode": "ask",
                "stream": True,
                "thinking": False,
                "thinking_level": settings.llm_thinking_level,
                "max_tool_calls": settings.serving_max_tool_calls,
                "top_k": settings.default_query_top_k,
                "statute_code": None,
            },
            limits={
                "message_chars": MAX_MESSAGE_CHARS,
                "top_k": MAX_TOP_K,
                "max_body_bytes": max_body_bytes,
                "heartbeat_seconds": int(max(heartbeat_seconds, 0)),
                "context_window_tokens": settings.llm_context_window_tokens,
            },
            toggles=list(_TOGGLE_NAMES),
        )

    @app.get("/api/stats", response_model=StatsResponse)
    async def stats() -> StatsResponse:
        return StatsResponse(stats=virtual_ca.stats())

    # ---------------------------------------------------------- graph explorer

    @app.get("/api/graph/overview", response_model=GraphOverview)
    async def graph_overview() -> GraphOverview:
        return GraphInspector(virtual_ca.storage).overview()

    @app.get("/api/graph/search", response_model=GraphSearchResult)
    async def graph_search(
        q: Annotated[str, Query(max_length=MAX_QUERY_CHARS)] = "",
        label: Annotated[str | None, Query(max_length=64)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_SEARCH_LIMIT)] = DEFAULT_SEARCH_LIMIT,
    ) -> GraphSearchResult:
        try:
            return GraphInspector(virtual_ca.storage).search(q, label=label, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/graph/neighborhood", response_model=GraphNeighborhood)
    async def graph_neighborhood(
        uid: Annotated[str, Query(min_length=1, max_length=MAX_UID_CHARS)],
        hops: Annotated[int, Query(ge=1, le=2)] = 1,
        direction: Direction = "both",
        labels: Annotated[str | None, Query(max_length=512)] = None,
        edge_types: Annotated[str | None, Query(max_length=512)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_NEIGHBORHOOD_NODES)] = DEFAULT_NEIGHBORHOOD_NODES,
    ) -> GraphNeighborhood:
        try:
            view = GraphInspector(virtual_ca.storage).neighborhood(
                uid,
                hops=hops,
                direction=direction,
                labels=_split_csv(labels),
                edge_types=_split_csv(edge_types),
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if view is None:
            raise HTTPException(status_code=404, detail="graph node not found")
        return view

    @app.get("/api/graph/chunk", response_model=GraphChunk)
    async def graph_chunk(
        uid: Annotated[str, Query(min_length=1, max_length=MAX_UID_CHARS)],
    ) -> GraphChunk:
        normalized = uid.strip()
        if not normalized:
            raise HTTPException(status_code=400, detail="uid must not be blank")
        try:
            blocks = virtual_ca.get_chunk(normalized)
            if not blocks:
                raise HTTPException(status_code=404, detail="no chunk text loaded for uid")
            return build_graph_chunk(normalized, blocks)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------ sessions

    @app.post("/api/sessions", response_model=SessionResponse, status_code=201)
    async def create_session() -> SessionResponse:
        state = virtual_ca.session(virtual_ca.new_session_id())
        return SessionResponse(session=state.model_dump(mode="json"))

    @app.get("/api/sessions/{session_id}", response_model=SessionResponse)
    async def get_session(session_id: str) -> SessionResponse:
        sid = _session_or_400(session_id)
        state = virtual_ca.session(sid)
        return SessionResponse(session=state.model_dump(mode="json"))

    @app.delete("/api/sessions/{session_id}", response_model=SessionDeletedResponse)
    async def delete_session(session_id: str) -> SessionDeletedResponse:
        sid = _session_or_400(session_id)
        lock = session_locks.get(sid)
        if lock is not None and lock.locked():
            raise HTTPException(status_code=409, detail="session is currently processing a turn")
        return SessionDeletedResponse(deleted=virtual_ca.reset_session(sid))

    # --------------------------------------------------------------- chat

    @app.post("/api/chat/stream")
    async def chat_stream(payload: ChatRequest) -> StreamingResponse:
        session_id = payload.session_id or virtual_ca.new_session_id()
        existing = session_locks.get(session_id)
        if existing is not None and existing.locked():
            raise HTTPException(status_code=409, detail="session is already processing a turn")
        lock = existing if existing is not None else asyncio.Lock()
        session_locks[session_id] = lock
        await lock.acquire()
        released = False

        def release() -> None:
            nonlocal released
            if released:
                return
            released = True
            if lock.locked():
                lock.release()
            if session_locks.get(session_id) is lock:
                session_locks.pop(session_id, None)

        try:
            thinking = payload.thinking and thinking_allowed
            if payload.mode == "query":
                source: AsyncIterator[AgentEvent] = _query_event_source(
                    virtual_ca, payload, session_id
                )
            else:
                thinking_level = payload.thinking_level or settings.llm_thinking_level
                source = virtual_ca.ask_stream(
                    payload.message,
                    top_k=payload.top_k,
                    statute_code=payload.statute_code,
                    session_id=session_id,
                    thinking=thinking,
                    stream=payload.stream,
                    thinking_level=thinking_level,
                    max_tool_calls=payload.max_tool_calls,
                    attachments=payload.attachments,
                )
            turn_id = f"turn-{uuid.uuid4().hex[:12]}"
            frames = iter_sse_frames(
                source,
                turn_id=turn_id,
                heartbeat_seconds=heartbeat_seconds,
                on_finalize=release,
            )
            return StreamingResponse(
                frames,
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-transform",
                    "X-Accel-Buffering": "no",
                },
                background=BackgroundTask(release),
            )
        except Exception:
            release()
            raise

    return app
