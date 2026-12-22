# AGENTS.md — Virtual CA

> **Maintenance rule (mandatory):** Keep this file updated alongside every significant change.
> Whenever you add/remove files, commands, dependencies, env vars, schema details, or finish a
> significant change, update the **Repository layout**, **Commands**, **Design invariants** (if
> changed), and **Progress log** sections below in the same change.

> **Reference release for patterns & practices:** the main version of this agent is in
> production. This repository is a simplified, self-contained reference release shared so others
> can learn from, extend, and reuse its patterns. It is provided as-is, with no support, roadmap,
> or update commitment.
>
> **Educational use only:** this project is provided under the MIT License
> (https://opensource.org/license/mit) "as is", without warranty, for educational and research
> purposes only; not for production or real-life legal/tax decisions. See `README.md` and
> `LICENSE.md` for the full notice.

> **License:** MIT — see `LICENSE.md` (<https://opensource.org/license/mit>).

## Purpose

Virtual CA is a self-hosted, **all-local embedded**, **offline-document** Learning + Serving
GraphRAG backend for Indian Income Tax statutes (Income-tax Act 2025 / Rules 2026; historical
Income-tax Act 1961 / Rules 1962 and Finance Acts). It consumes **offline post-Docling
bundles** (Docling JSON + Markdown + optional metadata/artifacts) — **no Docling Serve
dependency**. The **Learning** part loads/classifies/understands documents, deterministically
extracts structure, uses an LLM (`local-llm`) for validated enrichment and memory notes,
and commits long-term memory to graph + vectors + FTS. The **Serving** part performs hybrid
GraphRAG retrieval and optional strictly grounded answering with citations. **All storage is
embedded and in-process** (ChromaDB, NetworkX, SQLite); there is no Postgres/AGE/pgvector, no
Docker, no database server, and no separate serving process — the embeddings/LLM gateway is the
only network dependency.

## Authoritative documents

1. `ARCHITECTURE.md` - **v3.2 authoritative design contract**: offline bundles, Learning/Serving
   agents, STM, contextual retrieval, small-to-big hydration, verification & stub rules,
   all-local embedded storage.
2. `README.md` - **strictly the user guide landing page**: installation, configuration, data
   availability, and how to run the Learning Agent and Serving Agent; detailed guides live in
   `docs/` and are linked from README. Do not put project layout, contributor workflow, or
   internal progress notes there.
3. `docs/` - detailed user guides referenced from `README.md`: `CONFIGURATION.md`, `LEARNING.md`,
   `SERVING.md`, `WEB_UI.md`, `MCP.md`, `KB_TRANSFER.md`.
4. `.env.example` - canonical list of environment variables and defaults (never put real secrets here).
5. `AGENTS.md` (this file) - contributor/agent conventions, project layout, invariants,
   commands, and progress log.
6. `PLAN.md` - implementation record for the optional **MCP server** (Streamable HTTP): locked
   decisions, tool/resource/prompt contract, security, slices, acceptance results and demo flow.
   Replace or retire it when the next planned feature lands.

## Current status

- **Complete, verified reference release.** All components are implemented and tested; storage is
  exclusively all-local embedded (ChromaDB + NetworkX + SQLite). No Postgres/AGE/pgvector, Docker,
  database server, or external serving daemon is part of the design. The optional local UI
  (`virtual-ca ui`) and optional MCP server (`virtual-ca mcp`) are additive in-process transports
  over the same embedded KB, loopback by default (run only one serving transport per
  `LOCAL_KB_DIR`).
- **Architecture v3.2 contract (docs/config):** offline post-Docling bundles; dual-loop Learning +
  Serving design; six design decisions (3 unified learning prompts: `table_classifier_v1`
  batched ≤ 10, `table_facts_v1`, `section_enricher_v1`; hard filters only deterministic metadata
  + applicability boolean flags / soft boost; serving hot path 1–2 LLM calls with deterministic
  verifier and `answer_repair_v1` only on hard failure; Small-to-Big hydration; union-based
  verification; stub awareness `has_full_text=false`); 6 prompts total;
  `LLM_MAX_CALLS_PER_DOC=1500`; `structure_repair_v1` deferred behind golden eval gate
  (Hit@8 ≥ 0.90). Legacy `STORAGE_BACKEND`/`DATABASE_URL`/`POSTGRES_*` variables are ignored.
- **Foundation:** `config.py` (pydantic-settings, URL slash normalization, `SecretStr` keys,
  `LLM_API_KEY`→`EMBEDDING_API_KEY` fallback), `models.py` (source/table/chunk/graph/applicability/
  memory-note/query-answer/verification/STM/registry-ledger contracts), storage `Protocol`s
  (`VectorStore`, `GraphStore`, `FTSStore`, `DocumentRegistry`, `LearningLedger`, `LLMCache`,
  `SessionStore`), local adapters (Chroma cosine with precomputed 2,560-dim vectors + scalar
  metadata/hard filters, NetworkX `MultiDiGraph` atomic `graph.json`, SQLite FTS5 + canonical
  chunks + `documents`/`learning_runs`/`learning_items`/`review_queue`/`llm_cache` in `fts.db`,
  `sessions.db`), `factory.py`. Contract suites in `tests/contracts/` are backend-agnostic.
- **Clients + Offline Loader:** `clients/embeddings.py` (batched `local-embeddings` = Qwen3 Embedding 4B, strict
  2,560-dim validation, instruction-aware query format, retry/backoff incl. `Retry-After`) and
  `clients/llm.py` (chat/JSON-mode/JSON-schema/tools, `reasoning_content` kept separate from
  `content`, empty-content budget retry, `Retry-After`-aware retry/backoff, `LLM_CONCURRENCY`
  semaphore, temperature-0-only content-hash cache via `LLMCache` keyed by SHA-256(model,
  prompt_version, request), token-usage mapping incl. `cached_tokens`, call/cache/retry stats)
  with shared `_http.py` retry helper. `documents/formats.py` (raw/wrapped/Markdown detection,
  bounded recursive unwrap of `json_content`, statute inference `ITA_2025`/`ITA_1961`/`ITR_2026`/
  `ITR_1962`, `metadata.json` with unknown keys → `extra`), `furniture.py` (reference-bundle
  running-header/footer/page-number patterns), `tables.py` (span-expanding grid builder,
  `TableManifest`, deterministic classification guess), `segmentation.py` (baseline run-in
  section splitter with greedy expected-sequence alignment + missing-coverage report),
  `loader.py` (`SourceBundleLoader`: `body.children` reading order with group recursion,
  furniture stripping, SHA-256 fingerprint → `doc_id`, sibling/`.md` + wrapped `md_content`
  attachment, directory dedup).
- **Deterministic Learning Core:** `documents/normalize.py` (UID scheme
  `{STATUTE}:{TYPE}:{NORMALIZED_ID}` with `CH/SEC/SUB/PROV/EXPL/RULE/FORM/CIRC/NOTIF/SCH/TABLE/
  MEM` + `STATUTE` tokens, citation-prefix stripping, alpha-suffix preservation, `10(10D)` →
  base + `raw_reference`, `115TD to 115TF` range expansion, section ordering keys),
  `documents/mapping_tables.py` (comparative-mapping row state machine: banner/header rows
  without breaking forward-fill, chapter/group bands, blank-cell forward-fill across tables
  (orphan 532), bracket wraps `45 [Read with Schedule`+`XIII] 46`, merged `13 14`, trailing-dot
  bands, multi-section old cells, mapping types direct/split/merged/new via reverse index,
  rotated-table degradation via `looks_rotated`), `documents/segmentation.py` sub-unit splitter
  (sub-sections incl. `(1)(a)`, provisos, explanations, clauses with parent anchors + guards;
  chapter/schedule spans, `span_text`), `learning/extractors.py` (deterministic graph:
  Statute/Chapter/Section/SubSection/Schedule nodes + `ENACTS`/`CONTAINS`, `MAPS_FROM` new→old
  with 1961 stubs, `CROSS_REFERENCES` incl. cross-statute year refs + rule/form/schedule stubs
  with per-source caps, footnote `IMPLEMENTED_BY`/`AMENDED_BY` with `w.e.f.` date parsing),
  `learning/chunks.py` (statutory chunk drafts, child units with `parent_uid` + hierarchy path,
  schedule chunks, bounded table attachments, template context headers, uid dedup),
  `learning/validator.py` deterministic commit gate (UID/label/type whitelists, endpoint
  resolution, parent links, evidence-quote verification), `learning/committer.py` (idempotent
  graph+FTS upsert with force reconciliation), `learning/agent.py` (`LearningAgent` pipeline:
  registry SHA-256 skip → manifests → mapping state machine → expected-sequence segmentation →
  hierarchy → extraction → validation → commit → ledger; `--dry-run`; unchanged re-learn = no-op,
  `--force` = 0 net change), `cli.py` learn/review/version. Reference-bundle deterministic
  regression: **536/536 mapping rows**, **659 `MAPS_FROM` edges** (rowspan-expanded mapping rows
  accumulate all old refs; e.g. 123 → 80C/80CCC/80CCE, 122 → 80A/80AB/80AC/80B), **43/43 rotated
  schedule tables flagged degraded & excluded**, 493/536 body-section anchors with the rest
  reported, 5,707 chunks, 6,774 nodes/9,075 edges, **0 rejected proposals**, idempotent.
- **Learning Agent + LTM Commit:** `prompts/` registry (`PromptTemplate` with SHA-256 content
  hashes; 3 learning prompts `table_classifier_v1`, `table_facts_v1`, `section_enricher_v1`;
  `learning_prompts_version()` feeds run signatures/cache invalidation); `learning/proposals.py`
  strict Pydantic LLM schemas (extra fields forbidden, enums/bounds, `ApplicabilityProposal` →
  `Applicability`); `learning/validator.py` proposal gates (taxonomy/enum, distinct in-range
  column roles, legal direction, deterministic UID forms only, normalized evidence quotes ≥ 12
  chars, numeric grounding for table facts, Rule/Form identifier grounding; Concept UID
  allowance); `learning/enrichment.py` (`LearningEnricher`: batched ≤ 10 table classification
  with heuristic fallback + column-role-aware mapping parse, rate/slab + compliance/form
  `table_facts_v1` with 40-row chunking, Rule/Form stubs + `PRESCRIBES` edges + `SUMMARIZES`,
  unified `section_enricher_v1` with oversized-section sub-unit splitting/merging, contextual
  headers, applicability boolean flags, Concept vertices + `TAGGED_WITH`, implicit
  `CROSS_REFERENCES` (stub targets, deterministic wins), `APPLIES_TO` facet concepts,
  `summary`/`mapping_explanation`/`table_fact` `MemoryNote`s, review-queue audit, LLM error →
  `partial`, budget hard stop → `budget_exhausted`); `learning/committer.py` contextual
  embedding batches (`context_header\n title\n statute_code\n markdown_content`, L2-normalize,
  64-chunk slices, Chroma upsert, delete-by-doc reconcile, embedding failure degradation);
  `LearningAgent` modes off/auto/full (`auto` skips short/boilerplate sections, `full` enriches
  all + bypasses cache), signature skip (SHA-256 + mode/model/prompt hash = 0 LLM calls; forced
  re-learn served from LLM cache), budget `max(cap, sections + tables + 50)`, dry-run parity;
  CLI `learn` (`--llm` defaults to `LEARN_LLM_MODE`, `--limit-sections`, `--report` JSON) +
  `review [--json]`; `scripts/learn_reference_bundle.py` offline synthetic embedder. Live
  gateway verification: hierarchy fixture `--llm auto --dry-run` (2/2 sections, 0 rejects) and
  committed run (12 vectors, unchanged skip); synthetic rate/compliance table doc (2
  classified, 5 facts, 4 links, 9 notes, 0 rejects).
- **Serving Agent + STM:** `prompts/serving.py` registers the 3 serving prompts
  (`serving_agent_system_v1`, `session_updater_v1`, `answer_repair_v1`; **6 prompts total**) +
  `serving_prompts_version()`; `serving/analyzer.py` deterministic citation extraction (sections
  incl. sub-section/clause refs, rules, forms, schedules, AY/TY/FY years, Finance Acts,
  circulars/notifications, Act mentions, working-memory ordinal provisos); `serving/rrf.py` RRF
  (k=60) + multiplicative soft applicability boost (category 0.15, regime 0.10, AY 0.05; hard
  filters stay deterministic-only, nothing dropped); `serving/context.py` relevance-first budget
  selection (6,000-char per-block cap) then authority ordering (current Act → prior Act → rules →
  forms → circulars → schedules → memory), stub blocks (`has_full_text=false`), provenance
  rendering with untrusted-data delimiters, context char budget; `serving/retrieval.py`
  `RetrievalEngine` (vector + FTS5 with deterministic hard filters + embedding-failure
  degradation to FTS, citation seeds incl. mapping-aware current/prior dual seeds +
  working-memory seeds, 1-hop graph expansion of top hits with edge-type decay (`MAPS_FROM` 0.8,
  `SUMMARIZES` 0.75, rules/forms 0.65, `CONTAINS` 0.6, `CROSS_REFERENCES` 0.45) and 15-neighbor
  per-source cap, Small-to-Big hydration of every child hit via graph `CONTAINS` to parent
  section/sub-section + sibling provisos/explanations/sub-sections, bidirectional deterministic
  `resolve_mapping` with direct/split/merged/new/omitted statuses + `has_full_text`,
  `section_neighborhood` category filtering, trace with `seed/hybrid/expanded/hydrated/final/
  ranked_uids`, deterministic title-overlap boost with define/definition/repeal synonyms);
  `serving/stm.py` `STMService` (sessions + TTL/reset/persistence, controlled profile slot
  vocab/normalization, override history, regex fallback, evidence/confidence-gated updater
  validation, extras, working memory active UIDs/section/mapping/last_provisos/recent_topic,
  rolling summary trigger + buffer trimming + deterministic fallback, prompt context formatting);
  `serving/tools.py` 4 strict OpenAI tool schemas + Pydantic arg validation (`resolve_mapping`,
  `get_section_neighborhood`, `hybrid_search` deterministic filters only, `get_chunk`), compact
  block payloads always carrying `has_full_text`; `serving/verifier.py` deterministic gate
  (strict `[uid]`, union-based plain-text mention check over context UIDs + 1-hop graph
  neighbors incl. stubs + verbatim context text, mapping status for split/merged/omitted, stub
  disclosure, groundedness/refusal, no reasoning leakage, soft regime/AY/prior-only warnings;
  `has_stub_disclosure` exported); `serving/agent.py` `ServingAgent` (`query` context-only no
  LLM; `ask` deterministic seed → bounded tool loop ≤ `SERVING_MAX_TOOL_CALLS` → verification →
  single `answer_repair_v1` only on hard failure → post-turn working-memory update + single
  `session_updater_v1` with regex fallback; 1-2 hot-path LLM calls typical; `Answer.trace`/
  `stm_delta` fields in `models.py`); `app.py` `VirtualCA` facade
  (`.learn/.query/.ask/.session/.reset_session/.stats/.close`, `collect_stats`); CLI
  `query`/`ask` (+ `--show-trace`)/`chat` (`--session-id`, `--new-session`,
  `--reset-session`)/`stats` + `learn`/`review`; local adapter helpers
  `SQLiteFTSStore.entity_type_counts` / `NetworkXGraphStore.label_counts`.
- **Evaluation, hardening & live integration:** expanded `tests/eval/`: 34 retrieval cases with
  `expected_pairs` mapping-pair recall and latency percentiles; 5 scripted multi-turn dialogues
  (10 turns) covering profile slots, second-proviso follow-up via working memory + tool
  `get_chunk`, split mapping/stub disclosure, slot override history, repair-once unknown
  citation, stub rule disclosure, rolling summary; 10 labeled table-classification cases;
  scripted Learning Agent cost/safety/latency job; 27 reference-bundle queries (17 mapping
  pairs); 13 gov rules/forms/schedules queries (`gov_queries.json`, `build_gov_kb`); metrics
  runner (`python -m tests.eval.runner [--reference] [--json] [--report PATH]`) and committed
  report `tests/eval/eval_report.json`.
  - Metrics: synthetic retrieval **Hit@8 1.000 (34/34), MRR 0.919, mapping-pair recall 1.000
    (9/9)**, query p50 ~16 ms; dialogue verification pass 1.000, citation resolution 1.000
    (12/12), unsupported claim rate 0.000, mapping-flag completeness 1.000, stub disclosure
    accuracy 1.000, STM slot accuracy 1.000 (20/20), follow-up resolution 1.000 (1/1), hot-path
    within budget 1.000 (max 2 calls, 1 repair); table classification 1.000 (10/10); learning
    proposal safety 1.000 (29 accepted / 0 rejected / 0 review, 4 LLM calls, 48/24 tokens,
    ~$0.000019, ~148 ms); reference bundle **Hit@8 0.963 (26/27), MRR 0.890, mapping-pair
    recall 1.000 (17/17)**, query p50 ~84 ms; gov Rules 2026/forms/schedules **Hit@8 1.000
    (13/13), MRR 0.769**, query p50 ~113 ms; all 17 gates pass.
  - Tuning: FTS5 BM25 column weights (`title=5`, `context_header=2`, `markdown_content=1`);
    heuristic table classifier recognizes index vs toc, rate/slab cells, and compliance/form
    cells without captions. `structure_repair_v1` remains deferred/not needed (deterministic
    repairs + eval pass all gates; 536/536 reference mapping rows, 43 degraded excluded).
  - Live integration script `scripts/integration_check.py`: `/models` check, chat + JSON-mode +
    forced tool-call smoke, 2,560-dim document/query embedding check, mini auto-learn on the
    hierarchy fixture with live embeddings/LLM → query + grounded ask (verification + citation
    resolution + session persistence) → stats; optional `--real-bundle [PATH]
    [--real-bundle-mode off|auto]` learn report + stats; non-zero exit on failure; all error
    output redacted (keys never printed). Unit tests with MockTransport cover
    pass/fail/redaction/optional path. Live run passed: models endpoint listed
    local-llm (16 models), JSON + echo_value tool call ok, embeddings 2560, mini learn
    completed (12 chunks, 2 LLM calls), query 9 blocks, live answer verified with 8 citations in
    3 hot-path calls / 0 repairs, session persisted.
- **KB export/import (Phase 3):** `storage/local/transfer.py` (`export_kb`, `import_kb`,
  `KBMeta`, `KBExportReport`, `KBImportReport`, `KBTransferError`) packages `kb_meta.json` +
  `fts.db` + `graph.json` + `chroma/` + optional `sessions.db` as a directory or `.zip`, validates
  versions/schema/dimensions/counts/SQLite integrity/graph/Chroma/session counts, requires
  `--force` for non-empty targets, and swaps atomically with rollback; `VirtualCA.export_kb` /
  `.import_kb` close/reopen owned storage; CLI `export-kb` / `import-kb` (`--sessions`/
  `--no-sessions`, `--force`, `--dry-run`, `--json`). Sessions excluded by default; zip extraction
  rejects traversal/symlink/unexpected entries; registry/signatures, LLM cache and stored vectors
  travel unchanged (unchanged `learn` skips; forced re-learn costs 0 LLM calls).
- **Local web UI + streaming (additive transport layer):** optional `[web]` extra (FastAPI +
  uvicorn); `virtual-ca ui [--host] [--port] [--open] [--allow-thinking] [--allow-remote]`
  (`WEB_HOST=127.0.0.1`, `WEB_PORT=8000`, `WEB_ALLOW_THINKING=false`; non-loopback bind requires
  `--allow-remote`; lazy import hint when `[web]` is missing). `clients/llm.py`
  `chat(..., stream, on_delta, reasoning_budget_tokens)` with `LLMDelta` SSE parsing
  (content/reasoning/tool-call fragments/usage/`[DONE]`, pre-stream retry + non-SSE/4xx fallback,
  mid-stream failure, cache parity, no caching of truncated responses) and thinking-budget
  sizing (`max_tokens = budget + output reserve` clamped under `LLM_CONTEXT_WINDOW_TOKENS` with
  a conservative prompt estimate + 4,096 margin; payload fields in cache key);
  `serving/events.py` typed `AgentEvent`s; `serving/agent.py` shared `_run_ask(..., emit,
  stream, thinking, thinking_budget_tokens)` with unchanged `ask()`,
  new `ask_stream()` (`turn_started`, `stage`, `thinking`, `llm_call`, `answer_delta`,
  `answer_reset`, `tool_call`, `tool_result`, `verification`, `stm_update`, `warning`, `error`,
  `done`; live draft replaced on repair; `done` authoritative; cancellation never saves partial
  STM; additive `Answer.trace.timings_ms`/`llm_calls`/`features` metadata plus `model`,
  `thinking_budget_tokens`, and `usage` totals across answer/repair/updater calls); the thinking
  budget applies to the answer hot path + repair, never the session updater;
  `VirtualCA.ask_stream()` / `ask()` accept `thinking_budget_tokens`, plus `new_session_id()`.
  `web/` (`__init__.py` options/loopback check, `schemas.py` strict requests incl. budget presets,
  `streaming.py` SSE envelope/heartbeat, `server.py` FastAPI app/routes/locks/Origin
  guard/security headers/generic 500, `runner.py` uvicorn/banner/browser open, `static/`
  zero-build HTML/CSS/ES modules with "Chamber Ledger" light/dark design): endpoints `GET /`,
  `/static/*`, `/api/capabilities`, `/api/stats`, `POST/GET/DELETE /api/sessions`,
  `POST /api/chat/stream` (SSE envelope `id`/`event`/`data`, one terminal event, ~15 s
  heartbeat, per-session `409` lock, body 64 KiB, message ≤ 8,000 chars). Thinking is ephemeral
  and gated by server flag + request toggle; never in `Answer`/trace/citations/STM/logs/exports.
  `/api/capabilities` advertises `llm_model`, `thinking_budget_presets`, default budget and
  `limits.context_window_tokens`. UI toggles (localStorage): Streaming, Show thinking, Trace
  timeline, Sources & citations, Session memory, Raw events; five-level text size (XS/S/M/L/XL,
  default M, localStorage); header model chip + composer model/context note; per-memo model +
  total token badge; Trace model/usage grid (prompt -> completion, cached, LLM calls, thinking
  budget); ask/query mode, thinking-budget presets (64K/96K/128K/192K/MAX 262,144; disabled in
  Query mode), `top_k`, statute filter; strict CSP (no inline script/style/handlers), all
  model/document text rendered via DOM text nodes with safe markdown (GFM pipe tables with
  column alignment, blockquotes, nested lists, headings, bold/italic/strikethrough, inline code,
  citations, links); completed responses and restored answers expose memo-header Copy +
  Download actions (raw Markdown answer or Query retrieval digest, browser-only Clipboard/Blob
  APIs, `.md` download filename `virtual-ca-<answer|retrieval>-<memo>-<date>.md`, hidden until
  finalized),
  and each thinking block header has an icon-only Copy button for its raw reasoning text
  (disabled until text arrives; explicit user click only; still never persisted).
  Serving-only v1 (no learn/export/import/review mutations). `scripts/integration_check.py`
  adds live streaming smoke checks.
- **MCP server (Streamable HTTP, additive transport layer):** optional `[mcp]` extra
  (`mcp>=2.3,<3`, official MCP Python SDK v2 `MCPServer`); `virtual-ca mcp [--host] [--port]
  [--allow-remote]` (`MCP_HOST=127.0.0.1`, `MCP_PORT=8001`, `MCP_ALLOWED_HOSTS`,
  `MCP_ALLOWED_ORIGINS`; non-loopback requires `--allow-remote`; lazy import hint when `[mcp]` is
  missing; `virtual_ca/mcp/__init__.py` stdlib-only). `mcp/server.py` builds a stateless
  (`stateless_http=True`) JSON-response (`json_response=True`) Streamable HTTP app at `/mcp`
  (plus `GET /` index), 256 KiB body limit, explicit `TransportSecuritySettings` DNS-rebinding
  allowlist (loopback hosts/origins; remote bind host + optional allowlists; wildcard remote bind
  without allowlist disables the SDK check with a warning), strict response headers
  (`nosniff`/`DENY`/`no-referrer`/`no-store`), `McpGuardMiddleware` generic JSON-RPC-shaped
  `500`, lifespan closes the shared `VirtualCA`; `mcp/runner.py` uvicorn runner/banner/bind-fail
  exit 1; `mcp/tools.py` 10 strict Serving-only tools (`ask`, `query_context`, `hybrid_search`,
  `get_chunk`, `get_section_neighborhood`, `resolve_mapping`, `create_session`, `get_session`,
  `reset_session`, `get_stats`) with `ToolAnnotations`, `extra="forbid"` schema patching,
  `content_truncated` 1,600-char block cap, pack/provenance fields on every block, exact
  LLM-disabled error, per-session `asyncio` turn locks (`session is already processing a turn`),
  sanitized `ToolError`s, and no reasoning; `mcp/resources.py` 5 static resources
  (`guide`/`capabilities`/`stats`/`documents`/`packs`) + 3 templates (`packs/{pack_id}` with
  sanitized documents, `sessions/{session_id}`, `chunks/{uid}` full untruncated hydrated text);
  `mcp/prompts.py` 3 static client prompt templates (`grounded_answer`, `research_question`,
  `compare_section_mapping`) + server instructions; `net.py` shared loopback helper;
  `serving/validation.py` shared request validators/limits (used by web schemas + MCP tools);
  `VirtualCA`/`ServingAgent` read-only helper additions (`hybrid_search`, `get_chunk`,
  `section_neighborhood`, `resolve_mapping`, `get_session`, `list_documents`). No new internal
  prompts or pipeline stages (inventory stays 6). `scripts/integration_check.py` adds an
  optional MCP SDK-client smoke step (`--skip-mcp` to skip); `tests/integration/test_live_mcp.py`
  is gated on `VIRTUAL_CA_LIVE=1`. Serving-only/read-only KB scope.
- **Verification:** **683 passed, 3 live-skipped** (686 collected; live-gateway tests gated on
  `VIRTUAL_CA_LIVE=1`: 2 live-client + 1 live-MCP), ruff/format/mypy-strict clean (196 files
  formatted; 73 source files type-checked), coverage **90%** (11,005 statements, 789 missed;
  3,938 branches, 534 partial); golden eval **all 17 gates pass** (`overall_passed=True`); wheel
  check includes `virtual_ca/mcp/*` (6 modules) and `[mcp]` extra metadata. Live integration
  `scripts/integration_check.py` PASS including the new MCP SDK smoke (10 tools, query 11 blocks,
  verified `ask` with 9 citations, session persisted 2 turns + reset); live
  `tests/integration/test_live_mcp.py` passed. Web UI suite adds
  `tests/unit/clients/test_llm_stream.py`, `tests/unit/serving/test_agent_stream.py`,
  `tests/unit/web/test_{server,runner,streaming}.py`, `tests/unit/test_cli_ui.py` and web config
  tests; UI-refinement tests cover reasoning-budget payload/clamping/cache keys, agent budget +
  token totals, capabilities/default/override/validation and static text-size/budget markup.
  `web/__init__.py` 100%, `runner.py` 100%, `events.py` 100%, `streaming.py` 97%,
  `schemas.py` 97%, `server.py` 94%, `config.py` 100%. MCP suite adds
  `tests/unit/mcp/{helpers,conftest,test_tools,test_resources_prompts,test_server,test_runner}.py`,
  `tests/unit/test_cli_mcp.py`, `tests/unit/serving/test_mcp_facade.py`, config tests,
  `tests/integration/test_live_mcp.py` and integration-script tests.
- **Live KB (`.local_kb`):** 3 documents committed (proprietary bundle → bare Act → Rules 2026) —
  13,909 chunks = vectors, 15,836 nodes, 20,487 edges, 659 `MAPS_FROM` edges (repaired
  2026-12-21: proprietary + bare Act re-learned with `--llm off --force`; Rules untouched);
  Rules `--llm auto`: 2,169 accepted / 357 rejected / 26 review (383-item queue); see Progress
  log for detail.
- `.env` exists locally (git-ignored) and holds the configured gateway key
  (`EMBEDDING_API_KEY`).
- Gateway probes (live, 2026-12-22): `<LLM_BASE_URL>/models` lists 16 models including
  `local-embeddings` (Qwen3 Embedding 4B, 32,768 context) and `local-llm` (393,216 context,
  `function_calling`, `reasoning`, `structured_output`). `POST <LLM_BASE_URL>/chat/completions`
  with `local-llm` works (200; returns `content` + `reasoning_content`; JSON mode works).
  `local-embeddings` and legacy `qwen3-embedding-4b` return identical 2,560-dim vectors (gateway
  reports underlying model `qwen3-embedding-4b`); legacy `qwen3.8-flash-next` returns 404
  `model_not_found`.
- Reference bundle inspected: `data/examples/income-tax-bare-2025-india/proprietary/` (910 pages, 303 tables;
  section mapping clean pp. 12–40, schedule mapping rotated/garbled pp. 41–83, run-in section
  headings). Details in **Reference dataset notes** below.

## Environment & tooling

- Platform: Windows (PowerShell). Interpreter: repo-local `.venv` — Python 3.10.11.
- Always prefer `.\.venv\Scripts\python.exe` (or activate `.venv`); do not rely on global `python`.
- Git repo on branch `main` with remote `origin` (branch renamed from `master` by user; pushes are
  user-controlled — commits are local unless asked). `.env` and `.venv/` are git-ignored.
- Package uses `src/` layout, Hatchling build backend, package `virtual_ca`, dist name `virtual-ca`.
- Optional extras: `dev` (pytest, pytest-asyncio, pytest-cov, mypy, ruff, pre-commit), `web`
  (FastAPI + uvicorn, needed only for `virtual-ca ui`; tests import FastAPI via TestClient) and
  `mcp` (official MCP Python SDK v2 `mcp>=2.3,<3`, needed only for `virtual-ca mcp`; tests import
  `mcp`/`httpx2`/uvicorn, so install `".[dev,web,mcp]"` for the full suite; a missing `[mcp]`
  extra makes the MCP unit suite fail at import and the integration smoke step skip). The former
  `postgres` extra (`psycopg`, `pgvector`) was removed in v3.2; those packages may still linger
  in an existing `.venv` but are not dependencies or used anywhere.
- Node.js is NOT required: the frontend is plain static files; optional syntax check can copy
  `web/static/app.js` to a temp `.mjs` and run `node --check`.

## Commands

| Task | Command |
|---|---|
| Install (editable + extras) | `.\.venv\Scripts\python.exe -m pip install -e ".[dev,web,mcp]"` (or `".[dev]"` / `".[dev,web]"` / `".[dev,mcp]"` subsets) |
| Run local web UI | `.\.venv\Scripts\virtual-ca.exe ui --port 8000 [--open] [--allow-thinking] [--allow-remote]` |
| Run MCP server | `.\.venv\Scripts\virtual-ca.exe mcp [--port 8001] [--allow-remote]` (default `http://127.0.0.1:8001/mcp`) |
| Run all tests | `.\.venv\Scripts\python.exe -m pytest` |
| Unit tests (offline) | `.\.venv\Scripts\python.exe -m pytest tests/unit` |
| Tests with coverage | `.\.venv\Scripts\python.exe -m pytest --cov --cov-report=term-missing` |
| Lint | `.\.venv\Scripts\python.exe -m ruff check .` |
| Lint + autofix | `.\.venv\Scripts\python.exe -m ruff check . --fix` |
| Format | `.\.venv\Scripts\python.exe -m ruff format .` |
| Format check | `.\.venv\Scripts\python.exe -m ruff format --check .` |
| Type check | `.\.venv\Scripts\python.exe -m mypy` |
| Golden eval (offline + reference) | `.\.venv\Scripts\python.exe -m tests.eval.runner --reference --report tests/eval/eval_report.json` |
| Golden eval (offline fast) | `.\.venv\Scripts\python.exe -m tests.eval.runner` |
| Export local KB | `.\.venv\Scripts\virtual-ca.exe export-kb <dir-or-zip> [--sessions\|--no-sessions] [--json]` |
| Import KB package | `.\.venv\Scripts\virtual-ca.exe import-kb <dir-or-zip> [--force] [--dry-run] [--json]` |
| Validate an info pack | `.\.venv\Scripts\virtual-ca.exe pack validate data/examples/packs/mandatory/01-hra-exemption` |
| Learn an info pack (same `pack_id` replaces) | `.\.venv\Scripts\virtual-ca.exe pack learn <pack-dir-or-zip> [--dry-run] [--report PATH]` |
| Inspect info packs | `.\.venv\Scripts\virtual-ca.exe pack list [--track mandatory\|developmental]` / `pack show <pack_id>` |
| Hard reset info packs | `.\.venv\Scripts\virtual-ca.exe pack reset --yes` (or `--track ...`, `--dry-run`) |
| Live integration check | `.\.venv\Scripts\python.exe scripts\integration_check.py` (optional `--real-bundle`, `--skip-mcp`) |
| Pre-commit (optional) | `.\.venv\Scripts\pre-commit.exe install` then `run --all-files` |
| CLI version | `.\.venv\Scripts\virtual-ca.exe --version` |

## Repository layout

```text
virtual-ca/
├── LICENSE.md               # MIT License (https://opensource.org/license/mit)
├── ARCHITECTURE.md          # authoritative v3.2 design contract (do not silently diverge)
├── PLAN.md                  # implementation record: optional MCP server (Streamable HTTP)
├── AGENTS.md                # this file — contributor guide + progress log
├── README.md                # user guide only (install/config/run Learning & Serving agents + UI/MCP)
├── BENCHMARK.md             # tests, golden eval, real-bundle benchmarks & why it performs well
├── docs/                    # detailed user guides linked from README.md:
│                            # CONFIGURATION.md, LEARNING.md, SERVING.md, WEB_UI.md, MCP.md,
│                            # KB_TRANSFER.md
├── pyproject.toml           # packaging + ruff/mypy/pytest/coverage settings
├── .env.example             # documented env vars; copy to .env
├── .gitignore               # ignores .env, .venv, .local_kb, .archive, raw data under data/examples/ (tracks layout READMEs + .gitkeep)
├── .editorconfig
├── .pre-commit-config.yaml
├── .python-version
├── .github/workflows/ci.yml
├── .archive/                # git-ignored local source zips/PDFs + one-off sanitize script
├── data/examples/           # tracked layout docs/placeholders + synthetic info pack fixtures; raw bundles git-ignored
│                            # income-tax-bare-2025-india/{act,rules}/README.md + proprietary/.gitkeep
│                            # packs/ — 7 illustrative mandatory/developmental packs (6 pack_ids) + README.md
├── scripts/                 # integration_check.py (live gateway + optional real bundle + optional
│                            # MCP SDK smoke), learn_reference_bundle.py, probe_reference_bundle.py
├── custom/agents/anythingllm/  # AnythingLLM custom agent skill package (copy into AnythingLLM
│                            # storage; local installs synced): virtual-ca-tax-research (retrieval dossier),
│                            # virtual-ca-kb-lookup (targeted follow-up/ask), SYSTEM_PROMPT.md,
│                            # INSTALL.md, README.md, tests/smoke.mjs
├── src/virtual_ca/
│   ├── __init__.py          # `__version__`
│   ├── py.typed
│   ├── cli.py               # learn <bundle> [--statute] [--llm off|auto|full] [--force]
│   │                        # [--dry-run] [--limit-sections N] [--report PATH];
│   │                        # pack validate|learn|list|show|remove|reset;
│   │                        # query/ask/chat/stats; review [--json]; export-kb/import-kb;
│   │                        # ui [--host/--port/--open/--allow-thinking/--allow-remote];
│   │                        # mcp [--host/--port/--allow-remote]; version
│   ├── app.py               # VirtualCA facade (.learn/.query/.ask/.ask_stream/.session/
│   │                        # .get_session/.list_documents/.hybrid_search/.get_chunk/
│   │                        # .section_neighborhood/.resolve_mapping/.reset_session/.stats/
│   │                        # .export_kb/.import_kb; pack methods .validate_pack/.learn_pack/
│   │                        # .list_packs/.get_pack/.remove_pack/.reset_packs/.close)
│   ├── config.py            # pydantic-settings, all envs incl. WEB_HOST/WEB_PORT/
│   │                        # WEB_ALLOW_THINKING + MCP_HOST/MCP_PORT/MCP_ALLOWED_HOSTS/
│   │                        # MCP_ALLOWED_ORIGINS (local-only storage)
│   ├── net.py               # shared is_loopback_host helper (web + MCP; stdlib-only)
│   ├── models.py            # SourceDocument/Table, Chunk, Graph, Applicability, MemoryNote,
│   │                        # Query/Answer/Verification, STM, registry/ledger
│   ├── clients/             # embeddings.py, llm.py (incl. SSE streaming + LLMDelta),
│   │                        # __init__.py, _http.py retry helper
│   ├── prompts/             # registry.py (versioned templates + SHA-256 hashes),
│   │                        # learning.py (3 learning prompts),
│   │                        # serving.py (3 serving prompts; 6 total)
│   ├── documents/           # loader.py, formats.py, furniture.py, tables.py,
│   │                        # segmentation.py; normalize.py (UID scheme),
│   │                        # mapping_tables.py (row state machine, column roles)
│   ├── learning/            # agent.py, extractors.py, chunks.py, committer.py;
│   │                        # proposals.py, enrichment.py, validator.py
│   ├── packs/               # generic mandatory/developmental Information Packs:
│   │                        # models.py, paths.py, loader.py, unitizer.py, builder.py,
│   │                        # agent.py (validate/learn/replace/remove/reset)
│   ├── serving/             # analyzer.py, rrf.py, retrieval.py, stm.py, tools.py,
│   │                        # verifier.py, context.py, agent.py, events.py (AgentEvent),
│   │                        # validation.py (shared request validators/limits)
│   ├── web/                 # __init__.py (UiOptions/loopback re-export), schemas.py, streaming.py (SSE),
│   │                        # server.py (FastAPI app/routes/SSE bridge/middleware),
│   │                        # runner.py (uvicorn/browser open), static/{index.html,styles.css,
│   │                        # app.js,favicon.svg} (zero-build frontend, no CDN)
│   ├── mcp/                 # optional MCP Streamable HTTP server ([mcp] extra; Serving-only):
│   │                        # __init__.py (McpOptions/constants, stdlib-only), prompts.py
│   │                        # (server instructions/guide/3 static templates), tools.py (10
│   │                        # strict tools/payload builders/session locks), resources.py
│   │                        # (5 static + 3 template resources), server.py (MCPServer +
│   │                        # Starlette app/transport security/guard middleware/lifespan),
│   │                        # runner.py (uvicorn/banner/lifecycle)
│   └── storage/             # protocols.py, factory.py (local-only in v3.2)
│       └── local/           # chroma.py, networkx.py (atomic graph.json), sqlite_db.py, fts.py,
│                            # packs.py (info_packs registry), registry.py, ledger.py,
│                            # llm_cache.py, sessions.py, transfer.py
│                            # (KB export/import, kb_meta.json, validation, atomic swap)
└── tests/
    ├── contracts/           # backend-agnostic contract suites
    ├── unit/                # offline tests: config, models, prompts, storage contracts/
    │                        # persistence/factory, clients (MockTransport incl. streaming),
    │                        # documents (loader/formats/furniture/tables/normalize/
    │                        # mapping-tables/segmentation), learning (extractors/validator/
    │                        # proposal gates/agent/chunks/enrichment/helpers/committer), storage
    │                        # phase-2 merge/stub + transfer/export-import tests, serving
    │                        # (analyzer/rrf/context/retrieval/tools/stm/verifier/agent/streaming
    │                        # agent/cli/app + test_mcp_facade), packs (loader/builder/agent +
    │                        # serving pack tests), web (server/streaming/runner), mcp (tools/
    │                        # resources_prompts/server/runner), cli (learn/review/export-kb/
    │                        # import-kb, test_cli_packs, test_cli_ui, test_cli_mcp), integration
    │                        # script
    ├── integration/         # env-gated live smoke (VIRTUAL_CA_LIVE=1; incl. test_live_mcp.py)
    │                        # + skipped-if-absent reference-bundle regression (proprietary
    │                        # bundle + gov act + gov rules; loader + deterministic learn + auto
    │                        # dry-run limited + eval)
    ├── fixtures/            # tracked synthetic Docling/wrapped/Markdown fixtures + metadata.json
    │                        # + mapping-glitch/hierarchy/bare-act/rules fixtures
    └── eval/                # golden retrieval eval (34 synthetic + 27 reference + 13 gov
                             # rules/forms/schedules queries), multi-turn scripts, learning/table
                             # eval, runner, eval_report.json
```

## Configuration rules

- **No hardcoded URLs or credentials anywhere in code.** Everything comes from env vars / `.env`
  through `virtual_ca.config` (pydantic-settings). `.env.example` is the canonical list of
  variable names and safe placeholder defaults. **No `DOCLING_*` variables** — Docling is not
  called.
- `.env` is git-ignored and holds the configured gateway key (`EMBEDDING_API_KEY`). Never print,
  log, echo, or commit the key.
- Normalize duplicate slashes in configured URLs in the config layer.
- `EMBEDDING_API_KEY` is sent as `Authorization: Bearer <key>` to **both** embeddings and LLM.
  `LLM_API_KEY` (optional) overrides it for LLM calls when non-empty.
- Embeddings: `EMBEDDING_API_URL=https://your-gateway.example/v1/embeddings`, model
  `local-embeddings` (Qwen3 Embedding 4B), 2,560 dims validated per response. Query embedding uses Qwen3
  instruction-aware format (`Instruct: <EMBEDDING_QUERY_INSTRUCTION>\nQuery: <query>`); documents
  embed `context_header + title + statute_code + markdown_content` without instruction
  (contextual retrieval header; deterministic template fallback when LLM off).
- LLM: `LLM_BASE_URL=https://your-gateway.example/v1`, model `local-llm`, OpenAI-compatible
  `/chat/completions`. Responses include `content` and `reasoning_content` - never store or return
  reasoning traces as memory/answer; handle empty `content` (token budget). Use structured/JSON
  output + Pydantic validation; cache LLM calls by SHA-256 of `(model, prompt_version, request)`.
  `LLM_MAX_CALLS_PER_DOC=1500` learning budget; `LLM_CONTEXT_WINDOW_TOKENS=262144` (default model
  context; sizes `max_tokens` for thinking-budget presets); `LEARN_LLM_MODE=auto`; STM config
  `STM_MAX_TURNS=8`, `STM_SUMMARY_TRIGGER=12`, `STM_DB_PATH=./.local_kb/sessions.db`,
  `STM_TTL_HOURS=72`.
- Storage is always all-local embedded under `LOCAL_KB_DIR` (Chroma `chroma/`, `graph.json`,
  `fts.db`, `sessions.db`). There are **no** `STORAGE_BACKEND`, `DATABASE_URL`, or `POSTGRES_*`
  settings; stale values for those removed variables are ignored (`extra="ignore"`).
- Web UI: `WEB_HOST=127.0.0.1`, `WEB_PORT=8000`, `WEB_ALLOW_THINKING=false`; `--host`, `--port`,
  `--open`, `--allow-thinking`, `--allow-remote` CLI flags override defaults. Non-loopback binds
  require `--allow-remote` (no authentication). No external CDN/font/script URLs; the frontend is
  served only from bundled static files. Thinking-budget presets are constants
  `THINKING_BUDGET_PRESETS=(65536, 98304, 131072, 196608, 262144)` with default `65536`
  (`DEFAULT_THINKING_BUDGET_TOKENS`); all presets are validated by `ChatRequest` and mapped to
  the gateway `reasoning_budget_tokens` field.
- MCP server: `MCP_HOST=127.0.0.1`, `MCP_PORT=8001`, optional comma-separated
  `MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS` for non-loopback binds; `--host`, `--port`,
  `--allow-remote` override defaults. Non-loopback binds require `--allow-remote` (no
  authentication). MCP dependencies live only in the optional `[mcp]` extra (`mcp>=2.3,<3`);
  `virtual_ca/mcp/__init__.py` is stdlib-only and `virtual-ca mcp` imports the runner lazily.
  Fixed MCP constants: `/mcp` path, 262,144-byte body limit, 1,600-char tool block cap; no
  thinking/reasoning is ever exposed over MCP.

## Design invariants (from ARCHITECTURE.md v3.2 — do not violate)

- **Offline document side:** no Docling HTTP calls, no async task polling, no multipart PDF upload.
  Accept offline post-Docling bundles: raw `DoclingDocument` JSON, docling-serve-style wrapped
  result (`document.json_content`/`md_content`), and Markdown-only fallback; optional
  `metadata.json`; ignore images/artifacts. Fingerprint source bytes with SHA-256 for dedup.
- **Two-part agent:** `learning/` writes long-term memory; `serving/` reads it. No cross-layer
  imports from `storage/` into learning/serving logic; both depend only on Protocols
  (`VectorStore`, `GraphStore`, `FTSStore`, plus registry/ledger/`SessionStore`).
- **Deterministic-first, LLM-validated:** deterministic parsers own structure/facts. Every LLM
  proposal must pass Pydantic schema validation, label/edge-type whitelist, UID resolution against
  the registry, evidence-quote verification (quote must exist in the referenced source block), and
  numeric check for table facts before commit. Rejected proposals are logged. LLM never invents
  arbitrary UIDs/citations.
- **Prompt budget (6 prompts total):**
  - Learning: `table_classifier_v1` (batched ≤ 10 tables/call, first 2–3 rows + heading only),
    `table_facts_v1` (rate/slab/compliance/form tables), `section_enricher_v1` (**one unified
    structured call per Section**: contextual header + applicability + concepts + implicit links +
    summary + evidence). **No `faq` / `concept_note` generation**; no separate
    context-header/applicability/concept/linker prompts. `structure_repair_v1` deferred until
    golden eval requires it. Budget: `LLM_MAX_CALLS_PER_DOC=1500`
    (`effective = max(cap, sections + tables + 50)`); hard stop + resumable ledger; cached.
  - Serving: `serving_agent_system_v1` (handles reference resolution + planning + tool choice +
    grounded answer in one reasoning call; tool continuation up to `SERVING_MAX_TOOL_CALLS=4`),
    `session_updater_v1` (single post-turn call: profile slot deltas + rolling summary),
    `answer_repair_v1` (**only** after a hard deterministic verifier failure, once). No separate
    `query_planner_v1`, `reference_resolver_v1`, `slot_extractor_v1` prompts. Hot path = 1–2 LLM
    calls; citation extraction and verification are pure Python.
- **UID scheme:** deterministic `{STATUTE}:{TYPE}:{NORMALIZED_ID}`
  (e.g. `ITA_2025:SEC:80C`, `ITA_2025:SUB:2-1`, `ITA_2025:PROV:123-2`, `ITR_2026:RULE:5`,
  `ITA_2025:FORM:3CD`, `ITA_2025:CH:III`, `ITA_2025:SCH:XV`, `ITA_2025:MEM:SEC-2-summary`;
  global concepts `CONCEPT:<slug>`). Statute codes: `ITA_2025`, `ITR_2026`, `ITA_1961`, `ITR_1962`
  (CLI `--statute` override). All vertex/edge upserts idempotent; re-learning unchanged bundle is
  a no-op (cache document hash + model/prompt versions + LLM cache). Shared global `CONCEPT:<slug>`
  nodes preserve existing properties/provenance across documents (aliases union-merged) and are
  retained by `delete_by_doc` while another document still references them.
- **All-local embedded LTM (sole backend):** Chroma `PersistentClient(path=LOCAL_KB_DIR/"chroma")`
  / `EphemeralClient()` in tests; always pass precomputed 2,560-dim embeddings (never Chroma
  default EF). NetworkX `MultiDiGraph` persisted atomically to `LOCAL_KB_DIR/"graph.json"` via
  `nx.node_link_data` / `nx.node_link_graph` (pass `edges="edges"` explicitly; NetworkX 3.4+ uses
  `edges`, not `links`). SQLite `FTS5` in `LOCAL_KB_DIR/"fts.db"` for BM25 + canonical chunks +
  registry/ledger/LLM cache tables; STM in `LOCAL_KB_DIR/"sessions.db"` via `SessionStore`.
  No Postgres/AGE/pgvector, Docker assets, database server, or serving daemon; everything runs
  in-process in the CLI/library. The storage Protocols stay the only storage boundary, but no
  external-database adapter is part of the design.
- **Graph schema:** vertices `Statute`, `Chapter`, `Section`, `SubSection` (`kind` ∈ `sub_section |
  proviso | explanation | clause`), `Rule`, `Form`, `CircularOrNotification`, `Schedule`,
  `Concept`, `MemoryNote` (`kind` ∈ `summary | mapping_explanation | table_fact`); edges `ENACTS`,
  `CONTAINS`, `MAPS_FROM`, `IMPLEMENTED_BY`, `PRESCRIBES`, `CROSS_REFERENCES`, `AMENDED_BY` +
  `APPLIES_TO`, `SUMMARIZES`, `TAGGED_WITH`, `RELATES_TO`. Provenance attrs: `stub`,
  `has_full_text`, `method` (`deterministic`|`llm`), `confidence`, `learn_run_id`, `model`,
  `prompt_version`, `evidence`, `source_doc_id`, `source_page`.
- **Mappings:** `MAPS_FROM` direction is **new → old** (`ITA_2025` → `ITA_1961`);
  `mapping_type` ∈ `direct | split | merged | new | omitted`; clause-level old refs
  (`10(10D)`) normalize to base section with `raw_reference`. Only `comparative_mapping_table`
  (column roles from `table_classifier_v1` / deterministic schema) feeds `MAPS_FROM`; body tables
  are chunk context / `table_fact` notes; degraded/rotated tables excluded & flagged.
- **Smart loading & segmentation:** reading order from `body.children`; labels advisory (`code` is
  prose; `section_header` unreliable); strip embedded running headers/footers; grids from
  `table_cells` offsets/spans; `last_known_headers` + cross-page blank-cell carry-over; run-in
  section splitter using monotonic section numbers + title-before-number pattern; provisos and
  explanations split into child `SubSection` units (`kind`); cleaned Markdown built from JSON.
- **Small-to-Big hydration:** child units (sub-section/proviso/explanation/clause) are indexed for
  precision, but when a child is retrieved or fetched via `get_chunk`, **auto-hydrate parent
  Section/SubSection + sibling provisos/explanations** (deduped, budget-capped) before context
  reaches the Serving Agent. Never hand a naked proviso to the agent.
- **Long-term memory:** unified retrieval units in `statutory_chunks` (`uid` PK, `entity_type` ∈
  `section | subsection | proviso | explanation | rule | form | circular | notification |
  schedule | table_fact | memory_note`; `metadata` JSON with `context_header`, `parent_uid`,
  `hierarchy_path`, `has_full_text`, mapping info, `source_uids`, `memory_kind`, applicability
  JSON + boolean flags, method/confidence). `MemoryNote` kinds: `summary`, `mapping_explanation`,
  `table_fact` (no `concept_note`/`faq` chunks). Embedding text =
  `context_header + title + statute_code + markdown_content`.
- **Recall-safe filtering:** hard vector/FTS pre-filters ONLY on deterministic metadata
  (`statute_code`, `entity_type`, `doc_id`). Applicability (`regime`, `taxpayer_categories`,
  `assessment_year`) is stored as boolean flags (`applies_individual`, `applies_huf`,
  `applies_firm`, `applies_llp`, `applies_company`, `applies_trust`, `applies_aop_boi`,
  `applies_non_resident`, `applies_unspecified`, `applies_old_regime`, `applies_new_regime`,
  `applies_regime_both`) and applied as a **post-retrieval soft boost** in RRF/authority reranking
  — never a hard LLM-derived filter.
- **Serving:** deterministic prep (citation extraction + baseline retrieval seed + STM prompt) →
  `serving_agent_system_v1` with tools `resolve_mapping`, `get_section_neighborhood`,
  `hybrid_search`, `get_chunk` (1–2 calls typical, ≤ 4 tool continuations) → RRF (k=60) + soft
  applicability boost + 1-hop expansion + small-to-big hydration + authority order **Current Act
  (2025/2026) → Mapped Prior Act (1961/1962) → Rules → Forms → Circulars/Notifications →
  Schedules/Remarks → Memory notes**; provenance on every block. `query` = context blocks only;
  `ask`/`chat` = grounded answer + `[uid]` citations.
- **Deterministic self-verification gate (no LLM):** (1) every `[uid]` must exist in
  retrieved/hydrated/1-hop-expanded context blocks; (2) plain-text statutory mentions must be in
  the union of context-block UIDs, 1-hop graph neighbors (including stubs), or identifiers/numbers
  appearing verbatim in retrieved context text — else hard fail; (3) `MAPS_FROM` split/merged/
  omitted mapping status must be stated when discussed — else hard fail; (4) reliance on stub
  (`has_full_text=false`) must be disclosed as full text not loaded — else hard fail; (5) legal
  claims need ≥ 1 citation else refuse; (6) no `reasoning_content` leakage. Hard failure ⇒
  `answer_repair_v1` once; still failing ⇒ best effort + warnings + `VerificationReport`.
- **STM layers:** Taxpayer Profile slots (`assessee_type`, `tax_regime`, `assessment_year`,
  `residential_status`, `extras` + provenance/evidence/history), Active Legal Context
  (`active_uids`, `active_section`, `active_mapping`, `last_provisos`, `recent_topic`),
  Conversation Buffer (`STM_MAX_TURNS=8`) + rolling summary (`STM_SUMMARY_TRIGGER=12`, produced by
  the same post-turn `session_updater_v1`). Session isolation, TTL, `--reset-session`.
- **KB export/import:** `export-kb` / `import-kb` and `VirtualCA.export_kb` / `.import_kb`
  snapshot/restore the exact embedded stack (`chroma/`, `graph.json`, `fts.db`, optional
  `sessions.db`) plus `kb_meta.json`. Close any process using the KB before transfer; exports must
  go outside `LOCAL_KB_DIR` to an empty/absent destination; imports require `force` for non-empty
  targets, validate versions (including **exact `chromadb` version**)/dimensions/counts/integrity,
  and swap atomically with rollback. Registry SHA-256/signatures, LLM cache and stored vectors
  travel unchanged (no re-embedding; unchanged learn skips; forced re-learn uses cache, 0 LLM
  calls). Sessions are excluded by default for privacy; packages without sessions never overwrite
  an external `STM_DB_PATH`. Exports contain learned content + cached responses — treat as
  sensitive.
- **Stub awareness:** un-ingested targets (`ITA_1961`, `ITR_2026`, forms/rules) are stub nodes
  (`stub=true`, `has_full_text=false`); all tools/metadata expose `has_full_text`; agent must
  state *"Mapped from 1961 Act Section X (full 1961 statutory text not yet loaded in KB)"* rather
  than filling prior-law content from pretraining.
- **Streaming + local web UI (additive, no new prompts or stages):** `ask()` behavior is
  unchanged; `ask_stream()` yields typed `AgentEvent`s and shares the same `_run_ask` core.
  Streamed answer deltas are a live draft only: deterministic verification runs after drafting,
  `answer_reset` precedes any replaced answer, and `done` is authoritative. Model
  `reasoning_content` ("thinking") is an opt-in ephemeral diagnostic channel gated by the server
  flag **and** request toggle; it never enters `Answer`, `done`, trace, citations, STM/session
  state, logs, errors, capabilities, or KB exports, and the UI renders it as plain text only.
  Completed-response Copy/Download actions and thinking-block copy icons are client-side only
  (raw Markdown answer, Query retrieval digest, or raw reasoning text); they stay hidden until a
  turn is finalized (thinking icons disable until text arrives) and never persist reasoning or
  add server endpoints.
  `/` and `/static/*` are served with `Cache-Control: no-cache` (ETag revalidation, so UI
  updates are never masked by heuristically cached assets); `/api/*` stays `no-store`. The page
  loads `/static/app.js?v=...` and `/static/styles.css?v=...` cache-busted URLs so even an old
  pre-header cached asset is bypassed on a normal reload after this change.
  `virtual-ca ui` binds loopback by default (non-loopback requires `--allow-remote`); no CORS;
  mutating `/api/` requests with a mismatched `Origin` are rejected (`403`); strict CSP with no
  inline scripts/styles/event handlers; all model/document text is rendered as escaped DOM text
  nodes; thinking budgets cap only model reasoning (`reasoning_budget_tokens`) with
  context-window-safe `max_tokens`; `Answer.trace.usage` aggregates tokens across answer,
  repair and session-updater calls without reasoning text; v1 is Serving-only (chat/query,
  stats, sessions, toggles, text size, model/token readouts, thinking budgets) -
  learning/export/import/review mutations remain CLI-only.
- **Delivery scope:** deterministic core + validated Learning Agent + Serving Agent/STM deliver
  `learn --llm auto` + `chat` end-to-end on `ITA_2025`, plus optional all-local transports:
  browser UI (`virtual-ca ui`) with streaming/thinking/trace toggles and MCP Streamable HTTP
  server (`virtual-ca mcp`). `structure_repair_v1` is deferred until local golden eval reaches
  **Hit@8 ≥ 0.90**. Storage stays all-local embedded (no Postgres/AGE/pgvector).
- **MCP server (optional `[mcp]` extra, ARCHITECTURE §5.5):** additive stateless JSON Streamable
  HTTP transport at `/mcp` (default `127.0.0.1:8001`) over the same `VirtualCA`, retrieval,
  verification and STM; single process, one serving transport per `LOCAL_KB_DIR` (`ui` and `mcp`
  must not run simultaneously against the same KB). Serving-only/read-only KB scope: exactly 10
  tools (`ask`, `query_context`, `hybrid_search`, `get_chunk`, `get_section_neighborhood`,
  `resolve_mapping`, `create_session`, `get_session`, `reset_session`, `get_stats`), 8 resources
  (5 static + `packs/{pack_id}`, `sessions/{session_id}`, `chunks/{uid}` templates), 3 static
  client prompt templates; no learn/pack/review/export/import or other KB writes. `ask` is the
  only tool calling the internal LLM (exact LLM-disabled `ToolError`, optional
  `thinking_budget_tokens` preset cap forwarded as `reasoning_budget_tokens`); model
  `reasoning_content`/thinking diagnostics are **never** exposed over MCP. Per-session asyncio
  turn locks reject concurrent `ask`/`reset_session` with `session is already processing a turn`;
  domain sessions stay in STM SQLite keyed by explicit `session_id`. Tool args are strict
  (`extra="forbid"`), tool blocks cap `content` at 1,600 chars with `content_truncated` and carry
  provenance + pack fields, full hydrated text only via `virtualca://chunks/{uid}`. No new
  internal prompts or pipeline stages (internal inventory stays 6; MCP prompt templates never
  call the gateway). Loopback by default; non-loopback requires `--allow-remote` (no auth); SDK
  DNS-rebinding allowlist (`MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS` optional for remote binds;
  wildcard remote bind without allowlist disables the SDK check with a warning); no CORS; 256
  KiB body limit (`413`); strict response headers; generic JSON-RPC-shaped `500`; no secrets,
  `source_path`, hashes or reasoning in responses/capabilities/errors. Missing `[mcp]` extra
  prints an install hint and leaves base/`[web]` installs working.
- **Information Packs (mandatory/developmental, ARCHITECTURE §3.5):** separate deterministic
  generic path (`virtual-ca pack ...`, `VirtualCA.*_pack`, `PackAgent`). Identity/replacement is
  scoped by `pack_id` with no effective dates; same fingerprint is a no-op and a different
  fingerprint replaces the whole pack. Packs never mutate statutory nodes and never create
  statutory stubs; mandatory packs require ≥1 existing statutory anchor, developmental packs warn
  if none. `SUPPLEMENTS` edges anchor `InfoUnit`/fact units to statutory nodes; retrieval chunks
  use `entity_type="info_unit"` with null `statute_code` and metadata `track`, `pack_id`,
  `revision`, `issuer`, `pack_title`, `unit_kind`, `fact_key`, `fact_value`, `fact_unit`,
  `anchors`. Authority order inserts `mandatory` then `developmental` after `schedules` and
  before `memory`. Verifier requires cited supplemental blocks to carry track + `pack_id`
  (`unattributed_supplement`). `pack remove`/`pack reset` delete pack artifacts only, prune stale
  pack UIDs from session working memory, and a full reset sweeps orphan pack graph/chunk/vector
  entries back to exact statutory baseline counts. `SCHEMA_VERSION=2`; KB export/import includes
  `info_packs`. v1 packs use no LLM prompt (inventory remains 6).

## Code conventions

- Python 3.10 syntax (`X | None`, built-in generics); `from __future__ import annotations`.
- Full type hints; mypy runs in `strict` mode over `src/`. Keep third-party untyped imports in
  `[[tool.mypy.overrides]]`.
- Async HTTP via `httpx.AsyncClient`; no blocking network calls in async paths.
- Pydantic v2 models for config, LLM I/O schemas, and data contracts; storage adapters speak the
  Pydantic contract models (converting to/from backend formats internally); protocols are typed
  with Pydantic models rather than untyped dicts.
- Library code logs via `logging`; no `print` except CLI output.
- Ruff rules include `E,F,W,I,N,B,UP,C4,SIM,ASYNC,RUF,PT`; line length 100; format on save.
- Keep modules small and aligned with the layout above; avoid cross-layer imports.

## Testing conventions

- Unit tests are fully offline and fast: `chromadb.EphemeralClient()`, in-memory NetworkX,
  SQLite `:memory:`, `httpx.MockTransport` for embedding + LLM clients, fake embedder/LLM, temp dirs.
- Storage contract suites live in `tests/contracts/` (backend-agnostic mixins) with concrete local
  adapter subclasses under `tests/unit/storage/`; every adapter must pass the same mixins.
  Contract conventions: search `score` is higher-is-better (vector = cosine
  similarity, FTS = negated BM25); `HardFilters` accepts only `statute_code`/`entity_type`/
  `doc_id`; edge identity = `(source, target, edge_type, resolved_key)` where an explicit `key`
  discriminates parallel edges and the default key (the edge type) replaces on re-upsert;
  Chroma `EphemeralClient` instances share one in-process system, so each test store needs a
  unique collection name; never pass `None`-valued metadata keys to Chroma (scalar-only).
- LLM tests must cover: JSON mode, `reasoning_content` + empty content handling, retry/backoff,
  prompt cache hits, tool-call parsing/validation, table-classifier batching (≤ 10), learning
  budget cap, proposal validator rejections (bad schema, disallowed label, unknown UID, missing/
  false evidence quote, mismatched numeric fact), and grounded answer citation enforcement.
- Serving tests must cover: deterministic verifier (strict `[uid]`, union-based plain-text mention
  check including verbatim context text & 1-hop stub nodes, mapping flags, stub disclosure,
  refusal), repair only on hard failure, Small-to-Big hydration (proviso hit returns parent +
  siblings), soft applicability boost with hard filters only on deterministic keys, STM slot
  extraction/override/evidence, working-memory "second proviso" resolution, rolling summary via
  `session_updater_v1`, session isolation/TTL, and hot-path LLM call count ≤ 2 on scripted turns.
- Web UI/streaming tests must cover: SSE deltas/reasoning separation/fragmented tool args/
  malformed frames/pre-stream retry/mid-stream failure/empty-content reset/cache parity/non-SSE
  fallback; `ask_stream` event order/parity/thinking-gate/ephemeral isolation/cancellation;
  LLM `reasoning_budget_tokens` payload/max_tokens clamping/cache keys; agent budget forwarding
  (answer + repair, updater excluded), budget validation, `trace.usage`/`trace.model` totals;
  FastAPI capabilities (model/budget presets/context window), stats, session CRUD, query SSE,
  ask SSE with/without thinking, `stream=False` thinking-once, budget default/override/validation,
  validation limits, Origin guard, session busy `409`, generic `500`, static assets + CSP/no-inline,
  5-level text-size + budget-preset markup; CLI `ui` parser/gates/lazy-extra hint and runner
  loopback/browser-open/bind-error paths. Frontend has no Node test toolchain; verify with
  static audit + `node --check` on a temp `.mjs` copy + manual browser smoke.
- MCP tests must cover: SDK client round-trip (`initialize`, tool annotations + strict schemas,
  resources/templates/prompts, all 10 tools incl. `ask` with/without session, session CRUD/locks,
  LLM-disabled exact error, content cap/`content_truncated`/full chunk resource, sanitized pack
  documents, no reasoning); transport security (loopback allowlist, `--allow-remote` gate +
  warning, extra allowlists, wildcard warning, 421 Host/403 Origin/413 body/security headers/
  stateless JSON), guard middleware generic 500, CLI `mcp` parser/gates/lazy hint, runner banner/
  bind failure/shutdown, read-only facade helpers. Use loopback `Host` headers (SDK DNS-rebinding
  protection rejects test hosts without port).
- Mark external-service tests `@pytest.mark.integration`; live gateway calls also
  `@pytest.mark.live`.
- Required coverage areas: bundle loader variants, table classification/multi-page stitching,
  section splitting, proviso/explanation segmentation, cross-reference extraction, mapping-type
  derivation, RRF scoring + soft boost, idempotent upserts, authority ordering/provenance, memory
  notes (`summary`/`mapping_explanation`/`table_fact`) + concept tagging, golden eval (Hit@8 ≥
  0.90 release gate), reference-bundle regression (910 pages, 303 tables, 29 mapping
  tables, 43 degraded, 536/536 sections or reported misses).
- Do not bake real API keys into tests; read from env and skip live tests when absent.

## Data handling

- Offline post-Docling bundles for local runs: `data/examples/` is git-ignored
  (`income-tax-bare-2025-india/{act,rules,proprietary}` holds local runtime JSONs +
  `metadata.json`; `proprietary` is the normalized reference bundle). Only tracked layout notes
  `act/README.md` + `rules/README.md` and `proprietary/.gitkeep` are committed; raw processed
  data is skipped due to size (tens of MB) and redistribution constraints, with a strictly
  non-commercial case-by-case offer documented in the root `README.md` and linked from the
  bundle READMEs. Bulky local `.zip` archives,
  original PDFs, and the one-off sanitizer live under the git-ignored `.archive/`. Never commit
  large bundles/artifacts.
- Synthetic Docling JSON fixtures: `tests/fixtures/` (tracked).
- Local runtime artifacts: `.local_kb/` (git-ignored; embedded Chroma dir, `graph.json`,
  `fts.db` incl. chunks/registry/ledger/LLM cache, `sessions.db`). No external DB or Docker
  volumes are used.

## Reference dataset notes — `data/examples/income-tax-bare-2025-india/proprietary/`

Docling pre-processed output bundle for the Income-tax Act, 2025 (original 253.9 MB total,
git-ignored). Current runtime files are only `bundle.json` (13.3 MB) + `metadata.json`; the
original `.zip` and one-off `sanitize_bundle.py` live under
`.archive/income-tax-act-2025-india/`. The notes below describe the original full bundle.

- Files originally: `Income-Tax-Act-2025.json` (17.3 MB, raw **DoclingDocument v1.12.0**, 910 pages, 4,328
  texts, 303 tables, 10 pictures, 42 groups), `.md` (2.78 MB, 10,304 lines), `.html`, `.doctags`,
  `.dclx` (zip: `document.xml` + assets), `artifacts/` (910 page PNGs + 10 images).
  No original PDF present. `origin.filename = "Income-Tax-Act-2025.pdf"`.
- **Statute code:** `ITA_2025`; `effective_from = 2026-04-01`.
- **Offline import:** loader accepts raw `DoclingDocument` OR wrapped `document.json_content`;
  compute document SHA-256 from bundle/source bytes; physical `prov.page_no` is 1-based PDF page.
- **Tables (303):**
  - PDF pp. 12–40 (tables 1–29, after cover table 0): clean 4-column **section mapping**
    (`Section No. | Chapter/title | Page No. | Parallel Section(s) of Income-tax Act, 1961`),
    covering 2025 sections 1–536 → 1961 sections. Header banner+header rows repeat on every page.
    Row types: chapter bands (`[1-3]` + `CHAPTER I-...`), sub-heading bands (`[123-137]` / `A. ...` /
    `1. Registration` — NOT chapters/sections), section rows (incl. `123 [Read with Schedule XV]`),
    continuation rows with blank leading cells + extra 1961 sections (rowspans and page carry-over:
    table 29 starts with orphan continuation rows for section 532 from table 28 → forward-fill state
    across tables/pages is mandatory). Old-section cells may contain multiple space/comma/"and"/range
    refs (`9 9A`, `10(10A)`, `166 167`, `11, 12 12A and 139`, `115TD to 115TF`). Known extraction
    glitches to repair in normalization: merged `13 14`, bracket wrap `45 [Read with Schedule` +
    `XIII] 46`, `55 [Read with Schedule` + `XIV]`, trailing-dot section numbers (`1.`).
  - PDF pp. 41–83 (tables 30–72, then t73 starts p89): **Schedule mapping tables are printed
    rotated 90°** and Docling did NOT deskew; extraction is garbled (3–11 columns, scrambled word
    order, mixed cells; confirmed against page images, e.g. p. 42). Exclude from section
    `MAPS_FROM` parsing via header/shape classifier; flag `quality: degraded`; optional LLM
    classification but never invent mappings. Schedule mapping isn't required for graph edges.
  - PDF pp. 89–905 (tables 73–302): 230 body/schedule tables (rule/form tables, rates, lists);
    keep schema-agnostic (attach rendered table Markdown to enclosing section/schedule chunk) —
    only tables matching the known mapping schema produce `MAPS_FROM` edges.
- **Text/segmentation findings:**
  - Section headings are **run-in**, not `section_header` labels: body blocks contain title before
    number, e.g. `"Short title, extent and commencement. 1. (1) This Act..."`, `"Definitions. 2. ..."`,
    `"Deductions to be made in computing total income. 122. (1) ..."`. Only 189 `section_header`
    items exist (mostly cover/TOC/chapter/`Table`). Section 2 spans PDF pp. 84–111; section 3 starts
    mid-block on p. 111. A deterministic section splitter keyed on monotonic section numbers
    (1..536) + title-before-number pattern is needed (simple `N. (1)` regex only finds ~321).
  - 490 prose blocks are mislabeled `code` (rendered as ``` fences in MD); treat both `text` and
    `code` labels as prose and build cleaned chunk Markdown from JSON, not the raw `.md`.
  - Running headers/footers leak into body blocks (committee imprint ×825, `[Sec a-b]` ×597,
    `CH. ...` ×302, `Income-tax Act, 2025 [Sec ...]` ×219, standalone page numbers). Strip via
    regex in addition to ignoring `page_header`/`page_footer` labels.
  - Footnotes are mostly `list_item`/`text` items like `"15 Rule 163, Income Tax Rules, 2026."` and
    `"16 Substituted by the Finance Act, 2026, w.e.f. 1-4-2026..."` → feed `IMPLEMENTED_BY`,
    `PRESCRIBES`, `AMENDED_BY` extraction.
  - Minor encoding: 3 U+FFFD chars in MD (formula fractions); prose itself is clean UTF-8.
  - Use `body.children` refs for reading order (not raw array order); resolve `#/texts/N`,
    `#/tables/N`, `#/groups/N`; strip `![Image](artifacts/...)` refs.
- **Schedules:** 16 `SCHEDULE` headings in body (from `SCHEDULE I [See section 9(12)]` etc.);
  chunk/attach as statutory units (`entity_type=schedule`, optional `Schedule` vertex).

## Progress log

- **2026-12-17 — Project bootstrap**
  - Created Hatchling `pyproject.toml` (deps: chromadb, httpx, networkx, pydantic,
    pydantic-settings; extras `dev`, later `postgres` removed; ruff/mypy/pytest/coverage config;
    console script `virtual-ca = virtual_ca.cli:main`).
  - Added `.env.example`, `.gitignore`, `.editorconfig`, `.python-version`,
    `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `README.md`, `AGENTS.md`.
  - Scaffolded `src/virtual_ca/` package with subpackages, `py.typed`, minimal CLI stub, bootstrap
    smoke test, `tests/{unit,integration,fixtures}`, `data/examples/`, `scripts/`.
  - Synced local `.env` (git-ignored) with `.env.example` keys while preserving
    `EMBEDDING_API_KEY`; installed `.venv` editable with dev extras. Tooling verified green:
    `ruff check .`, `ruff format --check .`, `mypy`, `pytest` (3 smoke tests),
    `virtual-ca --version` → `virtual-ca 0.1.0`.
  - Inspected `data/examples/income-tax-act-2025-india/` bundle; recorded **Reference dataset
    notes** above.
- **2026-12-17 — Architecture v2 (offline Learning + Serving)**
  - Rewrote `ARCHITECTURE.md` to v2: offline post-Docling bundle contract (raw DoclingDocument /
    wrapped result / Markdown fallback / optional `metadata.json`), smart loader & table
    classification, deterministic-first + LLM-validated **Learning Agent** with long-term memory
    (`Concept`, `MemoryNote`, `SUMMARIZES`/`TAGGED_WITH`/`RELATES_TO`), **Serving Agent** with
    hybrid retrieval + grounded `ask`, unified `statutory_chunks` table for chunks + memory notes,
    documents table without Docling task id, LLM gateway contract.
  - Removed all `DOCLING_*` configuration and Docling Serve references; added `DOCUMENTS_DIR` and
    `LLM_*` variables (`LLM_BASE_URL`, `LLM_MODEL=qwen3.8-flash-next`, `LLM_API_KEY` fallback to
    `EMBEDDING_API_KEY`, timeouts/retries/cache/concurrency/min-confidence, `CONTEXT_MAX_CHARS`,
    `SERVING_MAX_TOOL_CALLS`); synced local `.env`.
  - Live-probed the configured gateway LLM: `qwen3.8-flash-next` chat completion + JSON mode work;
    model metadata reports 262,144 context, 32,768 max output, function calling/reasoning/
    structured output; response carries `reasoning_content` alongside `content`.
  - Renamed package placeholders `ingestion/` → `learning/`, `retrieval/` → `serving/`; added
    `documents/`; updated `README.md`, `data/examples/README.md`, `AGENTS.md`.
- **2026-12-17 — Proposal v3 → v3.1 review fixes adopted; renamed to `PROPOSAL.md`**
  - Added proposal v3 (now `PROPOSAL.md`, renamed from `PRAPOSAL.md`): two-stage offline loader +
    LLM table/format taxonomy, contextual retrieval headers, applicability metadata + `APPLIES_TO`,
    hierarchical legal chunking, STM (taxpayer profile slots, working memory, conversation buffer
    + rolling summary), agentic Serving loop with `resolve_mapping` /
    `get_section_neighborhood` / `hybrid_search` tools + verification, testing/eval, cost/privacy,
    risks, walkthroughs.
  - Accepted six engineering review fixes folded into `ARCHITECTURE.md` v3.1:
    1. Collapsed learning prompts to 3 (`table_classifier_v1`, `table_facts_v1`, unified
       `section_enricher_v1`); dropped `faq`/`concept_note` generation; deferred
       `structure_repair_v1`; `LLM_MAX_CALLS_PER_DOC=1500` (scales with sections+tables).
    2. Hard filters only on deterministic metadata (`statute_code`, `entity_type`, `doc_id`);
       applicability stored as boolean flags and applied as post-RRF soft boost.
    3. Serving hot path 1–2 LLM calls: deleted planner/resolver prompts; reference resolution +
       tool choice inside `serving_agent_system_v1`; deterministic verification in Python;
       `answer_repair_v1` only on hard failure; single post-turn `session_updater_v1`.
    4. Small-to-Big hydration: child units indexed; parent section/sub-section + sibling
       provisos/explanations auto-hydrated before context reaches the agent.
    5. Verification union rule: strict `[uid]` check; plain-text mentions validated against union
       of context UIDs, 1-hop graph nodes (incl. stubs), and identifiers verbatim in context text.
    6. Stub awareness: `has_full_text=false` exposed by tools/context; missing prior-law text must
       be disclosed, never filled from pretraining.
  - Removed duplicate `entity_type` metadata key in proposal; added v3.1 env vars to `.env.example`
    and synced `.env` (`LLM_MAX_CALLS_PER_DOC=1500`, `LEARN_LLM_MODE=auto`, `STM_MAX_TURNS=8`,
    `STM_SUMMARY_TRIGGER=12`, `STM_DB_PATH=./.local_kb/sessions.db`, `STM_TTL_HOURS=72`).
  - Prompt inventory now **6 prompts total** (3 learning + serving agent + session updater +
    conditional repair). `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `PROPOSAL.md` reconciled.
- **2026-12-17 — Foundation (config, models, storage)**
  - `config.py`: pydantic-settings with all env vars; URL slash normalization; `SecretStr` for API
    keys; `LLM_API_KEY` falls back to `EMBEDDING_API_KEY`; cross-field checks (STM trigger ≥
    turns); path helpers.
  - `models.py`: controlled vocabularies + `SourceDocument`/`SourceBlock`/`TableData`/
    `TableManifest`, `Chunk`/`ChunkMetadata` (12 applicability boolean flags synced from
    `Applicability`), `MemoryNote` (+ `to_chunk()`), graph `GraphNode`/`GraphEdge` (resolved-key
    identity)/`GraphSubgraph`, `HardFilters` (deterministic keys only), `ContextBlock`/
    `QueryRequest`/`QueryResult`/`Citation`/`VerificationReport`/`Answer`, STM (`ProfileSlot`+
    history, `TaxpayerProfile`, `ActiveLegalContext`, `ConversationTurn`, `SessionState` with TTL),
    registry/ledger (`DocumentRecord`, `LearningRun`, `LearningItem`, `ReviewItem`, `LLMCacheEntry`).
  - `storage/protocols.py`: `VectorStore`, `GraphStore` (1–2 hop neighbors, edge identity
    `(source,target,type,key)` with default key = edge type), `FTSStore`, `DocumentRegistry`
    (SHA-256 dedup), `LearningLedger` (runs/items/review queue), `LLMCache`, `SessionStore`
    (TTL-aware load + prune); all scores higher-is-better.
  - Local adapters: `chroma.py` (cosine, precomputed 2,560-dim vectors, scalar metadata + hard
    filters, `close()`), `networkx.py` (atomic `graph.json` via temp file + `os.replace`,
    `edges="edges"` node-link format, `GraphPersistenceError`), `sqlite_db.py` (shared connection
    + WAL + idempotent schema), `fts.py` (FTS5 `unicode61 remove_diacritics 2`, operator-safe
    query sanitizer, BM25 negated to higher-is-better, canonical `chunks` table for hydration),
    `registry.py`/`ledger.py`/`llm_cache.py`/`sessions.py`; `factory.py` (`create_storage` /
    `create_local_storage`).
  - Tests: 132 green; backend-agnostic contract suites in `tests/contracts/` with local concrete
    subclasses; persistence tests (graph.json atomic layout, SQLite + Chroma reopen); config/
    models tests. `ruff check`, `ruff format --check`, `mypy` clean; coverage 95%.
- **2026-12-17 — Clients + Offline Smart Loader**
  - `clients/_http.py`: shared `post_json_with_retry` (retryable statuses {429,500,502,503,504},
    `Retry-After`-aware backoff with jitter, transport-error retries, bounded attempts) +
    `error_detail`/`backoff_delay` helpers.
  - `clients/embeddings.py`: `EmbeddingsClient` — batched (`EMBEDDING_BATCH_SIZE`), strict count +
    2,560-dim + numeric validation per response, Qwen3 query format
    (`Instruct: <instruction>\nQuery: <q>`), Bearer auth from `EMBEDDING_API_KEY`, owned/injected
    `httpx.AsyncClient` lifecycle, typed errors (`EmbeddingsHTTPStatusError` /
    `EmbeddingsTransportError` / `EmbeddingsResponseError`).
  - `clients/llm.py`: `LLMClient` — chat with JSON mode / JSON schema (`response_format`),
    tool-call parsing into validated `ToolCall` models, `reasoning_content` kept strictly
    separate from `content`, empty-content budget retries raising `LLMEmptyContentError(reasoning=...)`
    on exhaustion, `LLM_CONCURRENCY` semaphore around network calls, temperature-0-only cache via
    `LLMCache` protocol (key = SHA-256 of canonical `{model, prompt_version, request}`), usage
    mapping incl. `prompt_tokens_details.cached_tokens`, `stats_calls/cache_hits/retries` +
    `reset_stats()`.
  - `documents/formats.py`: `detect_format` (raw Docling v1.x / wrapped / Markdown),
    `unwrap_docling` (bounded depth-5 recursive unwrap incl. JSON-string `json_content` +
    `md_content` extraction), `infer_metadata` (filename → origin.name → cover content, 4 statute
    patterns), `load_metadata_json` (unknown keys stored in `BundleMetadata.extra`).
  - `documents/furniture.py`: reference-bundle patterns (committee imprint lines, `[Sec ...]`,
    standalone `CH. ...`, `Income-tax Act, 2025 [Sec ...]` running titles), leading/trailing
    standalone page-number lines, page-number-only detection, Markdown image-ref stripping.
  - `documents/tables.py`: `build_grid` (prefers expanded `data.grid`; falls back to
    `data.table_cells` with span filling), `build_table_manifest` (shape, header rows via
    keyword/data-row heuristics, first 3 rows, column signature, caption/heading), deterministic
    `guess_classification` (mapping via caption/4-col shape, toc/rate/form keywords),
    `build_manifests(doc)` with nearest preceding text block as heading.
  - `documents/segmentation.py`: baseline run-in splitter — title-before-number regex with
    `(1)`-or-capital lookahead, line-lead number-first regex for TOC/Markdown headings, banned-word
    title rejection, no-title `N. (1)` fallback, greedy expected-sequence alignment, duplicate/
    out-of-sequence + missing-coverage warnings.
  - `documents/loader.py`: `SourceBundleLoader` — `body.children` reading order with group
    recursion, `seen` dedup by `self_ref`, picture refs silently ignored, `_is_table_item` by
    label or `data.grid`/`table_cells`, furniture strip + skip counters in
    `SourceDocument.warnings`, SHA-256 fingerprint → `doc_id = sha256[:16]`, page count, sibling
    `.md` / wrapped `md_content` attachment, Markdown fallback, directory dedup by SHA-256.
  - Fixtures: `docling_sections.json`, `docling_wrapped.json`, `markdown_only.md`,
    `metadata.json`.
  - Tests: 83 new (214 total, 2 live-skipped) — `MockTransport` client suites and documents
    suites; `tests/integration/test_live_clients.py` (`VIRTUAL_CA_LIVE=1` gate) and
    `tests/integration/test_reference_bundle.py` (skipped-if-absent reference-bundle
    regression); `scripts/probe_reference_bundle.py` local regression probe. `ruff check`,
    `ruff format --check`, `mypy` strict clean; coverage 93%.
- **2026-12-17 — Deterministic Learning Core**
  - `documents/normalize.py`: UID scheme + `parse_uid`/`make_uid`/`statute_uid`/`concept_uid`,
    citation normalization (strips `Section`/`Sec.`/`u/s`, dots/spaces/hyphens, keeps alpha
    suffixes), `section_key` ordering, `parse_old_section_cell` (comma/space/`and` refs,
    clause citations `10(10A)` → base + clause, same-base alpha-range expansion `115TD to 115TF`
    bounded at 30).
  - `documents/mapping_tables.py`: `parse_mapping_tables` row state machine — banner/header rows
    skipped without breaking cross-table forward-fill, chapter bands, sub-heading bands reset
    state, bracket wraps, merged `13 14` → two rows + warning, trailing-dot band numbers,
    blank-cell continuation accumulates old refs (orphan 532 across tables), mapping types
    (`direct`/`split`/`merged` via reverse old→new index/`new`), rotated/garbled tables flagged
    `degraded_unreadable`/`quality=degraded` and yield zero mappings.
  - `documents/segmentation.py` extended: `split_sub_units` (sub-section markers incl. `(1)(a)`
    sequences, `Provided (also|further) that`, `Explanation N.—`, clauses with container anchors;
    sentence-start prefix + capital/quote/paren lookahead guards reject references), `detect_chapters`/
    `detect_schedules` (line-anchored roman spans), `span_text` (positional extraction).
  - `learning/extractors.py`: `build_deterministic_graph` — Statute/Chapter/Section/SubSection/
    Schedule vertices with provenance, `ENACTS` (statute→chapter/schedule), `CONTAINS`
    (chapter→section, section→sub-unit, sub-unit→clause), `MAPS_FROM` new→old with 1961
    statute/section stubs, `CROSS_REFERENCES` (sections incl. hyphenated `80-IA` + cross-statute
    year suffix, `sub-section (n) [of section X]`, rules → `ITR_2026` stubs, `Form No.` → FORM
    stubs, `Schedule <roman>`; self-ref skip; 50-targets/section cap), footnote `IMPLEMENTED_BY`
    (Rule 163 → `ITR_2026:RULE` stub) and `AMENDED_BY` (Finance Act → `FA_<year>` statute stub
    with `w.e.f.` date normalization); edge identity dedup.
  - `learning/chunks.py`: `build_chunks` — section chunks (lead or full text, template context
    header, hierarchy path, mapping metadata, page ranges), child-unit chunks
    (subsection/proviso/explanation with `parent_uid`; clauses as subsection chunks), schedule
    chunks, bounded Markdown table attachments (`render_table_markdown`), uid dedup with warnings.
  - `learning/validator.py`: deterministic commit gate — UID format, node-label/edge-type
    whitelists, endpoint resolution, chunk parent links/entity types, evidence-quote verification
    against section/table-row/block registries (mapping evidence = exact `row N:` grid line).
  - `learning/committer.py` + `learning/agent.py`: `MemoryCommitter` (idempotent upserts, `force`
    = `delete_by_doc` reconcile), `LearningAgent.learn_document/learn_bundle` (registry SHA-256
    skip → manifests → mapping parse → expected-sequence segmentation → chapters/schedules →
    sub-units → graph → chunks → validation → commit → ledger; `--dry-run` commits nothing).
  - `cli.py`: `virtual-ca learn <bundle> [--statute CODE] [--llm off|auto|full] [--force] [--dry-run]`
    + `version`/`--version` (storage closed by `main`).
  - Fixtures: `docling_mapping_glitches.json`, `docling_hierarchy.json`; `scripts/learn_reference_bundle.py`
    local learn regression probe. Reference-bundle regression: 536/536 mapping rows, 566
    `MAPS_FROM` edges, 43/43 degraded rotated tables, 493/536 body anchors (misses reported),
    ~3,900 chunks/~3,800 nodes/~6,100 edges, **0 rejected proposals**.
  - Tests: 39 new (253 total); ruff/format/mypy strict clean; coverage 93%.
- **2026-12-17 — Architecture v3.2: all-local embedded storage only**
  - Confirmed LTM needs only the embedded stack: ChromaDB (`PersistentClient`, precomputed
    2,560-dim vectors), NetworkX `MultiDiGraph` → atomic `graph.json`, SQLite FTS5 + canonical
    chunks + registry/ledger/LLM cache (`fts.db`), SQLite STM (`sessions.db`) — all in-process
    under `LOCAL_KB_DIR`; no database server, Docker, or serving process.
  - `config.py`: removed `STORAGE_BACKEND`, `DATABASE_URL`, `POSTGRES_POOL_MIN_SIZE/MAX_SIZE`,
    `database_url_value`, and postgres/DSN cross-field validation. Legacy env vars are ignored
    by pydantic-settings (`extra="ignore"`).
  - `storage/factory.py`: `create_storage()` always builds the local stack; removed the
    postgres branch and `storage/postgres/`.
  - `pyproject.toml`: dropped `postgres` optional extra (`psycopg`, `pgvector`) and their mypy
    overrides; `.env.example` dropped storage backend/`DATABASE_URL`/`POSTGRES_*`; `.gitignore`
    dropped Docker volume entries.
  - Tests updated; docs bumped to **v3.2** (`ARCHITECTURE.md`, `PROPOSAL.md`, `README.md`, this
    file).
- **2026-12-17 — Learning Agent + LTM Commit**
  - `prompts/`: registry (`PromptTemplate` name/version/SHA-256 hash; `registry_version`),
    learning prompts `table_classifier_v1` (batch ≤10), `table_facts_v1`, `section_enricher_v1`;
    combined `learning_prompts_version()` stored as run `prompt_version`.
  - `learning/proposals.py`: strict Pydantic outputs + `applicability_from_proposal`,
    `slugify`/`concept_slug`.
  - `learning/validator.py`: `ProposalValidator` gates — taxonomy/confidence/legal direction,
    distinct valid in-range column roles, normalized evidence quotes, numeric grounding of table
    facts, Rule/Form identifier normalization + source grounding, deterministic UID resolution for
    implicit links, concept UID validation.
  - `documents/mapping_tables.py`: `_apply_column_roles` reorders grids into canonical
    `[new, title, page, old]` using validated LLM column roles before the row state machine.
  - `learning/enrichment.py`: `EnrichmentBudget` (non-cached calls only; `set_limit` exact
    effective budget; cache hits free), `LearningEnricher` stages with audit items/review queue:
    table classification batches, table facts with 40-row chunking, section enrichment with
    oversized-section splitting/merging, contextual headers, applicability flags, concepts,
    implicit links, summaries/mapping explanations, `MemoryNote` nodes/edges, applicability
    facet concepts, `effective_budget_limit`, `estimate_cost_usd`, `select_uncertain_tables`.
  - `learning/committer.py`: `embedding_text`, `l2_normalize`, slice-wise async embed→Chroma
    upsert (64 chunks), `delete_by_doc` reconciliation, graceful embedding-failure warning.
  - `learning/agent.py`: `LearningAgent` modes off/auto/full, lazy/injected LLM + embeddings
    clients, signature skip, re-learn reconciliation, budget exhaustion/partial statuses +
    resumable cache, ledger token usage/cost/finish status, `limit_sections`,
    `LearningReport` extensions.
  - `cli.py`: `--llm` defaults to `LEARN_LLM_MODE`, `--limit-sections`, `--report` JSON,
    `review [--json]`; `learning/__init__.py` exports.
  - Tests: +51 (301 total); live gateway checks passed on hierarchy fixture and synthetic
    rate/compliance table doc. ruff/format/mypy strict clean; 301 passed, 2 skipped; coverage 92%.
- **2026-12-17 — Serving Agent + STM**
  - `prompts/serving.py`: 3 serving prompts (6 prompts total) + `serving_prompts_version()`.
  - `serving/analyzer.py`: deterministic citation extraction (sections incl. subsections/clauses,
    rules, forms, schedules, AY/TY/FY, Finance Acts, circulars/notifications, Act references,
    working-memory ordinal provisos).
  - `serving/rrf.py`: RRF k=60 + multiplicative soft applicability boost (category/regime/AY);
    nothing hard-filtered on LLM-derived metadata.
  - `serving/context.py`: authority tier classification + assembly, provenance rendering with
    untrusted delimiters, stub blocks (`has_full_text=false`).
  - `serving/retrieval.py`: `RetrievalEngine` hybrid vector+FTS with deterministic hard filters +
    embedding-failure degradation; citation/working-memory seeds; 1-hop expansion; Small-to-Big
    hydration; bidirectional `resolve_mapping`; category-filtered `section_neighborhood`; trace.
  - `serving/stm.py`: `STMService` sessions/TTL/reset, profile slots + controlled vocabulary +
    override history + regex fallback, evidence/confidence-gated updater validation, working
    memory, rolling summary trigger + deterministic fallback + buffer trimming, context formatting.
  - `serving/tools.py`: 4 strict tool schemas + Pydantic arg validation; compact block payloads
    always expose `has_full_text`.
  - `serving/verifier.py`: strict `[uid]`, union-based plain-text mention verification, mapping
    flag, stub disclosure, groundedness/refusal, no reasoning leakage, soft warnings.
  - `serving/agent.py`: `ServingAgent.query` (context-only, no LLM) + `ask` (bounded tool loop,
    single repair only on hard failure, post-turn updater + regex fallback, working-memory update,
    persist session); `models.Answer` gained `trace`/`stm_delta`.
  - `app.py`: `VirtualCA` facade; `cli.py`: `query`/`ask`/`chat`/`stats`; adapter helpers
    `entity_type_counts`/`label_counts`.
  - Tests: +64 (365 total, 2 live-skipped) — analyzer/rrf/context/retrieval/tools/stm/verifier/
    agent/cli/app + eval; coverage 90%. Initial golden eval: 31 cases over 5 categories, Hit@8
    1.00, MRR 0.88 (gate ≥ 0.90). Live gateway check: 25 real embeddings, turn 1 verified with 2
    hot-path calls (tool + answer, 0 repairs), turn 2 second-proviso answered with 1 call via STM
    working memory, profile/turns/last_provisos persisted.
- **2026-12-17 — Evaluation, Hardening & Live Integration**
  - Expanded `tests/eval/`: 34 retrieval cases with `expected_pairs` mapping-pair recall and
    latency percentiles; 5 scripted multi-turn dialogues (10 turns); 10 labeled table-
    classification cases; scripted Learning Agent job; 27 reference-bundle queries; metrics
    runner (`python -m tests.eval.runner [--reference] [--json] [--report PATH]`) and committed
    report `tests/eval/eval_report.json`.
  - Metrics achieved: synthetic retrieval Hit@8 1.000 (34/34), MRR 0.919, mapping-pair recall
    1.000 (9/9), query p50 ~17 ms; dialogues all 1.000 (verification, citation resolution 12/12,
    unsupported claims 0.000, mapping flags, stub disclosure, STM slots 20/20, follow-up 1/1,
    hot path max 2 calls, 1 repair); table classification 10/10; learning 4 scripted calls,
    48/24 tokens, ~$0.000019, ~146 ms, 27 accepted/0 rejected/0 review, safety 1.000; reference
    bundle Hit@8 1.000 (27/27), MRR 0.909, mapping-pair recall 1.000 (17/17), p50 ~63 ms; all
    gates pass.
  - Tuning driven by reference eval failures: context selection by relevance before authority
    ordering with 6,000-char per-block cap; expansion edge decay + 15-per-source cap; title-overlap
    boost with define/repeal synonyms; FTS5 BM25 column weights (title 5, context_header 2,
    content 1); heuristic table classifier handles index vs toc, rate/slab cells and
    compliance/form cells. `structure_repair_v1` stays deferred (not needed; gates pass).
  - `scripts/integration_check.py`: models + chat/JSON/tool smoke + 2560-dim embeddings + mini
    auto learn → query/ask (verification/citation resolution/session) → stats; optional
    `--real-bundle`; redacted errors; non-zero exit on failure. Live run passed all required
    steps (16 models listed, echo_value tool call ok, 2560 dims, mini learn 12 chunks / 2 LLM
    calls, query 9 blocks, live answer verified with 8 citations in 3 hot-path calls / 0
    repairs); optional real bundle skipped by default. Unit tests with MockTransport cover
    pass/fail paths and redaction.
  - Verification: **372 passed, 2 live-skipped**, ruff/format/mypy strict clean, coverage 90%.
    Docs updated (`AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `PROPOSAL.md`).
- **2026-12-17 — Documentation cleanup & educational-use notice**
  - Removed external attribution and publication-metadata wording from `README.md`,
    `ARCHITECTURE.md`, `PROPOSAL.md`, `AGENTS.md`, `data/examples/README.md`, and fixtures;
    renamed the primary `DocType` value to `act_document`, removed the unused optional metadata
    field, and simplified prompt/fallback wording.
  - Added an educational-use-only, "as is", no-warranty, not-for-production/real-life-use notice
    to `README.md` and brief notices to `ARCHITECTURE.md`, `PROPOSAL.md`, and `AGENTS.md`.
- **2026-12-17 — README: Continuous Learning Agent framing & data availability**
  - Framed the project in `README.md` as a worked educational example of a **Continuous Learning
    Agent** for continuously changing finance/compliance/tax/law domains; added a dedicated
    section describing the learn → remember → apply → verify loop.
  - Documented that document data / `/data` is not distributed due to infringement concerns and
    lack of authorization to distribute training sources; users must supply their own eligible
    dataset and run the Learning Agent. Updated `data/examples/README.md` and prerequisites.
- **2026-12-18 — MIT License**
  - Added canonical `LICENSE.md` (MIT License, Copyright (c) 2026 Nilay Parikh), recognized
    automatically by GitHub.
  - `pyproject.toml`: `license = "MIT"`, `license-files = ["LICENSE.md"]`, project URLs (incl.
    License → https://opensource.org/license/mit), `LICENSE.md` in sdist include, build backend
    `hatchling>=1.27` for PEP 639 license metadata.
  - `README.md`: added License section linking `LICENSE.md` and
    https://opensource.org/license/mit; reframed the educational-use notice as intent/disclaimer
    consistent with MIT. Updated `ARCHITECTURE.md` and this file's notices.
- **2026-12-18 — Archive-only disclosure**
  - Added an archive/not-maintained warning to the top notices in `README.md`,
    `ARCHITECTURE.md`, and this file: the repository is a scoped-down proof of concept derived
    from original work, disclosed as-is for learning, extension, reuse, and benefit, with no
    support/roadmap/update commitment.
  - Clarified in the README License section that MIT applies to the code and artifacts and that
    archive status describes maintenance posture only.
  - `pyproject.toml`: Development Status classifier changed to `7 - Inactive`.
- **2026-12-18 — Reduced/hardcoded reference-implementation notice**
  - Documented in `README.md` only: commercially sensitive code and practices were removed and
    replaced with hardcoded simplifications, especially around LLM-based graph construction and
    enrichment in the Learning Agent; validation is now static/deterministic (originally
    implemented with a custom LoRA based on IBM Granite Guardian), with other adjustments keeping
    the example lightweight and easy to learn. The hardcoding is intentional, not a production
    defect.
  - Other documents keep their existing archive/educational notices unchanged.

- **2026-12-18 — PLAN.md + Phase 0 proprietary-bundle cleanup**
  - Added `PLAN.md` (working plan + progress tracker): proprietary-reference-bundle cleanup (Phase 0),
    gov bare act/rules onboarding (Phase 1), learning-module accuracy improvements + domain
    hardcoding (Phase 2), KB export/import capability (Phase 3), docs (Phase 4). Registered in
    the repository layout above.
  - Added one-off, hardcoded `data/examples/income-tax-act-2025-india/sanitize_bundle.py`
    (git-ignored with the rest of `data/examples`; stdlib-only; never imported by the runtime —
    the loader scans only top-level `*.json` excluding `metadata.json`). Removes book provenance:
    front/back-matter pages 1–11 + 910, furniture blocks, running committee/imprint
    footers, `origin.filename`/`binary_hash`, page-image URIs, pictures, and writes neutral
    `bundle.json` + `metadata.json`; originals moved to `.sanitize-backup\` until user approval
    (`--purge-backup`). Flags: `--apply`, `--force`, `--verify`, `--purge-backup`,
    `--purge-original-zip`; default is a dry-run report.
  - Applied + verified: loader smoke test clean (1 doc, ITA_2025, 2,235 blocks, pp. 12–908);
    per-page block parity vs original loader output 890/890; deterministic learning dry-run
    parity — identical counts (536 mappings, 566 `MAPS_FROM`, 43 degraded tables, 3,973 chunks,
    4,989 nodes, 7,248 edges, 0 rejected); zero blocklist hits for publisher/institution/author terms.
    Pending user validation of `bundle.json` before purge + re-learn. No `src/` code changes.
- **2026-12-18 — Phase 1: gov act/rules onboarding + normalized-bundle re-learn**
  - User approved the normalized bundle; purged `.sanitize-backup\` (originals deleted). The
    original archive `data/examples/Income-Tax-Act-2025.zip` remains — user decision pending.
  - Added `metadata.json` for `data/examples/income-tax-bare-2025-india/act` (ITA_2025,
    effective 2026-04-01) and `.../rules` (ITR_2026, effective 2026-03-20) — filename-based
    inference does not match either gov filename.
  - Gazette furniture: no new patterns needed — all gov furniture-layer blocks (17 act / 2,445
    rules) carry `page_header`/`page_footer` labels already skipped by the loader; body scans
    show no gazette/`(Contd. on page N)` leakage into body blocks.
  - Updated reference-bundle consumers to load `bundle.json` + dir `metadata.json` (fallback to
    the raw filename for non-normalized checkouts): `tests/integration/test_reference_bundle.py`
    (302 tables, 232 tables_classified expectations), `tests/eval/reference.py`,
    `scripts/learn_reference_bundle.py`, `scripts/probe_reference_bundle.py`,
    `scripts/integration_check.py` (dir-based default). All consumers read `metadata.json` when
    present instead of relying on filename inference.
  - Re-learned the normalized proprietary bundle into a fresh `.local_kb` (`--llm off`): 536 mappings,
    566 `MAPS_FROM`, 43 degraded tables, 3,973 chunks, 4,989 nodes, 7,248 edges, 3,968/3,973
    embeddings (5 oversized chunks exceed the gateway 32k-token batch limit — dynamic batch
    sizing deferred to Phase 2); `query` smoke OK. LLM enrichment deferred to Phase 2 (prompt
    rework) to avoid paying twice.
  - Baseline dry-run measurement on gov docs (temp KB, no commit): bare act anchors **341/536**
    sections; rules doc yields **8** units — both require the Phase 2 segmentation/extractor work
    (bare-act title-stitch, rule-unit parsing), so act/rules are not committed to the KB yet.
  - Verification: 369 unit+integration tests pass; reference golden eval all gates pass;
    ruff/format/mypy clean. `PLAN.md` tracker updated (Phases 0-1).
- **2026-12-18 - Phase 2: learning-module accuracy improvements + gov docs learned**
  - **Segmentation (`documents/segmentation.py`):** `segment_bare_units` (preceding
    `section_header` title, `N. Title` header candidates, gap-fill/title adoption, expected-sequence
    coverage report), `segment_rule_units` (rules region ends at first `FORM NO.`/`APPENDIX`;
    run-in `N. Title.-` rules; monotonic numbered candidates + title-only candidates; expected
    sequence), `detect_forms` (`FORM NO.` spans + first descriptive title before table/body),
    `first_rule_region_boundary`, `stitch_chapter_titles`, ordinal schedules (`THE FIRST SCHEDULE`
    → `SCH I`; deduped by roman; uppercase-only to avoid prose false positives), nested clause
    splitting (letter chains + roman sub-clauses `(a)`→`(i)` with parent chain `s1-a`),
    `resolve_sub_units` (duplicate-safe deterministic `-2`/`-3` UIDs + latest-parent resolution,
    shared by chunks/extractors; 0 duplicate/dangling on act/rules/reference bundle). Bare Act:
    **536/536 sections**, 22 chapters, 16 schedules; Rules 2026: **333 rules + 138 forms**,
    0 missing-coverage warnings.
  - **Loader/extraction (`documents/loader.py`, `learning/extractors.py`, `chunks.py`,
    `agent.py`):** restore Docling list `marker` into canonical block text (no duplication);
    Rule/Form vertices + `CONTAINS` (statute→rule/form; `rule_no`/`form_no`/`description`);
    per-statute default cross-ref targets (`ITR_2026` unqualified section refs → `ITA_2025:SEC:*`);
    footnote regex variants (`1.` numbering, `Renumbered`, `Substituted for`) + `Renumbered as`
    amendment edges; `unit_kind` threading through learning pipeline; rule chunks (context header
    `Title — Rule N, ...`), form chunks (`entity_type=form`, `FORM:<no>`, descriptive title
    `Form No. N: <description>`, hierarchy statute→form, table attachments); capped table
    attachments with per-section/form aggregated warnings; `formats._STATUTE_PATTERNS` handles
    underscores / `IT-Rules` gov filenames.
  - **Embeddings (`clients/embeddings.py`):** `estimate_embedding_tokens` (3 chars/token),
    `plan_embedding_batches` (`EMBEDDING_MAX_REQUEST_TOKENS=30_000`, count cap, token split,
    oversized single text truncated, order preserved), budgeted `embed_documents`; fixes the
    gateway 32k-token batch failures (3,968/3,973 reference-bundle shortfall). Embedding failure handling in
    `learning/committer.py` continues remaining slices and aggregates failures in one warning.
  - **Storage invariants:** `storage/local/networkx.py` `_merge_node` stub no-downgrade (full-text
    node never downgraded by stub, keeps title/rule_no/section_number/kind/anchor/roman/form_no/
    source_page and Rule/Form label, updates provenance); `storage/local/fts.py`
    `merge_chunk_metadata` (deterministic re-learn over LLM-enriched chunk keeps LLM
    header/applicability/method/model/prompt/confidence, ORs `has_full_text`, unions `source_uids`,
    prefers incoming deterministic mapping fields, replaces content/title/page/doc).
  - **Enrichment (`prompts/learning.py`, `learning/enrichment.py`):** `section_enricher_v1`
    generalized to "enrich one Indian income-tax statutory unit" with `unit_kind` in user payload;
    rule memory-note UIDs `ITR_2026:MEM:RULE-<n>-summary`; unit label/prefix handling. Prompt
    template content hash changes run signature automatically.
  - **Serving verifier (`serving/verifier.py`):** loaded rule/form chunks treated as full text
    (`has_full_text and not stub` override stale graph stub nodes); stub disclosure fires only for
    genuinely missing text (e.g. `ITR_1962`); ITR `SUB/PROV/EXPL` UIDs map to rule identifier;
    rule/form/schedule allowed identifiers include entity type + section_number.
  - **Tests/eval/fixtures:** new `docling_bare_act.json` / `docling_rules.json`; tests added for
    embedding budgeting, loader markers, bare-act/rules/forms/ordinal schedules/nested clauses/
    `resolve_sub_units`, Rule/Form extractors + chunks, FTS metadata merge, NetworkX no-downgrade,
    serving loaded-rule/form vs genuine stub, gov act/rules integration regression, and
    `test_chunks.py`; `gov_queries.json` + `build_gov_kb` / gov eval section in runner
    (`gov_rule_form_schedule_hit_at_8` gate); `BENCHMARK.md` added + brief README results section.
  - **Verification:** **410 passed, 2 skipped** (live gateway gate); coverage **90%**; ruff
    check/format + mypy strict clean; golden eval **all 17 gates pass** — synthetic Hit@8 1.000
    (34/34) MRR 0.919; reference ITA_2025 Hit@8 0.963 (26/27) MRR 0.890 mapping-pair recall 1.000
    (17/17); gov rules/forms/schedules Hit@8 1.000 (13/13) MRR 0.769; max p95 116.5 ms; integration
    reference regression 7 passed.
  - **Live `.local_kb`:** 3 documents committed in order proprietary bundle → bare Act → Rules
    2026: 13,909 chunks = 13,909 vectors, 15,768 nodes, 16,318 edges (536 sections, 333 rules,
    138 forms, 16 schedules, 1,039 table facts, 1,359 memory notes, 1,175 unique concepts).
    Proprietary bundle `--llm off --force` (5,707 chunks/vectors; 6,706 nodes; 8,982 edges;
    536 mappings; 566 `MAPS_FROM`; 43 degraded tables excluded; 0 rejected) and bare Act
    `--llm off` (7,577 chunks/vectors; 7,670 nodes; 10,000 edges; 536 sections, 22 chapters,
    16 schedules, 7,025 sub-units, 2,337 cross-references, 7 cross-ref-cap warnings, 0 rejected).
    Rules `--llm auto`: initial pass made 1,198 LLM calls (85 classifier batches, 779 table-fact
    calls, 334 rule-enrichment calls; 1,591,543 prompt / 3,841,775 completion tokens, ~$2.16),
    then failed at graph commit because `_accept_table_fact`/evidence lookup used `ITR_2026:SEC:*`
    targets for a rules document. Fixed both to use `RULE` when `unit_kind == "rule"`
    (`learning/enrichment.py`, `learning/agent.py`) + regression test
    `test_rule_table_fact_targets_rule_uid_not_section_uid`; retry `--llm auto --force` replayed
    all 1,198 responses from LLM cache (0 new calls) and committed: 5,538 chunks/vectors, 6,983
    nodes, 8,390 edges, 333 rules, 138 forms, 3,708 sub-units, 1,123 cross-references, 1,039
    table facts, 53 table links, 1,443 accepted concept links (1,175 unique Concept nodes in KB),
    1,359 memory notes, 320 rules enriched / 1 skipped, 2,169 accepted / 357 rejected / 26 review
    proposals (383-item review queue; 292 rejections are 4,096-token output truncations, 65 are
    evidence-quote/schema/identifier validation failures), 8 table-size-cap warnings. Query
    smoke (`ITR_2026` Rule 30) returned full-text blocks; grounded `ask` (Rule 43 → Form 24)
    verification passed with citations.
- **2026-12-19 — Phase 3: KB export/import (`feat/kb-export-import`)**
  - Added `src/virtual_ca/storage/local/transfer.py`: `KBMeta`/`KBExportReport`/`KBImportReport`/
    `KBTransferError`, `export_kb`, `import_kb`. Package = `kb_meta.json` (format/schema/package/
    chromadb versions, collection, embedding dim/model, LLM model, counts) + `chroma/` +
    `graph.json` + `fts.db` (SQLite `backup()` snapshot) + optional `sessions.db`; directory or
    atomic `.zip`; destination must be outside `LOCAL_KB_DIR` and absent/empty. Import validates
    meta/version/dim/collection/counts, SQLite integrity+schema+counts, graph structure/counts,
    Chroma collection/dim/vector count, session counts; zip extraction rejects traversal/
    absolute/backslash/symlink/unexpected entries; directory import copies only known entries;
    non-empty target requires `force` (dry-run previews `requires_force`); staging beside target,
    atomic swap with backup/rollback and temp cleanup. Session semantics: default excludes
    sessions (external session DB untouched); package with sessions replaces external session DB
    atomically or relocates inside target; unadvertised `sessions.db` dropped on validation.
  - `storage/local/__init__.py` exports transfer symbols; `app.py` adds `VirtualCA.export_kb` /
    `import_kb` (owned storage only; closes serving/storage and reopens via
    `_close_for_transfer`/`_reopen_owned_storage` in `finally`); `cli.py` adds `export-kb`
    (`--sessions`/`--no-sessions` default exclude, `--json`) and `import-kb` (`--force`,
    `--dry-run`, `--json`) parsers + `run_export_kb_command`/`run_import_kb_command` with
    structured text/JSON output and error exit codes. Manifest (`kb_meta.json`) is a simple JSON
    retaining expected import configuration (format/schema/package/chromadb versions, collection,
    embedding dim/model, LLM model, session flag, counts); `embedding_model` mismatch rejects
    before target change, while package-version/LLM-model differences warn (README includes a
    sample manifest).
  - Tests: new `tests/unit/storage/test_transfer.py` (21 tests covering directory/zip round
    trips, stats/query parity, unchanged learn skip, forced re-learn with 5 cache hits / 0 LLM
    calls, sessions include/exclude/external/nested, dry-run/force/empty target, export/import
    validation and corruption errors, zip traversal/symlink/unexpected entries, rollback,
    session metadata/corruption, target-state anomalies, staging cleanup) + shared helpers
    `tests/unit/transfer_helpers.py`; `tests/unit/serving/test_app.py` facade round-trip/failure/
    reopen/owned-storage tests; `tests/unit/test_cli.py` parser defaults/flags + text/JSON/error
    tests.
  - Docs updated: `PLAN.md` Phases 3-4 checked with verification results, `README.md` export/
    import section + caveats + facade methods + bundle-hygiene note + counts, `ARCHITECTURE.md`
    merge/upsert policies, KB export/import/portability (§4.5), CLI/library, status, `BENCHMARK.md`
    counts/coverage note, this file (status/layout/commands/invariants/checklist).
  - **Live gate check (2026-12-19):** exported the real 3-doc `.local_kb` (358.2 MB,
    `contains_sessions=false`); `kb_meta.json` matched runtime (`chromadb_version=1.5.9`,
    `package_version=0.1.0`, `schema_version`/`format_version=1`, `collection_name=statutory_chunks`,
    `embedding_dim=2560`, models, counts 13,909 chunks/vectors, 15,768 nodes, 16,318 edges,
    1,201 LLM cache, 383 review items, 0 sessions); tampered `chromadb_version=0.0.0` rejected
    with `KBTransferError` before target creation; import into fresh target matched all stats
    (3 documents, 536 sections, 333 rules, 138 forms, 16 schedules) with zero warnings; temp
    artifacts cleaned.
  - **Verification:** **435 passed, 2 skipped** (437 collected; live-gateway tests gated on
    `VIRTUAL_CA_LIVE=1`); coverage **90%** (8,070 statements, 593 missed); `ruff check .`,
    `ruff format --check .` (140 files), `mypy` strict (51 source files) clean; golden eval
    `python -m tests.eval.runner --reference --json` → **overall_passed=True, all 17 gates pass**.
  - **Archive follow-up (2026-12-19):** original `data/examples/Income-Tax-Act-2025.zip` moved to
    git-ignored `.archive/income-tax-act-2025-india/` (see data-trim entry below).

- **2026-12-19 — Data trim: archive local zips/PDFs, keep `data/examples/` runtime-only**
  - Moved all local `.zip` archives to git-ignored repo-root `.archive/` mirroring the
    `data/examples/` subtree: `income-tax-act-2025-india/Income-Tax-Act-2025.zip` (228.25 MB),
    `income-tax-bare-2025-india/act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip` (485.13 MB),
    `income-tax-bare-2025-india/rules/En-Notified-IT-Rules-2026-20-03-2026.zip` (459.04 MB).
    Source PDFs not present inside those zips (`act` 3.15 MB, `rules` 9.64 MB) and the one-off
    `sanitize_bundle.py` (23 KB) were also moved to `.archive/` for preservation.
  - Removed duplicate extracted `.dclx`/`.html`/`.md` files from act/rules bundles after
    SHA-256 verification against the corresponding zip entries; kept the Docling JSON +
    `metadata.json`. `data/examples/` reduced ~1.9 GB → ~72 MB (only runtime JSONs + README) and
    remains git-ignored (`data/examples/*`); added `.archive/` to `.gitignore`.
  - Docs updated: `.gitignore`, `README.md`, `data/examples/README.md`, `PLAN.md`, `AGENTS.md`.
  - **Verification:** integration reference/gov regression 7 passed; full suite **435 passed,
    2 skipped**; golden eval `python -m tests.eval.runner --reference --json` →
    **overall_passed=True, all 17 gates pass**.

- **2026-12-19 — Rename reference bundle to `proprietary/`, tracked layout READMEs/placeholders**
  - User renamed the normalized reference bundle directory to
    `data/examples/income-tax-bare-2025-india/proprietary/`. Updated all reference consumers:
    `tests/eval/reference.py`, `tests/integration/test_reference_bundle.py`,
    `scripts/{integration_check,learn_reference_bundle,probe_reference_bundle}.py`,
    `tests/unit/test_models.py`, `README.md`, `ARCHITECTURE.md`, `AGENTS.md`.
  - Added tracked `data/examples/income-tax-bare-2025-india/act/README.md`,
    `.../rules/README.md`, `.../proprietary/.gitkeep`. `.gitignore` now allows exactly those
    placeholders; all raw processed JSON/metadata remains ignored (verified with
    `git check-ignore`). READMEs state raw processed data is skipped due to size (tens of MB) and
    offer strictly non-commercial case-by-case release via the maintainer.
  - Updated `README.md` and `data/examples/README.md` disclosure: no proprietary material we do
    not have the right to distribute is disclosed/distributed; raw data stays git-ignored.
  - **Verification:** reference-bundle integration **7 passed**; complete suite **435 passed,
    2 skipped**; golden eval `python -m tests.eval.runner --reference --json` →
    **overall_passed=True, all 17 gates pass**; `ruff check .`, `ruff format --check .`
    (142 files) and `mypy` strict (51 source files) clean.

- **2026-12-19 — README simplification (single-source docs)**
  - Root `README.md` remains canonical for the data-availability disclosure/non-commercial offer,
    bundle layout/accepted inputs/hygiene, and links to `BENCHMARK.md` for detailed results.
  - `data/examples/README.md` links to root Data availability/Prepare documents and keeps only the
    optional `metadata.json` example; `act/README.md` and `rules/README.md` list expected files
    and link to Data availability; `tests/fixtures/README.md` links to `tests/README.md`.

- **2026-12-19 - Phase 4 docs finalized; `PLAN.md` retired**
  - Updated the Phase 4 tracker with final doc scope and verification, synced `BENCHMARK.md`
    with the current checks, then removed `PLAN.md` from the repository.
  - Removed stale `PROPOSAL.md` references from `AGENTS.md`/`ARCHITECTURE.md`; `PLAN.md` and
    `PROPOSAL.md` are no longer tracked. `AGENTS.md` layout/checklist updated.
  - Verification: relative Markdown links resolve; docs-only changes after the last full run
    (**435 passed / 2 skipped**, golden eval **17/17 gates**, `ruff`/format/mypy clean).

- **2026-12-19 - Graph ownership/commit integrity, verifier stub false positives, repair truncation**
  - `storage/local/networkx.py`: `_merge_node` no longer lets a stub overwrite a full-text node's
    properties, provenance (`source_doc_id`/`learn_run_id`), label, or title, so a later document
    (e.g. Rules) cannot take ownership of an Act node and `delete_by_doc` cannot remove it;
    `upsert_edges` validates every endpoint before applying any edge (atomic batch).
  - `learning/committer.py`: `MemoryCommitter.commit` validates edge endpoints after the optional
    forced reconcile *before* deleting/indexing/mutating anything, preventing partial commits from
    being flushed on close.
  - `serving/verifier.py`: plain-text mentions of a stub identifier already present verbatim in
    loaded non-stub context text (e.g. a loaded rule referencing a section/form) no longer trigger
    `missing_stub_disclosure`; genuine stub citations and unloaded-stub plain-text mentions still
    require disclosure.
  - `clients/llm.py` + `serving/agent.py`: never cache or replay cached `finish_reason=length`
    responses; `answer_repair_v1` uses configured output budget (4096 default instead of hardcoded
    2048) and treats invalid JSON or truncated responses as repair failures instead of returning
    raw JSON as the answer (best-effort draft is kept with a warning).
  - Tests/regression: graph stub ownership/delete, atomic edge batch, committer prevalidation and
    force Rules ownership preservation, verifier loaded-text vs genuine stub disclosure, invalid/
    truncated repair handling, LLM truncated-response non-caching; fixed nested `repair_response`
    fixture in `tests/eval/multi_turn_scripts.json`.
  - Verification: **533 passed, 2 skipped** (live gateway tests gated on `VIRTUAL_CA_LIVE=1`);
    `ruff check .`, `ruff format --check .` (156 files), `mypy` strict (57 source files) clean;
    golden eval `python -m tests.eval.runner --reference --json` → **overall_passed=True, all 17
    gates pass**.
  - Local `.local_kb/graph.json` corruption from earlier failed Rules runs was not modified; repair
    by re-learning the bare Act (`virtual-ca learn data/examples/income-tax-bare-2025-india/act
    --statute ITA_2025 --llm off --force`).

- **2026-12-19 - Shared Concept node provenance and delete safety**
  - `storage/local/networkx.py`: global `Concept` node merges preserve existing properties and
    provenance (`name`, `facet`, `confidence`, `model`, `prompt_version`, `learn_run_id`,
    `source_doc_id`), union aliases, and only fill missing fields, so re-learning one document
    (e.g. bare Act `--llm auto --force`) cannot rewrite Rules-enriched concepts.
  - `delete_by_doc` keeps shared `CONCEPT:*` nodes still referenced by another document's edges,
    reassigning ownership/provenance from a deterministic remaining edge, and removes them with
    the last reference; returns the count of actually removed nodes.
  - `storage/protocols.py` documents the shared-concept delete semantics.
  - Tests: concept merge provenance/aliases/missing-field fill, shared-concept delete retention
    and provenance handoff until last reference, and committer force/relearn round trip preserving
    shared concepts across Rules/Act documents.
  - Verification: **537 passed, 2 skipped** (live gateway tests gated on `VIRTUAL_CA_LIVE=1`);
    `ruff check .`, `ruff format --check .` (156 files), `mypy` strict (57 source files) clean;
    golden eval `python -m tests.eval.runner --reference --json` → **overall_passed=True, all 17
    gates pass**.

- **2026-12-19 - Local web UI + streaming (PLAN.md Phases 1-5; optional `[web]` extra)**
  - **Phase 1 (LLM streaming):** `clients/llm.py` gained `LLMDelta(reasoning|content|reset)` and
    `chat(..., stream=False, on_delta=None)` using OpenAI-compatible SSE parsing (fragmented
    tool-call arguments assembled, usage optional, `[DONE]`/malformed frames tolerated,
    reasoning kept separate from content). Pre-stream retry/backoff applies; pre-stream 4xx or
    non-SSE body falls back to non-streaming; mid-stream failure surfaces cleanly; empty-content
    reset/retry preserved; cache keys and results match non-streaming calls; `finish_reason=length`
    responses are never cached. `tests/unit/clients/test_llm_stream.py` added.
  - **Phase 2 (agent events):** new `serving/events.py` typed `AgentEvent` models/sinks.
    `ServingAgent._run_ask(..., emit, stream, thinking)` is the shared core; `ask()` keeps its
    existing non-streaming behavior, `ask_stream()` yields `turn_started`, `stage`, `thinking`,
    `llm_call`, `answer_delta`, `answer_reset`, `tool_call`, `tool_result`, `verification`,
    `stm_update`, `warning`, `error`, `done`. A live draft streams via `answer_delta`; tool
    calls/repair emit `answer_reset` before replacement; `done` carries the authoritative
    `Answer`/`QueryResult`; `stream=False` still emits stage/tool/verifier events (and one
    `thinking` event when thinking is enabled on the non-streamed path); `Answer.trace` gains
    additive `timings_ms`, `llm_calls` metadata and `features: {streaming, thinking}` — never
    reasoning text. Thinking is gated, ephemeral, and absent from `Answer`/trace/session;
    closing the iterator cancels without saving a partial STM update. `VirtualCA.ask_stream()`
    and `new_session_id()` added. `tests/unit/serving/test_agent_stream.py` added;
    `scripts/integration_check.py` gained live streaming checks + unit tests.
  - **Phase 3 (server/auth-free local server + CLI):** `[web]` extra in `pyproject.toml`
    (FastAPI + uvicorn; mypy overrides); `config.py` `WEB_HOST=127.0.0.1`, `WEB_PORT=8000`,
    `WEB_ALLOW_THINKING=false`; `web/__init__.py` (`UiOptions`, `is_loopback_host`, stdlib-only),
    `web/schemas.py` (strict request/response DTOs: message 1-8,000 chars, `mode` ask|query,
    `top_k` 1-50, statute `[A-Z0-9_-]`, session ID `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`),
    `web/streaming.py` (SSE envelope `id`/`event`/`data` `{seq,type,ts,turn_id,data}`, one
    terminal `done`/`error`, `: keep-alive`), `web/server.py` (FastAPI app factory + lifespan,
    static assets, `/api/capabilities`, `/api/stats`, session CRUD, `POST /api/chat/stream` SSE
    bridge with per-session `409` lock/heartbeat/disconnect cancel, Origin guard `403` on
    mutating `/api/`, body limit 64 KiB `413`, generic 500 caught inside `WebGuardMiddleware`,
    strict CSP/security headers, no CORS, no-store on `/api/`), `web/runner.py` (uvicorn runner,
    loopback/remote gate, ready banner, delayed browser open, bind-failure exit 1). CLI
    `virtual-ca ui` parser + `run_ui_command` (`--host`, `--port`, `--open`, `--allow-thinking`,
    `--allow-remote`; lazy import hint when `[web]` missing; `main` dispatch).
    Tests: `tests/unit/web/test_server.py` (20), `test_runner.py` (16), `test_streaming.py` (8),
    `tests/unit/test_cli_ui.py`, web config tests in `tests/unit/test_config.py` — all green.
  - **Phase 4 (frontend):** zero-build `web/static/index.html` (11.4 KB), `styles.css` (46.7 KB),
    `favicon.svg`, `app.js` (104 KB) — "Chamber Ledger" editorial light/dark design with local
    font stacks, no CDN/Node; SSE client via `fetch` + `ReadableStream` + `AbortController` Stop;
    streaming draft + repair replacement, verification badge, warnings, clickable citations
    opening cited blocks in Sources; inspector tabs Trace / Sources / Session / Thinking / Raw
    events; persisted toggles (Streaming, Show thinking [capability-gated], Trace timeline,
    Sources & citations, Session memory, Raw events); session New/Reset + reload STM restore;
    query mode, advanced `top_k`/statute controls; safe text-node rendering + minimal
    `http(s)`-only markdown links; ARIA live status, keyboard send, reduced motion, mobile
    layout. Static audit: all DOM IDs referenced exist, no innerHTML/unsafe HTML APIs, no inline
    script/style/event handlers, no external URLs; `node --check` passed on temp `.mjs` copy.
  - **Phase 5 (CI/docs/verification):** `.github/workflows/ci.yml` installs `".[dev,web]"`;
    `README.md` gained optional install, `virtual-ca ui` usage/flags, `WEB_*` config rows, a
    "Local web UI (optional)" section (features, toggles, thinking ephemerality, security/scope,
    `ask_stream`); `ARCHITECTURE.md` gained the additive §5.4 streaming/web-UI contract,
    invariant #11, env/CLI/test-plan/live-integration updates (prompt count unchanged at 6);
    `BENCHMARK.md` and this file updated. `PLAN.md` phase tracker completed.
  - Full-tree verification: **533 passed, 2 skipped** (535 collected); coverage **90%** (8,883
    statements, 633 missed; 3,272 branches, 426 partial); `ruff check .` clean; `ruff format
    --check .` 156 files formatted; `mypy` strict 57 source files clean; golden eval
    `tests.eval.runner --reference --report tests/eval/eval_report.json` → `overall_passed=True`,
    **17/17 gates pass**; wheel build check includes all `web/static/*` assets and `events.py`.
  - Live verification: `scripts/integration_check.py` PASS (models 16 listed, chat JSON/tool,
    streaming 58 content + 65 reasoning deltas, embeddings 2,560 dims, mini-learn 12 chunks /
    2 LLM calls, query 13 blocks, verified answer with 8 citations in 3 hot-path calls / 0
    repairs / 612 streamed deltas; optional real-bundle skipped). Local UI server smoke on
    `.local_kb` (port 8765, no thinking): `/` 200 + strict CSP, `app.js` 200 (104,065 B),
    capabilities `llm_enabled=true`, stats, session create, query SSE
    (`turn_started,stage,stage,done`). On port 8766 with `--allow-thinking`: assets served
    (`app.js` 200), capabilities `thinking_allowed=true`, live ask SSE emitted
    `turn_started=1, stage=8, llm_call=4, thinking=637, tool_call=3, tool_result=3,
    answer_delta=468, verification=1, stm_update=1, done=1` with terminal `done`. Headless
    Chrome rendered the UI from the running server (layout, capabilities badges, created
    session, composer) in a screenshot; manual interactive browser click-through
    (toggles/citations/Stop) remains a human checklist item in `PLAN.md`.

- **2026-12-19 - Web UI refinements: text size, model/tokens, thinking budgets**
  - **Thinking budgets (backend):** `config.py` adds `LLM_CONTEXT_WINDOW_TOKENS=262144`,
    `THINKING_BUDGET_PRESETS=(65536, 98304, 131072, 196608, 262144)` and
    `DEFAULT_THINKING_BUDGET_TOKENS=65536`; `clients/llm.py` `chat(..., reasoning_budget_tokens=None)`
    sends the gateway `reasoning_budget_tokens` field and sizes `max_tokens = budget + output
    reserve`, clamped to the context window minus a conservative serialized-prompt estimate
    (chars/3 + per-message overhead) and 4,096-token safety margin (payload fields participate
    in the cache key). `ServingAgent.ask`/`ask_stream`/`_run_ask` and `VirtualCA.ask`/`ask_stream`
    accept `thinking_budget_tokens`; it applies to the answer hot path and `answer_repair_v1`
    call (never `session_updater_v1`), and `turn_started` reports it. `trace` gains `model`,
    `thinking_budget_tokens` and `usage` totals (`prompt_tokens`, `completion_tokens`,
    `total_tokens`, `cached_tokens`, `llm_calls`, `hot_path_llm_calls`, `updater_llm_calls`).
  - **Web API:** `ChatRequest.thinking_budget_tokens` is optional and restricted to the presets
    (default 65536 in `/api/chat/stream`, Ask mode only); `/api/capabilities` now advertises
    `llm_model`, `thinking_budget_presets`, `defaults.thinking_budget_tokens` and
    `limits.context_window_tokens` (no secrets).
  - **Frontend:** Features adds a five-level text-size selector (XS/S/M/L/XL, default M;
    `html[data-text-size]` root scaling, `body` at `1rem`, persisted in
    `localStorage['virtual-ca.textSize.v1']`) with radiogroup/arrow-key semantics. Header gains
    a configured-model chip; composer hint shows model + context window; Ask-mode composer adds
    the thinking-budget select (64K/96K/128K/192K/MAX 262,144, disabled in Query mode). Each
    completed Ask memo shows model and total-token badges; Trace adds a model/usage grid
    (total, prompt -> completion, cached tokens, LLM calls, thinking budget); live `llm_call`
    events update the trace grid and terminal `done` pins authoritative totals; `turn_started`
    detail includes the budget. Static/browser smoke confirmed model chip/note, budget selector,
    5-level text-size state and CSP-safe markup (no inline script/style/handlers).
  - **Tests/docs:** new/updated coverage in `tests/unit/clients/test_llm.py`
    (budget payload, window clamp, cache-key separation, validation), `test_llm_stream.py`
    (stream payload budget), `tests/unit/serving/test_agent.py` (budget on answer not updater,
    usage totals, validation), `test_agent_stream.py` (turn_started/trace budget + usage), and
    `tests/unit/web/test_server.py` (capabilities shape, schema presets, budget default/override
    forwarding, validation, static text-size/budget markup). Docs updated in `README.md`,
    `ARCHITECTURE.md` (§5.4 + env/CLI/tests/status), `BENCHMARK.md`, `PLAN.md` (Phase 6) and
    `.env.example` (`LLM_CONTEXT_WINDOW_TOKENS`).
  - **Verification:** **544 passed, 2 skipped** (546 collected; live-gateway tests gated on
    `VIRTUAL_CA_LIVE=1`); coverage **90%** (8,991 statements, 640 missed; 3,326 branches,
    435 partial); `ruff check .` clean; `ruff format --check .` 156 files formatted; `mypy`
    strict 57 source files clean; `node --check` passed on temp `.mjs` copy; local HTTP
    `/api/capabilities` smoke + headless Chrome DOM/screenshot confirmed rendered model chip,
    model/context note, budget selector and 5-level text-size controls. Manual browser
    click-through remains a human checklist item in `PLAN.md`.

- **2026-12-19 - Chat markdown rendering fix (GFM tables, blockquotes, nested lists)**
  - **Cause:** `web/static/app.js` `renderMarkdown` only handled headings (`#`-`####`), code
    fences, hr, flat bullet/ordered lists and paragraphs; pipe-table lines were swallowed into
    paragraphs and printed as raw `| ... |` text (and `#####`/`> quotes`/nested lists likewise
    stayed raw).
  - **Fix:** added a safe GFM pipe-table parser/renderer (`splitMarkdownTableRow`,
    `parseMarkdownTableDelimiter`, `markdownTableAt`, `renderMarkdownTable`) producing
    `div.md-table-wrap > table.md-table` with `thead`/`tbody`/`tr`/`th`/`td` and
    left/center/right alignment classes (`md-align-*`), inline cell rendering (bold, code,
    clickable citations, links), escaped `\|` handling and padding/truncation to header column
    count; paragraph accumulation now stops at table starts so preceding text no longer
    swallows tables. Added blockquote rendering (`>` with recursive markdown inside), nested
    list parsing with continuations (`consumeMarkdownList`), heading support through `######`,
    and inline italic/underscore emphasis, strikethrough and triple-bold (`<em>`, `<del>`,
    `<strong><em>`) with guards against math/snake_case false positives. All output still built
    with `document.createElement`/text nodes (no `innerHTML`/`eval`, CSP-safe).
  - **Styles:** `.answer-content .md-table-wrap` (bordered, horizontally scrollable wrapper),
    `table.md-table` (compact sans table, header background, row zebra striping, vertical
    column borders, `overflow-wrap:anywhere`, alignment classes), and
    `.answer-content blockquote` (brass left rule/background).
  - **Verification:** static web/CLI tests **46 passed** (`tests/unit/web/test_server.py`
    assertions extended for table/blockquote renderer hooks and CSS); a Node DOM harness
    exercised the extracted renderer for aligned tables, no-outer-pipe tables, escaped pipes,
    non-table pipe paragraphs, column mismatch fallback, blockquotes, nested/continuation lists,
    headings 1-6, code fences, links/citations, inline emphasis/strike/triple-bold without
    false positives, paragraph→table transitions, table→list boundaries and tables nested
    inside list items (12/12 checks); `node --check` passed; a real headless-Chrome preview
    (actual `styles.css` + extracted renderer) confirmed one rendered table, blockquote and
    nested lists with aligned columns/bold/code/citation styling in a screenshot; full
    `pytest -q` **544 passed, 2 skipped**; `ruff check .`/`ruff format --check .` clean and
    strict `mypy` clean. Manual browser click-through remains a human checklist item.

- **2026-12-19 - README split into `docs/` guides**
  - Slimmed root `README.md` (28.4 KB -> 12.9 KB) to the overview/quickstart/user-guide landing
    page and moved detailed sections without losing content into `docs/CONFIGURATION.md`,
    `docs/LEARNING.md`, `docs/SERVING.md`, `docs/WEB_UI.md`, and `docs/KB_TRANSFER.md`.
  - Removed README duplication with existing canonical docs: configuration now links
    `docs/CONFIGURATION.md` + `.env.example` + `ARCHITECTURE.md` §7; test commands link
    `BENCHMARK.md`; official references link `ARCHITECTURE.md` §11. Preserved README anchors
    `#data-availability` and `#prepare-documents` used by `data/examples/` READMEs.
  - Updated `AGENTS.md` authoritative-documents and repository-layout sections. Docs-only change;
    no source/test code modified.

- **2026-12-19 - User-facing narrative cleanup**
  - Reframed docs around the release story: the main agent version is in production; this
    repository is a simplified reference release for patterns & practices.
  - Removed internal phase/process wording from user-facing docs (`README.md`,
    `ARCHITECTURE.md`, `BENCHMARK.md`), removed the tracked `PLAN.md` phase/progress tracker,
    and dropped the internal bug-story/phase notes from benchmark prose. Updated `AGENTS.md`
    notices/status/layout accordingly.

- **2026-12-21 — Mapping rowspan fix (section 80C lookup / verification investigation)**
  - **Cause:** `documents/tables.py::build_grid` expands vertical Docling spans into repeated rows,
    but `documents/mapping_tables.py::_parse_table_rows` overwrote `rows_by_number` whenever the
    same new-section number reappeared. In the reference bundle, section 123's `row_span=3` cell
    (80C, 80CCC, 80CCE) kept only 80CCE, section 122 kept only 80B, and trailing group-band rows
    with an empty old cell (e.g. 152/153/262) wiped even the last real mapping. No
    `ITA_1961:SEC:80C` node/edge existed, so `resolve_mapping("80C", ITA_1961 → ITA_2025)`
    returned `found=false`; the model searched and found only 80CCE, the draft mentioned `80C`
    (absent from the KB/graph/context), the verifier correctly flagged
    `unsupported_plaintext_mention`, and `answer_repair_v1` produced the "insufficient context"
    answer.
  - **Fix:** repeated section rows are merged into one `SectionMapping` (accumulating old refs;
    contiguous repeated rows keep multi-row evidence), title/remarks prefer the real non-band row,
    and empty-old-cell group-band rows (`A. ...`, `D.-...`, `B-...`) are skipped instead of
    overwriting. Added unit regression in `tests/unit/documents/test_mapping_tables.py` and
    real-bundle assertions in `tests/integration/test_reference_bundle.py`.
  - **Verification:** reference-bundle mapping old refs 566 → 659 (mappings still 536; nodes
    6,706 → 6,774; edges 8,982 → 9,075; 0 rejected); fixed temp-KB lookup
    `resolve_mapping("80C", ITA_1961 → ITA_2025)` returns `found=true`, status `split`,
    `[ITA_2025:SEC:123]` + `[ITA_1961:SEC:80C]`, and a split/stub-disclosing answer passes the
    verifier; full suite **546 passed, 2 skipped**; golden eval **17/17 gates pass**;
    ruff/format/mypy clean.
  - **Local KB repair + force re-learn safety:** `.local_kb` carried earlier failed-Rules-run
    graph damage (193 ITA_2025 section nodes rules-owned stubs; only 349 `MAPS_FROM` edges).
    Stop the UI and re-learned proprietary (`30ad2...`) + bare Act (`d53c...`) with
    `--llm off --force` (5,707 + 7,577 chunks re-embedded, 0 LLM calls; Rules 2026 untouched,
    5,538 chunks); all 536 ITA_2025 sections restored full-text. Running bare Act `--force`
    after proprietary initially dropped 24 `MAPS_FROM` edges from mapping-only sections because
    `delete_by_doc` deleted nodes still referenced by another document's edges; fixed
    `NetworkXGraphStore.delete_by_doc` to retain any node still referenced by another doc's edge
    (ownership reassigned; generalizes shared-Concept rule) + test
    `test_force_act_relearn_preserves_other_doc_mapping_edge`; restored the 24 edges in
    `.local_kb` -> 659 `MAPS_FROM`, 15,836 nodes, 20,487 edges, 13,909 chunks/vectors. Live
    `resolve_mapping("80C", ITA_1961 → ITA_2025)` returns `found=true`, status `split`,
    `[ITA_2025:SEC:123]` + `[ITA_1961:SEC:80C]`; UI server restarted on port 8000.

- **2026-12-21 - Response copy/download actions + thinking-block copy icon (web UI)**
  - `web/static/app.js`: added CSP-safe DOM/SVG icons (`svgIcon` for copy/check/download, no
    `innerHTML`), `copyTextToClipboard` (`navigator.clipboard.writeText` with offscreen-textarea
    `execCommand('copy')` fallback that restores focus/selection), `copyTextWithFeedback`
    (toast + `aria-live` announcement + temporary `Copied`/check-icon state), and
    `downloadTextFile` (Blob `text/markdown;charset=utf-8`, temporary anchor + revoked object URL).
    Each assistant memo card now has a hidden `.memo-actions` response-action group rendered by
    `renderResponseActions` only when `responseMarkdownForTurn` returns a finalized payload:
    completed Ask answers and restored answers copy/download the exact raw Markdown answer
    (including `[uid]` citations); completed Query memos export a Markdown digest of the question
    and retrieved blocks; streaming, stopped, error and empty turns keep actions hidden/cleared.
    Download filenames are safe `virtual-ca-answer-<memo|history>-<YYYY-MM-DD>.md` /
    `virtual-ca-retrieval-<memo>-<YYYY-MM-DD>.md`. Each Thinking block header now has an
    icon-only `.thinking-copy-btn` (`.thinking-head-tools`) that copies only that block's latest
    raw `block.text`, stays disabled until non-whitespace reasoning arrives, and works for live
    streaming blocks (state synced in `processThinkingEvent`) and re-rendered blocks.
  - `web/static/styles.css`: added `.clipboard-proxy`, `.memo-actions`/`.memo-action-btn` (+
    copied state/icon swap), `.thinking-head-tools`/`.thinking-copy-btn` (+ disabled/copied
    states) using existing light/dark tokens and focus-visible/reduced-motion behavior.
  - `tests/unit/web/test_server.py` static assertions extended for response-action/copy/download
    and thinking-copy markers + CSS selectors; DOM harness (8/8 groups) verified streaming/stopped
    hidden vs done/restored/query visible, exact raw Markdown copy, Clipboard API rejection and
    legacy fallback with focus restore and proxy cleanup, failure toast, Markdown Blob/filename,
    and thinking copy disabled-until-text + latest streamed text. `docs/WEB_UI.md` updated.
  - **Verification:** `node --check` passed; `pytest -q` **546 passed, 2 skipped**; `ruff check .`
    clean; `ruff format --check .` 160 files formatted; strict `mypy` clean (57 source files).

- **2026-12-21 - Static asset cache headers (copy buttons appeared missing)**
  - **Cause:** the browser kept a heuristically cached pre-change `/static/app.js`/`styles.css`;
    `StaticFiles` sent `ETag`/`Last-Modified` but no `Cache-Control` (only `/` was `no-cache`),
    so a normal reload could reuse the old module without revalidating and the new response
    actions/thinking-copy controls never appeared even though the server served the new files.
  - **Fix:** `web/server.py` `WebGuardMiddleware` now adds `Cache-Control: no-cache` to
    `/static/*` responses (ETag still yields cheap `304`s); `/api/*` remains `no-store`.
    `web/static/index.html` additionally references `/static/app.js?v=...` and
    `/static/styles.css?v=...` (currently `20261221b`) so an already-open tab with a pre-header
    cached asset gets fresh files on an ordinary reload (no hard refresh/restart needed; `/` is
    already no-cache and served from disk). Response Copy/Download actions moved into the memo
    header (visible immediately without scrolling past long answers; header status follows the
    action group via `.memo-actions:not([hidden]) + .memo-status`) and the asset token bumped.
    Regression assertions added for the static cache headers and the versioned asset URLs;
    `docs/WEB_UI.md` updated.
  - **Live verification:** clean-profile headless Chrome against the running server rendered
    Query memo Copy/Download actions (labels, aria, SVG icons, visible 32px action row) and, on
    a real Ask with thinking enabled, 4 Thinking blocks each with a visible 30x30 copy button
    and 943 reasoning chars; screenshots confirmed both panels. Clipboard writes still require
    a focused browser (headless unfocused copy correctly falls back and reports failure).
  - **Verification:** `tests/unit/web/test_server.py` 21 passed; full suite **547 passed,
    2 skipped**; `ruff check .`/`ruff format --check .` (160 files) and strict `mypy`
    (57 source files) clean.

- **2026-12-21 - Information Pack plan + mandatory/developmental example fixtures (pre-implementation)**
  - Added `PLAN.md` for mandatory/developmental **Information Packs**: separate `pack` CLI
    (`validate/learn/list/show/remove/reset`), whole-pack replacement scoped by `pack_id` (no
    effective-date/supersession semantics), generic deterministic pipeline with
    `annotations.json` links/facts, `InfoPack`/`InfoUnit` graph + `info_unit` retrieval units,
    authority order after statutory tiers, and hard reset back to the statutory-only baseline.
    No runtime/source code changed; `PLAN.md` is the working contract for implementation slices.
  - Added 7 tracked synthetic example packs under `data/examples/packs/` (6 unique `pack_id`s):
    `HRA_EXEMPTION` v1 + v2 (same ID, replacement/revision demo), `EFILING_RETURN_PROCEDURE`,
    `TDS_SALARY_COMPLIANCE` (mandatory); `TAX_SLAB_STRUCTURE` (Docling table),
    `REBATE_MARGINAL_RELIEF`, `ADVANCE_TAX_INSTALMENTS` (developmental). Each pack has
    `pack.json`, a Docling document and `annotations.json`; synthetic/illustrative only.
  - Updated `.gitignore` to track `data/examples/packs/**` while raw bundles stay ignored;
    documented the fixtures in `data/examples/README.md` and `data/examples/packs/README.md`.
  - Verified locally: all 7 packs parse, annotation quotes resolve to exactly one generic unit,
    all statutory anchors exist in `.local_kb/graph.json`, fact values are grounded in quotes,
    and no duplicate fact keys exist. Full test suite not re-run (docs/fixtures only).

- **2026-12-21 - Mandatory/developmental Information Packs implemented**
  - Added `src/virtual_ca/packs/` (`models.py`, `paths.py`, `loader.py`, `unitizer.py`,
    `builder.py`, `agent.py`): safe directory/zip loading, strict `pack.json` +
    `annotations.json` validation, fingerprints, generic Docling heading/table unitization,
    quote resolution, numeric/literal fact grounding, anchor checks, graph nodes/edges
    (`InfoPack`, `InfoUnit`, `CONTAINS`, `SUPPLEMENTS`), pack chunks (`entity_type=info_unit`,
    nullable `statute_code`), replacement with rollback, embedding degradation, session pruning,
    remove and hard reset/orphan sweep.
  - Models/storage: `PackTrack`/`LearningTrack`/`PackRelation`/`InfoUnitKind`, pack metadata on
    `ChunkMetadata`/`ContextBlock`, `AUTHORITY_ORDER` with mandatory/developmental before memory,
    `HardFilters` track/pack_id, `InfoPackRecord`, `info_packs` table (`SCHEMA_VERSION=2`),
    `SQLitePackRegistry`/`PackRegistry`, FTS/Chroma pack fields + filters, cleanup helpers,
    KB export/import counts/required tables updated.
  - CLI/facade: `virtual-ca pack validate|learn|list|show|remove|reset` (remove/reset require
    `--yes`; `--dry-run` previews); `VirtualCA.validate_pack/.learn_pack/.list_packs/.get_pack/
    .remove_pack/.reset_packs`; `learn` rejects pack directories; `stats` exposes pack counts.
  - Serving: `SUPPLEMENTS` expansion (decay 0.85), authority tiers/rendering/compact payloads/
    tool filters + neighborhood `supplements`, serving/repair prompts mark packs supplemental,
    verifier `unattributed_supplement` check.
  - Docs: `PLAN.md` marked implemented with results/demo; `ARCHITECTURE.md` §3.5 + graph/
    retrieval/verifier/CLI/library updates; `README.md` expanded with the three-track overview,
    pack commands/table, layout + `pack.json`/`annotations.json` examples, lifecycle rules,
    hard-reset behavior, example matrix, demo flow and Python API; `docs/LEARNING.md` (pack
    guide + schema); `docs/SERVING.md` (pack retrieval/verification + stats); `docs/WEB_UI.md`
    (supplemental source display); `docs/KB_TRANSFER.md` (schema_version 2, info_packs);
    `BENCHMARK.md` (579 tests, pack coverage).
  - New tests: `tests/unit/packs/{helpers,test_loader,test_builder,test_agent}.py`,
    `tests/unit/serving/test_packs_serving.py`, `tests/unit/test_cli_packs.py`; updated transfer
    schema expectations. Full suite **579 passed, 2 live-skipped**; `ruff check`/`ruff format
    --check` clean; strict `mypy` clean (65 source files). Examples used in tests come from
    `data/examples/packs/`.

- **2026-12-21 - Mermaid system architecture diagram in ARCHITECTURE.md**
  - Added an `Architecture diagram` subsection to `ARCHITECTURE.md` §1 with a GitHub-flavored
    Mermaid flowchart covering statutory learning, generic Information Pack learning, all-local
    embedded LTM (`ChromaDB`, NetworkX `graph.json`, SQLite `fts.db`/`sessions.db`), the Serving
    Agent tool/retrieval/verification/repair loop, session STM (`session_updater_v1`), transport
    interfaces (CLI, Python facade, optional web UI/SSE), KB export/import, and the external
    embeddings/LLM gateway. Diagram syntax validated with the Mermaid parser.

- **2026-12-21 - Optional MCP server (Streamable HTTP)**
  - **Dependencies/config:** `[mcp]` extra (`mcp>=2.3,<3`, official MCP Python SDK v2 `MCPServer`;
    mypy override; sdist includes `PLAN.md`), CI installs `".[dev,web,mcp]"`; config adds
    `MCP_HOST=127.0.0.1`, `MCP_PORT=8001`, `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`
    (`.env.example` updated); shared `net.py` (`is_loopback_host`, re-exported from `web/__init__.py`)
    and `serving/validation.py` (request limits/validators shared by web schemas + MCP tools).
  - **Facade/agent helpers (additive, read-only):** `ServingAgent`/`VirtualCA` gained
    `hybrid_search`, `get_chunk`, `section_neighborhood`, `resolve_mapping`; `VirtualCA.get_session`
    (non-creating) and `VirtualCA.list_documents`. Existing query/ask/streaming behavior unchanged.
  - **MCP package (`src/virtual_ca/mcp/`):** `__init__.py` (`McpOptions`/constants, stdlib-only),
    `prompts.py` (`SERVER_INSTRUCTIONS`, `GUIDE_MARKDOWN`, 3 static prompt templates),
    `tools.py` (10 strict Serving-only tools with `ToolAnnotations`, `extra="forbid"` schema
    patching, `content_truncated` 1,600-char block cap, pack/provenance fields, exact LLM-disabled
    error, per-session `asyncio` locks, sanitized `ToolError`s, no reasoning), `resources.py`
    (5 static resources + 3 templates; pack detail strips hash/path keys), `server.py`
    (`MCPServer` + Starlette app, stateless JSON Streamable HTTP at `/mcp`, `GET /` index,
    262,144-byte body limit, explicit `TransportSecuritySettings`, `McpGuardMiddleware` generic
    JSON-RPC-shaped 500, lifespan close), `runner.py` (uvicorn runner/banner/`KeyboardInterrupt`→0/
    bind failure→1, closes `VirtualCA`).
  - **CLI:** `virtual-ca mcp [--host] [--port] [--allow-remote]`; blank host/non-loopback without
    `--allow-remote` exit 2; lazy import with exact `pip install -e ".[mcp]"` hint on missing extra.
  - **Tests:** `tests/unit/mcp/{helpers,conftest,test_tools,test_resources_prompts,test_server,
    test_runner}.py`, `tests/unit/test_cli_mcp.py`, `tests/unit/serving/test_mcp_facade.py`,
    config MCP tests in `tests/unit/test_config.py`, `tests/integration/test_live_mcp.py`
    (`VIRTUAL_CA_LIVE=1`-gated). `scripts/integration_check.py` adds an optional MCP SDK-client
    smoke step (`--skip-mcp`; skipped when `[mcp]` is missing) with offline tests in
    `tests/unit/test_integration_script.py`.
  - **Docs:** new `docs/MCP.md`; `README.md` overview/install/MCP section; `ARCHITECTURE.md` §5.5,
    diagram, invariant #12, §6.2/§7/§8/§9/§10; `AGENTS.md`; `docs/CONFIGURATION.md`,
    `docs/SERVING.md`, `docs/WEB_UI.md`; `BENCHMARK.md`; `data/examples` pack README links updated;
    `PLAN.md` marked implemented with results.
  - **Verification:** **682 passed, 3 live-skipped** (685 collected; live-gateway tests gated on
    `VIRTUAL_CA_LIVE=1`: 2 live-client + 1 live-MCP); `ruff check .` clean; `ruff format --check .`
    196 files formatted; strict `mypy` clean (73 source files); coverage **90%** (11,005
    statements, 789 missed; 3,938 branches, 534 partial); golden eval
    `tests.eval.runner --reference --report tests/eval/eval_report.json` **all 17 gates pass**;
    wheel contains 6 `virtual_ca/mcp/*` modules + `[mcp]` extra metadata; live
    `scripts/integration_check.py` PASS including `mcp_smoke` (initialized `virtual-ca 0.1.0`,
    10 tools, query 11 blocks, verified `ask` with 9 citations, session persisted 2 turns and
    reset); live `tests/integration/test_live_mcp.py` passed.

- **2026-12-22 — Model aliases updated (`local-embeddings`, `local-llm`)**
  - Updated defaults/configuration: `Settings.embedding_model` and `EMBEDDING_MODEL` →
    `local-embeddings`; `Settings.llm_model` and `LLM_MODEL` → `local-llm` (updated local `.env`,
    `.env.example`, client docstrings, tests/contracts, docs and plan examples; added config
    default assertions). Embedding dimension stays 2,560.
  - Live gateway validation: `/models` lists both aliases (16 models). `local-embeddings` and
    legacy `qwen3-embedding-4b` returned identical 2,560-dim vectors for 3 documents + an
    instructed query (max absolute difference `0.0`; gateway reports underlying model
    `qwen3-embedding-4b`, metadata Qwen3 Embedding 4B). `local-llm` chat, JSON mode, forced tool
    call (`echo_value`) and SSE streaming (content + reasoning deltas) all passed; gateway
    metadata reports 393,216 context with `function_calling`/`reasoning`/`structured_output`
    (display name Mistral 5 Nano (Basalt)); legacy `qwen3.8-flash-next` now returns 404
    `model_not_found` from the gateway.
  - Existing `.local_kb` validated unchanged with the new aliases (13,909 chunks = vectors,
    3 documents): `resolve_mapping("80C", ITA_1961 → ITA_2025)` returns split
    `ITA_2025:SEC:123` / `ITA_1961:SEC:80C`; query top hit `ITA_2025:SEC:123`; grounded `ask`
    verified (0 hard failures, 2 citations, model `local-llm`); UI SSE `ask` through
    `/api/chat/stream` verified with terminal `done` (model `local-llm`). Stale `ui`/`mcp`
    processes started before the `.env` update had cached `qwen3.8-flash-next` (UI 404); both were
    restarted with the new config — `/api/capabilities` now reports `llm_model: local-llm`.
  - Verification: **683 passed, 3 live-skipped** (686 collected); `ruff check .` clean;
    `ruff format --check .` 196 files formatted; strict `mypy` 73 source files clean;
    `scripts/integration_check.py` **PASS** (`models_endpoint` `local-llm` listed, `llm_smoke`
    JSON + tool, `llm_stream` 27 content / 64 reasoning deltas, `embeddings_dim` 2,560,
    `mini_learn_ask` verified with 2 citations / 0 repairs, `mcp_smoke` verified `ask` with 6
    citations).

- **2026-12-22 — AnythingLLM tax-agent workflow tuning (batched lookup, tool/length budgets)**

  - Updated `custom/agents/anythingllm/SYSTEM_PROMPT.md`: strict per-turn budget of one research call plus at most one batched lookup call (2 tool calls total), no expansion/re-fetch of already-shown evidence or listed `[GAP]`s, and a concise answer target of ≤1,100 words (hard ceiling ~1,600 words / 10,000 chars).
  - Updated `virtual-ca-kb-lookup/handler.js`: `chunk`/`mapping` accept up to 6 comma-separated UIDs/sections per call, `neighborhood` up to 4; compact per-block caps (lookup output ≤20k chars, per-block cap 12k) and `ask` documented as optional only. Updated `virtual-ca-tax-research/handler.js`: 18 evidence blocks / 13.5k evidence chars / 2k per block / 30k final slice, and heading-only section lead blocks omitted when operative text lives in child sub-units. Synced `plugin.json`, READMEs, `README.md`, `INSTALL.md` (including measured live-run notes and the AnythingLLM reasoning-wrapper caveat) and extended `tests/smoke.mjs` assertions.
  - Verification: `node --check` passed on both handlers and smoke harness; `node tests/smoke.mjs` live MCP smoke passed (all assertions; 18,821 chars / 4,019 ms). Installed skill copies under AnythingLLM `storage/plugins/agent-skills/` are byte-identical to source (handler/plugin/README SHA-256 checked).
  - Installed AnythingLLM runtime limits (`AGENT_MAX_TOOL_CALLS=4`, `GENERIC_OPEN_AI_MAX_TOKENS=32768` in AnythingLLM storage `.env`), updated workspace 15 `openAiPrompt` in `anythingllm.db` to the exact 9,380-char/57-line prompt (SHA-256 prefix `1046e6ea3869`), restarted AnythingLLM, and kept a consistent DB/env/skills backup.
  - Live API `@agent` run on the same full FY 2026-27 computation as chat 197: 473.2 s metrics / 482.4 s wall (from 1,040.7 s), completion 24,843 tokens (from 54,427), prompt 36,743 (from 429,693), visible final answer 4,175 chars / 617 words (from 7,063 chars), exactly 2 tool calls (research + one batched lookup of 6 UIDs) vs ~26 calls/max-tool warnings. Logs confirm both skills attached, reranker 40→15 tools in 3.7 s, and no max-tool-call warnings; visible answer includes conditional computation, `[GAP]` surcharge disclosure, mapping statuses and `[uid]` citations. Deterministic audit: all 14 cited `[uid]` values resolve to full-text chunks in `.local_kb`, graph mapping types match, prior-Act targets are stubs, and arithmetic/rounding reconciles.
  - Raw AnythingLLM response still contains a 77,155-char wrapped reasoning block before the final answer (total stored text 81,345 chars; AnythingLLM adds think tags): diagnosed as AnythingLLM's own `GenericOpenAiLLM.handleStream` wrapping gateway `reasoning_content` for its reasoning UI, not skill/MCP leakage (skills never request/print reasoning). Gateway accepts `reasoning_budget_tokens` (64 → 65 reasoning tokens) but ignores `reasoning_effort` and advertises no `reasoning_efforts`, so AnythingLLM's per-chat reasoning control is unavailable without vendor/provider changes; vendor files were left unmodified.

- **2026-12-22 — AnythingLLM custom agent skills package (`custom/agents/anythingllm/`)**
  - Added copy-only AnythingLLM custom skill package (no changes to Virtual CA runtime or AnythingLLM storage):
    `virtual-ca-tax-research` (hubId `virtual-ca-tax-research`; deterministic retrieval dossier over the
    local MCP server using `get_stats`, `hybrid_search`, `query_context`, `resolve_mapping`,
    `get_section_neighborhood`, and `virtualca://chunks/{uid}` full-text resources; topic detection/coverage
    checks for new-regime slabs, ESOP/17/73, salary/19, STCG 111A/196, LTCG 112A/198, dividend/interest
    92/93, surcharge/marginal relief, rebate 87A/156, cess, rounding 516, holding period; bounded ≤26
    blocks / 26k evidence chars; explicit stub/mapping/pack/truncation flags and gaps) and
    `virtual-ca-kb-lookup` (hubId `virtual-ca-kb-lookup`; actions `chunk` full/compact, `mapping` auto/explicit
    direction, `neighborhood`, filtered `search`, optional `ask`, `stats`). Both follow AnythingLLM
    `skill-1.0.0` manifests (`plugin.json`, `handler.js`, bundled `mcp-client.js`; setup arg
    `VIRTUAL_CA_MCP_URL` default `http://127.0.0.1:8001/mcp`; 3 examples each), always return strings in
    try/catch, validate inputs before MCP calls, never expose reasoning/thinking/trace, and are read-only
    against the KB.
  - Added `SYSTEM_PROMPT.md` (recommended AnythingLLM agent/workspace system prompt: research-first,
    exact `[uid]` citations, step-wise computation order, gap/unverified input handling, disclosures,
    no-reasoning discipline), `README.md`, `INSTALL.md` (Desktop/Docker/local copy paths/commands, URL and
    Docker networking notes, Agent Skills enablement, prompt placement, testing/troubleshooting), per-skill
    READMEs, and `tests/smoke.mjs` live handler smoke harness.
  - Verified against live MCP: `node --check` on handlers/client; `tests/smoke.mjs` all checks pass
    (validation errors, lookup actions incl. full chunk s.73 and mapping 111A/80C/202, filtered search,
    neighborhood, full FY 2026-27/AY 2027-28 scenario dossier with expected UIDs and mapping lines, no
    reasoning fields). Current live KB dossier correctly flags `[GAP]` for surcharge rate table rows
    (First Schedule table text absent from loaded chunks) while retrieving marginal-relief/rebate/cess/
    STCG/LTCG/ESOP evidence; optional `ask` action verified returning a server-verified answer with
    citations when `local-llm` is configured.

## Delivery checklist

- [x] **Architecture v3.1** — Offline dual-loop Learning/Serving design + six review fixes folded into docs/env
- [x] **Architecture v3.2** — All-local embedded storage only: Postgres/AGE/pgvector + Docker removed; ChromaDB + NetworkX + SQLite in-process
- [x] **Foundation** — config (v3.2 envs), models, storage Protocols, local backend (Chroma/NetworkX/SQLite FTS + registry/ledger/STM tables) + tests
- [x] **Clients + Offline Loader** — embeddings + LLM (retry/cache/JSON/tools), offline smart bundle loader, table pre-parser, baseline segmenter, fixtures/tests
- [x] **Deterministic Learning Core** — table state machine, UID normalization, hierarchy segmentation (provisos/explanations), extractors (`MAPS_FROM`, xrefs, rules/forms, amendments, stubs), ledger, `learn --llm off`
- [x] **Learning Agent + LTM Commit** — 3 learning prompts, validation gate, contextual embeddings + LTM commit, `learn` CLI (auto/off/full, dry-run, budget), review queue
- [x] **Serving Agent + STM** — deterministic prep, RRF + soft boost + 1-hop expansion + small-to-big hydration, tools, Serving Agent, deterministic verifier + conditional repair, `session_updater_v1`, CLI `query`/`ask`/`chat`/`stats`, golden eval Hit@8 ≥ 0.90 gate
- [x] **Evaluation, hardening & live integration** — expanded golden eval + reference bundle eval, tuning, `structure_repair_v1` deferred/not needed, `scripts/integration_check.py`
- [x] **Phase 0-1** — sanitized normalized reference bundle (`bundle.json` + `metadata.json`), gov bare Act + Rules 2026 onboarding, reference consumers updated, normalized bundle re-learned
- [x] **Phase 2** — bare-act/rules/forms/ordinal-schedule segmentation, Rule/Form extraction, merge/stub invariants, embedding batching, gov eval + fixtures + regression
- [x] **Phase 3** — KB export/import (`kb_meta.json`, `export-kb`/`import-kb`, `VirtualCA.export_kb`/`import_kb`, `storage/local/transfer.py`) with validation, atomic swap/rollback, session handling, round-trip/cache-reuse/error tests
- [x] **Phase 4** — docs (`README.md`, `ARCHITECTURE.md`, `BENCHMARK.md`, `AGENTS.md`, bundle READMEs); earlier bundle/gov/KB plan retired after completion (the file now tracks the local web UI plan)
- [x] Data trim — move all local `.zip` + source PDFs to git-ignored `.archive/`, keep `data/examples/` runtime-only (JSON + metadata, still git-ignored)
- [x] Bundle layout — rename reference bundle to `income-tax-bare-2025-india/proprietary/`, track act/rules READMEs + proprietary `.gitkeep`, keep raw processed data git-ignored, update README disclosure (non-commercial case-by-case offer)
- [x] Local web UI + streaming - optional `[web]` extra, `virtual-ca ui` CLI, FastAPI/SSE server, zero-build frontend with toggleable thinking/trace/sources/session/raw panels, `LLMClient.chat(stream)`, `ServingAgent.ask_stream`, CI `".[dev,web]"`, docs, tests, live integration + local HTTP/SSE smoke (manual browser click-through remains a human checklist item)
- [x] Web UI refinements - five-level persisted text size (XS/S/M/L/XL, default M), model name + token usage readouts (`llm_model`, per-memo totals, Trace usage grid, `trace.usage`/`trace.model`), thinking-budget presets 64K/96K/128K/192K/MAX 262,144 wired UI -> API -> agent -> gateway `reasoning_budget_tokens` with context-window-safe `max_tokens`; tests/docs/local HTTP + headless Chrome smoke; manual browser click-through remains a human checklist item
- [x] Response actions & thinking copy - Copy/Download buttons on finalized Ask/Query/restored responses (raw Markdown answer or retrieval digest, `.md` download, clipboard fallback, hidden while streaming/stopped/error) and icon-only Copy button on Thinking blocks (raw latest reasoning text, disabled until text); CSP-safe DOM/SVG, tests, DOM harness, docs
- [x] Information Packs (mandatory/developmental) - plan + 7 example fixtures (`PLAN.md`, `data/examples/packs/`), generic pack pipeline (`packs/`), `pack` CLI, `info_packs` registry (schema v2), replacement/rollback, remove/hard reset/session pruning, serving authority/expansion/verifier integration, KB transfer, docs + tests (579 passed, 2 live-skipped)
- [x] MCP server (Streamable HTTP) - optional `[mcp]` extra, `virtual-ca mcp` CLI, stateless JSON `/mcp` app with SDK DNS-rebinding allowlist + `--allow-remote` gate, 10 Serving-only strict tools (incl. grounded `ask`, sessions, stats), 8 resources (incl. full `chunks/{uid}`), 3 static prompt templates, no reasoning exposure, shared validation helpers, docs (`docs/MCP.md` + ARCHITECTURE §5.5/README/AGENTS/BENCHMARK), integration MCP smoke + live test, full verification
- [x] Model alias config - default/`.env` model IDs updated to `local-embeddings` (Qwen3 Embedding 4B, identical vectors) and `local-llm`; tests/docs updated, existing `.local_kb` query/ask/UI SSE validated, stale UI/MCP processes restarted, 683 passed + live integration PASS
- [x] AnythingLLM custom agent skills - package under `custom/agents/anythingllm/` (virtual-ca-tax-research + virtual-ca-kb-lookup, SYSTEM_PROMPT/README/INSTALL, live smoke test) using local Virtual CA MCP retrieval/full-chunk resources; installed/synced locally in AnythingLLM storage with runtime limits and workspace prompt; live API `@agent` run verified
