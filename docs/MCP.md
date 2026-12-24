# MCP server (optional)

`virtual-ca mcp` exposes the online serving agent (Serving Agent) over **MCP Streamable HTTP** on
`http://127.0.0.1:8001/mcp` by default. It is the MCP counterpart of `virtual-ca ui` (port 8000):
same embedded knowledge base, same online serving agent, retrieval, verification and STM behavior —
just a different transport for compatible AI applications to access tools and KB operations.

The server is **Serving-only and read-only for the knowledge base**: it can retrieve context,
answer grounded questions, resolve mappings, inspect sessions/stats and manage STM sessions, but
it cannot learn documents, mutate packs, resolve review items or export/import the KB.

## Quickstart

```powershell
# One-time: install the optional MCP dependencies (official MCP Python SDK v2)
.\.venv\Scripts\python.exe -m pip install -e ".[mcp]"

# Serve on loopback (defaults: MCP_HOST=127.0.0.1, MCP_PORT=8001)
.\.venv\Scripts\virtual-ca.exe mcp

# Custom port or non-loopback bind (trusted networks only — no authentication)
.\.venv\Scripts\virtual-ca.exe mcp --port 8765
.\.venv\Scripts\virtual-ca.exe mcp --host 0.0.0.0 --port 8001 --allow-remote
```

Banner (stdout):

```text
Virtual CA MCP: http://127.0.0.1:8001/mcp
transport: Streamable HTTP (stateless, JSON responses)
LLM: enabled (local-llm)
```

When `LLM_ENABLED=false`, the last line reads
`LLM: disabled (ask unavailable; retrieval tools only)`.

`GET /` returns a small JSON index (`{"name": "virtual-ca", "version": "...", "endpoint": "/mcp"}`)
for discoverability; the MCP endpoint is `POST /mcp`.

**Client configuration example** (MCP-capable clients that accept Streamable HTTP servers):

```json
{
  "mcpServers": {
    "virtual-ca": {
      "type": "http",
      "url": "http://127.0.0.1:8001/mcp"
    }
  }
}
```

The transport is stateless with JSON responses (`stateless_http=True`, `json_response=True`): no
`Mcp-Session-Id` header is required across calls, and there is no GET event stream or resumability.
Conversation memory is domain state in STM SQLite, keyed by the explicit `session_id` tool argument.

## CLI and configuration

```text
virtual-ca mcp [--host HOST] [--port PORT] [--allow-remote]
```

| Flag / setting | Effect |
|---|---|
| `--host` / `MCP_HOST` | Bind address (default `127.0.0.1`). Non-loopback hosts require `--allow-remote`. |
| `--port` / `MCP_PORT` | Listen port `1–65535` (default `8001`). |
| `--allow-remote` | Explicit opt-in for a non-loopback bind; prints a no-authentication warning. |
| `MCP_ALLOWED_HOSTS` | Optional comma-separated extra `Host` header entries for non-loopback binds (e.g. `mcp.example.com:*,192.168.1.5:*`). |
| `MCP_ALLOWED_ORIGINS` | Optional comma-separated extra `Origin` entries for non-loopback binds. |

- Exit codes: `0` clean shutdown, `1` start/bind failure, `2` validation or missing-extra error.
- Missing `[mcp]` extra prints an install hint:
  `virtual-ca mcp: error: MCP dependencies are not installed (...). Install them with: pip install -e ".[mcp]"`.
- No `--open` and no `--allow-thinking`: the MCP server never exposes model thinking/reasoning.
- Base installs and `[web]`-only installs are unaffected; MCP dependencies are isolated in the
  optional `[mcp]` extra (`mcp>=2.3,<3`).

Fixed constants: endpoint path `/mcp`, request body limit `262144` bytes (256 KiB), tool block
content cap `1600` characters.

## Tools (10)

All tools return one compact JSON object (as text JSON content and structured content). Unknown
argument keys are rejected (`isError=true`); tool failures use sanitized MCP tool errors with no
stack traces, secrets or reasoning text.

| Tool | Calls internal LLM? | Writes STM? | Purpose |
|---|---|---|---|
| `ask` | **Yes** (server-side online serving agent) | Only when `session_id` is passed | Verified citation-grounded answer with `[uid]` citations, compact source provenance, verification and token usage. |
| `query_context` | No | No (reads session profile/working memory if `session_id` is passed) | Deterministic context blocks ordered by domain-specific source precedence and expanded with small-to-big (parent-document) retrieval (same as Web Query mode / CLI `query`). |
| `hybrid_search` | No (embedding gateway only) | No | Direct vector + FTS5 lookup with deterministic filters; no graph expansion or parent-document context expansion. |
| `get_chunk` | No | No | Fetch one UID with small-to-big (parent-document) context expansion (parent + siblings). |
| `get_section_neighborhood` | No | No | Related rules, forms, cross-references, notes, mappings and supplement pack units. |
| `resolve_mapping` | No | No | Deterministic current↔prior section mapping lookup. |
| `create_session` | No | Creates a session | Create a fresh STM session and return its `session_id` + state. |
| `get_session` | No | No | Read-only STM session lookup (`found=false` without creating). |
| `reset_session` | No | Deletes a session | Clear a session (idempotent); refused while that session is busy with `ask`. |
| `get_stats` | No | No | KB statistics, pack summaries, LLM gate/model, transport mode and limits. |

Annotations are hints only: retrieval/read tools (`query_context`, `hybrid_search`, `get_chunk`,
`get_section_neighborhood`, `resolve_mapping`, `get_session`, `get_stats`) are `readOnlyHint=true`,
`destructiveHint=false`, `idempotentHint=true`; `ask` and `create_session` are non-read-only and
non-idempotent; `reset_session` is `destructiveHint=true`, `idempotentHint=true`.

### Block shape (shared by retrieval tools)

MCP blocks reuse the internal compact Serving tool payload and add `content_truncated`:

```json
{
  "uid": "ITA_2025:SEC:123",
  "statute_code": "ITA_2025",
  "entity_type": "section",
  "title": "...",
  "section_number": "123",
  "authority_tier": "current_act",
  "has_full_text": true,
  "stub": false,
  "mapping_type": null,
  "mapping_remarks": null,
  "context_header": "...",
  "content": "...(<= 1600 chars)...",
  "content_truncated": true,
  "track": "statutory",
  "pack_id": null,
  "revision": null,
  "issuer": null,
  "unit_kind": null,
  "fact_key": null,
  "anchors": []
}
```

Every block carries provenance plus the pack fields (`track`, `pack_id`, `revision`, `issuer`,
`unit_kind`, `fact_key`, `anchors`). `content` is capped at 1600 characters per block;
`content_truncated=true` means the full text is available through the
`virtualca://chunks/{uid}` resource (or `get_chunk`/resource reads for the expanded block set).

### `ask`

Arguments (strict; same limits as web `ChatRequest`):

| Argument | Type | Bounds / default |
|---|---|---|
| `question` | string, required | 1–8,000 chars, non-blank |
| `session_id` | string, optional | `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; when supplied the session is loaded/created and STM is persisted; omitted = ephemeral (`session_id=null`, no STM write) |
| `top_k` | integer, optional | 1–50; default `DEFAULT_QUERY_TOP_K` (8) |
| `statute_code` | string, optional | normalized `[A-Z0-9][A-Z0-9_-]{0,31}` |
| `thinking_level` | string, optional | `low`, `mid` or `high`; default `LLM_THINKING_LEVEL` (`low`); resolved server-side to the configured gateway `reasoning_effort` for answer/repair calls only (never the session updater); reasoning is never returned |
| `max_tool_calls` | integer, optional | `>= 0`; max tool calls in the answer reasoning loop (`0` disables tools); omitted uses `SERVING_MAX_TOOL_CALLS` (default `4`) |
| `include_trace` | boolean, optional | default `false`; includes the existing `Answer.trace` (no reasoning text) |

Result:

```json
{
  "answer": "Markdown answer with [ITA_2025:SEC:123] citations...",
  "session_id": "client-1",
  "citations": ["ITA_2025:SEC:123", "ITA_2025:SEC:124"],
  "sources": [
    {
      "uid": "ITA_2025:SEC:123",
      "title": "...",
      "statute_code": "ITA_2025",
      "entity_type": "section",
      "authority_tier": "current_act",
      "has_full_text": true,
      "stub": false,
      "mapping_type": null,
      "track": "statutory",
      "pack_id": null,
      "revision": null
    }
  ],
  "verification": {
    "passed": true,
    "hard_failures": [],
    "warnings": []
  },
  "warnings": [],
  "llm_calls": 2,
  "model": "local-llm",
  "usage": {
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "cached_tokens": 0,
    "total_tokens": 0,
    "llm_calls": 2,
    "hot_path_llm_calls": 1,
    "updater_llm_calls": 1
  },
  "session_updated": true,
  "stm_delta": {}
}
```

- `citations` are the cited UIDs in answer order (deduplicated); `sources` are provenance summaries
  for cited UIDs present in the answer's blocks.
- `usage` comes from `Answer.trace.usage` (zeros when absent); `model` from `Answer.trace.model` or
  `settings.llm_model`.
- `include_trace=true` adds `"trace": {...}` (the existing trace; never reasoning).
- If the server has `LLM_ENABLED=false`, `ask` returns the exact tool error:
  `LLM is disabled (LLM_ENABLED=false); use query_context, hybrid_search, get_chunk or resolve_mapping (no server LLM required).`
- Concurrent `ask` calls for the same `session_id` are rejected with
  `session is already processing a turn`; different sessions (or no session) run concurrently.

### `query_context`

Arguments: `question` (required, 1–8,000 non-blank), `session_id` (optional, read-only profile /
working-memory seed; never writes STM and does not take the turn lock), `top_k` (1–50, default 8),
`statute_code` (optional), `include_trace` (boolean, default `false`).

Result: `{"question": "...", "blocks": [McpBlock, ...]}` plus `"trace"` only when
`include_trace=true`. Blocks are ordered by domain-specific source precedence and expanded with
small-to-big (parent-document) context expansion, including citation seeds and 1-hop expansion.

### `hybrid_search`

Arguments: `query` (required, 1–8,000 non-blank), `top_k` (1–50, default 8), `filters` (optional
strict object accepting only deterministic keys `statute_code`, `entity_type`, `doc_id`, `track`,
`pack_id`; unknown keys are rejected). `entity_type` accepts `section`, `subsection`, `proviso`,
`explanation`, `rule`, `form`, `circular`, `notification`, `schedule`, `table_fact`, `memory_note`,
`info_unit`; `track` accepts `statutory`, `mandatory`, `developmental`.

Result:

```json
{
  "query": "...",
  "filters": {"statute_code": "ITA_2025"},
  "results": [{"uid": "...", "score": 0.91, "content_truncated": false, "...": "..."}],
  "embedding_degraded": false
}
```

No graph expansion or parent-document context expansion; use `query_context` or `get_chunk` for
that. Ranking uses RRF (k=60) + ranking-only applicability boost; filters are deterministic hard
filters only.

### `get_chunk`

Argument: `uid` (required, 1–128 chars). Result:
`{"uid": "...", "hydrated_uids": ["..."], "blocks": [McpBlock, ...]}` (`hydrated_uids` is the API
field name for the expanded block UIDs) with the requested unit plus parent and sibling
sub-sections/provisos/explanations. Missing UID → tool error (`chunk not found: <uid>`).

### `get_section_neighborhood`

Arguments: `uid` (required), `hops` (integer 1–2, default 1), `include` (optional array of
`provisos`, `subsections`, `rules`, `forms`, `xrefs`, `notes`, `mapping`, `supplements`). Result:
`{"uid": "...", "hops": 1, "blocks": [{...McpBlock, "relations": [...]}, ...]}`. Missing UID →
tool error (`no chunk or node found for <uid>`).

### `resolve_mapping`

Arguments: `section` (required, 1–128 chars: section number like `80C`, `194J`, a section UID,
or a child-unit UID; clause/subsection suffixes such as `202(1)` or `10(10D)` and child UIDs
such as `ITA_2025:SUB:20-1` resolve to their base section/rule), `from_act`, `to_act` (required
statute codes, normalized uppercase; supported directions are `ITA_2025↔ITA_1961` and
`ITR_2026↔ITR_1962`).

Result (same shape as the internal Serving tool, plus MCP blocks):

```json
{
  "found": true,
  "section": "80C",
  "from_act": "ITA_1961",
  "to_act": "ITA_2025",
  "source_uid": "ITA_1961:SEC:80C",
  "source_has_full_text": false,
  "mapping_statuses": ["split"],
  "status": "split",
  "mappings": [
    {
      "new_uid": "ITA_2025:SEC:123",
      "old_uid": "ITA_1961:SEC:80C",
      "mapping_type": "split",
      "remarks": "...",
      "raw_reference": "80C",
      "has_full_text": false
    }
  ],
  "blocks": [{"uid": "ITA_2025:SEC:123", "has_full_text": true, "...": "..."}]
}
```

Unsupported act pair/direction or blank section → tool error. A valid lookup with no mapping (or
for a section/rule absent from the KB, e.g. an unmapped prior-Act section) returns `found=false`
normally so the client can report it.

### Sessions and stats

- `create_session()` — no arguments; returns
  `{"session_id": "...", "session": <SessionState JSON>}`.
- `get_session(session_id)` — returns
  `{"session_id": "...", "found": true, "session": <SessionState JSON>}` or
  `{"session_id": "...", "found": false, "session": null}` without creating/renewing.
- `reset_session(session_id)` — returns `{"session_id": "...", "deleted": true|false}`; missing
  sessions return `deleted=false`; busy sessions are refused with the busy tool error.
- `get_stats()` — returns `version`, `llm_enabled`, `llm_model`, `transport`
  (`{"type": "streamable-http", "path": "/mcp", "stateless": true, "json_response": true}`), `stats`
  (same object as `VirtualCA.stats()`), `packs` summaries and `limits`
  (`message_chars`, `top_k_max`, `block_content_chars`, `max_body_bytes`,
  `thinking_levels`, `default_thinking_level`, `default_max_tool_calls`).

## Resources (8)

| URI | MIME | Content |
|---|---|---|
| `virtualca://guide` | `text/markdown` | Usage guide: tool workflow, citation rules, incomplete-source (`has_full_text=false`/`stub`), mapping and pack semantics, session usage, limits, educational-use disclaimer. |
| `virtualca://capabilities` | `application/json` | Version, LLM enabled/model, transport mode, limits, defaults, exposed tool/resource/prompt names (no secrets). |
| `virtualca://stats` | `application/json` | Same statistics object as `VirtualCA.stats()` / `/api/stats`. |
| `virtualca://documents` | `application/json` | Learned document summaries (`doc_id`, `statute_code`, `filename`, `effective_date`, `source_format`, `ingested_at`, `learn_run_id`) — no local source paths or hashes. |
| `virtualca://packs` | `application/json` | Learned Information Pack summaries (`pack_id`, `track`, `title`, `revision`, `issuer`, `unit_count`, `fact_count`, `anchor_count`, `learned_at`). |
| `virtualca://packs/{pack_id}` | `application/json` | One pack summary plus `summary`, `statute_codes`, sanitized `documents` and `learn_run_id` (no UID lists, hashes or paths). |
| `virtualca://sessions/{session_id}` | `application/json` | Serialized STM `SessionState`; read-only, never auto-creates; missing/expired → resource error. |
| `virtualca://chunks/{uid}` | `application/json` | Small-to-big (parent-document) expanded blocks for one UID with **full untruncated** `content` and provenance flags (same context expansion as `get_chunk`). |

Resource templates validate IDs/UIDs with the same rules as tools; missing or invalid values raise
resource errors.

## Prompts (3, static client templates)

| Prompt | Arguments | Purpose |
|---|---|---|
| `grounded_answer` | `question`, optional `session_id` | Instructs the client model to call `ask`, present the verified answer with exact `[uid]` citations, report verification/warnings, disclose incomplete sources (`has_full_text=false`/`stub`) and supplemental pack attribution, and fall back to `query_context` if the LLM is disabled. |
| `research_question` | `question`, optional `statute_code` | Instructs an external model to research with `query_context` → `get_section_neighborhood` / `get_chunk` / `resolve_mapping` as needed, cite exact returned `[uid]` values only, disclose unloaded prior-law text (`has_full_text=false`), mapping status and pack attribution. |
| `compare_section_mapping` | `section`, optional `from_act` (default `ITA_2025`), optional `to_act` (default `ITA_1961`) | Uses `resolve_mapping` and `get_chunk` to compare mapped provisions, state direction/status (`direct`/`split`/`merged`/`new`/`omitted`), and disclose when mapped full text is not loaded (`has_full_text=false`). |

These are MCP `prompts/*` templates that return message text only; they never call the LLM or
tools server-side and are **not** part of the six-prompt internal gateway registry. The internal
prompt inventory stays unchanged at six.

## Recommended workflows

- **Grounded answer:** `grounded_answer` prompt (or call `ask` directly). Present the returned
  `answer` with its exact `[uid]` citations, `verification`, and `warnings`.
- **Context-only research (no server LLM):** `query_context` first; follow up with
  `get_section_neighborhood`, `get_chunk`, and `resolve_mapping`. For truncated blocks, read
  `virtualca://chunks/{uid}` for full expanded text. Cite only exact `[uid]` values returned by
  tools.
- **Multi-turn conversation:** `create_session` once, pass the returned `session_id` to `ask` /
  `query_context` on later turns, inspect with `get_session` / `virtualca://sessions/{session_id}`,
  and clear with `reset_session`. Sessions expire per `STM_TTL_HOURS` (72 by default).
- **Mapping comparison:** use `compare_section_mapping` or call `resolve_mapping`; state direction
  and mapping status; fetch mapped units with `get_chunk` only for returned UIDs; disclose when
  `has_full_text=false`.
- **Status/diagnostics:** `get_stats`, `virtualca://stats`, `virtualca://capabilities`,
  `virtualca://documents`, `virtualca://packs`.

## Incomplete-source (`has_full_text=false`), mapping and pack semantics

- **Incomplete sources (`stub`):** `has_full_text=false` / `stub=true` means the full text is not
  loaded in the KB (typically prior-law `ITA_1961`/`ITR_1962` or un-ingested rules/forms).
  Disclose the coverage gap instead of filling prior-law text from memory.
- **Mappings:** `MAPS_FROM` edges point new → old. `mapping_type` is `direct`, `split`, `merged`,
  `new` or `omitted`; for split/merged/omitted mappings, state the mapping status.
- **Information Packs:** blocks with `track` `mandatory` or `developmental` are supplemental
  Information Pack content, not statute. Name the `pack_id` and prefer statutory text on conflict;
  mandatory guidance ranks above developmental when both overlap.
- **Source precedence (domain-specific `authority_tier`):** `current_act → prior_act → rules →
  forms → circulars → schedules → mandatory → developmental → memory`.

## Limits, security and privacy

- **Binding:** default `127.0.0.1:8001`. Non-loopback hosts are refused unless `--allow-remote`
  (exit `2`); the server has **no authentication**, so use `--allow-remote` only on trusted networks.
- **DNS-rebinding protection:** explicit SDK `Host`/`Origin` allowlist. Loopback defaults allow
  `127.0.0.1`, `localhost`, `[::1]` (with optional ports) and their `http://` origins. Non-loopback
  binds add the concrete bind host plus optional comma-separated `MCP_ALLOWED_HOSTS` /
  `MCP_ALLOWED_ORIGINS`. A wildcard bind (`0.0.0.0`/`::`) without extra hosts disables the SDK
  `Host`/`Origin` check and prints a prominent warning (trusted networks only).
- **No CORS:** browser cross-origin JSON calls without preflight are not enabled; unexpected
  loopback browser origins are rejected by the SDK allowlist.
- **Request limits:** 256 KiB request body (`413` before parsing); `question`/`query` 1–8,000
  non-blank chars; `top_k` 1–50; strict session/statute patterns; `uid`/`section` ≤128 chars;
  `filters` strict keys only; `include` enum only; `thinking_level` enum (`low`/`mid`/`high`) only;
  `max_tool_calls` integer `>= 0` only.
- **Headers:** every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer` and `Cache-Control: no-store`.
- **Errors:** validation failures are SDK/Pydantic tool errors (`isError=true`); anticipated
  failures use sanitized tool errors; unexpected exceptions return a generic HTTP 500
  JSON-RPC-shaped error without details (details are logged server-side only).
- **Secrets and reasoning:** capabilities/stats/resources/errors never include API keys, env
  values, `source_path`, document hashes or model `reasoning_content`. Thinking diagnostics are
  never exposed over MCP.
- **Scope:** read-only KB plus STM session create/read/reset only. No learn, pack mutation,
  review resolution, KB export/import or other KB writes.

## Single-process caveat

The embedded storage stack (ChromaDB + NetworkX + SQLite) is **single-process**. Run only one
Serving process (`virtual-ca ui` **or** `virtual-ca mcp`, not both) against the same
`LOCAL_KB_DIR`, and stop the server before CLI learning, pack changes, review resolution or KB
export/import. Two MCP clients may share one running server; per-session turn locks prevent
concurrent `ask` turns on the same `session_id`.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `MCP dependencies are not installed (...)` | Install the extra: `python -m pip install -e ".[mcp]"`. |
| Connection refused | Start `virtual-ca mcp`; confirm the port matches (`MCP_PORT`, default `8001`) and no other process holds it. |
| HTTP `421` (misdirected request) | The client sent a `Host` header not in the DNS-rebinding allowlist. Connect via `127.0.0.1`/`localhost`, or for remote binds add the host to `MCP_ALLOWED_HOSTS`. |
| HTTP `403` on a browser/preflight request | Unexpected `Origin` or CORS preflight; MCP has no CORS. Connect from a non-browser MCP client or allow the origin for remote binds. |
| HTTP `413` | Request body exceeded 256 KiB; send smaller payloads. |
| `ask` returns `LLM is disabled ...` | Server started with `LLM_ENABLED=false`; use `query_context`, `hybrid_search`, `get_chunk` or `resolve_mapping`, or enable the LLM. |
| `session is already processing a turn` | Another `ask` is in flight for that `session_id`; wait, use a different session, or omit `session_id` for one-off calls. |
| Long `ask` timeouts | `ask` runs the same bounded agentic serving loop (answer + optional self-correction/repair + session update) as CLI/web; use a lower `thinking_level` (`low`/`mid`), a lower `max_tool_calls`, increase the client timeout, or use `query_context`. |
| `421`/bind failure on startup | Port in use (`exit 1`) or non-loopback host without `--allow-remote` (`exit 2`). |
| Results look stale or KB is locked | Stop `virtual-ca ui`/`mcp` before CLI learning/pack/export/import; do not run both servers on the same `LOCAL_KB_DIR`. |

## Educational-use notice

Virtual CA is an educational/reference implementation provided under the MIT License "as is",
without warranty; it does not provide legal or tax advice. Always verify against official
statutory sources and consult a qualified professional before relying on any output.
