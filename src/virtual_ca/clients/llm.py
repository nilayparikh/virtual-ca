"""OpenAI-compatible chat-completions client (``local-llm``).

Handles JSON mode / JSON schema, tool calls, ``reasoning_content`` (kept
strictly separate from ``content`` — reasoning traces must never flow into
memory or answers), empty-content budget retries, bounded retry/backoff, a
concurrency semaphore, and a content-hash cache persisted via the
:class:`~virtual_ca.storage.protocols.LLMCache` protocol.

Cache key = SHA-256 of ``(model, prompt_version, canonical request)``; only
temperature-0 calls are cached.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from types import TracebackType
from typing import Any, Literal

import httpx
from pydantic import Field

from virtual_ca.clients._http import (
    RETRYABLE_STATUS_CODES,
    RetryExhaustedError,
    backoff_delay,
    error_detail,
    post_json_with_retry,
    retry_after_seconds,
)
from virtual_ca.config import REASONING_EFFORTS, Settings
from virtual_ca.models import LLMCacheEntry, TokenUsage, _Model
from virtual_ca.storage.protocols import LLMCache

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Base class for LLM client failures."""


class LLMDisabledError(LLMError):
    """Raised when the client is called while ``LLM_ENABLED=false``."""


class LLMHTTPStatusError(LLMError):
    """Non-retryable (or retry-exhausted) HTTP error from the gateway."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"LLM request failed with HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class LLMTransportError(LLMError):
    """Network-level failure after retries were exhausted."""

    def __init__(self, attempts: int, cause: BaseException) -> None:
        super().__init__(f"LLM request failed after {attempts} attempt(s): {cause}")
        self.attempts = attempts
        self.cause = cause


class LLMInvalidResponseError(LLMError):
    """Malformed gateway response (bad JSON, missing choices, bad tool args)."""


class LLMEmptyContentError(LLMError):
    """Response had empty content and no tool calls after budget retries."""

    def __init__(self, message: str, reasoning: str | None = None) -> None:
        super().__init__(message)
        self.reasoning = reasoning


class ToolCall(_Model):
    """Parsed and validated assistant tool call."""

    id: str = ""
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMDelta(_Model):
    """One streamed fragment from a chat-completion response.

    ``reasoning`` and ``content`` deltas are always kept separate. ``reset``
    tells an observer to discard content already emitted for the current call
    (empty-content retry).
    """

    kind: Literal["reasoning", "content", "reset"]
    text: str = ""


class LLMResponse(_Model):
    """Envelope for one chat-completion response.

    ``content`` and ``reasoning`` are kept separate; callers must only consume
    ``content`` (and ``tool_calls``) for memory/answers. ``cached`` marks
    cache hits; ``attempts`` counts gateway attempts used (incl. empty-content
    retries).
    """

    content: str | None = None
    reasoning: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    finish_reason: str | None = None
    model: str = ""
    usage: TokenUsage = Field(default_factory=TokenUsage)
    cached: bool = False
    attempts: int = Field(default=1, ge=1)


def _parse_tool_calls(raw: Any) -> list[ToolCall]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LLMInvalidResponseError("message.tool_calls is not a list")
    calls: list[ToolCall] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise LLMInvalidResponseError("tool call entry is not an object")
        function = entry.get("function")
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            raise LLMInvalidResponseError("tool call is missing function.name")
        name = function["name"]
        args_raw = function.get("arguments")
        if args_raw is None:
            arguments: dict[str, Any] = {}
        elif isinstance(args_raw, dict):
            arguments = args_raw
        elif isinstance(args_raw, str):
            try:
                parsed: Any = json.loads(args_raw)
            except json.JSONDecodeError as exc:
                raise LLMInvalidResponseError(
                    f"tool call {name!r} arguments are not valid JSON"
                ) from exc
            if not isinstance(parsed, dict):
                raise LLMInvalidResponseError(f"tool call {name!r} arguments are not an object")
            arguments = parsed
        else:
            raise LLMInvalidResponseError(f"tool call {name!r} arguments have unexpected type")
        call_id = entry.get("id")
        calls.append(
            ToolCall(
                id=str(call_id) if isinstance(call_id, str) else "",
                name=name,
                arguments=arguments,
            )
        )
    return calls


def _parse_usage(raw: Any) -> TokenUsage:
    if not isinstance(raw, dict):
        return TokenUsage(llm_calls=1)
    details = raw.get("prompt_tokens_details")
    cached = 0
    if isinstance(details, dict):
        try:
            cached = int(details.get("cached_tokens") or 0)
        except (TypeError, ValueError):
            cached = 0
    try:
        prompt = int(raw.get("prompt_tokens") or 0)
        completion = int(raw.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        prompt, completion = 0, 0
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        cached_tokens=cached,
        llm_calls=1,
    )


_PROMPT_CHARS_PER_TOKEN = 3
_IMAGE_CONTENT_PART_TYPES = frozenset({"image_url", "input_image"})
_IMAGE_PROMPT_TOKEN_ESTIMATE = 2048


def _strip_image_payloads(
    messages: Sequence[Any],
) -> tuple[Sequence[Any], int]:
    """Drop base64 image data from the estimate; count image parts separately."""
    result: list[Any] = []
    images = 0
    changed = False
    for message in messages:
        if isinstance(message, dict) and isinstance(message.get("content"), list):
            new_parts: list[Any] = []
            message_changed = False
            for part in message["content"]:
                if isinstance(part, dict) and part.get("type") in _IMAGE_CONTENT_PART_TYPES:
                    images += 1
                    message_changed = True
                    changed = True
                    placeholder: dict[str, Any] = {"type": part.get("type")}
                    image_url = part.get("image_url")
                    if isinstance(image_url, dict) and image_url.get("detail") in (
                        "low",
                        "high",
                        "auto",
                    ):
                        placeholder["detail"] = image_url["detail"]
                    new_parts.append(placeholder)
                else:
                    new_parts.append(part)
            if message_changed:
                new_message = dict(message)
                new_message["content"] = new_parts
                result.append(new_message)
                continue
        result.append(message)
    return (result if changed else messages), images


def estimate_prompt_tokens(
    messages: Sequence[dict[str, Any]],
    *,
    tools: Sequence[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    response_format: dict[str, Any] | None = None,
) -> int:
    """Conservative prompt-token estimate for a chat-completion request.

    Serializes every request part and divides by a deliberately low
    chars-per-token ratio (3) on top of per-message framing overhead, so the
    estimate tends to exceed typical English tokenization and leaves headroom
    for gateway tokenizer differences when ``max_tokens`` is sized. Base64
    ``image_url`` data URLs are excluded from the character count and replaced
    with a fixed conservative per-image token estimate.
    """
    message_list = list(messages)
    estimated_messages, image_count = _strip_image_payloads(message_list)
    chars = len(json.dumps(estimated_messages, ensure_ascii=False, default=str))
    if tools:
        chars += len(json.dumps(list(tools), ensure_ascii=False, default=str))
    if tool_choice is not None:
        chars += len(json.dumps(tool_choice, ensure_ascii=False, default=str))
    if response_format is not None:
        chars += len(json.dumps(response_format, ensure_ascii=False, default=str))
    tokens = chars // _PROMPT_CHARS_PER_TOKEN + 16 * len(message_list) + 512
    return tokens + image_count * _IMAGE_PROMPT_TOKEN_ESTIMATE


def _cache_key(model: str, prompt_version: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"model": model, "prompt_version": prompt_version, "request": payload},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LLMClient:
    """Bounded chat-completions client with cache, tools, and usage accounting.

    ``cache`` may be any :class:`LLMCache` implementation (locally
    ``SQLiteLLMCache``). Network calls are serialized through an
    ``asyncio.Semaphore`` sized by ``LLM_CONCURRENCY``.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        cache: LLMCache | None = None,
        client: httpx.AsyncClient | None = None,
        backoff_base: float = 1.0,
    ) -> None:
        self._settings = settings
        self._cache = cache
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_seconds))
            self._owns_client = True
        self._backoff_base = backoff_base
        self._sem = asyncio.Semaphore(settings.llm_concurrency)
        self._chat_url = f"{settings.llm_base_url}/chat/completions"
        self.stats_calls = 0
        self.stats_cache_hits = 0
        self.stats_retries = 0

    def reset_stats(self) -> None:
        """Zero the call/cache-hit/retry counters."""
        self.stats_calls = 0
        self.stats_cache_hits = 0
        self.stats_retries = 0

    def _headers(self) -> dict[str, str]:
        key = self._settings.llm_api_key_effective
        if not key:
            return {}
        return {"Authorization": f"Bearer {key}"}

    async def chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        prompt_version: str,
        json_mode: bool = False,
        json_schema: dict[str, Any] | None = None,
        json_schema_name: str = "response",
        strict_json: bool = False,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        cache: bool = True,
        stream: bool = False,
        on_delta: Callable[[LLMDelta], Awaitable[None]] | None = None,
    ) -> LLMResponse:
        """One chat-completion call with retries, cache, and validation.

        Args:
            messages: OpenAI-style message dicts (roles may include assistant
                tool calls and ``tool`` results).
            prompt_version: version tag of the calling prompt; part of the
                cache key and required by convention.
            json_mode: force JSON output (``response_format`` json_object).
            json_schema: optional JSON schema for structured output.
            tools: OpenAI tool definitions; responses are parsed into
                :class:`ToolCall` objects with validated JSON arguments.
            reasoning_effort: optional gateway ``reasoning_effort`` tier
                (``low``/``medium``/``high``/``max`` etc.). When omitted, the
                configured ``LLM_REASONING_EFFORT`` default is used if non-blank.
            cache: when false the response is neither read from nor written
                to the cache (non-zero temperatures are never cached).
            stream: request an SSE stream and forward fragments to ``on_delta``.
            on_delta: optional async callback receiving reasoning/content/reset
                deltas. Reasoning is never mixed into ``content``.
        """
        if not self._settings.llm_enabled:
            raise LLMDisabledError("LLM client is disabled (LLM_ENABLED=false)")
        if not prompt_version.strip():
            raise ValueError("prompt_version must not be empty")
        messages_list = list(messages)
        if not messages_list:
            raise ValueError("messages must not be empty")
        payload = self._build_payload(
            messages_list,
            json_mode=json_mode,
            json_schema=json_schema,
            json_schema_name=json_schema_name,
            strict_json=strict_json,
            tools=tools,
            tool_choice=tool_choice,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            reasoning_effort=reasoning_effort,
            stream=stream,
        )
        effective_temperature = float(payload["temperature"])
        cacheable = (
            cache
            and self._settings.llm_cache_enabled
            and self._cache is not None
            and effective_temperature == 0.0
        )
        cache_payload = dict(payload)
        cache_payload.pop("stream", None)
        cache_key = (
            _cache_key(self._settings.llm_model, prompt_version, cache_payload)
            if cacheable
            else None
        )
        if cache_key is not None and self._cache is not None:
            entry = self._cache.get(cache_key)
            if entry is not None:
                try:
                    response = LLMResponse.model_validate(entry.response)
                except Exception as exc:
                    logger.warning("discarding corrupt cached LLM response %s: %s", cache_key, exc)
                    self._cache.delete(cache_key)
                else:
                    if response.finish_reason == "length":
                        logger.warning("discarding truncated cached LLM response %s", cache_key)
                        self._cache.delete(cache_key)
                    else:
                        self.stats_cache_hits += 1
                        response.cached = True
                        return response
        if stream:
            try:
                return await self._request_stream_with_content_retry(
                    payload, prompt_version, cache_key, on_delta
                )
            except LLMHTTPStatusError as exc:
                if exc.status_code not in (400, 404, 405, 415, 422):
                    raise
                logger.warning(
                    "LLM gateway rejected streaming (HTTP %d); falling back to non-streaming",
                    exc.status_code,
                )
                non_stream_payload = dict(payload)
                non_stream_payload.pop("stream", None)
                return await self._request_with_content_retry(
                    non_stream_payload, prompt_version, cache_key
                )
        return await self._request_with_content_retry(payload, prompt_version, cache_key)

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        json_mode: bool,
        json_schema: dict[str, Any] | None,
        json_schema_name: str,
        strict_json: bool,
        tools: Sequence[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        temperature: float | None,
        max_output_tokens: int | None,
        reasoning_effort: str | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self._settings.llm_model, "messages": messages}
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": json_schema_name,
                    "schema": json_schema,
                    "strict": strict_json,
                },
            }
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = list(tools)
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
        payload["temperature"] = (
            self._settings.llm_temperature if temperature is None else temperature
        )
        output_reserve = (
            self._settings.llm_max_output_tokens if max_output_tokens is None else max_output_tokens
        )
        configured_effort = reasoning_effort
        if configured_effort is None:
            configured_effort = self._settings.llm_reasoning_effort or None
        if configured_effort is not None:
            normalized_effort = configured_effort.strip().lower()
            if normalized_effort not in REASONING_EFFORTS:
                allowed = ", ".join(REASONING_EFFORTS)
                raise ValueError(f"reasoning_effort must be one of: {allowed}")
            payload["reasoning_effort"] = normalized_effort
        payload["max_tokens"] = output_reserve
        if stream:
            payload["stream"] = True
        return payload

    async def _request_with_content_retry(
        self,
        payload: dict[str, Any],
        prompt_version: str,
        cache_key: str | None,
    ) -> LLMResponse:
        budget = 1 + self._settings.llm_max_retries
        used = 0
        last_reasoning: str | None = None
        while True:
            async with self._sem:
                try:
                    http_response, attempts = await post_json_with_retry(
                        client=self._client,
                        url=self._chat_url,
                        payload=payload,
                        headers=self._headers(),
                        max_retries=budget - used - 1,
                        backoff_base=self._backoff_base,
                        logger=logger,
                        label="llm",
                    )
                except RetryExhaustedError as exc:
                    raise LLMTransportError(exc.attempts, exc.last_error) from exc
            used += attempts
            self.stats_retries += attempts - 1
            if http_response.status_code != 200:
                raise LLMHTTPStatusError(http_response.status_code, error_detail(http_response))
            parsed = self._parse_response(http_response)
            last_reasoning = parsed.reasoning
            if parsed.tool_calls or (parsed.content is not None and parsed.content.strip()):
                parsed.attempts = used
                self.stats_calls += 1
                if cache_key is not None:
                    self._store_cache(cache_key, prompt_version, parsed)
                return parsed
            if used >= budget:
                raise LLMEmptyContentError(
                    f"LLM returned empty content after {used} attempt(s)", reasoning=last_reasoning
                )
            self.stats_retries += 1
            logger.warning("llm returned empty content (attempt %d/%d); retrying", used, budget)
            await asyncio.sleep(backoff_delay(used - 1, base=self._backoff_base))

    async def _request_stream_with_content_retry(
        self,
        payload: dict[str, Any],
        prompt_version: str,
        cache_key: str | None,
        on_delta: Callable[[LLMDelta], Awaitable[None]] | None,
    ) -> LLMResponse:
        budget = 1 + self._settings.llm_max_retries
        attempts = 0
        last_reasoning: str | None = None
        while True:
            attempts += 1
            emitted = False

            async def forward(delta: LLMDelta) -> None:
                nonlocal emitted
                emitted = True
                if on_delta is not None:
                    await on_delta(delta)

            try:
                async with (
                    self._sem,
                    self._client.stream(
                        "POST",
                        self._chat_url,
                        json=payload,
                        headers=self._headers(),
                    ) as response,
                ):
                    if response.status_code != 200:
                        await response.aread()
                        if response.status_code in RETRYABLE_STATUS_CODES and attempts < budget:
                            delay = retry_after_seconds(response)
                            if delay is None:
                                delay = backoff_delay(attempts - 1, base=self._backoff_base)
                            self.stats_retries += 1
                            logger.warning(
                                "llm stream retryable status %d (attempt %d/%d), retrying in %.2fs",
                                response.status_code,
                                attempts,
                                budget,
                                delay,
                            )
                            await asyncio.sleep(delay)
                            continue
                        raise LLMHTTPStatusError(response.status_code, error_detail(response))
                    content_type = response.headers.get("content-type", "")
                    if "text/event-stream" not in content_type:
                        await response.aread()
                        parsed = self._parse_response(response)
                    else:
                        parsed = await self._consume_stream(response, forward)
            except httpx.HTTPError as exc:
                if emitted or attempts >= budget:
                    raise LLMTransportError(attempts, exc) from exc
                self.stats_retries += 1
                logger.warning(
                    "llm stream transport error (attempt %d/%d): %s",
                    attempts,
                    budget,
                    exc,
                )
                await asyncio.sleep(backoff_delay(attempts - 1, base=self._backoff_base))
                continue
            last_reasoning = parsed.reasoning
            if parsed.tool_calls or (parsed.content is not None and parsed.content.strip()):
                parsed.attempts = attempts
                self.stats_calls += 1
                if cache_key is not None:
                    self._store_cache(cache_key, prompt_version, parsed)
                return parsed
            if attempts >= budget:
                raise LLMEmptyContentError(
                    f"LLM returned empty content after {attempts} attempt(s)",
                    reasoning=last_reasoning,
                )
            self.stats_retries += 1
            if emitted and on_delta is not None:
                await on_delta(LLMDelta(kind="reset"))
            logger.warning(
                "llm stream returned empty content (attempt %d/%d); retrying", attempts, budget
            )
            await asyncio.sleep(backoff_delay(attempts - 1, base=self._backoff_base))

    async def _consume_stream(
        self,
        response: httpx.Response,
        on_delta: Callable[[LLMDelta], Awaitable[None]] | None,
    ) -> LLMResponse:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_fragments: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        usage = TokenUsage(llm_calls=1)
        model = self._settings.llm_model
        async for raw_line in response.aiter_lines():
            line = raw_line.strip()
            if not line or line.startswith(":") or line.startswith("event:"):
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                break
            try:
                body: Any = json.loads(data)
            except json.JSONDecodeError:
                logger.warning("ignoring malformed LLM stream frame")
                continue
            if not isinstance(body, dict):
                continue
            body_model = body.get("model")
            if isinstance(body_model, str) and body_model:
                model = body_model
            if "usage" in body:
                usage = _parse_usage(body.get("usage"))
            choices = body.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            choice = choices[0]
            if not isinstance(choice, dict):
                continue
            finish = choice.get("finish_reason")
            if isinstance(finish, str):
                finish_reason = finish
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                message = choice.get("message")
                delta = message if isinstance(message, dict) else {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                content_parts.append(content)
                if on_delta is not None:
                    await on_delta(LLMDelta(kind="content", text=content))
            reasoning_raw = delta.get("reasoning_content")
            if not isinstance(reasoning_raw, str):
                reasoning_raw = delta.get("reasoning")
            if isinstance(reasoning_raw, str) and reasoning_raw:
                reasoning_parts.append(reasoning_raw)
                if on_delta is not None:
                    await on_delta(LLMDelta(kind="reasoning", text=reasoning_raw))
            tool_calls = delta.get("tool_calls")
            if isinstance(tool_calls, list):
                self._accumulate_tool_fragments(tool_fragments, tool_calls)
        raw_tool_calls: list[dict[str, Any]] = []
        for index in sorted(tool_fragments):
            fragment = tool_fragments[index]
            if not fragment["name"]:
                continue
            raw_tool_calls.append(
                {
                    "id": fragment["id"],
                    "type": "function",
                    "function": {
                        "name": fragment["name"],
                        "arguments": fragment["arguments"],
                    },
                }
            )
        return LLMResponse(
            content="".join(content_parts) if content_parts else None,
            reasoning="".join(reasoning_parts) if reasoning_parts else None,
            tool_calls=_parse_tool_calls(raw_tool_calls),
            finish_reason=finish_reason,
            model=model,
            usage=usage,
        )

    @staticmethod
    def _accumulate_tool_fragments(
        fragments: dict[int, dict[str, str]], entries: list[Any]
    ) -> None:
        for position, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            raw_index = entry.get("index")
            index = raw_index if isinstance(raw_index, int) else position
            fragment = fragments.setdefault(index, {"id": "", "name": "", "arguments": ""})
            call_id = entry.get("id")
            if isinstance(call_id, str) and call_id and not fragment["id"]:
                fragment["id"] = call_id
            function = entry.get("function")
            if isinstance(function, dict):
                name = function.get("name")
                if isinstance(name, str) and name:
                    fragment["name"] = name
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    fragment["arguments"] += arguments

    def _parse_response(self, response: httpx.Response) -> LLMResponse:
        try:
            body: Any = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMInvalidResponseError("gateway returned a non-JSON body") from exc
        if not isinstance(body, dict):
            raise LLMInvalidResponseError("gateway response is not a JSON object")
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMInvalidResponseError("gateway response has no choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise LLMInvalidResponseError("choice is not an object")
        message = first.get("message")
        if not isinstance(message, dict):
            raise LLMInvalidResponseError("choice has no message object")
        content_raw = message.get("content")
        reasoning_raw = message.get("reasoning_content")
        content = content_raw if isinstance(content_raw, str) else None
        reasoning = reasoning_raw if isinstance(reasoning_raw, str) else None
        finish = first.get("finish_reason")
        return LLMResponse(
            content=content,
            reasoning=reasoning,
            tool_calls=_parse_tool_calls(message.get("tool_calls")),
            finish_reason=finish if isinstance(finish, str) else None,
            model=str(body.get("model") or self._settings.llm_model),
            usage=_parse_usage(body.get("usage")),
            attempts=1,
        )

    def _store_cache(self, cache_key: str, prompt_version: str, response: LLMResponse) -> None:
        if self._cache is None:
            return
        if response.finish_reason == "length":
            logger.warning("not caching truncated LLM response (finish_reason=length)")
            return
        entry = LLMCacheEntry(
            cache_key=cache_key,
            model=self._settings.llm_model,
            prompt_version=prompt_version,
            response=response.model_dump(mode="json"),
        )
        self._cache.set(entry)

    async def close(self) -> None:
        """Close the underlying HTTP client (only when owned by this client)."""
        if self._owns_client and not self._client.is_closed:
            await self._client.aclose()

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()
