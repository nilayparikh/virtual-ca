"""Typed events emitted by the Serving Agent streaming pipeline.

The web layer wraps these events in SSE envelopes. Event payloads must remain
JSON-serializable and must never include model reasoning text outside the
dedicated ``thinking`` event type.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import Field

from virtual_ca.models import _Model

AgentEventType = Literal[
    "turn_started",
    "stage",
    "thinking",
    "llm_call",
    "answer_snapshot",
    "answer_reset",
    "answer_delta",
    "tool_call",
    "tool_result",
    "verification",
    "stm_update",
    "warning",
    "error",
    "done",
]

AgentEventSink = Callable[["AgentEvent"], Awaitable[None]]


class AgentEvent(_Model):
    """One streaming pipeline event."""

    type: AgentEventType
    data: dict[str, Any] = Field(default_factory=dict)
