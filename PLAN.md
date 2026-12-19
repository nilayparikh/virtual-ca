# PLAN — Local Web UI for Virtual CA

> Status: **complete**. This file tracks the design and implementation of an optional,
> all-local web UI served by `virtual-ca ui`. Update the phase checklist and the progress log
> as work lands; keep `ARCHITECTURE.md`, `AGENTS.md`, `README.md`, and `.env.example` in sync.

## Goal

Add a command-line-served browser UI for the Serving Agent:

- `virtual-ca ui --port 8765` serves the app on the given port (loopback by default).
- Chat UI with grounded answers, citations, sources, verification, session memory.
- **Streaming** pipeline events and answer tokens over Server-Sent Events (SSE).
- **Thinking** panel (model `reasoning_content`) and **trace** timeline, both toggleable in the
  page, plus a raw-event inspector.
- No new prompts, no new pipeline stages, no external service. All-local embedded storage stays
  the only backend. Existing CLI/`ask()` behavior is unchanged.

## Design decisions

| Area | Decision |
|---|---|
| Server | Optional `[web]` extra: FastAPI + uvicorn. Single process, one shared `VirtualCA`; no multiple workers (embedded Chroma/SQLite). |
| Transport | `POST /api/chat/stream` → `text/event-stream`; browser consumes via `fetch` + `ReadableStream` (supports POST bodies, toggles, and `AbortController`). Heartbeat comments during long model waits. |
| Pipeline | Refactor `ServingAgent.ask` into a shared `_run_ask(..., emit, stream, thinking)` core. `ask()` keeps today's non-streaming behavior; `ask_stream()` yields typed events. |
| LLM streaming | Extend `LLMClient.chat(..., stream=False, on_delta=None)` with OpenAI-compatible SSE parsing, reasoning/content deltas, fragmented tool-call assembly, usage tolerance, pre-stream retries, mid-stream failure handling, and cache parity with non-stream calls. |
| Thinking | Separate **ephemeral diagnostic** channel only. Gated by `WEB_ALLOW_THINKING` (default false) + per-request `thinking`. Never enters `Answer`, `done`, trace, citations, STM/session state, exports, logs, or errors. UI labels it diagnostic/unverified and renders it as plain text. |
| Streaming answer | Stream a live draft; deterministic verification runs afterwards. On repair, emit `answer_reset` then the repaired answer. `done` is authoritative. |
| Frontend | Zero-build static HTML/CSS/ES modules shipped in the package. No Node toolchain, no CDN, no telemetry. Safe escaped markdown renderer. |
| Sessions | Reuse `STMService`; UI session ID in `localStorage`; New/Reset via API. Diagnostics are live-only; reload restores STM turns/profile/summary, not past thinking/trace. |
| Security | Loopback default; non-loopback requires `--allow-remote` + warning; same-origin only (no CORS), Origin check on mutating requests; message length limits; no secrets in capabilities/events. Optional token auth deferred. |
| Scope | v1: chat (ask), context-only query, stats, sessions, toggles. No learn/export/import/review mutations from the UI (they close/replace storage). |

## Architecture

```text
virtual-ca ui --host 127.0.0.1 --port 8765 [--open] [--allow-thinking]
  └─ web/runner.py → uvicorn.Server(create_app(settings, options))
       └─ FastAPI app (web/server.py)
            ├─ GET /                       static/index.html
            ├─ GET /static/*               app.js, styles.css
            ├─ GET /api/capabilities       feature gates/defaults (no secrets)
            ├─ GET /api/stats              collect_stats()
            ├─ POST/GET/DELETE /api/sessions
            └─ POST /api/chat/stream       SSE bridge (queue/heartbeat/cancel/lock)
                 └─ VirtualCA → ServingAgent._run_ask
                      retrieval → LLM/tool loop → verifier → repair → STM
                 └─ Browser: fetch POST + SSE parser + AbortController
```

## API and event contract

Endpoints: `GET /`, `GET /static/*`, `GET /api/capabilities`, `GET /api/stats`,
`POST /api/sessions`, `GET /api/sessions/{id}`, `DELETE /api/sessions/{id}`,
`POST /api/chat/stream`.

Turn request:

```json
{
  "message": "...",
  "session_id": "sess-...",
  "mode": "ask",
  "top_k": 8,
  "statute_code": "ITA_2025",
  "stream": true,
  "thinking": false,
  "thinking_budget_tokens": 65536
}
```

SSE envelope: `id: <seq>`, `event: <type>`, `data: {seq, type, ts, turn_id, data}`; exactly one
terminal event (`done` or `error`); `: keep-alive` comments every ~15 s.

Events: `turn_started`, `stage`, `thinking`, `llm_call`, `answer_reset`, `answer_delta`,
`tool_call`, `tool_result`, `verification`, `stm_update`, `warning`, `error`, `done`.
`done.answer` is the existing `Answer` model; `done.result` is `QueryResult` for query mode.
`Answer.trace` gains additive `timings_ms`, `llm_calls` (metadata only), `features`,
`model`, `thinking_budget_tokens` (when budgeted) and `usage` totals (prompt/completion/
cached/total tokens and hot-path/updater call counts). `turn_started` reports
`thinking_budget_tokens` for Ask turns.

## UI

- Header: brand, session controls (new/reset), KB stats, theme, Features.
- Chat: user/assistant turns, streamed draft + cursor, live activity line, Stop, verification
  badge, warnings, clickable citation chips, LLM/timing badges.
- Inspector: Activity/Trace (retrieval breakdown, stages, LLM calls, tool calls, verification
  checks), Sources (blocks with provenance/stub/mapping badges), Session (profile, working
  memory, summary, delta), Raw events.
- Thinking: per-call collapsible diagnostic panels, plain text only, off by default.
- Toggles (localStorage): Streaming (request), Show thinking (request + capability gate),
  Trace, Sources & citations, Session memory, Raw events. Text-size selector (XS/S/M/L/XL,
  default M, persisted in localStorage). Advanced: thinking-budget presets (64K/96K/128K/192K/
  MAX 262,144; Ask mode only), `top_k`, statute filter, ask/query mode.
- Model/token display: header model chip + composer model/context note; per-memo total token
  badge and model footer item; Trace model/usage grid (prompt → completion, cached tokens, LLM
  calls, thinking budget).
- Safety: escape all model/document text; minimal safe markdown; no raw HTML; http(s)-only links.
- Accessibility/responsive: keyboard send, ARIA live status, focus states, reduced motion,
  mobile drawers.

## Files

```text
PLAN.md                              # this file
src/virtual_ca/clients/llm.py        # stream/on_delta support, SSE parsing, cache parity
src/virtual_ca/clients/__init__.py   # export LLMDelta
src/virtual_ca/serving/events.py     # AgentEvent models + sink types
src/virtual_ca/serving/agent.py      # shared _run_ask, ask_stream, live trace/thinking
src/virtual_ca/app.py                # facade ask_stream/new_session_id
src/virtual_ca/config.py             # WEB_HOST/WEB_PORT/WEB_ALLOW_THINKING; budget presets; context window
src/virtual_ca/cli.py                # `ui` subcommand
src/virtual_ca/web/__init__.py
src/virtual_ca/web/server.py         # FastAPI app, routes, SSE bridge, locks, Origin check
src/virtual_ca/web/schemas.py        # request/response DTOs
src/virtual_ca/web/streaming.py      # SSE encoding, heartbeat helpers
src/virtual_ca/web/runner.py         # uvicorn runner, loopback/remote gate, browser open
src/virtual_ca/web/static/index.html
src/virtual_ca/web/static/styles.css
src/virtual_ca/web/static/app.js
tests/unit/clients/test_llm_stream.py
tests/unit/serving/test_agent_stream.py
tests/unit/web/test_server.py
tests/unit/web/test_streaming.py
tests/unit/test_cli_ui.py           # ui parser/runner tests
tests/unit/test_integration_script.py # streaming integration-check tests
pyproject.toml                       # [web] extra
.github/workflows/ci.yml             # install .[dev,web]
.env.example                         # WEB_* settings + LLM_CONTEXT_WINDOW_TOKENS
README.md / ARCHITECTURE.md / AGENTS.md / BENCHMARK.md
```

## Phases

### Phase 1 — Streaming LLM transport

- [x] `LLMDelta` model + `chat(..., stream, on_delta)`
- [x] SSE parser: content, reasoning, tool-call fragments, usage, `[DONE]`, malformed frames
- [x] Retry before first delta; mid-stream failure behavior; empty-content retry
- [x] Cache parity between streaming and non-streaming calls
- [x] Pre-stream 4xx fallback to non-streaming call
- [x] MockTransport tests + live streaming probe in `scripts/integration_check.py`

### Phase 2 — Agent event pipeline

- [x] `serving/events.py` event models and sink types
- [x] `_run_ask` shared core; `ask()` behavior preserved
- [x] `ask_stream()` events: stages, thinking, llm calls, tools, answer deltas/resets,
      verification, stm update, done
- [x] Thinking gate + no reasoning in `Answer`/trace/session/logs
- [x] Additive trace timings/llm call metadata
- [x] Cancellation-safe (no partial STM save)
- [x] Event-order/parity tests

### Phase 3 — Web server + CLI

- [x] `[web]` extra, settings, lazy import hint
- [x] FastAPI app factory + lifespan; static files
- [x] capabilities/stats/session endpoints
- [x] SSE bridge: envelope, heartbeat, single terminal event, disconnect cancel, per-session lock
- [x] Origin check, limits, error mapping
- [x] `virtual-ca ui` flags + runner (loopback/remote gate, bind errors, `--open`)
- [x] ASGI/CLI tests

### Phase 4 — Frontend

- [x] `index.html` layout, responsive/dark-light design
- [x] SSE client, streaming chat, Stop, error handling
- [x] Feature toggles + capability gating
- [x] Thinking panel, trace timeline, sources/citations, STM panel, raw events
- [x] Session management, reload restore, query mode, advanced filters
- [x] Safe markdown renderer; accessibility pass
- [x] Browser smoke checklist (static audit + `node --check`; live local HTTP/SSE smoke)

### Phase 5 — Hardening, docs, verification

- [x] Full test suite + coverage ≥ 90%
- [x] ruff / format / mypy strict clean
- [x] Golden eval 17 gates
- [x] Live streaming smoke
- [x] README / ARCHITECTURE / AGENTS / `.env.example` / CI updates
- [x] Local server / HTTP / SSE smoke (UI assets, capabilities, sessions, query stream, live ask with streaming + thinking enabled; headless Chrome screenshot render)
- [ ] Manual browser click-through (human visual/interaction check: streaming, toggles, citations, reload, Stop; automated static audit + `node --check` + local HTTP/SSE smoke + screenshot passed)

### Phase 6 - UI refinements (text size, model/tokens, thinking budgets)

- [x] Five-level text-size selector (XS / S / M / L / XL, default M) in Features; root font
      scaling via `html[data-text-size]`, persisted in `localStorage`, CSP-clean markup
- [x] Model name + token usage display: capabilities `llm_model`; header chip/composer note;
      per-memo total tokens + model; Trace model/usage grid; `trace.model`/`trace.usage` totals
- [x] Thinking-budget presets 64K / 96K / 128K / 192K / MAX (262,144) wired UI -> `ChatRequest`
      -> agent -> gateway `reasoning_budget_tokens`; context-window-safe `max_tokens` sizing;
      updater call unbudgeted
- [x] Tests for budget payload/clamp/cache keys, agent budget/usage, web capabilities/default/
      override/validation/static markup; docs updated; local HTTP + headless Chrome smoke passed

## Test plan

- **LLM stream:** deltas, reasoning separation, fragmented tool args, usage, `[DONE]`, malformed
  frames, pre-stream retry, mid-stream error, empty-content retry, cache parity, fallback.
- **Agent stream:** event order for direct answer/tool loop/repair/STM; thinking gated and absent
  from `done`/`Answer`/saved session; cancellation persists nothing; `ask()` parity.
- **Web:** capabilities gating, validation errors, SSE framing/seq/single-terminal, heartbeat,
  409 session busy, session CRUD, query mode, LLM disabled, stats, Origin check, static assets.
- **CLI:** `ui` parser defaults/flags, lazy-extra error, runner fake, port/host validation.
- **Frontend:** manual browser smoke (streaming, toggles, thinking, repair replacement, citations,
  reload, query mode, Stop) + optional scripted check; no Node test toolchain added.

## Progress log

- **2026-12-19 — Plan created.** Architecture and phase tracker added; implementation starting
  with Phase 1 (streaming LLM transport).
- **2026-12-19 — Phase 1-2 implemented and tested.** `LLMClient.chat(stream=True, on_delta=...)`
  with `LLMDelta`, SSE parsing, fragmented tool-call assembly, usage tolerance, pre-stream
  retry/fallback, mid-stream failure, cache parity and truncated-response non-caching
  (`tests/unit/clients/test_llm_stream.py`, 10 tests). `serving/events.py` + shared
  `ServingAgent._run_ask(emit, stream, thinking)`, `ask_stream()`, `VirtualCA.ask_stream()`,
  additive trace metadata, thinking gate/ephemeral isolation, cancellation without partial STM
  (`tests/unit/serving/test_agent_stream.py`, 8 tests). `scripts/integration_check.py` gained
  live streaming smoke checks (+4 unit tests).
- **2026-12-19 — Phase 3 implemented and tested.** `[web]` extra (FastAPI + uvicorn),
  `WEB_HOST`/`WEB_PORT`/`WEB_ALLOW_THINKING`, `virtual-ca ui` CLI flags + lazy-extra hint,
  `web/` package (schemas, SSE streaming, FastAPI app/SSE bridge/locks/Origin guard/security
  headers/generic 500, uvicorn runner + browser open + loopback/remote gate).
  `tests/unit/web/test_server.py` (20), `test_runner.py` (16), `test_streaming.py` (8),
  `tests/unit/test_cli_ui.py`, web config tests — all passing.
- **2026-12-19 — Phase 4 implemented.** Zero-build `web/static/` frontend (HTML/CSS/JS/favicon)
  with Chamber Ledger design, streaming draft + repair replacement, Stop, verification badge,
  clickable citations, Trace/Sources/Session/Thinking/Raw tabs, persisted toggles + capability
  gating, session New/Reset/reload restore, query mode, advanced controls, safe text-node
  rendering + minimal http(s)-only markdown. Static audit clean; `node --check` on temp `.mjs`
  copy passed; no Node toolchain added.
- **2026-12-19 — Phase 5 closeout.** CI installs `".[dev,web]"`; README, ARCHITECTURE (§5.4
  streaming/web UI addendum, invariant 11), AGENTS.md, BENCHMARK.md and `.env.example` updated.
  Full verification results: **533 passed, 2 live-skipped** (535 collected); coverage **90%**
  (8,883 statements, 633 missed); ruff/format (156 files)/mypy strict (57 files) clean;
  golden eval 17/17 gates; live integration PASS (streaming smoke 58 content + 65 reasoning
  deltas); local HTTP/SSE smoke passed (468 `answer_delta`, 637 `thinking`, 4 `llm_call`
  events on a live ask with `--allow-thinking`, terminal `done`, query SSE, asset/CSP checks);
  headless Chrome rendered the UI screenshot from the running server. Manual interactive browser
  click-through remains unchecked as a human checklist item (static audit + `node --check` +
  HTTP/SSE smoke passed).
- **2026-12-19 - Phase 6 UI refinements.** Added the five-level text-size selector (XS/S/M/L/XL,
  default M, persisted in `localStorage`; root font scaling with `body` at `1rem`);
  model/token display (capabilities `llm_model`/`thinking_budget_presets`/`context_window_tokens`,
  header model chip, composer model/context note, per-memo total token badge + model footer,
  Trace usage grid, `trace.model`/`trace.usage` totals across answer/repair/updater calls); and
  thinking-budget presets (64K/96K/128K/192K/MAX = 262,144) wired through the composer select,
  `ChatRequest.thinking_budget_tokens`, `ServingAgent`/`VirtualCA` and
  `LLMClient.chat(reasoning_budget_tokens=...)` with `max_tokens = budget + output reserve`
  clamped under `LLM_CONTEXT_WINDOW_TOKENS` (conservative prompt estimate + 4,096 margin);
  the session-updater call stays unbudgeted. Tests added for LLM budget payload/clamp/cache
  keys, agent budget + usage totals, web capabilities/default/override/validation and static
  markup; ruff/format/mypy clean; full suite green. Local HTTP capability smoke + headless
  Chrome DOM/screenshot confirmed the model chip, model note, budget selector and 5-level text
  size control render. Manual browser click-through remains a human checklist item.
- **2026-12-19 - Chat markdown rendering fix.** `renderMarkdown` lacked pipe-table support, so
  model answers with GFM tables printed raw `| ... |` text; blockquotes, nested lists and
  `#####` headings were also unrendered. Added safe DOM-based GFM table rendering (alignment
  classes, escaped pipes, cell inline formatting/citations, scrollable wrapper), blockquotes,
  recursive nested/continuation lists, headings through `######`, inline emphasis/strikethrough
  and paragraph lookahead so tables after prose render correctly. Added
  `.md-table-wrap`/`table.md-table`/blockquote CSS and static renderer hooks assertions; verified
  with a 12-case Node DOM harness, `node --check`, a headless Chrome preview screenshot, and
  web/CLI tests (manual browser click-through remains open).
