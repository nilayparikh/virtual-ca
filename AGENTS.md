# AGENTS.md — Virtual CA

> **Maintenance rule:** Keep this file current and concise. Update it in the same change whenever
> you add/remove files, commands, dependencies, env vars, schema details or invariants. This is the
> **only** contributor/agent guide: keep agent conventions here, keep `README.md` a simple user
> landing page, and keep detailed user guides in `docs/`. Add no progress log — update **Current
> state** instead.

> **Educational reference release.** The main version of this agent runs in production; this
> repository is a simplified, self-contained reference release for learning, extension and reuse
> of patterns and practices, provided "as is" with no support/roadmap/update commitment. Provided
> under the MIT License (`LICENSE.md`, https://opensource.org/license/mit) for educational and
> research purposes only — not for production or real-life legal/tax decisions.

## Purpose

Virtual CA is a self-hosted, **all-local embedded**, **offline-document** **agentic GraphRAG**
backend with **deterministic orchestration** for Indian Income Tax statutes (Income-tax Act 2025 /
Rules 2026; historical Income-tax Act 1961 / Rules 1962 and Finance Acts). It consumes offline
post-Docling bundles (Docling JSON + Markdown + optional metadata/artifacts) with **no Docling
Serve dependency**.

- **Offline incremental indexing pipeline** (repo name: **Learning Agent**; CLI `learn`) loads/
  classifies documents, deterministically extracts structure, uses `local-llm` for validated
  enrichment and memory notes, and commits persistent **long-term memory** (knowledge graph +
  vectors + FTS). It updates the index incrementally **without model retraining** (not "continual
  learning"). Separate generic mandatory/developmental **Information Packs** provide supplementary
  knowledge.
- **Online serving agent** (repo name: **Serving Agent**) runs an agentic RAG loop over hybrid
  GraphRAG retrieval (vector + BM25/FTS5 + graph, RRF fusion), small-to-big (parent-document)
  context expansion, a bounded tool loop (hard `max_tool_calls` cap), citation-grounded generation,
  deterministic verification and one-shot self-correction/repair; session **short-term/working
  memory** is SQLite-backed.
- **Storage** is embedded and in-process (ChromaDB, NetworkX, SQLite) under `LOCAL_KB_DIR`; there
  is no Postgres/AGE/pgvector, Docker, database server, or separate serving process. The
  embeddings/LLM gateway is the only network dependency.

## Terminology conventions (established Agentic AI terms)

Use established terms in docs/comments; keep repository/code names only as identifiers:

- **Offline incremental indexing pipeline** — not "continual/continuous learning" (no model weights
  are trained). Repo/code name: Learning Agent.
- **Online serving agent / agentic RAG loop** — deterministic orchestration + bounded tool loop
  (hard `max_tool_calls` iteration cap). Repo/code name: Serving Agent. Avoid "dual-loop".
- **Hybrid retrieval / GraphRAG** with **Reciprocal Rank Fusion (RRF, k=60)**; **small-to-big
  (parent-document) context expansion** in prose (avoid "hydration"; code keeps `hydrate()`,
  `hydrated_uids`). "Soft applicability boost" is an implementation label: describe it as a
  ranking-only applicability boost, never a hard filter. `authority_tier` is domain-specific
  source-precedence ordering (current Act → prior Act → Rules → Forms → Circulars/Notifications →
  Schedules/Remarks → mandatory packs → developmental packs → memory notes), not a generic term.
- **Memory** — session/working memory (STM) + long-term memory (LTM; semantic graph/chunks +
  incremental indexing ledger).
- **Verification** — deterministic verifier/critic (post-generation verification) + one-shot
  self-correction/repair (`answer_repair_v1`). Do not call it "Corrective RAG" (CRAG refers to
  retrieval-quality correction). Grounding supplies evidence, not guaranteed correctness.
- **Incomplete-source disclosure / coverage-gap flagging** in prose (`stub` / `has_full_text=false`
  remain code/data field names; avoid "stub-aware").
- **Human-in-the-loop (HITL) review** for rejected/low-confidence proposals; **agent
  tracing/observability** for traces, usage and verification reports; **MCP** for tool integration.

## Authoritative documents

1. `ARCHITECTURE.md` — v3.2 authoritative design contract (do not silently diverge).
2. `README.md` — concise user guide landing page only (install, configure, quick start, data
   availability, prepare documents, docs links). Keep it simple.
3. `docs/` — detailed user guides: `CONFIGURATION.md`, `LEARNING.md`, `SERVING.md`, `WEB_UI.md`,
   `MCP.md`, `KB_TRANSFER.md`.
4. `.env.example` — canonical environment variable list/defaults (never real secrets).
5. `AGENTS.md` (this file) — sole agent/contributor guide: conventions, layout, commands,
   invariants, dataset notes.
6. `PLAN.md` — implementation record for the optional MCP server; retire/replace when the next
   planned feature lands.
7. `BENCHMARK.md` — tests, golden eval, real-bundle benchmarks; `data/examples/packs/README.md` —
   illustrative pack fixtures.

## Current state

- **Complete, verified reference release.** All components implemented and tested; storage is
  exclusively all-local embedded (ChromaDB + NetworkX + SQLite). Optional local UI (`virtual-ca ui`,
  `[web]`) and MCP server (`virtual-ca mcp`, `[mcp]`) are additive Serving-only in-process
  transports over the same KB, loopback by default. Run only one serving transport per
  `LOCAL_KB_DIR`.
- **Verification snapshot (2026-12-23):** **735 passed, 3 live-skipped** (live gateway tests gated on
  `VIRTUAL_CA_LIVE=1`); coverage **90%**; `ruff check .`, `ruff format --check .` and strict `mypy`
  clean; golden eval **all 17 gates pass** (synthetic Hit@8 1.000, reference 0.963, gov rules/forms/
  schedules 1.000). Full suite requires `".[dev,web,mcp]"`. `scripts/integration_check.py` passes
  including optional MCP SDK smoke and live streaming checks.
- **Ask-mode web attachments (text + image):** `POST /api/chat/stream` accepts optional ephemeral
  `ChatRequest.attachments` (Ask mode only; Query rejects). Shared validation in
  `serving/attachments.py`: ≤4 files; text 20,000 chars each / 40,000 total (allowed plain-text
  media types); images raw-base64 PNG/JPEG/WebP/GIF with magic-byte check, 4 MiB decoded each /
  8 MiB total; sanitized basenames. Text is delimited as untrusted user data; images become
  OpenAI-compatible `image_url` data URLs for the vision-capable `local-llm`; those serving/repair
  calls bypass the LLM cache; only metadata (`name`/`kind`/`media_type`/`bytes`) appears in
  events/trace; content never enters STM, logs, errors or KB exports. Local UI has attach button,
  drag/drop, paste, chips and user-bubble pills (Ask only). Verifier lets text attachments extend
  the plaintext-mention pool, tolerates unchecked mentions when an image is attached, and accepts
  attachment-grounded answers without KB citations with warnings; strict `[uid]`, mapping and
  incomplete-source disclosure rules stay mandatory for KB blocks.
- **Browser-saved sessions (web UI, client-side only):** `localStorage` key
  `virtual-ca.savedSessions.v2` (schema version 2; ≤30 validated entries, ~1.5M serialized chars)
  stores Ask-only snapshots per server session id (`sessionId`, `title`, `createdAt`, `updatedAt`,
  `turns[{question, answer, preRepairAnswer?, citedUids, verified}]`; no
  trace/sources/thinking/raw events/Query turns/attachments). Existing
  `virtual-ca.savedSessions.v1` entries are read/migrated on load and the legacy key is removed
  after a successful v2 write; invalid/oversized optional `preRepairAnswer` is dropped without
  losing the final answer. Toolbar has Save session, saved-sessions dropdown, Delete saved copy;
  Save
  upserts, then completed Ask turns auto-update the saved entry; New session auto-saves a dirty
  current conversation; Reset confirms and deletes both server session and matching browser copy;
  Delete saved copy is local-only. Jumping renders the snapshot immediately, updates
  `virtual-ca.session.v1` last-active id, and background-syncs `GET /api/sessions/{id}` to warn when
  server STM is expired/reset/different (snapshots restore visible history only; earlier turns are
  not re-sent). Stored data is treated as untrusted; quota/corrupt/blocked storage surfaces errors
  and never reports saved. No new endpoints/schemas/dependencies/CSP changes.
- **Pre-repair vs final verified answer tabs (web UI):** completed Ask memos where deterministic
  repair changed the answer show an inline two-tab switcher (`Pre-repair draft` vs `Final
  verified` / `Final · needs review`) so the pre-repair draft and post-repair answer can be
  compared. Server support: `Answer.pre_repair_answer` (only when initial verification failed and
  repair was attempted) and one SSE `answer_snapshot` event `{stage: "pre_repair", text}` emitted
  before `answer_reset`/repair in both streaming and `stream=False` modes; final `answer`,
  verification, citations and STM stay authoritative. Tabs show only when a pre-repair draft is
  present and distinct from the final text; no repair/identical fallback stays single-view.
  Tabs appear on `done`, default to Final, support click + Left/Right/Home/End roving tabindex and
  ARIA tabs, preserve scroll, are rendered safely via DOM text nodes, and keep Copy/Download
  tied to the active view (`virtual-ca-pre-repair-<memo>-<date>.md` for pre-repair). Browser-saved
  snapshots carry optional `preRepairAnswer`; server STM restores only final answers and cannot
  show tabs. No new prompt/endpoint/dependency; CLI/MCP payloads unchanged.
- **Read-only Graph Explorer (web UI, `/graph`):** separate zero-build static page linked from
  the chat header (**Graph**); Serving-only, read-only, no LLM/prompts/writes/new env vars/deps.
  Canvas draws bounded graph neighborhoods with a small deterministic force layout (pan, wheel
  zoom, node drag, click nodes/edges, double-click/expand button merges neighbors); stubs are
  dashed and `MAPS_FROM` mapping types are shown. Sidebar searches by UID/title/identifier
  (node-label filter) and toggles edge-type filters; inspector drawer shows sanitized node/edge
  properties, incident edges and a capped expanded text preview. Endpoints: GET
  `/api/graph/overview`, `/api/graph/search`, `/api/graph/neighborhood`, `/api/graph/chunk`.
  Caps: search default 20/max 50; neighborhood max 250 nodes and 600 edges with `truncated`;
  chunk preview max 12 blocks × 4,000 chars; property strings 2,000 chars (long values
  truncated, `source_path` dropped). No whole-graph dump, no sessions/thinking/keys/hashes/source
  paths; `GraphStore` Protocol gained `label_counts`, `edge_type_counts`, `search_nodes`
  (exact/identifier matches first, non-stub before stub; returned in `(nodes, total)`).
  Static files remain CSP-safe (no inline script/style/handlers, no raw HTML); `/graph` and
  `/static/*` use `no-cache`, `index.html` bumped `?v=`. Graph-only for now (no vector explorer).
- **Prompt inventory: 6 total** — 3 learning (`table_classifier_v1` batched ≤10, `table_facts_v1`,
  unified `section_enricher_v1`) + 3 serving (`serving_agent_system_v1`, `session_updater_v1`,
  `answer_repair_v1`). No new internal prompts for UI/MCP/packs/attachments (serving + repair
  prompt text gained Ask-mode attachment rules and the serving prompt interpolates the configured
  `max_tool_calls` budget). `structure_repair_v1` deferred behind golden eval
  gate (Hit@8 ≥ 0.90; deterministic pipeline already exceeds it).
- **Tracked example Docling bundles:** compressed DoclingDocument JSON + `metadata.json` archives
  are committed for the bare Income-tax Act, 2025 (`act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip`,
  ~1.1 MB from 14.0 MB JSON) and Income-tax Rules, 2026
  (`rules/En-Notified-IT-Rules-2026-20-03-2026.zip`, ~2.8 MB from 47.6 MB JSON); extract in place
  with `Expand-Archive ... -Force` before `learn` (extracted files stay git-ignored). `proprietary/`
  remains an undistributed placeholder.
- **Live local KB (`.local_kb`, git-ignored):** 3 documents committed (normalized proprietary
  bundle → bare Act 2025 → Rules 2026) — 13,909 chunks = vectors, 15,836 nodes, 20,487 edges,
  659 `MAPS_FROM` edges. Rules `--llm auto` run: 2,169 accepted / 357 rejected / 26 review
  (383-item queue). Model aliases: `local-embeddings` (Qwen3 Embedding 4B, 2,560 dims) and
  `local-llm` (Mistral 5 Nano Preview / NemoChonk-Nano-95B-A7B via the Basalt GoModel gateway,
  reasoning-capable; native `reasoning_effort` tiers low/high/max, gateway also accepts
  none/medium; no reasoning_budget_tokens cap is used; gateway metadata reports 393,216 context
  though the HF card lists 1M).
- `.env` exists locally (git-ignored) with the configured gateway key (`EMBEDDING_API_KEY`).
- `custom/agents/anythingllm/` is a copy-only AnythingLLM custom skill package (not runtime code);
  it consumes the local MCP server and has its own README/INSTALL/smoke test. The skills retrieve
  full chunk text in bulk and support batched multi-round lookups bounded by the host tool-call
  circuit breaker; output safety ceilings defer UIDs rather than truncating chunk text.

## Environment & tooling

- Platform: Windows (PowerShell). Use repo-local `.venv` (Python 3.10.11):
  `.\.venv\Scripts\python.exe` / `.\.venv\Scripts\virtual-ca.exe`; do not rely on global `python`.
- Git repo on `main`; pushes are user-controlled — commits are local unless asked. `.env`,
  `.venv/`, `.local_kb/`, `.archive/` and extracted raw `data/examples/` files are git-ignored
  (the tracked Docling `.zip` archives under `income-tax-bare-2025-india/{act,rules}/` are the
  exception).
- Hatchling `src/` layout; package `virtual_ca`, dist name `virtual-ca`. Optional extras:
  `dev` (pytest, pytest-asyncio, pytest-cov, mypy, ruff, pre-commit), `web` (FastAPI + uvicorn),
  `mcp` (official MCP Python SDK v2 `mcp>=2.3,<3`). CI installs `".[dev,web,mcp]"`. A missing
  `[mcp]` extra makes the MCP unit suite fail at import and the integration smoke skip; `ui`/`mcp`
  print lazy install hints when their extra is missing.
- Node.js is NOT required: frontend is plain static files plus locally vendored
  `web/static/vendor/katex.min.js`; optional syntax check can copy `web/static/app.js` or
  `web/static/graph.js` to a temp `.mjs` and run `node --check`.

## Commands

| Task | Command |
|---|---|
| Install (editable + extras) | `.\.venv\Scripts\python.exe -m pip install -e ".[dev,web,mcp]"` (or `".[dev]"` / subsets) |
| Run local web UI | `.\.venv\Scripts\virtual-ca.exe ui --port 8000 [--open] [--allow-thinking] [--allow-remote]` |
| Run MCP server | `.\.venv\Scripts\virtual-ca.exe mcp [--port 8001] [--allow-remote]` |
| Run all tests | `.\.venv\Scripts\python.exe -m pytest` |
| Unit tests (offline) | `.\.venv\Scripts\python.exe -m pytest tests/unit` |
| Tests with coverage | `.\.venv\Scripts\python.exe -m pytest --cov --cov-report=term-missing` |
| Lint / format / types | `.\.venv\Scripts\python.exe -m ruff check .` / `ruff format .` / `mypy` |
| Golden eval (offline + reference) | `.\.venv\Scripts\python.exe -m tests.eval.runner --reference --report tests/eval/eval_report.json` |
| Golden eval (offline fast) | `.\.venv\Scripts\python.exe -m tests.eval.runner` |
| Learn / review | `.\.venv\Scripts\virtual-ca.exe learn <bundle-or-dir> [--statute CODE] [--llm off\|auto\|full] [--force] [--dry-run] [--limit-sections N] [--report PATH]`; `review [--json]` |
| Pack commands | `.\.venv\Scripts\virtual-ca.exe pack validate <path>` / `pack learn <path>` / `pack list [--track ...]` / `pack show <id>` / `pack remove <id> [--yes]` / `pack reset [--track ...] [--yes]` |
| Export / import KB | `.\.venv\Scripts\virtual-ca.exe export-kb <dir-or-zip> [--sessions\|--no-sessions] [--json]`; `import-kb <dir-or-zip> [--force] [--dry-run] [--json]` |
| Live integration check | `.\.venv\Scripts\python.exe scripts\integration_check.py` (optional `--real-bundle`, `--skip-mcp`) |
| Pre-commit (optional) | `.\.venv\Scripts\pre-commit.exe install` then `run --all-files` |
| CLI version | `.\.venv\Scripts\virtual-ca.exe --version` |

## Repository layout

```text
virtual-ca/
├── README.md                # concise user landing page only
├── ARCHITECTURE.md          # authoritative v3.2 design contract
├── AGENTS.md                # this file — sole agent/contributor guide
├── BENCHMARK.md             # tests, eval, benchmarks
├── PLAN.md                  # MCP implementation record (retire/replace for next feature)
├── LICENSE.md
├── docs/                    # CONFIGURATION.md, LEARNING.md, SERVING.md, WEB_UI.md, MCP.md, KB_TRANSFER.md
├── data/examples/           # tracked zipped Docling bundles (act/rules) + READMEs; extracted raw files git-ignored
│   └── packs/               # 7 tracked synthetic mandatory/developmental fixtures (6 pack_ids) + README
├── custom/agents/anythingllm/ # copy-only AnythingLLM skill package (uses MCP; not runtime code)
├── scripts/                 # integration_check.py, learn_reference_bundle.py, probe_reference_bundle.py
├── src/virtual_ca/
│   ├── cli.py app.py config.py models.py net.py
│   ├── clients/             # embeddings.py, llm.py (SSE streaming, cache, tools), _http.py
│   ├── prompts/             # registry.py, learning.py (3 prompts), serving.py (3 prompts)
│   ├── documents/           # loader.py, formats.py, furniture.py, tables.py, segmentation.py, normalize.py, mapping_tables.py
│   ├── learning/            # agent.py, extractors.py, chunks.py, committer.py, proposals.py, enrichment.py, validator.py
│   ├── packs/               # models.py, paths.py, loader.py, unitizer.py, builder.py, agent.py
│   ├── serving/             # analyzer.py, rrf.py, retrieval.py, stm.py, tools.py, verifier.py, context.py, agent.py, events.py, validation.py, attachments.py, inspection.py
│   ├── web/                 # __init__.py, schemas.py, streaming.py, server.py, runner.py, static/{index.html,graph.html,styles.css,graph.css,app.js,graph.js,favicon.svg,vendor/katex.min.js}
│   ├── mcp/                 # __init__.py, prompts.py, tools.py, resources.py, server.py, runner.py
│   └── storage/             # protocols.py, factory.py, local/{chroma,networkx,sqlite_db,fts,packs,registry,ledger,llm_cache,sessions,transfer}.py
└── tests/
    ├── contracts/           # backend-agnostic storage contract mixins
    ├── unit/                # offline tests: config, models, prompts, storage, clients, documents, learning, serving, packs, web, mcp, cli, transfer
    ├── integration/         # VIRTUAL_CA_LIVE=1 live tests + skipped-if-absent reference/government regressions
    ├── fixtures/            # synthetic Docling/wrapped/Markdown/metadata fixtures
    └── eval/                # golden retrieval (34 synthetic + 27 reference + 13 gov), dialogue scripts, learning/table eval, runner, eval_report.json
```

## Configuration rules

- **No hardcoded URLs or credentials anywhere in code.** Everything comes from env vars / `.env`
  via `virtual_ca.config` (pydantic-settings). `.env.example` is canonical. Never print, log, echo or
  commit keys. Normalize duplicate slashes in configured URLs.
- `DOCLING_*` variables are not used (Docling is offline only). Storage is always all-local embedded
  under `LOCAL_KB_DIR`; there are **no** `STORAGE_BACKEND`, `DATABASE_URL` or `POSTGRES_*` settings
  (stale values ignored via `extra="ignore"`).
- Auth: `EMBEDDING_API_KEY` is sent as `Authorization: Bearer <key>` for both embeddings and LLM;
  optional non-empty `LLM_API_KEY` overrides it for LLM. `EMBEDDING_MODEL=local-embeddings`
  (2,560 dims validated per response). Query embeddings use Qwen3 instruction-aware format;
  document embeddings use `context_header + title + statute_code + markdown_content`.
- LLM: `LLM_MODEL=local-llm`, OpenAI-compatible `/chat/completions`, `reasoning_content` kept
  separate from `content`, empty-content retry, JSON/structured/tools, retry/backoff with
  `Retry-After`, concurrency semaphore, temperature-0-only content-hash cache keyed by SHA-256 of
  `(model, prompt_version, request)`. Never cache/replay `finish_reason=length`. Max output budget
  `4096` by default. Learning budget `LLM_MAX_CALLS_PER_DOC=1500`
  (`effective = max(cap, sections + tables + 50)`). Default `LEARN_LLM_MODE=auto`.
- Context/thinking (independent): `LLM_CONTEXT_WINDOW_TOKENS=262144` (context 64K–256K; no
  reasoning token cap). Thinking levels `low/mid/high` via `LLM_THINKING_LEVEL=low` (default)
  map only to gateway `reasoning_effort`: `LLM_THINKING_LOW_EFFORT=low`,
  `LLM_THINKING_MID_EFFORT=high`, `LLM_THINKING_HIGH_EFFORT=max` (all env-configurable; no
  `LLM_THINKING_*_TOKENS`, no `reasoning_budget_tokens` sent). Served Ask calls forward
  `reasoning_effort` for answer hot path + repair, never the session updater; `max_tokens`
  remains the normal output reserve (`LLM_MAX_OUTPUT_TOKENS`). `LLM_REASONING_EFFORT=low`
  (default) applies to unbudgeted learning/updater calls; blank restores the gateway/model
  default. `LLMClient.chat` accepts optional `reasoning_effort`; Web/MCP requests use
  `thinking_level` (`low|mid|high`) and capabilities advertise `thinking_levels` (`level`,
  `label`, `reasoning_effort`) + `defaults.thinking_level`.
- Max tool calls: `SERVING_MAX_TOOL_CALLS=4` (`0` disables tools) is the server default,
  overridable per turn via optional `max_tool_calls` in `VirtualCA`/`ServingAgent`, Web
  `ChatRequest` + UI, MCP `ask`, or CLI `ask`/`chat --max-tool-calls`; the serving prompt
  interpolates the effective budget and trace/answering stage expose `max_tool_calls`.
  Web capabilities advertise `defaults.max_tool_calls`; MCP limits advertise
  `default_max_tool_calls` and capabilities defaults include `max_tool_calls`.
- STM: `STM_MAX_TURNS=8`, `STM_SUMMARY_TRIGGER=12`, `STM_DB_PATH=./.local_kb/sessions.db`,
  `STM_TTL_HOURS=72`.
- Web UI: `WEB_HOST=127.0.0.1`, `WEB_PORT=8000`, `WEB_ALLOW_THINKING=false`; flags `--host`,
  `--port`, `--open`, `--allow-thinking`, `--allow-remote`. Non-loopback binds require
  `--allow-remote` (no authentication). No CDN/external URLs.
- MCP: `MCP_HOST=127.0.0.1`, `MCP_PORT=8001`, optional comma-separated `MCP_ALLOWED_HOSTS` /
  `MCP_ALLOWED_ORIGINS` for non-loopback binds; flags `--host`, `--port`, `--allow-remote`.
  Non-loopback binds require `--allow-remote` (no authentication). `virtual_ca/mcp/__init__.py` is
  stdlib-only; runner imported lazily. Fixed constants: `/mcp` path, 262,144-byte body limit,
  1,600-char tool block cap; no reasoning ever exposed over MCP.

## Design invariants (ARCHITECTURE.md v3.2 — do not violate)

- **Offline document side:** no Docling HTTP calls, async polling or PDF upload. Accept raw
  `DoclingDocument` JSON, wrapped results (`document.json_content`/`md_content`) and Markdown-only
  fallback; optional `metadata.json`; ignore images/artifacts. Fingerprint source bytes with
  SHA-256 (`doc_id = sha256[:16]`). Reading order from `body.children` (groups recursed).
- **Two-part agent:** `learning/` writes LTM; `serving/` reads it. No cross-layer imports from
  `storage/` into learning/serving logic; both depend only on Protocols (`VectorStore`,
  `GraphStore`, `FTSStore`, `DocumentRegistry`, `LearningLedger`, `LLMCache`, `SessionStore`).
- **Deterministic-first, LLM-validated:** deterministic parsers own structure/facts. Every LLM
  proposal passes Pydantic schema/whitelist validation, UID resolution against the registry,
  evidence-quote verification against source blocks, and numeric grounding for table facts;
  rejected/low-confidence items go to the review queue and never enter the KB. LLM never invents
  UIDs/citations.
- **Prompt budget (6 total):** Learning — `table_classifier_v1` (batched ≤10, first 2–3 rows +
  heading), `table_facts_v1` (rate/slab/compliance/form tables), unified `section_enricher_v1`
  (one structured call per section: contextual header + applicability + concepts + implicit links +
  summary + evidence). Serving — `serving_agent_system_v1` (reference resolution + planning + tool
  choice + grounded answer; tool loop ≤ `SERVING_MAX_TOOL_CALLS`, default `4`, prompt budget
  interpolated, 1–2 calls typical),
  `session_updater_v1` (single post-turn call: profile slot deltas + rolling summary),
  `answer_repair_v1` (only after a hard deterministic verifier failure, once). No separate
  planner/resolver/slot prompts, no `faq`/`concept_note`; `structure_repair_v1` deferred.
- **UID scheme:** deterministic `{STATUTE}:{TYPE}:{NORMALIZED_ID}`, e.g. `ITA_2025:SEC:80C`,
  `ITA_2025:SUB:2-1`, `ITA_2025:PROV:123-2`, `ITR_2026:RULE:5`, `ITA_2025:FORM:3CD`,
  `ITA_2025:CH:III`, `ITA_2025:SCH:XV`, `ITA_2025:MEM:SEC-2-summary`; global concepts
  `CONCEPT:<slug>`. Statute codes `ITA_2025`, `ITR_2026`, `ITA_1961`, `ITR_1962`. Upserts
  idempotent; unchanged bundle is a no-op (SHA-256 + model/prompt signature + LLM cache). Shared
  `CONCEPT:<slug>` nodes preserve properties/provenance and are retained while another document
  references them.
- **Graph schema:** vertices `Statute`, `Chapter`, `Section`, `SubSection` (`kind` ∈ `sub_section |
  proviso | explanation | clause`), `Rule`, `Form`, `CircularOrNotification`, `Schedule`,
  `Concept`, `MemoryNote` (`kind` ∈ `summary | mapping_explanation | table_fact`), plus pack
  `InfoPack`/`InfoUnit`; edges `ENACTS`, `CONTAINS`, `MAPS_FROM`, `IMPLEMENTED_BY`, `PRESCRIBES`,
  `CROSS_REFERENCES`, `AMENDED_BY`, `APPLIES_TO`, `SUMMARIZES`, `TAGGED_WITH`, `RELATES_TO`,
  `SUPPLEMENTS`. Provenance attrs: `stub`, `has_full_text`, `method` (`deterministic`|`llm`),
  `confidence`, `learn_run_id`, `model`, `prompt_version`, `evidence`, `source_doc_id`,
  `source_page`.
- **Mappings:** `MAPS_FROM` is new → old (`ITA_2025` → `ITA_1961`); `mapping_type` ∈ `direct |
  split | merged | new | omitted`. Clause-level old refs (`10(10D)`) normalize to base section +
  `raw_reference`. Only `comparative_mapping_table` (column roles from classifier/deterministic
  schema) feeds `MAPS_FROM`; body tables are context/`table_fact`; degraded/rotated tables are
  excluded and flagged. Rowspan-expanded repeated section rows merge into one `SectionMapping`
  accumulating old refs; empty-old-cell band rows are skipped.
- **All-local embedded LTM (sole backend):** Chroma `PersistentClient(path=LOCAL_KB_DIR/"chroma")`
  / `EphemeralClient()` in tests, always precomputed 2,560-dim vectors (never Chroma default EF);
  NetworkX `MultiDiGraph` persisted atomically to `LOCAL_KB_DIR/"graph.json"` via
  `nx.node_link_data`/`nx.node_link_graph` with `edges="edges"`; SQLite FTS5 in
  `LOCAL_KB_DIR/"fts.db"` (BM25 + canonical chunks + registry/ledger/LLM cache/`info_packs`);
  STM in `LOCAL_KB_DIR/"sessions.db"` via `SessionStore`.
- **Smart loading & segmentation:** labels advisory (`code` is prose; `section_header`
  unreliable); strip running headers/footers/page numbers; grids from `table_cells` offsets/spans;
  cross-page blank-cell forward-fill; run-in section splitter (monotonic section numbers +
  title-before-number); provisos/explanations/nested clauses split into child `SubSection` units;
  Rule/Form/ordinal-schedule support; cleaned Markdown built from JSON.
- **Small-to-big (parent-document) retrieval:** child units (sub-section/proviso/explanation/clause)
  are indexed for precision, but any retrieved/fetched child automatically expands to its parent
  Section/SubSection + sibling provisos/explanations/sub-sections (deduped, budget-capped) before
  context reaches the agent. Never hand a naked proviso to the agent. (Code keeps `hydrate()` /
  `hydrated_uids` names.)
- **Long-term retrieval units:** unified `statutory_chunks` (`uid` PK, `entity_type` ∈ `section |
  subsection | proviso | explanation | rule | form | circular | notification | schedule |
  table_fact | memory_note | info_unit`; metadata JSON with `context_header`, `parent_uid`,
  `hierarchy_path`, `has_full_text`, mapping info, `source_uids`, `memory_kind`, applicability,
  method/confidence). Embedding text = `context_header + title + statute_code + markdown_content`.
  Hard vector/FTS pre-filters ONLY on deterministic metadata (`statute_code`, `entity_type`,
  `doc_id`, plus deterministic pack fields `track`/`pack_id` for explicit filtering);
  applicability (`regime`, `taxpayer_categories`, `assessment_year`) is stored as boolean flags
  (`applies_individual`, `applies_huf`, `applies_firm`, `applies_llp`, `applies_company`,
  `applies_trust`, `applies_aop_boi`, `applies_non_resident`, `applies_unspecified`,
  `applies_old_regime`, `applies_new_regime`, `applies_regime_both`) and applied only as a
  post-retrieval/post-RRF ranking-only applicability boost, never a hard LLM-derived filter.
- **Serving:** deterministic prep (citation extraction + baseline retrieval seed + STM prompt) →
  bounded agentic tool loop (`resolve_mapping`, `get_section_neighborhood`, `hybrid_search`,
  `get_chunk`; hard `max_tool_calls` cap)
  → RRF (k=60) + ranking-only applicability boost + 1-hop graph expansion (edge decay; 15-neighbor
  per-source cap) + small-to-big (parent-document) context expansion + relevance-first budget
  selection (6,000-char block cap) then domain-specific source-precedence ordering (called
  `authority_tier` in code): **current Act → prior Act → Rules → Forms → Circulars/Notifications →
  Schedules/Remarks → mandatory packs → developmental packs → memory notes**. Provenance on every
  block; `query` = context blocks only (no LLM); `ask`/`chat` = citation-grounded answer with
  `[uid]` citations.
- **Deterministic verifier/critic (post-generation verification, no LLM):** (1) every `[uid]` must
  exist in retrieved/expanded/1-hop-expanded context; (2) plain-text statutory mentions must be in
  the union of context-block UIDs, 1-hop graph neighbors (incl. unloaded/stub nodes), or
  identifiers/numbers appearing verbatim in retrieved context text; (3) split/merged/omitted
  `MAPS_FROM` status must be stated when discussed; (4) reliance on an unloaded source
  (`has_full_text=false` / `stub=true`) must be disclosed as full text not loaded (incomplete-source
  disclosure); (5) legal claims need ≥1 citation else refuse; (6) no `reasoning_content` leakage;
  (7) cited supplemental blocks need mandatory/developmental track + `pack_id`
  (`unattributed_supplement`). Hard failure ⇒ one-shot self-correction/repair via
  `answer_repair_v1`; still failing ⇒ best effort + warnings + `VerificationReport`.
- **STM layers:** Taxpayer Profile slots (`assessee_type`, `tax_regime`, `assessment_year`,
  `residential_status`, `extras` + provenance/evidence/history); Active Legal Context
  (`active_uids`, `active_section`, `active_mapping`, `last_provisos`, `recent_topic`);
  Conversation Buffer (`STM_MAX_TURNS=8`) + rolling summary (`STM_SUMMARY_TRIGGER=12`, produced by
  `session_updater_v1`). Session isolation, TTL, `--reset-session`.
- **Incomplete-source disclosure (coverage-gap flagging):** un-ingested targets (`ITA_1961`,
  `ITR_1962`, rules/forms) are unloaded nodes (`stub=true`, `has_full_text=false`); all
  tools/metadata expose `has_full_text`. Disclose unloaded text (e.g. "Mapped from 1961 Act
  Section X — full statutory text not loaded"); never fill prior-law content from pretraining.
  "Stub" remains the code/data field name; avoid "stub-aware" in prose.
- **Information Packs (mandatory/developmental):** separate generic deterministic path
  (`virtual-ca pack ...`, `VirtualCA.*_pack`, `PackAgent`); identity/replacement scoped by
  `pack_id` (`[A-Z][A-Z0-9_]{2,63}`), no effective dates/supersession lists; same fingerprint is
  a no-op, changed content replaces the whole previous pack atomically with rollback. Packs never
  mutate statutory nodes or create statutory stubs; mandatory packs require ≥1 existing statutory
  anchor, developmental packs warn if none. Links use generic relations (`supplements`,
  `operationalizes`, `elaborates`, `references`, `example`, `deadline`, `rate`, `exception`,
  `other`); quotes must resolve to exactly one unit; fact values must be grounded in their quote;
  duplicate fact keys rejected. Explicit `pack_id`/track identity is authoritative (no effective
  dates). InfoPack/InfoUnit nodes (`CONTAINS` pack→units; `SUPPLEMENTS` units/facts→statutory
  anchors) and `info_unit` chunks (null `statute_code`, metadata `track`, `pack_id`, `revision`,
  `issuer`, `pack_title`, `unit_kind` `text|table|fact`, `fact_key`, `fact_value`, `fact_unit`,
  `anchors`); UIDs `PACK:<ID>`, `PACK:<ID>:UNIT:<slug>`, `PACK:<ID>:FACT:<key>`. Pack no-LLM
  (inventory stays 6); embeddings use generic `context_header + title + markdown`, embedding
  failure degrades to FTS-only with warning. `pack remove`/`reset` delete pack artifacts only,
  prune stale pack UIDs from STM, full reset sweeps orphans back to exact statutory baseline;
  statutory docs/cache untouched. KB transfer includes `info_packs` (`SCHEMA_VERSION=2`).
- **KB export/import:** `export-kb`/`import-kb` and `VirtualCA.export_kb`/`.import_kb` snapshot/restore
  `kb_meta.json` + `chroma/` + `graph.json` + `fts.db` + optional `sessions.db` as directory or
  `.zip`. Close any process using the KB first; destination outside `LOCAL_KB_DIR`, absent/empty.
  Import validates versions (exact `chromadb` version)/dimensions/counts/integrity/graph/Chroma/
  sessions, rejects zip traversal/symlink/unexpected entries, requires `force` for non-empty
  targets, stages and swaps atomically with rollback. Registry/signatures, LLM cache and stored
  vectors travel unchanged (unchanged `learn` skips; forced re-learn uses cache, 0 LLM calls).
  Sessions excluded by default (packages without sessions never overwrite external
  `STM_DB_PATH`); exports are sensitive even without sessions.
- **Streaming + local web UI (additive):** `ask()` unchanged; `ask_stream()` yields typed
  `AgentEvent`s sharing `_run_ask`. Streamed deltas are a live draft only; verifier runs after
  drafting, `answer_reset` precedes replacement, `done` is authoritative; cancellation never saves
  partial STM. When initial verification fails, `answer_snapshot` carries the exact pre-repair
  draft before reset/repair (also with `stream=False`) and `Answer.pre_repair_answer` carries it
  in `done` (never reasoning; final answer/verification/STM remain authoritative).
  `reasoning_content`/thinking is opt-in ephemeral, gated by server flag AND request
  toggle; never in `Answer`/`done`/trace/citations/STM/logs/errors/capabilities/KB exports; UI
  renders plain text only. `/` and `/static/*` use `Cache-Control: no-cache` (ETag) + versioned
  asset URLs; `/api/*` `no-store`. Strict CSP with no inline script/style/handlers; model/document
  text rendered via DOM text nodes + safe markdown (GFM tables, blockquotes, nested lists, etc.);
  LaTeX math (`\[...\]`, `$$...$$`, `\(...\)`, `$...$`) rendered via bundled local KaTeX to
  sanitized MathML (MathML allowlist, no inline styles; raw TeX fallback on parse errors);
  copy/download actions client-side only, hidden until finalized; thinking-block copy per block.
  Ask-mode text/image attachments (see Current state) are inline JSON on `ChatRequest.attachments`
  (≤4; Query rejected 422), validated in schema + agent boundary, sent as delimited text + image
  `image_url` data URLs, cache-bypassed, metadata-only in events/trace, never persisted; sanitized
  422 details omit inputs. Browser-saved sessions (see Current state) stay 100% client-side on
  `localStorage` key `virtual-ca.savedSessions.v2` (migrating v1 on load) over existing session
  endpoints; snapshots are
  validated as untrusted data and never include attachments/trace/thinking/Query turns; optional
  `preRepairAnswer` only backs the pre-repair/final answer tabs and server STM restores never
  include it. Read-only
  Graph Explorer (`/graph` + `/api/graph/*`, see Current state) uses bounded sanitized views with
  explicit caps/`truncated` flags, no LLM calls or writes, no raw HTML/inline styles, and no
  `source_path`/hashes/secrets/session data. No CORS;
  mismatched Origin on mutating `/api/` → 403; per-session 409 lock; request body default 16 MiB
  (`max_body_bytes` for attachment base64; still 413 over cap); generic 500; Serving-only v1 (no
  learn/pack/export/import/review mutations).
- **MCP server (optional `[mcp]`):** stateless JSON Streamable HTTP app at `/mcp` (default
  `127.0.0.1:8001`) plus `GET /` index; Serving-only/read-only: exactly 10 tools (`ask`,
  `query_context`, `hybrid_search`, `get_chunk`, `get_section_neighborhood`, `resolve_mapping`,
  `create_session`, `get_session`, `reset_session`, `get_stats`), 8 resources (5 static + templates
  `packs/{pack_id}`, `sessions/{session_id}`, `chunks/{uid}`), 3 static prompt templates + server
  instructions; 6 internal prompts unchanged. Strict args (`extra="forbid"`), tool blocks capped
  1,600 chars with `content_truncated` + provenance/pack fields, full expanded text only via
  `virtualca://chunks/{uid}`. `ask` is the only tool calling internal LLM (exact LLM-disabled
  error, optional thinking-level `reasoning_effort`); never exposes reasoning. Per-session asyncio turn
  locks (`session is already processing a turn`); sanitized `ToolError`s; 256 KiB body limit;
  SDK DNS-rebinding allowlist (`MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS` optional for remote;
  wildcard remote bind without allowlist disables SDK check with warning), 421 Host/403 Origin/413
  body/security headers, guard middleware generic JSON-RPC-shaped 500. No secrets/`source_path`/
  hashes/reasoning in responses.

## Known regression traps

- Keep `local-embeddings` and `local-llm` as default model aliases; legacy model names are stale.
- Mapping row spans/continuations must accumulate every old-section ref (reference bundle: 536
  mapping entries, 659 `MAPS_FROM`): do not overwrite repeated new-section rows; skip empty-old-cell
  chapter/group band rows (`A. ...`, `D.-...`, `B-...`); keep merged `13 14`, bracket-wrapped
  (`45 [Read with Schedule` + `XIII] 46`), trailing-dot and multi-ref old cells working.
- `NetworkXGraphStore._merge_node`: a stub cannot downgrade/overwrite a full-text node or steal
  ownership; shared `CONCEPT:*` nodes merge fields/aliases and stay while any doc references them;
  `delete_by_doc` retains nodes still referenced by another doc's edges (reassign provenance);
  `upsert_edges` validates all endpoints before mutating; `MemoryCommitter.commit` prevalidates
  before forced reconcile/delete.
- Verifier: loaded rule/form chunks override stale graph stub flags; genuine unloaded stubs still
  need disclosure; stub identifiers mentioned verbatim in loaded context text do not trigger
  missing-stub-disclosure. Ask-mode attachments: text attachment content joins the verbatim
  mention pool; image attachment presence tolerates unchecked plaintext mentions with a warning;
  attachment-grounded answers without citations pass groundedness with a warning (strict `[uid]`,
  mapping-status and incomplete-source disclosure still apply to KB citations).
- Attachment validation/security: reject data-URL image content (must be raw base64), verify magic
  bytes match `media_type`, bound count/chars/decoded bytes, sanitize display names; never echo
  attachment content in 422 details (custom `RequestValidationError` handler keeps only
  `loc`/`msg`/`type`); disable LLM cache for attachment serving/repair calls; keep attachment
  content out of STM/events/traces/logs/exports; keep UI asset `?v=` bumped when changing files.
- Never cache/replay truncated (`finish_reason=length`) LLM responses; repair uses the configured
  output budget and returns a warning + best-effort draft on invalid/truncated repair JSON.
- `resolve_mapping` normalizes clause/subsection suffixes (`202(1)`, `10(10D)`) and child UIDs
  (`SUB`/`PROV`/`EXPL`) to the base section/rule; a valid lookup for a section/rule absent from
  the KB (e.g. unmapped prior-Act §202) returns `found=false` without `error`/`ToolError`.
  Unsupported act pairs/directions and blank identifiers still return tool errors.
- Web static cache headers: `/static/*` must stay `no-cache` and `index.html` / `graph.html`
  must bump `?v=` tokens so UI updates are not masked by heuristically cached assets.
- Graph Explorer: keep `/api/graph/*` bounded/read-only (search ≤50, neighborhood ≤250 nodes /
  ≤600 edges, chunk preview ≤12 blocks × 4,000 chars, property strings ≤2,000 chars); never
  return the whole graph, `source_path`, hashes, secrets or session data; return coherent
  subgraphs (edges only between returned nodes) with `truncated`; `graph.js` must stay
  DOM-text/CSS-class only under the strict CSP (no raw HTML, inline styles/handlers or external
  assets). Update asset `?v=` tokens when changing `graph.html`/`graph.js`/`graph.css` or
  `styles.css`.
- Browser-saved sessions: keep `virtual-ca.savedSessions.v2` schema versioned and compact (one
  entry per server session id; omit attachments/trace/thinking/Query turns); keep v1 migration
  read-and-remove-after-successful-v2-write; validate all loaded data and handle
  quota/corrupt/blocked storage without claiming saved; restored server turns must
  pair preceding user content with assistant turns so re-saving preserves questions; `GET
  /api/sessions/{id}` creates an empty session when absent, so always show a server-memory banner
  rather than assuming STM survived; `Reset` must remove the matching browser copy and `New
  session` auto-saves dirty current conversations before leaving; bump UI asset `?v=` tokens.
- Pre-repair tabs: capture the exact answering-stage draft before repair (`answer_snapshot` even
  when `stream=False`; `Answer.pre_repair_answer` in `done`); never include reasoning; show tabs
  only when pre-repair text is present and trim-distinct from the final answer; default Final,
  keep keyboard/ARIA tab semantics, preserve scroll on switch, render via safe DOM markdown (no
  raw HTML), and keep Copy/Download tied to the visible view. Browser snapshots may persist
  optional preRepairAnswer (sanitize/drop if invalid or oversized); server STM restore has no
  pre-repair text. Repair failures that leave the draft unchanged must stay single-view.
- Run only one serving transport (`ui` or `mcp`) per `LOCAL_KB_DIR`; both use in-process embedded
  storage.

## Code conventions

- Python 3.10 syntax (`X | None`, built-in generics); `from __future__ import annotations`.
- Full type hints; mypy strict over `src/`; untyped third-party imports in `[[tool.mypy.overrides]]`.
- Async HTTP via `httpx.AsyncClient`; no blocking network calls in async paths.
- Pydantic v2 models for config, LLM I/O and data contracts; storage adapters convert internally but
  protocols are typed with Pydantic models. Library logging via `logging`; no `print` except CLI.
- Ruff rules `E,F,W,I,N,B,UP,C4,SIM,ASYNC,RUF,PT`; line length 100; format on save. Keep modules
  small and aligned with layout; avoid cross-layer imports.

## Testing conventions

- Unit tests fully offline/fast: `chromadb.EphemeralClient()`, in-memory NetworkX, SQLite
  `:memory:`, `httpx.MockTransport`, fake embedder/LLM, temp dirs.
- Storage contract mixins live in `tests/contracts/` with concrete local subclasses in
  `tests/unit/storage/`. Contract conventions: search `score` higher-is-better (cosine similarity,
  negated BM25); `HardFilters` accepts only deterministic keys; edge identity =
  `(source, target, edge_type, resolved_key)` with explicit key or default edge type; Chroma
  EphemeralClient instances share one in-process system, so collection names must be unique; never
  pass `None`-valued metadata keys to Chroma.
- Cover: JSON mode, `reasoning_content`/empty-content handling, retry/backoff, prompt cache,
  tool-call parsing/validation, classifier batching (≤10), budget cap, proposal validator rejections,
  grounded-answer citation enforcement; verifier (strict `[uid]`, union-based plain-text check incl.
  context text/1-hop stubs, mapping flags, incomplete-source disclosure, refusal), one-shot
  self-correction/repair only on hard failure,
  small-to-big (parent-document) context expansion, ranking-only applicability boost, STM slots/override/working-memory/rolling
  summary/isolation/TTL, hot path ≤2 calls; SSE delta/reasoning separation/fragmented tool args/
  malformed frames/pre-stream retry/mid-stream failure/empty-content reset/cache parity/non-SSE
  fallback; `ask_stream` event order/parity/thinking gate/cancellation; thinking-level/effort payload/
  cache keys/agent forwarding/trace totals; Ask-mode attachments (text/image validation,
  magic-byte checks, limits, multimodal message parts, cache bypass, metadata-only trace, no
  content in STM/422, attachment-aware verifier/repair); pre-repair snapshot event (`answer_snapshot`
  ordering/text, stream-on/off, no reasoning) and `done.answer.pre_repair_answer` (set on repair
  success/failure, None without repair); FastAPI capabilities/stats/session
  CRUD/query/ask SSE/validation limits/Origin guard/409/500/CSP/text-size/thinking-level +
  max-tool-calls markup; pre-repair tab markers/static safety and v2 saved-session migration markers;
  Graph Explorer (`/graph` + assets headers/CSP/no-unsafe-markers,
  `/api/graph/{overview,search,neighborhood,chunk}` bounds/filters/truncation/404/400/422,
  no secrets/source paths, read-only stats parity, sanitized inspection views/chunk caps);
  CLI parser/gates/lazy hints/runner paths; MCP SDK
  round-trip/tools/resources/prompts/session locks/LLM-disabled error/content cap/full chunk/
  no reasoning/transport security/runner.
- Mark external-service tests `@pytest.mark.integration`; live gateway calls also
  `@pytest.mark.live` and gated on `VIRTUAL_CA_LIVE=1`; never bake real keys into tests.
- Golden eval release gate: Hit@8 ≥ 0.90; reference-bundle regression expects 536/536 mapping
  rows, 659 `MAPS_FROM`, 43/43 rotated degraded tables excluded, 0 rejected proposals.

## Data handling

- Offline post-Docling bundles for local runs live under `data/examples/`:
  `income-tax-bare-2025-india/{act,rules,proprietary}`. The compressed Docling JSON + metadata
  archives for `act/` (14.0 MB JSON → ~1.1 MB zip) and `rules/` (47.6 MB JSON → ~2.8 MB zip) are
  tracked; extracted JSON/metadata, the `proprietary/` bundle and `.archive/` stay git-ignored.
  Never commit extracted raw bundles, extra archives or third-party source files.
- Synthetic Docling fixtures live in `tests/fixtures/`; synthetic pack fixtures live in
  `data/examples/packs/` (7 packs, 6 unique `pack_id`s; illustrative only). Local runtime artifacts
  live in git-ignored `.local_kb/` (Chroma dir, `graph.json`, `fts.db`, `sessions.db`). No external
  DB or Docker volumes.

## Reference dataset notes — `data/examples/income-tax-bare-2025-india/proprietary/`

- Docling output for Income-tax Act 2025; current runtime files are `bundle.json` (13.3 MB) +
  `metadata.json` (normalized; original zip/sanitizer in `.archive/income-tax-act-2025-india/`).
  Statute `ITA_2025`, `effective_from=2026-04-01`; 910 PDF pages, 303 tables, 4,328 texts.
- PDF pp. 12–40 (tables 1–29): clean 4-column section mapping (`Section No. | Chapter/title |
  Page No. | Parallel Section(s) of Income-tax Act, 1961`) covering sections 1–536 → 1961. Header
  rows repeat per page; chapter/sub-heading bands, rowspans, continuation rows, orphan §532
  carry-over across tables require forward-fill. Old cells include multi-refs and ranges
  (`115TD to 115TF`, `10(10A)`, `11, 12 12A and 139`); glitches include merged `13 14` and bracket
  wraps `45 [Read with Schedule`/`XIII] 46`.
- PDF pp. 41–83 (tables 30–72): **schedule mapping tables printed rotated 90°**, garbled (3–11
  columns, scrambled cells). Detect by header/shape (`looks_rotated`), flag `quality: degraded`,
  exclude from `MAPS_FROM`; never invent mappings. PDF pp. 89–905 (tables 73–302): 230
  body/schedule tables → schema-agnostic Markdown context / `table_fact` notes.
- Section headings are run-in (`"Definitions. 2. ..."`); body blocks may be mislabeled `code`
  (treat as prose, build Markdown from JSON not raw `.md`). Strip embedded running headers/footers
  (`CH. ...`, `[Sec ...]`, standalone page numbers). Footnotes feed `IMPLEMENTED_BY`/`PRESCRIBES`/
  `AMENDED_BY` (`"15 Rule 163, Income Tax Rules, 2026."`, `"16 Substituted by the Finance Act,
  2026, w.e.f. 1-4-2026..."`). 16 schedule headings in body; 3 U+FFFD chars in MD. Resolve
  `#/texts/N`, `#/tables/N`, `#/groups/N` in `body.children` order; strip image refs.
