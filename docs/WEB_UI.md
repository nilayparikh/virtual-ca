# Local web UI (optional)

`virtual-ca ui` serves an all-local browser UI for the Serving Agent on a chosen port. The
frontend is plain HTML/CSS/ES modules bundled with the package — no Node build, no CDN, and no
extra network service.

```powershell
# One-time: install the optional web dependencies (FastAPI + uvicorn)
.\.venv\Scripts\python.exe -m pip install -e ".[web]"

# Serve on loopback and open the browser (defaults: WEB_HOST=127.0.0.1, WEB_PORT=8000)
.\.venv\Scripts\virtual-ca.exe ui --port 8765 --open

# Enable the ephemeral model-thinking diagnostics for this run
.\.venv\Scripts\virtual-ca.exe ui --port 8765 --allow-thinking

# Bind a non-loopback address (only on trusted networks — the UI has no authentication)
.\.venv\Scripts\virtual-ca.exe ui --host 0.0.0.0 --port 8765 --allow-remote
```

| Flag / setting | Effect |
|---|---|
| `--host` / `WEB_HOST` | Bind address (default `127.0.0.1`). Non-loopback hosts require `--allow-remote`. |
| `--port` / `WEB_PORT` | Listen port `1–65535` (default `8000`). |
| `--open` | Open the UI in the default browser once the server is ready. |
| `--allow-thinking` / `WEB_ALLOW_THINKING=true` | Server gate for the optional thinking diagnostics channel (off by default). |
| `--allow-remote` | Explicit opt-in for a non-loopback bind; prints a no-authentication warning. |

Static assets are served with `Cache-Control: no-cache` and ETag revalidation, and the page
references them with a `?v=` version token, so a normal page reload picks up UI updates after
upgrading the package (even if an older asset was cached before the header change); API
responses remain `no-store`. An already-open tab just needs a reload.

**What the page provides**

- **Chat (ask mode)** — grounded answers streamed token-by-token over Server-Sent Events
  (`POST /api/chat/stream`), with clickable `[uid]` citations, verification status and warnings,
  an in-place replacement when deterministic verification triggers `answer_repair_v1`, and a
  **Stop** control that aborts the request. The final `done` event is authoritative. Answers are
  rendered as safe markdown (headings, nested lists, links, emphasis, inline code, citations,
  blockquotes and GitHub-style pipe tables with column alignment) using DOM text nodes only —
  no raw HTML. Completed responses (including restored session history) expose **Copy** and
  **Download** actions in the memo header: Copy writes the raw Markdown answer (with `[uid]`
  citations) to the clipboard, and Download (the save/export action) saves it as
  `virtual-ca-answer-<memo>-<date>.md`; Query memos export a Markdown digest of the question and
  retrieved blocks. Both actions are hidden until the turn is finalized and stay entirely in
  the browser.
- **Query mode** - context-only retrieval with no LLM call, listing retrieved blocks that open
  in the Sources panel. Advanced controls add `top_k` (1-50) and an optional statute filter.
- **Thinking budget** - Ask-mode selector with `64K`, `96K`, `128K`, `192K` and
  `MAX (262,144)` presets (default `64K`), sent to the gateway as `reasoning_budget_tokens`.
  `max_tokens` is sized to fit the budget plus the answer reserve inside
  `LLM_CONTEXT_WINDOW_TOKENS` (clamped using a conservative prompt estimate and safety margin);
  the post-turn session updater call stays unbudgeted. The selector is disabled in Query mode.
- **Inspector panels** — Activity / Trace timeline (stages, LLM calls, tool calls, verifier
  checks, timings), Sources & citations (provenance, stub and mapping badges; supplemental
  Information Pack units appear with the `info_unit` badge and `mandatory`/`developmental`
  authority tier, and their context header names the pack/revision), Session memory (profile
  slots, working memory, summary, per-turn deltas), Thinking, and Raw events.
- **Thinking** — when enabled on the server *and* switched on in the page, streams the model's
  `reasoning_content` into per-call diagnostic panels. Thinking is ephemeral and unverified: it
  is never added to the answer, trace, citations, session state, logs, or KB exports, and the
  page renders it as plain text only. Each reasoning block header carries an icon-only Copy
  button that copies that block's current raw reasoning text through an explicit user click.
- **Feature toggles** (persisted in `localStorage`): Streaming, Show thinking (capability-gated
  by the server flag), Trace timeline, Sources & citations, Session memory, and Raw events.
  Turning a feature off hides its controls/panel; the server only sends thinking when allowed
  and requested.
- **Text size** - five-level selector (XS / S / M / L / XL, default M) in the Features panel
  scales the ledger typography; the choice is persisted in `localStorage`.
- **Model and token accounting** - the header chip and composer note show the configured
  `LLM_MODEL` and its context window. Each completed answer displays total tokens used
  (answer + repair + session-updater calls), and Trace breaks down model, prompt → completion,
  cached tokens, LLM call count and thinking budget. `/api/capabilities` advertises
  `llm_model`, `thinking_budget_presets`, `defaults.thinking_budget_tokens` and
  `limits.context_window_tokens`; `Answer.trace.usage` carries the aggregate totals.
- **Sessions** — reuses short-term memory (`New session` creates a fresh session, `Reset` clears
  the current one). The session ID is remembered in `localStorage`; reloading restores STM
  turns/profile/summary but not earlier live diagnostics.
- **KB docket and appearance** — knowledge-base statistics from `/api/stats`, light/dark theme,
  keyboard-friendly composer, responsive layout, and reduced-motion support.

**Safety and scope**

- Loopback-only by default and **no authentication** — bind non-loopback only with
  `--allow-remote` on trusted networks.
- Same-origin only: no CORS; mutating `/api/` requests with a mismatched `Origin` are rejected
  (`403`); responses carry a strict Content-Security-Policy (no inline scripts/styles), plus
  `nosniff`, `DENY` framing and `no-referrer`. Request bodies and message lengths are bounded
  (message up to 8,000 characters, body 64 KiB, `top_k` 1–50); unexpected errors return a generic
  message and secrets are never exposed in capabilities or events.
- v1 scope is Serving only: chat/query, stats, sessions and toggles. Learning (including
  Information Pack learn/remove/reset), KB export/import and review mutations are intentionally
  CLI-only (they close or replace embedded storage).
- Library entry point: `VirtualCA.ask_stream()` yields typed `AgentEvent`s (`turn_started`,
  `stage`, `thinking`, `llm_call`, `answer_delta`, `answer_reset`, `tool_call`, `tool_result`,
  `verification`, `stm_update`, `warning`, `error`, `done`); `ask()` and `ask_stream()` accept
  optional `thinking_budget_tokens` (forwarded to `LLMClient.chat` as
  `reasoning_budget_tokens`).

**MCP server:** the optional `virtual-ca mcp` command serves the same Serving Agent over MCP
Streamable HTTP on `http://127.0.0.1:8001/mcp` (see [MCP.md](MCP.md)). It never exposes thinking
diagnostics, has no browser frontend or SSE stream, and uses the same single-process caveat: do
not run `virtual-ca ui` and `virtual-ca mcp` simultaneously against the same `LOCAL_KB_DIR`.
