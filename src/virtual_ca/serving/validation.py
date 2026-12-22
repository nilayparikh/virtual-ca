"""Shared request validators for transport layers (web API, MCP server).

Pure Pydantic/regex helpers only -- no web or MCP imports -- so both transports
enforce identical limits and normalization without duplicating rules.
"""

from __future__ import annotations

import re

from virtual_ca.config import REASONING_EFFORTS, THINKING_LEVELS, ReasoningEffort, ThinkingLevel

MAX_MESSAGE_CHARS = 8000
MAX_TOP_K = 50

SESSION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
STATUTE_CODE_PATTERN = r"^[A-Z0-9][A-Z0-9_-]{0,31}$"

_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)
_STATUTE_CODE_RE = re.compile(STATUTE_CODE_PATTERN)


def validate_session_id(value: str) -> str:
    """Validate and return a session id, raising ``ValueError`` when invalid."""
    normalized = value.strip()
    if not _SESSION_ID_RE.fullmatch(normalized):
        raise ValueError("session_id must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    return normalized


def normalize_statute_code(value: str | None) -> str | None:
    """Normalize a statute code; blank/``None`` becomes ``None``.

    Raises:
        ValueError: when a non-blank code does not match the short-code pattern.
    """
    if value is None:
        return None
    normalized = value.strip().upper()
    if not normalized:
        return None
    if not _STATUTE_CODE_RE.fullmatch(normalized):
        raise ValueError("statute_code must be a short code such as ITA_2025")
    return normalized


def validate_thinking_level(value: str | None) -> ThinkingLevel | None:
    """Validate an optional thinking level (low/mid/high), raising ``ValueError``."""
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized not in THINKING_LEVELS:
        allowed = ", ".join(THINKING_LEVELS)
        raise ValueError(f"thinking_level must be one of: {allowed}")
    return normalized


def validate_reasoning_effort(value: str | None) -> ReasoningEffort | None:
    """Validate an optional gateway reasoning effort tier."""
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized not in REASONING_EFFORTS:
        allowed = ", ".join(REASONING_EFFORTS)
        raise ValueError(f"reasoning_effort must be one of: {allowed}")
    return normalized


def validate_max_tool_calls(value: int | None) -> int | None:
    """Validate an optional non-negative max tool-call budget."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("max_tool_calls must be a non-negative integer")
    return value


def validate_non_blank(value: str, *, field: str = "value") -> str:
    """Reject whitespace-only strings, raising ``ValueError`` otherwise."""
    if not value.strip():
        raise ValueError(f"{field} must not be blank")
    return value
