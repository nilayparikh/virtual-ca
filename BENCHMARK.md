# BENCHMARK.md — Tests, Golden Evaluation & Real-Bundle Benchmarks

Measured locally on Windows (Python 3.10.11, repo `.venv`) on 2026-12-21; live `.local_kb`
learning completed 2026-12-19. All metrics below
are reproducible from this checkout; commands are listed with each section. The reference
eval is optional (it runs only when the git-ignored bundles under `data/examples/` are present)
and uses an offline deterministic 64-dim lexical embedder, so the numbers are a conservative,
model-independent lower bound for the live 2,560-dim `local-embeddings` (Qwen3 Embedding 4B)
embeddings.

## Quick verification commands

```powershell
# Tests, lint, formatting, strict typing
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pytest --cov --cov-report=term-missing

# Full golden eval (synthetic corpus + real reference + gov act/rules when present)
.\.venv\Scripts\python.exe -m tests.eval.runner --reference --report tests/eval/eval_report.json

# Optional live gateway smoke (set VIRTUAL_CA_LIVE=1; needs .env credentials)
.\.venv\Scripts\python.exe -m pytest tests/integration/test_live_clients.py tests/integration/test_live_mcp.py
.\.venv\Scripts\python.exe scripts\integration_check.py
```

## 1. Test suite and static checks

| Check | Result |
|---|---|
| `pytest` (unit + integration + eval tests) | **683 passed, 3 skipped** (686 collected; the 3 skips are live-gateway tests gated on `VIRTUAL_CA_LIVE=1`: 2 live-client + 1 live-MCP) |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 196 files already formatted |
| `mypy` (strict, `src/`) | Success: no issues in 73 source files |
| Coverage (`pytest --cov --cov-report=term-missing`) | **90%** (11,005 statements, 789 missed; 3,938 branches, 534 partial; branch coverage enabled) |
| Real-bundle integration regression (`tests/integration/test_reference_bundle.py`) | **7 passed** (proprietary reference bundle, gov bare Act, gov Rules 2026) |
| Live gateway integration (`scripts/integration_check.py`, latest live run) | Models (`local-llm` listed) / chat+JSON+tool / streaming deltas / embeddings (2,560 dims) / mini-learn / query / streamed ask / session all passed; MCP Streamable HTTP smoke (official SDK client, ephemeral loopback port) passed: 10 tools, query 11 blocks, verified `ask` with 6 citations, STM session persisted (2 turns) and reset, capabilities resource; keys redacted |
| Local web UI smoke (`virtual-ca ui` + HTTP/SSE) | Static assets + headers/CSP, `/api/capabilities`, `/api/stats`, session create, query SSE (`turn_started,stage,stage,done`), live ask with `--allow-thinking` (`answer_delta`, `thinking`, `llm_call`, `tool_call/result`, `verification`, `stm_update`, terminal `done`) all passed; refinement smoke confirmed the model chip/note, independent Low/Mid/High thinking-level selector and five-level text-size control in served assets and headless Chrome DOM/screenshot |
| MCP server smoke (`virtual-ca mcp` + official SDK client) | Stateless JSON `/mcp` initialize + `tools/list` (10 annotated tools), resources list/templates/read (8 resources), prompts list/get (3 templates), strict-arg rejection, content cap/`content_truncated` + full chunk resource, DNS-rebinding Host/Origin allowlists (421/403), 413 body limit, security headers, generic 500; live MCP test (`tests/integration/test_live_mcp.py`) passed with `VIRTUAL_CA_LIVE=1` |

Additional coverage includes Docling marker restoration, dynamic embedding request budgeting,
bare-act/rules/forms/ordinal-schedule segmentation, nested clause UIDs, Rule/Form graph extraction
and cross-statute defaults, footnote variants, FTS metadata-preserving merge, NetworkX stub
no-downgrade, loaded-rule/form vs genuinely-missing stub verification, gov act/rules real-bundle
regression, and KB export/import round trips (directory and zip) with stats/query parity,
unchanged-learn skip, forced re-learn with 0 new LLM calls (cache reuse), session handling,
validation/error paths, rollback, and CLI/facade coverage.
The local web UI / streaming feature adds `MockTransport` SSE streaming tests (content/reasoning
deltas, fragmented tool calls, cache parity, non-SSE fallback), `ask_stream` event-order/thinking
gate/ephemeral isolation/cancellation tests, FastAPI app tests (capabilities, sessions, SSE
bridge, validation/limits, Origin guard, busy lock, generic 500, static assets + CSP/no-inline),
SSE envelope/heartbeat tests, and CLI `ui` + uvicorn runner tests. UI tests cover reasoning-effort
payload/cache-key, agent effort forwarding + `trace.usage` token totals,
capabilities/default/override/validation, static model/token/text-size/thinking-level markup, and the safe
markdown renderer (GFM pipe tables with alignment/escaped pipes/inline citations, blockquotes, and
nested lists). The frontend is zero-build static files (no Node toolchain in CI). Mandatory/
developmental Information Packs add 32 tests covering pack directory/zip loading and safety,
generic Docling unitization + tables, annotation quote/anchor/fact-grounding validation, whole-pack
replacement with rollback, embedding degradation, per-track/full hard reset with orphan sweep and
session-memory pruning, KB export/import round-trip, serving authority/rendering/tools/verifier,
and all `pack` CLI flows (using the seven fixtures in `data/examples/packs/`).
The optional MCP server adds tests for the 10 strict tools (annotations, `extra="forbid"`
schemas, `ask` with/without session, `query_context`, filters, parent-document-expanded chunks, neighborhood,
mapping, session locks, `get_stats`, LLM-disabled exact error, content cap + full chunk resource),
8 resources (sanitized pack/documents/session/chunk), 3 static prompts, transport security
(loopback allowlists, `--allow-remote` gate/warning, extra allowlists, wildcard warning, 421
Host / 403 Origin / 413 body / headers / stateless JSON), guard middleware generic 500, CLI
`mcp` parser/gates/lazy-extra hint, runner banner/bind-failure/shutdown, read-only facade
helpers, integration MCP smoke (`scripts/integration_check.py`) and the `VIRTUAL_CA_LIVE=1`
live MCP test.

## 2. Golden evaluation (`tests/eval/eval_report.json`)

All **17 gates pass** (`overall_passed: true`). Retrieval latency is measured per query on the
offline synthetic KB; the reference/gov KBs run the same in-process Chroma + NetworkX + SQLite
FTS5 pipeline.

| Benchmark | Cases | Hit@8 | MRR | Mapping-pair recall | p50 / p95 latency |
|---|---:|---:|---:|---:|---:|
| Synthetic corpus retrieval (6 categories) | 34 | **1.000** (34/34) | **0.919** | **1.000** (9/9) | 14.2 / 17.2 ms |
| Reference ITA_2025 bundle (deterministic learn) | 27 | **0.963** (26/27) | **0.890** | **1.000** (17/17) | 90.5 / 139.0 ms |
| Gov ITR_2026 rules/forms + ITA_2025 schedules | 13 | **1.000** (13/13) | **0.769** | n/a | 121.1 / 172.9 ms |

Per-category retrieval:

- Synthetic: conceptual 2/2, direct_lookup 10/10, mapping 9/9, notes_applicability 6/6,
  rates_thresholds 2/2, rules_forms 5/5.
- Reference ITA_2025: direct_lookup 11/12, mapping_direct 6/6, mapping_split 3/3,
  mapping_merged 3/3, mapping_new 3/3. The single miss is `ref-r2` ("Define accountant under the
  Income-tax Act, 2025"), which ranks section 172 first and puts the relevant definition child
  unit just outside the top 8 in the offline lexical-embedding proxy.
- Gov rules/forms/schedules: rule_lookup 5/5, form_lookup 4/4, schedule_lookup 4/4.

Other gated metrics (all **1.000** / PASS):

| Metric | Result |
|---|---|
| Scripted multi-turn dialogue verification pass rate | 1.000 (10 turns / 5 scripts) |
| Citation resolution rate | 1.000 (12/12) |
| Unsupported claim rate | 0.000 |
| Mapping-flag completeness | 1.000 (1 case) |
| Incomplete-source disclosure accuracy (`stub_disclosure_accuracy`) | 1.000 (2 cases) |
| STM slot accuracy | 1.000 (20/20) |
| Follow-up resolution (working-memory proviso) | 1.000 (1/1) |
| Hot-path LLM call budget | 1.000 (max 2 calls, 1 self-correction/repair) |
| Table classification (deterministic heuristic) | 1.000 (10/10) |
| Learning proposal safety | 1.000 (29 accepted / 0 rejected / 0 review) |
| Scripted learning job | 4 LLM calls, 48 prompt / 24 completion tokens, $0.000019, 132.0 ms |

Gates: `retrieval_hit_at_8`, `retrieval_mapping_pair_recall`, `query_p50_under_1s`,
`verification_pass_rate`, `citation_resolution_rate`, `unsupported_claim_rate`,
`mapping_flag_completeness`, `stub_disclosure_accuracy`, `stm_slot_accuracy`,
`follow_up_resolution`, `hot_path_call_budget`, `table_classification_accuracy`,
`learning_proposal_safety`, `learning_no_rejects`, `reference_hit_at_8`,
`reference_mapping_pair_recall`, `gov_rule_form_schedule_hit_at_8`.

## 3. Real-bundle learning benchmarks

Deterministic learning (`--llm off`) over the three git-ignored bundles (all proposals validated,
**0 rejected**):

| Bundle / statute | Unit coverage | Chunks | Graph nodes | Graph edges | Notes |
|---|---|---:|---:|---:|---|
| Proprietary reference bundle (`ITA_2025` publication with comparative-mapping tables) | **493 anchored sections**, 30 chapters, 16 schedules, 5,198 sub-units, **536/536 mapping rows**, 566 `MAPS_FROM` | 5,707 | 6,706 | 8,982 | **43/43 rotated/garbled schedule mapping tables flagged degraded and excluded**, never invented; nested clauses split with unique deterministic UIDs |
| Bare gov Act 2025 (as amended by FA 2026) | **536/536 sections**, 22 chapters, 16 schedules, 0 mappings | 7,577 | 7,670 | 10,000 | Bare-act title-stitch + `N. Title` headers; 0 coverage warnings |
| Notified Income-tax Rules, 2026 | **333 rules**, **138 forms**, 3,708 sub-units, 850 tables | 4,179 | 4,446 | 5,301 | Rules before first `FORM NO.` boundary; form descriptions + table attachments; monotonic expected rule sequence with no missing coverage warnings |

The three bundles are incrementally learnable into one local KB in the order proprietary
reference bundle → bare Act → Rules: deterministic re-learn preserves LLM enrichment and mapping
metadata, and stub no-downgrade keeps loaded Rule/Form nodes full-text while retaining provenance
updates.

### Live `.local_kb` learning results

All three bundles are committed in one local embedded KB in order proprietary reference bundle →
bare Act → Notified Rules 2026. Final `virtual-ca stats --json`: **3 documents, 13,909 chunks,
13,909 vectors, 15,768 graph nodes, 16,318 graph edges** — 536 sections, 333 rules, 138 forms,
16 schedules, 1,039 table facts, 1,359 memory notes, 1,175 concepts. A Rules/Form query smoke test
(ITR_2026 Rule 30) returns full-text blocks (`has_full_text: true`).

| Bundle | Learn mode | Chunks / embeddings | Graph nodes | Graph edges | Key results |
|---|---|---:|---:|---:|---|
| Proprietary ITA_2025 reference bundle | `--llm off --force` | 5,707 / 5,707 | 6,706 | 8,982 | 493 sections, 30 chapters, 16 schedules, 5,198 sub-units, **536 mappings / 566 `MAPS_FROM`**, 43 degraded tables excluded, **0 rejected** |
| Bare gov ITA_2025 Act | `--llm off` | 7,577 / 7,577 | 7,670 | 10,000 | **536/536 sections**, 22 chapters, 16 schedules, 7,025 sub-units, 2,337 cross-references, 7 cross-reference-cap warnings, **0 rejected** |
| Notified Income-tax Rules 2026 | `--llm auto --force` (replayed from cache) | 5,538 / 5,538 | 6,983 | 8,390 | **333 rules, 138 forms**, 3,708 sub-units, 1,123 cross-references; **320 rules enriched** (1 auto-skipped, 12 rejected), **1,039 table facts**, 53 table links, 1,443 accepted concept links, 1,359 memory notes, 383 pending review items, 8 table-attachment size-cap warnings |

Rules 2026 LLM enrichment detail:

- Initial enrichment made **1,198 LLM calls** (85 `table_classifier_v1` batches, 779
  `table_facts_v1` calls, 334 `section_enricher_v1` calls) using **1,591,543 prompt + 3,841,775
  completion tokens** (~$2.16 estimated) within the 1,500-call budget. A repeated run replayed all
  1,198 responses from the LLM cache with **0 new LLM calls** and committed.
- Proposal gates: **2,169 accepted** (810 tables classified + 1,039 table facts + 320 rule
  enrichments), **357 rejected**, **26 flagged for review** (20 low-confidence classifier
  fallbacks + 6 low-confidence table facts); rejected plus review items populate the
  **383-item** review queue. Rejections are **292 malformed JSON outputs from 4,096-token
  truncations** (2 classifier batches, 280 table-fact calls, 10 rule calls) and **65 validation
  failures** (45 table/link evidence quotes, 12 invalid form identifiers, 6 invalid rule
  identifiers, 1 section evidence quote, 1 schema error); nothing unvalidated is committed.
- The proprietary reference bundle was learned deterministically (`--llm off`) without LLM
  enrichment.

## 4. Why these benchmarks outperform generic RAG on legal and complex structured documents

Legal corpora are not ordinary prose: a section can run for dozens of pages across tables,
provisos, explanations and nested `(a)/(i)` clauses; a mapping table is a structured legal
crosswalk; section 2(92) and Rule 163(1)(a)(x) are exact identifiers, not fuzzy concepts; and a
wrong prior-law claim is a factual/legal error. Generic length-based chunking + dense vector RAG
loses precisely this structure. Virtual CA puts deterministic structure and legal-aware retrieval
first, and uses the LLM only behind validation gates:

1. **Deterministic parsing owns structure and facts.** Comparative mapping tables use a row state
   machine (banner/header rows, chapter bands, blank-cell forward-fill across pages/tables,
   bracket wraps, merged cells) recovering **536/536 rows** and safely excluding **43** rotated
   tables instead of hallucinating mappings from garbled grids. Bare-act title-stitching recovers
   **536/536** sections; rules segmentation resolves **333** rule units and **138** `FORM NO.`
   forms (ending the rule region at the first form/appendix) without coverage gaps. Nested clause
   splitting and deterministic UID suffixing keep every child unit uniquely addressable.
2. **Small-to-big (parent-document) hierarchical retrieval.** Sub-sections, provisos,
   explanations and clauses are indexed for precise lexical/semantic matching, but a child hit
   automatically expands to its parent section/rule and sibling provisos/explanations before
   reaching the agent. This avoids both extremes of naive RAG: diluted multi-page section
   embeddings and naked clauses taken out of context.
3. **Hybrid lexical + dense + graph retrieval with legal signals.** Vector + SQLite FTS5 BM25
   (`title=5`, `context_header=2`, `content=1`) results fuse with Reciprocal Rank Fusion (RRF,
   k=60), a deterministic title-overlap boost, and a ranking-only applicability boost. Citation
   extraction deterministically
   seeds exact section / rule / form / schedule / sub-section UIDs, mapping queries seed both
   current and prior-law targets, and 1-hop typed graph expansion brings in mapped provisions,
   rules, forms and cross-references with edge-type decay. Exact identifiers and legal crosswalks
   therefore rank even before an LLM sees the question.
4. **Structure-aware contextual enrichment.** LLM enrichment (`table_classifier_v1` batched
   ≤ 10 tables, `table_facts_v1`, generalized `section_enricher_v1` with `unit_kind`) proposes
   contextual headers, applicability flags, concepts, implicit links and summaries only after
   schema, UID, evidence-quote and numeric-grounding validation; rejected/low-confidence items go
   to the human-in-the-loop review queue. Applicability is never a hard LLM-derived filter:
   boolean flags apply as a post-retrieval ranking-only boost, preserving recall.
5. **Incremental multi-statute memory that does not corrupt itself.** Chunk indexing merges new
   deterministic content over prior LLM-enriched metadata (LLM headers/applicability win,
   `has_full_text` is OR-ed, sources are unioned), and graph upserts never downgrade a loaded node
   to an unloaded/stub node. Re-learning a bundle is idempotent, `--force` reconciles stale content, and indexing
   Rules 2026 after the Act fills Rule/Form stubs with full text without losing mapping/LLM
   metadata.
6. **Deterministic verifier/critic and incomplete-source disclosure.** Every `[uid]` citation is
   resolved (`citation_resolution 1.000`), plain-text legal mentions are checked against the union
   of context UIDs, 1-hop graph neighbors and verbatim context text, split/merged/omitted mapping
   statuses and incomplete-source (`has_full_text=false`) disclosures are enforced, and
   self-correction/repair runs only on hard failure. Disclosure wording fires only when the text
   is genuinely missing (e.g. `ITR_1962`), not for loaded `ITR_2026` rules/forms — a key
   correctness property for tax material.
7. **Evaluation that mirrors legal work.** Beyond section lookup and conceptual questions, the
   suite measures mapping-pair recall (new↔old provisions), multi-turn profile/working-memory
   follow-ups ("what does the second proviso say?"), incomplete-source/mapping disclosure,
   rule/form/schedule retrieval on real gov bundles, table-classification accuracy and proposal
   safety. High scores
   are therefore not an artifact of easy similarity queries; and because the architecture does the
   heavy lifting deterministically, the offline 64-dim lexical-embedding proxy already reaches
   **Hit@8 1.000 / 0.963 / 1.000** with **sub-200 ms p95** raw retrieval latency, while the
   default gateway configuration uses 2,560-dim `local-embeddings` (Qwen3 Embedding 4B) vectors
   plus the same
   deterministic parsing, graph and hybrid fusion.
