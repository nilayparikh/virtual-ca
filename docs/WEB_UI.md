# Local web UI (optional)

`virtual-ca ui` serves an all-local browser UI for the online serving agent (Serving Agent) on a
chosen port. The frontend is plain HTML/CSS/ES modules bundled with the package — no Node build, no
CDN, and no extra network service.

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

- **Ask-mode attachments** — attach plain-text documents (`.txt`, `.md`, `.csv`, `.tsv`, `.json`,
  `.log`, `.xml`, `.yaml`) and images (PNG, JPEG, WebP, GIF) via the **Attach files** button,
  drag-and-drop, or clipboard paste. Selected files appear as removable chips with kind/size; the
  user bubble records attachment pills. Limits mirror the server: at most 4 attachments; text
  20,000 characters each (40,000 total); images 4 MB each (8 MB total), sent as raw base64 in
  `ChatRequest.attachments`. Text is passed to the model inline and images as OpenAI-compatible
  `image_url` data URLs to the vision-capable `llm_model`. Attachments work in Ask mode only
  (hidden in Query mode); text/image content is validated on the server, never stored in session
  history/traces/logs or the LLM cache, and only sanitized metadata (`name`, `kind`, `media_type`,
  `bytes`) appears in `turn_started`/`trace`. Answers grounded only in attachments pass with a
  warning; statutory claims still need KB `[uid]` citations.
- **Chat (ask mode)** — citation-grounded answers streamed token-by-token over Server-Sent Events
  (`POST /api/chat/stream`), with clickable `[uid]` citations, verification status and warnings,
  an in-place replacement when post-generation verification triggers one-shot self-correction/
  repair (`answer_repair_v1`), and a **Stop** control that aborts the request. The final `done`
  event is authoritative. Answers are
  rendered as safe markdown (headings, nested lists, links, emphasis, inline code, citations,
  blockquotes, GitHub-style pipe tables with column alignment, and LaTeX math via locally bundled
  KaTeX rendered to sanitized MathML) using DOM APIs only — no raw HTML or inline styles.
  Math supports display `\[ ... \]` / `$$ ... $$` and inline `\( ... \)` / `$ ... $` delimiters
  (code spans and fences stay literal; unparseable expressions fall back to raw TeX). Completed
  responses (including restored session history) expose **Copy** and
  **Download** actions in the memo header: Copy writes the raw Markdown answer (with `[uid]`
  citations) to the clipboard, and Download (the save/export action) saves it as
  `virtual-ca-answer-<memo>-<date>.md`; Query memos export a Markdown digest of the question and
  retrieved blocks; a visible pre-repair tab exports as `virtual-ca-pre-repair-<memo>-<date>.md`.
  Both actions are hidden until the turn is finalized and stay entirely in the browser.
- **Pre-repair vs final verified answer tabs** — when initial post-generation verification by the
  deterministic verifier triggers `answer_repair_v1` and changes the answer, the completed Ask memo shows an inline two-tab
  switcher: **Pre-repair draft** and **Final verified** (or **Final · needs review** when final
  verification still fails). The pre-repair tab shows the draft before repair with a notice that
  it is unverified and not the saved answer, so you can compare what grounding/repair added or
  corrected. Tabs support click plus Left/Right/Home/End keyboard switching, ARIA tab/tabpanel
  roles and roving tabindex; selection is per memo and does not scroll the conversation. Tabs
  stay hidden for un-repaired turns and for repair failures that leave the answer unchanged.
  Copy/Download follow the visible tab. The server sends a one-time `answer_snapshot` event
  (`{stage: "pre_repair", text}`) when repair starts and carries `Answer.pre_repair_answer` in
  the authoritative `done` payload (both streaming and non-streaming requests).
- **Query mode** - context-only retrieval with no LLM call, listing retrieved blocks that open
  in the Sources panel. Advanced controls add `top_k` (1-50), optional statute filter and
  **Max tool calls** for Ask mode.
- **Thinking level** - Ask-mode selector with **Low / Mid / High** levels (default `Low`),
  configured by `LLM_THINKING_LEVEL` and `LLM_THINKING_*_EFFORT` (defaults: Low → gateway
  `reasoning_effort=low`; Mid → `high`; High → `max`). Each request sends `thinking_level`; the
  server forwards only `reasoning_effort` to the gateway — no `reasoning_budget_tokens` hard cap
  is applied. This is independent of the model context window (`LLM_CONTEXT_WINDOW_TOKENS`,
  shown in the composer/model chip and typically 64K–256K). `max_tokens` remains the normal
  configured output reserve (`LLM_MAX_OUTPUT_TOKENS`). The post-turn session updater and learning
  calls use `LLM_REASONING_EFFORT` (default `low`). The selector is disabled in Query mode.
- **Max tool calls** - Ask-mode numeric control (blank = server default `SERVING_MAX_TOOL_CALLS`,
  default `4`; `0` disables tools). Each request sends optional `max_tool_calls`, the prompt tells
  the model the same budget, and the Trace shows `max_tool_calls=<n>` in the `answering` stage plus
  `trace.max_tool_calls`. Disabled in Query mode.
- **Inspector panels (agent tracing/observability)** — Activity / Trace timeline (stages, LLM
  calls, tool calls, verifier checks, timings, citation and verification outcomes), Sources &
  citations (provenance, incomplete-source `has_full_text=false`/stub and mapping badges;
  supplemental Information Pack units appear with the `info_unit` badge and `mandatory`/
  `developmental` authority tier, and their context header names the pack/revision), Session memory
  (profile slots, working memory, summary, per-turn deltas), Thinking, and Raw events.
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
  cached tokens, LLM call count and thinking level/effort. `/api/capabilities` advertises
  `llm_model`, `thinking_levels` (level, label, configured `reasoning_effort`),
  `defaults.thinking_level`, `defaults.max_tool_calls` and `limits.context_window_tokens`;
  `Answer.trace.usage` carries the aggregate totals.
- **Sessions** — reuses server short-term memory (`New session` creates a fresh session, `Reset`
  confirms, clears the server session, deletes any matching browser-saved copy, and starts a new
  session). The last-active session ID is remembered in `localStorage`; reloading restores STM
  turns/profile/summary but not earlier live diagnostics.
- **Browser-saved sessions (client-side only)** — **Save session** stores a compact Ask-only
  transcript snapshot in `localStorage` (`virtual-ca.savedSessions.v2`, up to 30 entries and about
  1.5M serialized characters): completed question/answer pairs, optional distinct pre-repair
  draft (so restored memos keep their answer tabs), cited UIDs, verification flag and timestamps;
  Query turns, trace, sources, thinking, raw events and attachments are never saved. Existing
  `virtual-ca.savedSessions.v1` data is read and migrated to v2 on load; the legacy key is removed
  after a successful v2 write. There is one entry per server session ID; after the first explicit
  save, completed Ask turns
  auto-update that entry (the button shows **Saved** / **Save changes**);
  **Delete saved copy** removes only the browser copy. The saved-sessions dropdown restores a
  snapshot immediately and sets it as the active session, then background-checks
  `GET /api/sessions/{id}` to show whether server STM is still active or appears
  expired/reset/different; earlier visible turns are not re-sent to the model, so continuing on a
  fresh server session starts from the new question. `New session` auto-saves an unsaved current
  conversation first; `Reset` also removes the matching browser copy. Storage data is treated as
  untrusted and validated on load; quota/blocked-storage/corrupt-data failures show a toast and
  never report a session as saved. No server endpoint or storage change is involved; server STM
  restores contain only the final answer, so restored tabs are available only from browser
  snapshots.
- **Knowledge-graph explorer (`/graph`, read-only)** — the **Graph** link in the chat header
  opens a separate zero-build explorer page over the same local graph. Search nodes by UID,
  title or identifier (node-label filter, up to 50 results) and load a bounded 1–2 hop
  neighborhood with optional edge-type filters. The canvas supports pan, wheel zoom, node
  drag, click-to-select nodes/edges and double-click/node-button expansion (merged into the
  current view); unloaded nodes are dashed, `MAPS_FROM` mapping types are shown, and every view
  marks truncation when limits are hit. The inspector drawer shows selected node/edge properties
  (node label/statute/incomplete-source/full-text/mapping badges, provenance, incident edges) and
  can fetch a capped parent-document expanded-text preview (`Load expanded text`) for the selected
  UID. Read-only GET endpoints: `/api/graph/overview`, `/api/graph/search`,
  `/api/graph/neighborhood`, `/api/graph/chunk`. Server caps: search default 20 / max 50;
  neighborhood max 250 nodes and 600 edges; expanded preview max 12 blocks at 4,000 characters
  each; property strings max 2,000 characters and `source_path` is dropped. No LLM call, no
  session/KB write, no whole-graph dump, and no secrets/source paths/hashes/sessions/thinking; the
  page shares the same CSP, theme and text-size localStorage keys as the chat UI and has no
  vector-explorer view yet.
- **KB docket and appearance** — knowledge-base statistics from `/api/stats`, light/dark theme,
  keyboard-friendly composer, responsive layout, and reduced-motion support.

**Safety and scope**

- Loopback-only by default and **no authentication** — bind non-loopback only with
  `--allow-remote` on trusted networks.
- Same-origin only: no CORS; mutating `/api/` requests with a mismatched `Origin` are rejected
  (`403`); responses carry a strict Content-Security-Policy (no inline scripts/styles), plus
  `nosniff`, `DENY` framing and `no-referrer`. Request bodies and message lengths are bounded
  (message up to 8,000 characters; default body 16 MiB for Ask attachments, still configurable via
  `create_app(max_body_bytes=...)`, `413`; attachment limits above; `top_k` 1–50); validation error
  responses include only `loc`/`msg`/`type` and never echo attachment text or base64; unexpected
  errors return a generic message and secrets are never exposed in capabilities or events. Ask
  attachments bypass the LLM cache (content is ephemeral), while metadata-only summaries appear
  in live events/trace.
- Browser-saved sessions are stored unencrypted in this browser's `localStorage`; they are not sent
  to the server as history and can be removed with **Delete saved copy** or **Reset** (exports/KB
  packages do not include them). Clearing browser storage removes them.
- v1 scope is Serving only: chat/query, stats, sessions, toggles and the read-only graph
  explorer (`/graph`). Learning (including
  Information Pack learn/remove/reset), KB export/import and review mutations are intentionally
  CLI-only (they close or replace embedded storage).
- Library entry point: `VirtualCA.ask_stream()` yields typed `AgentEvent`s (`turn_started`,
  `stage`, `thinking`, `llm_call`, `answer_snapshot`, `answer_delta`, `answer_reset`, `tool_call`,
  `tool_result`, `verification`, `stm_update`, `warning`, `error`, `done`); `ask()` and
  `ask_stream()` accept
  `thinking_level` (`low`/`mid`/`high`, resolved to the configured gateway `reasoning_effort`
  tier) as well as explicit `reasoning_effort` (forwarded to `LLMClient.chat`; no token-count
  hard cap). Both also accept optional `max_tool_calls` (non-negative; `0` disables tools;
  omitted uses `SERVING_MAX_TOOL_CALLS`).

**MCP server:** the optional `virtual-ca mcp` command serves the same online serving agent
(Serving Agent) over MCP
Streamable HTTP on `http://127.0.0.1:8001/mcp` (see [MCP.md](MCP.md)). It never exposes thinking
diagnostics, has no browser frontend or SSE stream, and uses the same single-process caveat: do
not run `virtual-ca ui` and `virtual-ca mcp` simultaneously against the same `LOCAL_KB_DIR`.
