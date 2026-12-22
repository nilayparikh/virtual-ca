# PLAN.md — MCP Server (Streamable HTTP) for Virtual CA

Status: **Implemented** (2026-12-21) — all four slices are complete and verified; see
§19 Implementation results. Retained as the implementation record for the optional MCP server.

Date: 2026-12-21

Related documents: `ARCHITECTURE.md` (§5.4 web transport, §6 prompts, §7 config, §8 CLI),
`AGENTS.md`, `docs/WEB_UI.md`, `docs/SERVING.md`, `docs/CONFIGURATION.md`,
`src/virtual_ca/serving/` (agent, retrieval, tools, verifier, stm), `src/virtual_ca/web/`.

## 1. Goal

Serve Virtual CA as an **MCP (Model Context Protocol) server over Streamable HTTP** on port **8001**,
the same way `virtual-ca ui` serves the local browser UI on port 8000:

```text
virtual-ca ui  -> http://127.0.0.1:8000/      (browser UI, SSE)
virtual-ca mcp -> http://127.0.0.1:8001/mcp   (MCP endpoint, JSON responses)
```

The MCP server lets external MCP hosts (Claude Desktop/Code, Cursor, VS Code, MCP Inspector, custom
agents) use the existing local Knowledge Base **without a browser UI and without duplicating any
retrieval or answer logic**:

- read-only retrieval primitives already used by the Serving Agent;
- the full grounded `ask` pipeline with deterministic verification and citations;
- session (STM) management;
- read-only resources for KB metadata, packs, documents, sessions and full chunk text;
- static MCP prompt templates that guide an external model in using the tools safely.

Like `virtual-ca ui`, it is an **additive transport layer**: Serving-only, single process, over the
same embedded KB, with **no new internal LLM prompts, no new pipeline stages, and no change to
retrieval, verification or STM semantics**.

## 2. Locked v1 decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Command and default endpoint | New `virtual-ca mcp` subcommand; default `MCP_HOST=127.0.0.1`, `MCP_PORT=8001`; endpoint path `/mcp`. |
| 2 | Protocol / SDK | Official Python MCP SDK, new optional extra `[mcp]` = `mcp>=2.3,<3` (SDK v2 `MCPServer` API). No hand-rolled JSON-RPC. |
| 3 | Transport mode | Streamable HTTP, **stateless** (`stateless_http=True`) with **JSON responses** (`json_response=True`). No MCP transport session tracking, no SSE answer stream, no server-initiated sampling/elicitation/roots. |
| 4 | Domain sessions | Conversation state stays in the existing STM SQLite store, keyed by an explicit `session_id` tool argument — independent of MCP transport sessions. |
| 5 | Scope | **Serving only**, exactly like the web UI: retrieval, grounded answer, sessions, stats and read-only pack/document info. No learning, pack mutations, review resolution, export/import, or KB writes. |
| 6 | Auth / binding | Loopback only by default; **no authentication**; non-loopback bind requires `--allow-remote` and prints a warning; SDK DNS-rebinding protection enabled with a loopback allowlist by default. |
| 7 | LLM usage | Only the `ask` tool calls the internal LLM (same `ServingAgent` hot path as CLI/web). Deterministic tools never call the internal answer LLM; `query_context` and `hybrid_search` may call the embedding gateway (with existing FTS fallback). |
| 8 | Thinking / reasoning | Never exposed over MCP. No thinking toggle, no `reasoning_content`, no `thinking` events; only the optional `thinking_level` (`low|mid|high`, default `LLM_THINKING_LEVEL=low`) and `max_tool_calls` (default `SERVING_MAX_TOOL_CALLS=4`; `0` disables tools) on `ask`, resolved/forwarded server-side (same as web). |
| 9 | Prompt inventory | Unchanged at **6 internal gateway prompts**. MCP prompts are static client-side text templates returned by `prompts/get`; they trigger no server LLM call. |
| 10 | Process model | One process, one `VirtualCA`, one uvicorn worker (embedded Chroma/NetworkX/SQLite are not multi-process safe). Do not run `virtual-ca ui` and `virtual-ca mcp` simultaneously against the same `LOCAL_KB_DIR`. |
| 11 | Dependency isolation | The base install must keep working; `virtual-ca mcp` imports the MCP runner lazily and prints a `pip install -e ".[mcp]"` hint when the extra is missing. `virtual_ca/mcp/__init__.py` imports only the standard library. |

### Why stateless + JSON responses (recommended)

- Every v1 tool is request/response. Nothing needs server→client notifications (progress, sampling,
  elicitation, roots) or resumable SSE streams.
- No transport session lifecycle (no `Mcp-Session-Id` tracking, idle timeout, 404 after restart,
  max-session limits) and no extra state to keep in sync with the embedded KB.
- Legacy session-based requests and the modern single-exchange protocol (2026-07-28) are both
  handled by the SDK; domain multi-turn memory is explicit via `session_id`.
- Trade-off: no MCP progress/log notifications and no partial-answer streaming for slow `ask` calls.
  A later slice can switch to stateful/SSE if progress reporting is required; the tool surface does
  not change.

## 3. What is exposed — overview

### 3.1 Tools (10)

| Tool | Category | Calls internal LLM? | Writes STM? | Mirrors |
|---|---|---|---|---|
| `ask` | Grounded answer | **Yes** (server-side Serving Agent) | Only when `session_id` is passed | Web Ask mode / CLI `ask` |
| `query_context` | Deterministic retrieval | No | No (reads session profile/working memory if `session_id` passed) | Web Query mode / CLI `query` |
| `hybrid_search` | Deterministic low-level lookup | No (embedding gateway only) | No | Internal Serving tool `hybrid_search` |
| `get_chunk` | Deterministic hydration | No | No | Internal Serving tool `get_chunk` |
| `get_section_neighborhood` | Deterministic graph lookup | No | No | Internal Serving tool `get_section_neighborhood` |
| `resolve_mapping` | Deterministic mapping | No | No | Internal Serving tool `resolve_mapping` |
| `create_session` | Session | No | Creates session | Web `POST /api/sessions` |
| `get_session` | Session (read-only) | No | No | Web `GET /api/sessions/{id}` |
| `reset_session` | Session | No | Deletes session | Web `DELETE /api/sessions/{id}` |
| `get_stats` | Status (read-only) | No | No | Web `/api/stats` + `/api/capabilities` |

All tools return a single compact JSON object (delivered by the SDK as text JSON content and
structured content). Tool failures use MCP tool errors (`ToolError` → `isError=true`) with
sanitized messages; no stack traces, secrets, or reasoning text.

Tool annotations (hints only):

- retrieval/read tools + `get_stats`/`get_session`: `readOnlyHint=True`, `destructiveHint=False`,
  `idempotentHint=True`, `openWorldHint=False`;
- `ask`: `readOnlyHint=False` (may persist STM), `destructiveHint=False`, `idempotentHint=False`,
  `openWorldHint=False`;
- `create_session`: `readOnlyHint=False`, `destructiveHint=False`, `idempotentHint=False`;
- `reset_session`: `readOnlyHint=False`, `destructiveHint=True`, `idempotentHint=True`.

### 3.2 Resources (8)

| URI | MIME | Content |
|---|---|---|
| `virtualca://guide` | `text/markdown` | Usage guide: tool workflow, citation rules, stub/mapping/pack semantics, session usage, limits, educational-use disclaimer. |
| `virtualca://capabilities` | `application/json` | Version, LLM enabled/model, transport mode, limits, presets, exposed tool/resource/prompt names (no secrets). |
| `virtualca://stats` | `application/json` | Same statistics object as `VirtualCA.stats()` / `/api/stats`. |
| `virtualca://documents` | `application/json` | Learned documents summary (doc ids, statute codes, filenames, effective dates, source format, ingest time/run; **no local source paths or hashes**). |
| `virtualca://packs` | `application/json` | Learned information pack summaries (id, track, title, revision, issuer, counts, learned_at). |
| `virtualca://packs/{pack_id}` | `application/json` | One pack summary + document list + counts (no large `chunk_uids`/`node_uids` lists). |
| `virtualca://sessions/{session_id}` | `application/json` | Serialized STM `SessionState`; read-only, never auto-creates; missing → resource error. |
| `virtualca://chunks/{uid}` | `application/json` | Small-to-Big hydrated blocks for one UID with **full untruncated** `content` and provenance flags (same hydration rules as `get_chunk`). |

### 3.3 Prompts (3, static client templates)

| Prompt | Arguments | Purpose |
|---|---|---|
| `grounded_answer` | `question`, optional `session_id` | Instructs the client model to call `ask`, present the verified answer, keep exact `[uid]` citations, surface verification/warnings, disclose stubs and supplemental pack attribution, and fall back to `query_context` if the LLM is disabled. |
| `research_question` | `question`, optional `statute_code` | Instructs an external model to research with `query_context` → `get_section_neighborhood` / `get_chunk` / `resolve_mapping` as needed, cite exact returned `[uid]` values only, disclose stub prior-law text, mapping status and pack attribution. |
| `compare_section_mapping` | `section`, optional `from_act` (default `ITA_2025`), optional `to_act` (default `ITA_1961`) | Uses `resolve_mapping` and `get_chunk` to compare mapped provisions, state mapping direction/status (`direct`/`split`/`merged`/`new`/`omitted`), and disclose when mapped full text is not loaded. |

These are MCP `prompts/*` templates (server returns message texts only). They are **not** added to
`prompts/` registry and do not change the six internal gateway prompts.

### 3.4 Server instructions (`initialize` response)

The `MCPServer(instructions=...)` text will state, concisely:

- Virtual CA is a local GraphRAG KB for Indian Income Tax statutes (ITA_2025 / ITR_2026 + prior-law
  ITA_1961/ITR_1962 stubs) plus mandatory/developmental Information Packs.
- Use `ask` for a verified grounded answer with citations; use `query_context` for context-only
  retrieval (no LLM) and self-reasoning; use `hybrid_search` for filtered lookup, `get_chunk` for
  hydrated unit text, `get_section_neighborhood` for related material, `resolve_mapping` for
  2025↔1961 comparisons, and `get_stats` for KB status.
- Multi-turn memory requires a session: call `create_session`, reuse its `session_id` in `ask` /
  `query_context`, and use `reset_session` to clear it.
- Always cite exact `[uid]` values returned by tools; never invent UIDs or section numbers.
- `has_full_text=false` / `stub=true` means full text is not loaded — disclose that, do not fill
  prior-law text from memory.
- Blocks with `track` `mandatory`/`developmental` are supplemental Information Packs, not statute:
  name the pack (`pack_id`) and prefer statutory text on conflict.
- For split/merged/omitted mappings, state the mapping status.
- Tool block `content` is capped (1600 chars) and marked `content_truncated`; read
  `virtualca://chunks/{uid}` for full untruncated hydrated text.

## 4. Tools — detailed design

### 4.1 Shared payload conventions

MCP block payloads reuse `serving.tools.compact_block()` and keep every provenance flag. The MCP
payload builder adds `content_truncated` without changing the internal Serving tool payloads:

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

Non-statutory blocks (`track != "statutory"`) always include pack fields (`track`, `pack_id`,
`revision`, `issuer`, `unit_kind`, `fact_key`, `anchors`), exactly like the existing compact tool
blocks. Extra context-specific fields:

- `hybrid_search` results: `score` per block + `embedding_degraded`;
- `get_section_neighborhood`: `relations` per block (same relation objects as internal tool);
- `resolve_mapping`: `blocks` carry mapping type/remarks, and `mappings[]` entries carry
  `new_uid`, `old_uid`, `mapping_type`, `remarks`, `raw_reference`, `has_full_text`.

Content caps: list/search/hydration tools return at most 1600 characters per block `content`
(`content_truncated=true` when shortened). `virtualca://chunks/{uid}` returns full text.

### 4.2 `ask` — grounded answer (internal LLM)

**Arguments** (strict; unknown keys rejected, same limits as web `ChatRequest`):

| Argument | Type | Bounds / default |
|---|---|---|
| `question` | string, required | 1–8,000 chars, non-blank |
| `session_id` | string, optional | `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; if given, session is loaded/created and STM is persisted; if omitted, ephemeral (no STM write, response `session_id=null`) |
| `top_k` | integer, optional | 1–50; default `DEFAULT_QUERY_TOP_K` (8) |
| `statute_code` | string, optional | normalized `[A-Z0-9][A-Z0-9_-]{0,31}` |
| `thinking_level` | string, optional | `low`, `mid` or `high`; default `LLM_THINKING_LEVEL` (`low`); resolved server-side to the configured gateway `reasoning_effort` for the answer/repair calls only (never the session updater) |
| `max_tool_calls` | integer, optional | `>= 0`; max tool calls in the answer reasoning loop (`0` disables tools); omitted uses `SERVING_MAX_TOOL_CALLS` (`4`) |
| `include_trace` | boolean, optional | default `false`; when true include the existing `Answer.trace` (no reasoning text) |

**Behavior**: calls `VirtualCA.ask(...)` (same retrieval, bounded internal tool loop, deterministic
verification, one-shot repair on hard failure, STM update). Per-session lock rejects concurrent
`ask` calls on the same `session_id` with a tool error (`session is already processing a turn`),
mirroring the web `409` behavior; other sessions run concurrently. If `LLM_ENABLED=false`, returns
a tool error explaining that `ask` requires the LLM and pointing to `query_context`.

**Result** (compact; never includes full context blocks, trace by default, or reasoning):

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
  for cited UIDs that have a block in `answer.blocks` (one per UID).
- `usage` comes from `Answer.trace.usage` (zeros when absent); `model` from `Answer.trace.model` or
  `settings.llm_model`.
- Optional `trace` (only with `include_trace=true`) is the existing `Answer.trace` dict.

### 4.3 `query_context` — deterministic full retrieval (no LLM)

Mirrors web Query mode / CLI `query` (`VirtualCA.query`).

**Arguments**:

| Argument | Type | Bounds / default |
|---|---|---|
| `question` | string, required | 1–8,000 chars, non-blank |
| `session_id` | string, optional | valid session id; loads profile + working memory for soft applicability boost and working-memory seeds; **read-only**, no STM write and no session lock |
| `top_k` | integer, optional | 1–50; default 8 |
| `statute_code` | string, optional | normalized statute code |
| `include_trace` | boolean, optional | default `false` |

**Result**: `{"question": "...", "blocks": [McpBlock, ...]}` plus `"trace"` only when
`include_trace=true` (the existing `QueryResult.trace`; trimmed if needed to stay bounded).
Blocks are already authority-ordered and Small-to-Big hydrated, include citation-seed hits and
1-hop expansion, and expose `has_full_text`/stub/mapping/pack metadata.

### 4.4 `hybrid_search` — direct hybrid lookup

Mirrors internal Serving tool arguments and payload.

**Arguments**: `query` (required, 1–8,000 non-blank), `top_k` (1–50, default 8), `filters` (optional
strict object with only deterministic keys: `statute_code`, `entity_type`, `doc_id`, `track`,
`pack_id`; unknown keys rejected; `entity_type` accepts the existing `EntityType` values
`section|subsection|proviso|explanation|rule|form|circular|notification|schedule|table_fact|
memory_note|info_unit`; `track` is `statutory|mandatory|developmental`).

**Result**:

```json
{
  "query": "...",
  "filters": {"statute_code": "ITA_2025"},
  "results": [ {"uid": "...", "score": 0.91, "content_truncated": false, "...": "..."} ],
  "embedding_degraded": false
}
```

No expansion or hydration (use `query_context` or `get_chunk` for that). Backed by
`RetrievalEngine.hybrid_search(...)`, which uses RRF + soft applicability boost and deterministic
hard filters only.

### 4.5 `get_chunk` — hydrated unit fetch

**Arguments**: `uid` (required, 1–128 chars; exact chunk/stub UID).

**Result**: `{"uid": "...", "hydrated_uids": ["..."], "blocks": [McpBlock, ...]}` with compact
blocks (1600-char content cap) and Small-to-Big hydration (requested unit + parent + sibling
sub-sections/provisos/explanations). Missing UID / empty result → tool error. A proviso or
sub-section is never returned without its parent/siblings.

### 4.6 `get_section_neighborhood`

**Arguments**: `uid` (required), `hops` (integer 1–2, default 1), `include` (optional array of
categories from `provisos`, `subsections`, `rules`, `forms`, `xrefs`, `notes`, `mapping`,
`supplements`).

**Result**: `{"uid": "...", "hops": 1, "blocks": [{...McpBlock, "relations": [...]}, ...]}` plus
supplement anchor/relation metadata on `SUPPLEMENTS` edges. Missing UID → tool error. Uses
`RetrievalEngine.section_neighborhood(...)`.

### 4.7 `resolve_mapping`

**Arguments**: `section` (required, 1–128 chars: section number like `80C`, `194J`, or a UID),
`from_act`, `to_act` (required statute codes, normalized uppercase; supported pairs are the
existing mapping directions between current and prior Acts, i.e. ITA_2025↔ITA_1961 and
ITR_2026↔ITR_1962).

**Result** (same payload shape as the internal tool):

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
  "blocks": [ {"uid": "ITA_2025:SEC:123", "has_full_text": true, "...": "..."} ]
}
```

Unsupported act pair/direction or empty section → tool error. `found=false` without an engine
error (e.g. valid source with no mapping) returns the payload normally so the model can report it.

### 4.8 `create_session`

No arguments. Creates a fresh STM session (`VirtualCA.session(VirtualCA.new_session_id())`) and
returns `{"session_id": "...", "session": <SessionState JSON>}` (same shape as web
`POST /api/sessions`).

### 4.9 `get_session`

**Arguments**: `session_id` (required, validated). Read-only: returns
`{"session_id": "...", "found": true, "session": <SessionState JSON>}` or
`{"session_id": "...", "found": false, "session": null}` without creating a session.

### 4.10 `reset_session`

**Arguments**: `session_id` (required, validated). Refuses with a tool error while that session is
processing an `ask` turn; otherwise clears it and returns `{"session_id": "...", "deleted": bool}`
(idempotent: missing session returns `deleted=false`).

### 4.11 `get_stats`

No arguments. Returns KB status and server capabilities in one read-only call:

```json
{
  "version": "0.1.0",
  "llm_enabled": true,
  "llm_model": "local-llm",
  "transport": {"type": "streamable-http", "path": "/mcp", "stateless": true, "json_response": true},
  "stats": {"documents": 3, "chunks": 13909, "...": "..."},
  "packs": [
    {"pack_id": "HRA_EXEMPTION", "track": "mandatory", "title": "...", "revision": "v2",
     "issuer": "...", "unit_count": 0, "fact_count": 0, "anchor_count": 0, "learned_at": "..."}
  ],
  "limits": {
    "message_chars": 8000,
    "top_k_max": 50,
    "block_content_chars": 1600,
    "max_body_bytes": 262144,
    "thinking_levels": [
      {"level": "low", "label": "Low", "reasoning_effort": "low"},
      {"level": "mid", "label": "Mid", "reasoning_effort": "high"},
      {"level": "high", "label": "High", "reasoning_effort": "max"}
    ],
    "default_thinking_level": "low",
    "default_max_tool_calls": 4
  }
}
```

## 5. Resources — detailed design

- URI templates use MCP resource templates; SDK handles URI matching/decoding. Handlers validate
  IDs/UIDs with the existing rules and raise a resource error for invalid/missing values.
- JSON resources return Pydantic-serialized data (`model_dump(mode="json")`), never secrets or
  local filesystem `source_path`.
- `virtualca://guide`: short Markdown generated from the same text as server instructions plus a
  tool/resource index and the educational-use disclaimer.
- `virtualca://capabilities`: version, app name, LLM enabled/model, transport mode, limits,
  thinking preset list/default, exposed tool/resource/prompt names; no URLs containing keys, no env
  values, no secrets.
- `virtualca://stats`: `VirtualCA.stats()`.
- `virtualca://documents`: `DocumentRecord` summaries from `virtual_ca.storage.registry.list()` via a
  new facade read helper (`doc_id`, `statute_code`, `filename`, `effective_date`, `source_format`,
  `ingested_at`, `learn_run_id`, plus `metadata` count/filters? keep `metadata` omitted unless
  needed — minimally omit `sha256` and `source_path`).
- `virtualca://packs`: `InfoPackRecord` summary list from `list_packs()`; `virtualca://packs/{pack_id}`:
  summary record + documents + counts; missing pack → resource error.
- `virtualca://sessions/{session_id}`: read-only lookup (new non-creating facade helper
  `get_session`); missing/expired → resource error, never creates or renews a session.
- `virtualca://chunks/{uid}`: same hydration as `get_chunk` but with full `markdown_content`
  returned under `content` (no truncation) and the same provenance fields. Observed live-KB max
  single chunk ≈33 KB, so an explicit resource read remains bounded in practice; callers should
  still expect larger hydrated results for big sections/forms.

## 6. Prompts — detailed design

Prompt functions accept typed arguments with descriptions and return one user-role message (or a
short message list). They never call the LLM or tools server-side.

1. **`grounded_answer(question, session_id=None)`**
   - Message tells the client model to call `ask` with the question and (if provided) session id,
     then present the returned `answer` with its exact `[uid]` citations, verification status and
     warnings; disclose any `has_full_text=false` source; name pack `track`/`pack_id` for
     supplemental sources; do not add claims unsupported by the tool result; if `ask` reports the
     LLM is disabled, call `query_context` and answer only from returned blocks.
2. **`research_question(question, statute_code=None)`**
   - Message gives a retrieval workflow: call `query_context` first; then use
     `get_section_neighborhood` / `get_chunk` / `resolve_mapping` for follow-ups; cite only exact
     `[uid]` values returned by tools; state mapping status; disclose stubs; label mandatory/
     developmental pack content as supplemental; summarize what was found and any gaps.
3. **`compare_section_mapping(section, from_act="ITA_2025", to_act="ITA_1961")`**
   - Message tells the client to call `resolve_mapping(section, from_act, to_act)`, state the
     direction and mapping status/`mapping_type` for each mapping, fetch mapped units with
     `get_chunk` only for UIDs returned by the resolution, compare current vs prior provisions,
     and explicitly disclose when mapped prior-law text is not loaded (`has_full_text=false`).

## 7. Transport, sessions, lifecycle

- **Endpoint**: `POST /mcp` on the bound host/port (`http://127.0.0.1:8001/mcp` by default).
  A tiny `GET /` JSON index `{name, version, endpoint: "/mcp"}` is available for human
  discoverability; other paths return 404.
- **SDK wiring**:
  - `MCPServer` from `mcp.server` (`mcp>=2.3,<3`), constructed with `name="virtual-ca"`, `title`,
    `description`, `instructions`, `version=__version__`.
  - `mcp_http_app = mcp_server.streamable_http_app(streamable_http_path="/mcp",
    stateless_http=True, json_response=True, max_request_body_size=262144,
    transport_security=<explicit settings>)`.
  - Outer Starlette app: route `/` index + `Mount("/", app=mcp_http_app)`; outer lifespan runs
    `async with mcp_server.session_manager.run(): try: yield finally: await virtual_ca.close()`
    (a mounted sub-app's own lifespan does not run — without entering the session manager every
    request fails with "Task group is not initialized").
  - Tools/resources/prompts close over the injected `VirtualCA` and are registered on the
    `MCPServer` instance built per app; no module-level global KB.
- **Stateless behavior**: no `Mcp-Session-Id` tracking, no GET event stream, no resumability event
  store; each HTTP request is self-contained. Works after server restart without client
  re-initialization failures. Domain STM sessions live in `sessions.db` and survive restarts per
  existing TTL rules.
- **Per-session turn lock**: in-process `dict[str, asyncio.Lock]` like the web server; `ask` with
  `session_id` acquires the lock for the turn and releases on completion/error/cancellation;
  `reset_session` refuses while busy; concurrent `ask` on the same session returns a tool error
  instead of corrupting STM. Different sessions/no-session calls run concurrently (LLM concurrency
  remains capped by `LLM_CONCURRENCY`).
- **Process model**: single worker; never run `ui` and `mcp` simultaneously on the same
  `LOCAL_KB_DIR`; stop the server before CLI learning/pack/export/import operations (same embedded
  single-process rule as today).
- **Shutdown**: SIGINT/graceful uvicorn shutdown closes the session manager, Serving Agent, and
  storage once; bind failures exit non-zero with a friendly message.

## 8. Security, limits and privacy

| Area | Design |
|---|---|
| Binding | Default `127.0.0.1:8001`; non-loopback `--host` refused unless `--allow-remote` (exit 2, message says no authentication). Same warning text pattern as `ui`. |
| DNS rebinding protection | Explicit `TransportSecuritySettings`. Loopback defaults: allowed hosts `127.0.0.1`, `127.0.0.1:*`, `localhost`, `localhost:*`, `[::1]`, `[::1]:*`; allowed origins the `http://` equivalents. Non-loopback `--allow-remote`: add concrete bind host (`host:*`) plus optional comma-separated `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS`; wildcard bind (`0.0.0.0`/`::`) without any allowlist disables the SDK Host/Origin check and prints a prominent warning (trusted networks only, no auth). |
| Origin/CORS | No CORS headers. Browsers cannot call cross-origin JSON endpoints without preflight; SDK Host/Origin allowlist rejects unexpected browser origins on loopback. |
| Request body | `max_request_body_size=262144` (256 KiB) passed to the SDK (default 4 MiB lowered; SDK returns HTTP 413 before parsing). |
| Argument bounds | `question`/`query` 1–8,000 non-blank chars; `top_k` 1–50; `session_id` pattern `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; `statute_code` pattern; `uid`/`section` ≤128 chars; `filters` strict keys only; `include` enum only; `thinking_level` enum only; `max_tool_calls` integer ≥0. Shared validators extracted so web and MCP enforce identical limits. |
| Headers | Every response gets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`; no stack traces. |
| Errors | Validation handled by SDK/Pydantic (`isError=true`); anticipated failures raise `ToolError` with safe messages; unexpected exceptions are caught by ASGI middleware and return a generic HTTP 500 JSON-RPC-shaped error without details/secrets; details logged server-side only. |
| Secrets & privacy | No secrets in capabilities/stats/resources/errors; no `reasoning_content` anywhere; no `source_path`/`sha256` in document resource; no learning payloads or KB exports accessible. |
| Scope | Read-only KB + STM session create/read/reset only. No tools that mutate the KB, learn, remove/reset packs, export/import, or resolve review items. |

## 9. CLI, configuration and dependencies

### 9.1 CLI

```text
virtual-ca mcp [--host HOST] [--port PORT] [--allow-remote]
```

- `--host`: default `MCP_HOST` (`127.0.0.1`); non-loopback requires `--allow-remote`.
- `--port`: default `MCP_PORT` (`8001`); integer 1–65535.
- `--allow-remote`: explicit opt-in; prints no-authentication warning.
- No `--open`, no `--allow-thinking`.
- Lazy import of `virtual_ca.mcp.runner`; missing `mcp` SDK prints:
  `virtual-ca mcp: error: MCP dependencies are not installed (...). Install them with: pip install -e ".[mcp]"`.
- Banner (stdout) example:
  ```text
  Virtual CA MCP: http://127.0.0.1:8001/mcp
  transport: Streamable HTTP (stateless, JSON responses)
  LLM: enabled (local-llm)
  ```
  If `LLM_ENABLED=false`, print `LLM: disabled (ask unavailable; retrieval tools only)`.
- Exit codes: `0` clean shutdown, `1` start/bind failure, `2` validation/lazy-extra error.
- Runner mirrors `web/runner.py`: injectable `server_factory`, out/err streams, loopback gate,
  uvicorn config (`timeout_graceful_shutdown=3`, `access_log=False`, configured log level), final
  `VirtualCA.close()` in `finally`.

### 9.2 Settings (`.env.example` / `config.py`)

| Variable | Default | Meaning |
|---|---|---|
| `MCP_HOST` | `127.0.0.1` | Bind address; non-loopback needs `--allow-remote`. |
| `MCP_PORT` | `8001` | Listen port (1–65535). |
| `MCP_ALLOWED_HOSTS` | empty | Optional comma-separated extra Host header entries for non-loopback binds (e.g. `mcp.example.com:*,192.168.1.5:*`). |
| `MCP_ALLOWED_ORIGINS` | empty | Optional comma-separated extra Origin entries for non-loopback binds. |

Fixed constants: endpoint path `/mcp`, `max_request_body_size=262144`, block content cap `1600`.
No `MCP_PATH` env in v1 (can be added later if needed).

### 9.3 Optional dependency and tooling

- `pyproject.toml`: add
  ```toml
  mcp = [
    "mcp>=2.3,<3",
  ]
  ```
  (`mcp` 2.3 supports Python >=3.10 and pulls `starlette`/`uvicorn`; no FastAPI dependency needed
  for this extra — the MCP wrapper uses Starlette + plain ASGI middleware like `web/server.py`.)
- Add `"mcp.*"` to mypy `ignore_missing_imports` overrides alongside `fastapi.*`/`starlette.*`/
  `uvicorn.*`; avoid type-checking third-party SDK internals.
- CI installs `".[dev,web,mcp]"` so MCP tests run in CI.
- Base install and `[web]`-only install remain unchanged; `virtual_ca/mcp/__init__.py` is stdlib
  only (like `virtual_ca/web/__init__.py`) so CLI help/option validation works without the extra.

## 10. Code architecture and reuse

### 10.1 New package `src/virtual_ca/mcp/`

```text
src/virtual_ca/mcp/
├── __init__.py      # stdlib-only: McpOptions dataclass (+ shared loopback helper import)
├── server.py        # create_mcp_server(...) / create_mcp_app(...): MCPServer setup,
│                    # streamable HTTP app, Starlette wrapper, lifespan, guard middleware,
│                    # transport-security builder, GET / index
├── tools.py         # strict Pydantic arg models + 10 tool handlers + MCP payload builder
├── resources.py     # 8 resource handlers/templates + read-only facade reads
├── prompts.py       # 3 static MCP prompt templates + server instructions/guide text
└── runner.py        # uvicorn runner, banner, bind-failure handling (mirrors web/runner.py)
```

Test files: `tests/unit/mcp/{test_tools,test_resources_prompts,test_server,test_runner}.py`,
`tests/unit/test_cli_mcp.py`, plus small additions to existing config/app/facade tests and
optional live smoke in `tests/integration/` or `scripts/integration_check.py`.

### 10.2 Shared helpers / small refactors (no behavior change)

- **Loopback helper**: extract `is_loopback_host` into stdlib-only `src/virtual_ca/net.py`; both
  `ui` and `mcp` import it; re-export from `virtual_ca.web` for backward compatibility with
  existing imports/tests. MCP does not depend on the `web` package.
- **Request validation**: extract `MAX_MESSAGE_CHARS`, `MAX_TOP_K`, `validate_session_id`,
  statute-code validation into shared pure-Pydantic `virtual_ca/serving/validation.py` used by
  `web/schemas.py` and `mcp/tools.py`; existing web behavior/tests unchanged.
- **Payloads**: reuse `serving.tools.compact_block()`; MCP builder adds `content_truncated`
  without changing internal Serving tool payloads.

### 10.3 Facade / Serving Agent additions (additive)

`VirtualCA` currently exposes `.query()`, `.ask()`, `.ask_stream()`, `.stats()`, `.session()`,
`.reset_session()`, pack methods. Add thin public read helpers (delegating to the existing
`ServingAgent`/`RetrievalEngine` and storage; no new logic):

| Method | Purpose |
|---|---|
| `ServingAgent.hybrid_search(...)` / `VirtualCA.hybrid_search(...)` | Expose `RetrievalEngine.hybrid_search` (blocks + trace). |
| `ServingAgent.get_chunk(uid)` / `VirtualCA.get_chunk(uid)` | Expose `RetrievalEngine.get_chunk` (hydrated `ContextBlock`s). |
| `ServingAgent.section_neighborhood(...)` / `VirtualCA.section_neighborhood(...)` | Expose `RetrievalEngine.section_neighborhood`. |
| `ServingAgent.resolve_mapping(...)` / `VirtualCA.resolve_mapping(...)` | Expose `RetrievalEngine.resolve_mapping` (`MappingResolution`). |
| `VirtualCA.get_session(session_id) -> SessionState | None` | Read-only STM lookup (does not create/renew); needed by `get_session` tool and session resource. |
| `VirtualCA.list_documents() -> list[DocumentRecord]` | Wraps `storage.registry.list()` for the documents resource. |

`query_context` uses existing `VirtualCA.query(...)`; `ask` uses existing `VirtualCA.ask(...)`;
`create_session` uses existing `VirtualCA.new_session_id()` + `.session(...)`; `reset_session` uses
existing `.reset_session(...)`; `get_stats` uses existing `.stats()` + `.list_packs()`.

The MCP layer never imports storage adapters directly beyond these facade helpers and never
modifies retrieval/verification/STM behavior. Error types (`LLMDisabledError`, `LLMError`,
validation errors) are mapped to sanitized `ToolError`s.

## 11. Error handling and observability

- Tool validation errors (bad types/bounds/extra keys) are returned by the SDK as tool errors with
  schema messages; handlers do not leak internals.
- Explicit `ToolError` messages:
  - `ask` + `LLM_ENABLED=false`: "LLM is disabled (LLM_ENABLED=false); use query_context, hybrid_search, get_chunk or resolve_mapping (no server LLM required)."
  - gateway failures without secrets (e.g. "LLM request failed").
  - `get_chunk`/`get_section_neighborhood`/`resolve_mapping` missing or unsupported input: the
    existing engine error message.
  - session busy: "session is already processing a turn".
- Unexpected exceptions: ASGI middleware catches before response start, logs `logger.exception`
  server-side, returns generic 500 JSON-RPC error `{"jsonrpc":"2.0","id":null,"error":{"code":
  -32603,"message":"internal server error"}}` with security headers; never re-raises after
  response started.
- Logging via `logging` only (no `print` outside CLI/runner banner); no request bodies or secrets
  logged; `usage`/accepted requests handled by uvicorn with `access_log=False` like web.

## 12. Testing plan

All new unit tests are offline: use existing fake embedders/LLMs, temp KB contexts, and the
official MCP SDK client against an in-process ASGI app or ephemeral loopback port. Tests must send
loopback `Host` headers (or pass explicit `transport_security`) because loopback DNS-rebinding
protection rejects test hosts without a port.

### 12.1 Unit tests

- **Tools (`tests/unit/mcp/test_tools.py`)**
  - Tool list names/count, input schema required keys, bounds and strict-extra rejection.
  - `resolve_mapping` 80C split case and stub flags; unsupported direction → tool error; response
    parity with internal `ServingTools` payload.
  - `get_chunk` proviso hydration includes parent + siblings; missing UID → tool error.
  - `get_section_neighborhood` categories/relations/supplements; invalid `include` rejected.
  - `hybrid_search` deterministic filters only, pack filters (`track`/`pack_id`), unknown filter
    key rejected, `embedding_degraded` flag; no expansion/hydration.
  - `query_context` hydrated/authority-ordered blocks, read-only session effect (no new STM file
    rows), `include_trace` behavior, truncation flags, pack fields preserved.
  - `ask` compact result shape (answer/citations/sources/verification/warnings/usage/model/
    session_updated), no blocks/trace/reasoning by default, `include_trace=true` parity, LLM
    disabled tool error, blank/long questions, thinking-level enum/default forwarded and updater
    excluded, session lock busy error, ephemeral vs persistent session behavior.
  - `create_session`/`get_session`/`reset_session` lifecycle, `deleted=false` idempotence, busy
    reset refused, invalid session IDs rejected.
  - `get_stats` shape, pack summaries, no secrets; document resource excludes `source_path`/hash.
- **Resources & prompts (`tests/unit/mcp/test_resources_prompts.py`)**
  - List/read all 8 resources; templates decode `{pack_id}`/`{session_id}`/`{uid}`; missing/invalid
    IDs → resource errors; chunk resource returns full untruncated hydrated blocks; session
    resource is read-only; packs/documents payloads exclude large/sensitive fields; guide and
    capabilities contain no secrets/reasoning; prompts list/get render valid messages with
    defaults and optional args, and never call tools/LLM.
- **Server & transport (`tests/unit/mcp/test_server.py`)**
  - `create_mcp_app` wiring: `/mcp` responds to MCP initialize/tools/list/tools/call/resources/
    prompts through the official SDK client; `/` index JSON; unknown path 404.
  - Stateless JSON behavior: no MCP session cookie/header required across calls; restarting a new
    app + same `session_id` preserves STM via SQLite; lifespan enters session manager and closes
    `VirtualCA` on exit.
  - Security: loopback Host/Origin allowlist (unexpected Host → 421, unexpected Origin → 403),
    configured allowlist for remote mode, oversized body → 413, security headers/cache-control on
    responses, generic 500 for unhandled handler exception, no secrets/reasoning in error bodies,
    CORS absent.
  - Concurrency: two concurrent `ask` calls same session → one succeeds/one busy error; different
    sessions proceed; `reset_session` blocked while busy.
  - No mutation surface: tool list contains exactly the 10 tools (no learn/pack/export/import/
    review tools).
- **CLI/runner/config (`tests/unit/test_cli_mcp.py`, `tests/unit/mcp/test_runner.py`,
  `tests/unit/test_config.py`)**
  - Parser defaults (`MCP_HOST`/`MCP_PORT` 8001), `--host`/`--port`/`--allow-remote` overrides,
    invalid ports, blank host, remote refusal without flag, loopback hosts allowed.
  - Lazy-import hint when `mcp` is missing; keyboard interrupt; bind failure; banner text;
    runner loopback warning; `main` dispatch for `mcp`.
  - Settings defaults/validation/env loading; `.env.example` contains vars.
- **Facade reuse tests** in existing `tests/unit/serving/test_app.py` (or new
  `test_mcp_facade.py`): new `VirtualCA` helpers delegate to the shared Serving Agent/engine and
  preserve existing query/ask behavior.

### 12.2 Integration / live (optional-gated)

- Extend `scripts/integration_check.py` with an MCP smoke step (lazily skipped if `[mcp]` extra is
  absent or `--skip-mcp`): start the app on an ephemeral loopback port with the live gateway,
  initialize via SDK client, verify `tools/list`, `query_context`, a grounded `ask` (verification
  passed/citations present), `get_stats`, and session follow-up; errors redacted.
- Optional live test in `tests/integration/` marked `@pytest.mark.live` using the existing
  `VIRTUAL_CA_LIVE=1` gate.

### 12.3 Regression gates (must stay green)

- Existing suite (547 passed / 2 live-skipped baseline) unchanged plus new MCP tests.
- `ruff check .`, `ruff format --check .`, strict `mypy`.
- Golden eval `python -m tests.eval.runner --reference --report tests/eval/eval_report.json` — all
  17 gates pass (no retrieval/agent/prompt changes).
- Wheel build check includes `virtual_ca/mcp/*` modules and extras metadata.

## 13. Documentation and repository updates (implementation phase)

- **`docs/MCP.md`** (new): quickstart, install extra, client config example
  (`{"mcpServers": {"virtual-ca": {"type": "http", "url": "http://127.0.0.1:8001/mcp"}}}`), CLI/env
  table, tool reference with JSON shapes, resources, prompts, recommended workflows, sessions,
  pack/stub/mapping semantics, limits/security/scope, troubleshooting (connection refused, 421 Host,
  413 body, LLM disabled, long ask timeouts), and the single-process caveat.
- **`README.md`**: add MCP to the local interfaces overview/quickstart and link `docs/MCP.md`.
- **`ARCHITECTURE.md`**: add §5.5 "MCP server (Streamable HTTP, additive transport layer)" with
  tool/resource/prompt contract, stateless JSON choice, security/session rules; update §1 diagram
  transport interface, §6 prompt inventory note (MCP prompts are static client templates, total
  stays 6), §7 config, §8 CLI/library, §9 tests, §10 status; add invariant for MCP scope/no
  reasoning.
- **`AGENTS.md`**: authoritative docs item 6 (retire/rewrite `PLAN.md` entry for MCP), repository
  layout, commands (`virtual-ca mcp`), design invariants, current status, progress log; update
  delivery checklist.
- **`.env.example`**, **`docs/CONFIGURATION.md`**, **`docs/SERVING.md`**, **`BENCHMARK.md`**,
  **`docs/WEB_UI.md`** (cross-reference), **`pyproject.toml`**, **`.github/workflows/ci.yml`**.
- `PLAN.md`: mark implemented with results when done, then retire or replace with a short pointer
  as is repo convention.

## 14. Implementation slices

1. **Slice 1 — foundations and shared helpers**
   - `[mcp]` extra, settings (`MCP_HOST`, `MCP_PORT`, allowlist vars), `.env.example`, mypy
     override, CI extra.
   - Shared loopback helper + shared request validators; `McpOptions`; facade additions
     (`hybrid_search`, `get_chunk`, `section_neighborhood`, `resolve_mapping`, `get_session`,
     `list_documents`) and tests. No MCP imports required yet except optional package skeleton.
2. **Slice 2 — MCP surface (tools/resources/prompts)**
   - `mcp/tools.py`, `resources.py`, `prompts.py`, `server.py` server/tool registration and
     instructions/guide; payload builder; unit tests for every tool/resource/prompt through direct
     handler/SDK in-process calls.
3. **Slice 3 — HTTP app, transport security, runner, CLI**
   - `create_mcp_app` wrapper (Starlette, lifespan, guard middleware, DNS-rebinding settings,
     body limit, index route), `mcp/runner.py`, CLI `mcp` parser/command/lazy hint; transport,
     security, runner and CLI tests.
4. **Slice 4 — docs, integration smoke, full verification**
   - `docs/MCP.md` + README/ARCHITECTURE/AGENTS/config/docs updates, integration smoke, run full
     suite, lint, format, mypy, golden eval, wheel check; update `PLAN.md` status/results.

Each slice must keep existing tests/lint/mypy/eval green; slices 1–2 can land without exposing a
network endpoint until slice 3.

## 15. Acceptance criteria

- `pip install -e ".[dev,web,mcp]"` works; `.\.venv\Scripts\virtual-ca.exe mcp` starts on
  `http://127.0.0.1:8001/mcp`, prints the endpoint banner, and refuses non-loopback hosts without
  `--allow-remote`.
- Official MCP Python SDK client (and MCP Inspector) can initialize, list/read all resources and
  prompts, and call all 10 tools against a test/live KB:
  - `resolve_mapping("80C", "ITA_1961", "ITA_2025")` returns `found=true`, `status="split"`,
    `ITA_2025:SEC:123` with `has_full_text=true` and `ITA_1961:SEC:80C` stub
    `has_full_text=false`;
  - `get_chunk` on a proviso returns parent + sibling provisos;
  - `query_context` returns hydrated authority-ordered blocks and never writes STM;
  - `ask` returns a verified answer with exact `[uid]` citations and compact sources; a second
    call with the same `session_id` uses STM; `reset_session` clears it;
  - `get_stats` matches CLI/API stats; pack/doc/session/chunk resources read correctly.
- Security checks pass: loopback Host/Origin allowlist, `--allow-remote` gate + warning, 256 KiB
  body limit, argument bounds, security headers, generic 500, no secrets/reasoning/source paths in
  any response; tool list is Serving-only (10 tools, no KB mutations).
- No new internal prompts/stages; existing tests, ruff, format, strict mypy, golden eval 17/17 and
  coverage expectations pass; docs and `.env.example` updated.

## 16. Out of scope for this plan

- Learning (`learn`), pack learn/remove/reset, review resolution, KB export/import over MCP.
- Stdio transport (`virtual-ca mcp --stdio`), auth/OAuth, TLS termination, deployment behind a
  reverse proxy, CORS for browser-based MCP clients.
- Answer token streaming, MCP progress/log notifications, sampling/elicitation/roots, event store
  resumability; thinking/reasoning diagnostics.
- Running web UI and MCP in one process / multi-worker serving; combined `virtual-ca serve`.
- MCP completion handler for resource/prompt arguments.
- Changes to retrieval, ranking, verification, STM, prompts, or storage formats.

## 17. Risks and mitigations

| Risk | Mitigation |
|---|---|
| MCP SDK v2 API/tooling churn | Pin `mcp>=2.3,<3`; isolate all imports in `virtual_ca/mcp/`; lazy import in CLI; test against pinned SDK client; no hand-rolled JSON-RPC. |
| Embedded storage single-process | Document prominently: one Serving process per `LOCAL_KB_DIR`; do not run `ui` and `mcp` concurrently; stop before CLI mutations/export/import. |
| Unauthenticated network exposure | Loopback default, `--allow-remote` opt-in warning, DNS-rebinding Host/Origin allowlist, no CORS, bounded bodies/args, read-only KB scope. |
| MCP client context bloat | Compact blocks (1600-char cap, `content_truncated` flag), default `top_k=8`, `ask` returns sources without block bodies, full text only via explicit resource read; instructions explain budgets. |
| Long `ask` latency / client timeout | Same bounded Serving loop; document recommended client timeout; no server-side timeout added beyond existing gateway settings; future progress support only if needed. |
| Stateless JSON response compatibility | SDK negotiates legacy and 2026-07-28; verify with official SDK client + MCP Inspector before release; single constant can switch to SSE/stateful if a target host requires it. |
| Drift from web/CLI behavior | Reuse `VirtualCA`/`RetrievalEngine`/`ServingTools` building blocks; shared validation limits; parity tests compare payloads with existing tools; no duplicated retrieval logic. |

## 18. Open questions for review (resolved during implementation)

All five questions were resolved as recommended: (1) stateless Streamable HTTP with JSON
responses (`stateless_http=True`, `json_response=True`); (2) the 10-tool set exactly as listed
(including `get_session`); (3) `ask` keeps the optional `thinking_level`
(default `low`, resolved to configured gateway `reasoning_effort` only, never returning
reasoning); (4)
`virtualca://chunks/{uid}` provides full untruncated hydrated text; (5) `MCP_ALLOWED_HOSTS` /
`MCP_ALLOWED_ORIGINS` are supported for remote binds, and a wildcard remote bind without an
allowlist disables the SDK Host/Origin check with a prominent warning.

1. **Transport default**: confirm stateless + JSON responses (recommended; no streaming/progress).
   Alternative: stateful Streamable HTTP with SSE responses (`json_response=False`) for progress
   notifications and MCP transport sessions.
2. **Tool naming/set**: names above (`query_context`, `ask`, `hybrid_search`, `get_chunk`,
   `get_section_neighborhood`, `resolve_mapping`, `create_session`, `get_session`,
   `reset_session`, `get_stats`). Any naming preferences or tools to add/remove (e.g. omit
   `get_session` tool and rely on the session resource)?
3. **`ask` thinking level**: optional `thinking_level` (default `low`, resolved to configured gateway `reasoning_effort`,
   matching web) with no reasoning output, or omit the parameter entirely?
4. **Full-text chunk resource**: include `virtualca://chunks/{uid}` untruncated hydrated reads
   (recommended), or keep only compact tool blocks (1600-char cap)?
5. **Remote allowlist**: are optional `MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS` env vars acceptable
   for `--allow-remote` binds, or should wildcard remote binds simply disable DNS-rebinding
   protection with a warning (closer to `ui --allow-remote`)?

## 19. Implementation results

All four slices landed in one working tree (uncommitted at the time of writing):

- **Foundations/helpers:** `[mcp]` extra (`mcp>=2.3,<3`, mypy override, sdist `PLAN.md`), CI
  `".[dev,web,mcp]"`, `config.py` + `.env.example` (`MCP_HOST`, `MCP_PORT`, `MCP_ALLOWED_HOSTS`,
  `MCP_ALLOWED_ORIGINS`), `net.py` (`is_loopback_host`), `serving/validation.py` shared
  validators/limits, and additive read-only `VirtualCA`/`ServingAgent` helpers
  (`hybrid_search`, `get_chunk`, `section_neighborhood`, `resolve_mapping`, `get_session`,
  `list_documents`).
- **MCP package:** `src/virtual_ca/mcp/{__init__,prompts,tools,resources,server,runner}.py` —
  10 strict Serving-only tools, 5 static + 3 template resources, 3 static prompt templates,
  stateless JSON Streamable HTTP `/mcp` app with `McpGuardMiddleware`, explicit
  `TransportSecuritySettings`, 256 KiB body limit and lifespan close, plus uvicorn runner/banner.
- **CLI:** `virtual-ca mcp [--host] [--port] [--allow-remote]` with blank-host and
  non-loopback gates, lazy import and missing-extra install hint.
- **Tests:** `tests/unit/mcp/` (`test_tools`, `test_resources_prompts`, `test_server`,
  `test_runner`, `helpers`, `conftest`), `tests/unit/test_cli_mcp.py`,
  `tests/unit/serving/test_mcp_facade.py`, MCP config tests, `tests/integration/test_live_mcp.py`
  (`VIRTUAL_CA_LIVE=1`-gated), and optional MCP smoke in `scripts/integration_check.py`
  (`--skip-mcp`) with offline tests.
- **Docs:** new `docs/MCP.md`; updates to `README.md`, `ARCHITECTURE.md` (§5.5, diagram,
  invariant #12, §6.2/§7/§8/§9/§10), `AGENTS.md`, `docs/CONFIGURATION.md`, `docs/SERVING.md`,
  `docs/WEB_UI.md`, `BENCHMARK.md`, and pack example README links.

**Verification (2026-12-21):**

- `pytest`: **682 passed, 3 live-skipped** (685 collected; the skips are the 2 live-client tests
  and the live MCP test gated on `VIRTUAL_CA_LIVE=1`).
- `ruff check .` clean; `ruff format --check .` — 196 files formatted; strict `mypy` clean
  (73 source files).
- Coverage: **90%** (11,005 statements, 789 missed; 3,938 branches, 534 partial).
- Golden eval: `python -m tests.eval.runner --reference --report tests/eval/eval_report.json` —
  **all 17 gates pass** (`overall_passed=True`).
- Wheel check: built wheel contains all 6 `virtual_ca/mcp/*` modules, web static assets and
  `[mcp]` extra metadata (`Requires-Dist: mcp<3,>=2.3; extra == 'mcp'`).
- Live `scripts/integration_check.py`: PASS — models / LLM chat+JSON+tool / streaming /
  embeddings / mini-learn+streamed ask all passed, plus `mcp_smoke`: initialized
  `virtual-ca 0.1.0`, 10 tools, `query_context` 11 blocks, verified `ask` with 9 citations,
  session persisted (2 turns) and reset.
- Live `VIRTUAL_CA_LIVE=1 pytest tests/integration/test_live_mcp.py`: 1 passed.

Acceptance criteria from §15 are met; no internal gateway prompts or pipeline stages were added
(inventory remains 6), and no retrieval, verification, STM or storage semantics changed.
