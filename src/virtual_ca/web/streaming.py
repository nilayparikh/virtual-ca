"""Server-Sent Events framing for the local web API.

Browser clients consume ``POST /api/chat/stream`` via ``fetch`` +
``ReadableStream`` (so request bodies, toggles and ``AbortController`` work).
Every event is wrapped in an envelope::

    id: <seq>
    event: <type>
    data: {"seq": 1, "type": "...", "ts": "...", "turn_id": "...", "data": {...}}

Comment frames (``: keep-alive``) are emitted while the pipeline waits on slow
model calls. Exactly one terminal event (``done`` or ``error``) is written per
stream; if the producer ends without one, a protocol error is synthesized.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from typing import Any

from virtual_ca.serving.events import AgentEvent

logger = logging.getLogger(__name__)

TERMINAL_EVENT_TYPES = frozenset({"done", "error"})
HEARTBEAT_FRAME = ": keep-alive\n\n"


def utc_timestamp() -> str:
    """ISO-8601 UTC timestamp with millisecond precision (``Z`` suffix)."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_envelope(
    seq: int,
    event_type: str,
    data: dict[str, Any],
    *,
    turn_id: str,
    ts: str | None = None,
) -> dict[str, Any]:
    """Build the JSON payload carried by one SSE ``data:`` line."""
    return {
        "seq": seq,
        "type": event_type,
        "ts": ts if ts is not None else utc_timestamp(),
        "turn_id": turn_id,
        "data": data,
    }


def encode_sse(envelope: dict[str, Any]) -> str:
    """Encode one envelope as an SSE frame (``id``/``event``/``data``)."""
    payload = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return f"id: {envelope['seq']}\nevent: {envelope['type']}\ndata: {payload}\n\n"


def encode_heartbeat() -> str:
    """Encode an SSE comment frame used as a keep-alive."""
    return HEARTBEAT_FRAME


async def iter_sse_frames(
    source: AsyncIterator[AgentEvent],
    *,
    turn_id: str,
    heartbeat_seconds: float = 15.0,
    on_finalize: Callable[[], None] | None = None,
) -> AsyncIterator[str]:
    """Adapt an agent event stream into SSE frames with heartbeats.

    Guarantees:
    - strictly increasing sequence numbers (``seq`` starts at 1);
    - exactly one terminal ``done``/``error`` event;
    - heartbeat comment frames when no event arrives for ``heartbeat_seconds``;
    - closing the returned generator cancels the producer and finalizes the
      source (the Serving Agent cancels the turn without persisting a partial
      session update).

    ``on_finalize`` runs once in the ``finally`` block (used by the server to
    release the per-session lock).
    """
    queue: asyncio.Queue[AgentEvent | BaseException | None] = asyncio.Queue()

    async def pump() -> None:
        try:
            async for event in source:
                queue.put_nowait(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragmatic boundary: surface as error event
            queue.put_nowait(exc)
        finally:
            queue.put_nowait(None)

    producer = asyncio.create_task(pump())
    seq = 0
    terminal = False
    get_task: asyncio.Task[AgentEvent | BaseException | None] | None = None
    if heartbeat_seconds > 0:
        get_task = asyncio.create_task(queue.get())

    def next_frame(event_type: str, data: dict[str, Any]) -> str:
        nonlocal seq
        seq += 1
        envelope = make_envelope(seq, event_type, data, turn_id=turn_id)
        return encode_sse(envelope)

    try:
        while True:
            item: AgentEvent | BaseException | None
            if get_task is not None:
                done, _ = await asyncio.wait({get_task}, timeout=heartbeat_seconds)
                if not done:
                    yield encode_heartbeat()
                    continue
                item = get_task.result()
                get_task = asyncio.create_task(queue.get())
            else:
                item = await queue.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                terminal = True
                yield next_frame(
                    "error",
                    {"message": str(item) or "stream failed", "kind": type(item).__name__},
                )
                break
            if terminal:
                continue
            if item.type in TERMINAL_EVENT_TYPES:
                terminal = True
            yield next_frame(item.type, item.data)
            if terminal:
                break
        if not terminal:
            yield next_frame(
                "error",
                {
                    "message": "stream ended without a terminal event",
                    "kind": "StreamProtocolError",
                },
            )
    finally:
        if get_task is not None and not get_task.done():
            get_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await get_task
        if not producer.done():
            producer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await producer
        aclose = getattr(source, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:  # pragma: no cover - defensive cleanup
                logger.debug("error closing event source", exc_info=True)
        if on_finalize is not None:
            try:
                on_finalize()
            except Exception:  # pragma: no cover - defensive cleanup
                logger.exception("error in stream finalizer")
