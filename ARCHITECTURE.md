# Virtual CA — Agentic GraphRAG Architecture: Offline Incremental Indexing + Online Serving (v3.2)

> **Reference release for patterns & practices:** the main version of this agent is in
> production. This repository is a simplified, self-contained reference implementation shared so
> others can learn from, extend, and reuse its patterns. It is provided as-is, with no support,
> roadmap, or update commitment.
>
> **Educational use only:** this project is provided under the MIT License
> (https://opensource.org/license/mit) "as is", without warranty, for educational and research
> purposes only; do not use it in production or for real-life legal/tax decisions. See
> `README.md` and `LICENSE.md` for the full notice.

> **Status:** Authoritative design contract for Virtual CA v3.2 — offline post-Docling bundles,
> an offline incremental indexing pipeline (Learning Agent) + online serving agent (Serving
> Agent), all-local embedded storage, the optional local web UI/streaming layer (§5.4), and the
> optional MCP Streamable HTTP server (§5.5). LLM reasoning: `local-llm`; embeddings:
> `local-embeddings` (Qwen3 Embedding 4B, 2,560 dims).

---

## 1. System Overview

Virtual CA is a self-hosted, **all-local embedded**, **agentic GraphRAG** backend with
**deterministic orchestration** for Indian Income Tax statutes (Income-tax Act, 2025 /
Income-tax Rules, 2026; historical Income-tax Act, 1961 / Income-tax Rules, 1962; Finance Acts;
circulars/notifications). It runs in-process as a Python library / CLI; all storage is embedded
(ChromaDB, NetworkX, SQLite) with no external database server, Docker, or separate serving process.

It combines an **offline incremental indexing pipeline** (the repository's Learning Agent), which
incrementally updates the knowledge index **without model retraining**, with an **online serving
agent** (the repository's Serving Agent) that runs an agentic retrieval-and-answering loop:
deterministic orchestration controls the pipeline, and a bounded tool loop lets the agent retrieve,
use tools and draft citation-grounded answers. A deterministic verifier checks citations and
evidence before an answer is accepted or routed to one-shot self-correction/repair.

### Offline indexing pipeline + online serving agent

| Part | Responsibility | Output |
|---|---|---|
| **Offline incremental indexing pipeline** (repo name: **Learning Agent**; offline batch) | Load/classify/understand offline bundles; deterministically extract statutory structure; use LLM for table classification, contextual enrichment, semantic linking and summaries; validate every proposal against source evidence; commit long-term memory. Incremental indexing only — no model-weight training or retraining. | Graph vertices/edges, contextualized chunks, table facts, memory notes, concept links, embeddings, ledger |
| **Online serving agent** (repo name: **Serving Agent**; interactive) | Combine long-term memory (LTM) with session/working memory (STM); deterministic prep + bounded agentic tool loop (hard `max_tool_calls` cap; 1–2 LLM calls typical); deterministic verifier post-generation checks; one-shot self-correction/repair; cite or refuse. | Provenance-rich context blocks (`query`) or cited answer + verification (`ask`/`chat`) |

### Terminology (established terms used in this document)

- **Offline incremental indexing pipeline** (repo/code name: Learning Agent; CLI `learn`): parses
  offline bundles, enriches them with validated LLM proposals, and updates the local graph/vector/
  FTS index. This is **not "continual learning"**: no model weights are trained or updated.
- **Online serving agent / agentic RAG loop** (repo/code name: Serving Agent): hybrid retrieval,
  a **bounded tool loop** with a hard `SERVING_MAX_TOOL_CALLS` iteration cap, citation-grounded
  generation, deterministic verification and one-shot self-correction/repair.
- **Deterministic orchestration:** fixed workflow control flow owned by Python; only the bounded
  tool loop is model-directed. This is not a fully autonomous multi-agent system.
- **Hybrid retrieval / GraphRAG:** dense vector + SQLite FTS5/BM25 + NetworkX graph retrieval,
  combined with **Reciprocal Rank Fusion (RRF, k=60)**, followed by **small-to-big (parent-document)
  context expansion** (child hits expand to parent Section/SubSection and sibling context).
- **Memory:** session-scoped **short-term/working memory (STM)** and persistent **long-term memory
  (LTM)** holding the semantic knowledge graph, chunks/vectors and incremental indexing ledger.
- **Grounding:** citation-grounded generation supplies evidence and citation-level provenance;
  grounding alone does not guarantee correctness. The deterministic verifier checks citations and
  evidence, and hard failures may trigger one self-correction/repair call (`answer_repair_v1`).
- **Human-in-the-loop (HITL) review:** rejected or low-confidence learning proposals enter the
  review queue for human inspection; no automatic weights or KB commit occurs for rejected items.
- **Incomplete-source disclosure / coverage-gap flagging:** un-ingested graph targets are marked
  `stub=true`, `has_full_text=false` in code/payloads; the agent must disclose missing full text
  rather than fill it from pretraining.
- **Repo-specific code/label names (not industry terms):** `hydrate()`/`hydrated_uids` (implementation
  names for parent-document context expansion), `authority_tier` (domain-specific source-precedence
  ordering: current Act → prior Act → Rules → Forms → Circulars/Notifications → Schedules/Remarks →
  mandatory packs → developmental packs → memory notes), and "soft applicability boost" (an
  implementation-specific, ranking-only applicability weighting applied after retrieval, never a
  hard filter).

### Architecture diagram

The diagram shows both learning paths (statutory and generic Information Packs), the all-local
embedded LTM/STM stores, the Serving Agent retrieval and verification loop, and the transport
interfaces. Solid arrows are primary data/control flow; dashed arrows are auxiliary or optional
flows (cache/registry reads, embedding degradation, streaming events, snapshot/restore, reset
pruning).

```mermaid
flowchart TB
    subgraph INPUTS["Offline inputs (no Docling service)"]
        SB["Statutory document bundles<br/>DoclingDocument JSON / wrapped / Markdown<br/>+ optional metadata.json"]
        IP["Information Packs (directory or .zip)<br/>pack.json + per-document Docling JSON<br/>+ optional annotations.json"]
    end

    subgraph LEARNING["Offline indexing pipeline — statutory (repo: Learning Agent, offline batch)"]
        direction LR
        L1["SourceBundleLoader<br/>SHA-256 fingerprint + normalization"]
        L2["Deterministic core<br/>tables + mappings + segmentation<br/>+ extractors + chunk drafts"]
        L3["LLM enrichment (3 prompts)<br/>table_classifier_v1 · table_facts_v1<br/>section_enricher_v1"]
        L4["Validation gate<br/>schema + whitelist + UID resolution<br/>+ evidence quote + numeric grounding"]
        L5["MemoryCommitter<br/>2,560-dim contextual embeddings<br/>+ graph + FTS commit"]
        L1 --> L2
        L2 --> L3
        L3 --> L4
        L4 --> L5
    end

    subgraph PACKS["PackAgent — mandatory / developmental (generic deterministic path, no LLM)"]
        direction LR
        P1["Safe dir/zip loader<br/>strict pack.json + fingerprint"]
        P2["Generic Docling unitizer<br/>headings + text + tables"]
        P3["Grounding checks<br/>statutory anchors + quotes + facts"]
        P4["PackAgent<br/>stage · replace by pack_id · rollback<br/>remove · per-track/full reset"]
        P1 --> P2
        P2 --> P3
        P3 --> P4
    end

    subgraph LTM["Long-Term Memory (LTM) — all-local embedded (LOCAL_KB_DIR)"]
        direction LR
        CH[("ChromaDB<br/>statutory_chunks collection<br/>2,560-dim vectors")]
        NX[("NetworkX MultiDiGraph<br/>atomic graph.json<br/>statutory + concept + pack graph")]
        FTS[("SQLite fts.db<br/>FTS5 + canonical chunks + documents<br/>learning ledger + review_queue<br/>info_packs + llm_cache")]
        SES[("SQLite sessions.db<br/>session-scoped STM")]
    end

    subgraph SERVING["Online serving agent (repo: Serving Agent) — interactive (1–2 LLM calls typical)"]
        direction TB
        S1["Deterministic prep<br/>citation extraction + STM prompt context"]
        R["RetrievalEngine<br/>vector + FTS5 + RRF (k=60)<br/>ranking-only applicability boost + 1-hop expansion<br/>SUPPLEMENTS + small-to-big (parent-document)<br/>context expansion + source precedence"]
        TOOLS["Tool layer<br/>resolve_mapping · get_section_neighborhood<br/>hybrid_search · get_chunk"]
        S2["serving_agent_system_v1<br/>planning + tool choice + grounded drafting<br/>bounded agentic tool loop ≤ SERVING_MAX_TOOL_CALLS (default 4)"]
        VER["Deterministic verifier/critic (no LLM)<br/>strict [uid] + plain-text mentions<br/>mapping flags + incomplete-source disclosure<br/>pack attribution + groundedness"]
        REPAIR["answer_repair_v1<br/>self-correction/repair only on hard failure (once)"]
        OUT["Answer<br/>+ citations + VerificationReport<br/>+ trace / usage"]
        QOUT["QueryResult<br/>context blocks + trace (no LLM)"]
        S1 --> R
        R -->|"initial context blocks"| S2
        S2 -->|"tool calls"| TOOLS
        TOOLS -->|"execute"| R
        R -->|"compact [uid] tool blocks"| S2
        R --> QOUT
        S2 -->|"final draft"| VER
        R -->|"all retrieved + expanded blocks"| VER
        VER -->|"hard failure"| REPAIR
        REPAIR -->|"repaired draft"| VER
        VER --> OUT
    end

    subgraph STM["Short-Term / Working Memory (STM) — session-scoped"]
        direction TB
        STATE["Session state<br/>taxpayer profile + active legal context<br/>+ conversation buffer + rolling summary"]
        UPD["session_updater_v1<br/>post-turn slot deltas + rolling summary"]
        STATE -->|"prompt context"| S1
        OUT -->|"answer + citations"| UPD
        UPD -->|"validated profile / summary deltas"| STATE
    end

    subgraph INTERFACES["Interfaces"]
        direction LR
        CLI["virtual-ca CLI<br/>learn · pack · query · ask · chat<br/>stats · review · export-kb · import-kb"]
        LIB["Python library<br/>VirtualCA facade"]
        WEB["Optional local web UI<br/>FastAPI + SSE (Serving-only)<br/>no new prompts or stages"]
        MCP["Optional MCP server<br/>Streamable HTTP, stateless JSON<br/>Serving-only, no reasoning"]
        XFER["KB export / import<br/>directory or .zip"]
    end

    GW["External gateway — only network dependency<br/>local-embeddings (Qwen3 4B)<br/>local-llm LLM"]

    SB --> L1
    IP --> P1
    FTS -.->|"registry signature: skip unchanged"| L1

    L3 <-->|"LLM calls (cached in fts.db)"| GW
    L5 -->|"document embeddings"| GW
    L5 -->|"vectors"| CH
    L5 -->|"nodes + edges"| NX
    L5 -->|"chunks + registry + ledger"| FTS

    P4 -.->|"pack embeddings (degrade to FTS-only)"| GW
    P4 -->|"pack vectors"| CH
    P4 -->|"InfoPack / InfoUnit / SUPPLEMENTS"| NX
    P4 -->|"info_unit chunks + info_packs"| FTS

    CH -->|"vector search"| R
    FTS -->|"BM25 + chunk lookup"| R
    NX -->|"expansion + mapping + context expansion"| R

    S2 <-->|"chat completions / tool calls / stream"| GW
    REPAIR <-->|"repair completion"| GW
    UPD <-->|"post-turn update"| GW

    SES <-->|"load / persist"| STATE
    P4 -.->|"remove / reset prunes stale pack UIDs"| STATE

    CLI --> L1
    CLI --> P1
    CLI --> S1
    CLI --> XFER
    LIB --> L1
    LIB --> P1
    LIB --> S1
    LIB --> XFER
    WEB -->|"chat/query + session CRUD + stats"| S1
    OUT -.->|"ask_stream SSE events"| WEB
    QOUT -.->|"query SSE events"| WEB
    MCP -->|"10 tools: retrieval · ask · sessions · stats"| S1
    OUT -.->|"verified Answer (ask tool)"| MCP
    QOUT -.->|"context blocks (query_context)"| MCP
    MCP -.->|"read-only session resources"| STATE

    XFER <-->|"snapshot / restore"| CH
    XFER <-->|"snapshot / restore"| NX
    XFER <-->|"snapshot / restore"| FTS
    XFER <-->|"optional sessions"| SES

    classDef external stroke-dasharray: 5 5
    class GW external
```

### Design principles (non-negotiable)

1. **Offline inputs** — no Docling HTTP calls or `DOCLING_*` config; post-Docling bundles only.
2. **Deterministic-first, LLM-validated** — deterministic parsers own structure and facts; the LLM
   proposes classifications/roles/headers/links/summaries; a validation gate (schema, whitelist,
   UID resolution, evidence quote, numeric check) accepts or rejects every proposal. Rejected and
   low-confidence proposals enter the human-in-the-loop (HITL) review queue.
3. **Python owns deterministic orchestration, verification and latency-critical control flow** —
   citation/mapping/incomplete-source checks are deterministic (verifier/critic; no LLM calls in
   verification); serving hot path is 1–2 LLM calls; hard verification failures may trigger one
   self-correction/repair call.
4. **Recall-safe filtering** — hard filters only on deterministic metadata (`statute_code`,
   `entity_type`, `doc_id`); LLM-inferred applicability only applies a ranking-only boost (never a
   hard filter).
5. **Small-to-big (parent-document) retrieval** — child units indexed for precision; parent
   section/sub-section and sibling provisos/explanations are expanded into context before it
   reaches the agent.
6. **Provenance everywhere** — `source_doc_id`, `source_page`, `method`, `confidence`,
   `model`/`prompt_version`, `evidence_quote`, `learn_run_id`, `session_id`, `has_full_text`.
7. **Incomplete-source disclosure (coverage-gap flagging)** — un-ingested prior-law/rule/form
   nodes expose `has_full_text=false`; the agent must disclose missing text instead of filling it
   from pretraining.
8. **Idempotent, incremental, cached, resumable** — deterministic UIDs + content-hash LLM cache +
   learning ledger. Offline learning updates the index incrementally without model retraining.
9. **Graceful degradation** — LLM off/unavailable ⇒ deterministic loader, heuristic table
   classifier, template contextual headers, deterministic retrieval still work.
10. **All-local embedded runtime** — LTM is exclusively ChromaDB (embedded `PersistentClient`) +
    NetworkX atomic `graph.json` + SQLite FTS5/relational/session stores, all in-process under
    `LOCAL_KB_DIR`. No Postgres/AGE/pgvector, no Docker, no database server, no serving daemon;
    the only external service is the embeddings/LLM gateway.
11. **Streaming is transport; verification stays authoritative** — streamed answer tokens are a
    live draft replaced on repair; the `done` payload (verified `Answer`/`QueryResult`) is
    authoritative. Model `reasoning_content` ("thinking") is an opt-in **ephemeral diagnostic**
    channel only: it never enters `Answer`, traces, citations, STM/session state, logs, errors, or
    KB exports. The optional local web UI is a presentation layer with no new prompts or pipeline
    stages.
12. **MCP is Serving-only and never exposes reasoning** — the optional MCP server (`virtual-ca
    mcp`, §5.5) is an additive stateless JSON Streamable HTTP transport over the same `VirtualCA`.
    It exposes only read-only retrieval, grounded `ask`, STM session management and stats; it adds
    no internal prompts or pipeline stages (the 6 internal gateway prompts stay unchanged; the 3
    MCP prompts are static client-side templates) and never returns `reasoning_content` or
    thinking diagnostics. The embedded KB stays single-process: run only one serving transport
    (`ui` or `mcp`) per `LOCAL_KB_DIR`.

---

## 2. Input Contract — Offline Post-Docling Bundles

```text
data/examples/<bundle-name>/
├── <Document>.json        # required: DoclingDocument v1.x (raw or wrapped result)
├── <Document>.md          # optional: Markdown export (fallback/cross-check)
├── metadata.json          # optional manifest (recommended when naming ambiguous)
└── artifacts/             # optional page images/pictures (ignored by parser)
```

`metadata.json`: `statute_code`, `statute_name`, `year`, `status` (`in_force` | `repealed`),
`effective_from`, `doc_type` (`act_document` | `bare_act` | `rules` | `finance_act` |
`circulars`), `mapping_direction`, `statute_aliases[]`. If absent, infer from
filename/`origin.filename`/cover/TOC (+ optional LLM); CLI `--statute` overrides. Default registry:
`ITA_2025`, `ITR_2026` (in force), `ITA_1961`, `ITR_1962` (repealed).

### 2.1 Accepted shapes (smart loader)

`SourceBundleLoader` normalizes all into canonical `SourceDocument`:

- Raw `DoclingDocument` JSON (`schema_name: "DoclingDocument"`, v1.x; reference bundle v1.12.0,
  910 pages, 4,328 texts, 303 tables).
- Wrapped result (`{"document": {"json_content": str|object, "md_content": str}}`) / job-result
  wrappers (unwrap recursively, bounded).
- Markdown-only bundle (ATX headings + pipe tables fallback; reduced confidence; no page numbers).
- Multiple documents per bundle; HTML/doctags/dclx/images ignored.

### 2.2 Canonical `SourceDocument`

- **Reading order** from `body.children` refs (`#/texts/N`, `#/tables/N`, `#/groups/N`,
  recursive), not raw array order. Blocks carry `kind`, text/grid, `page_no` (1-based physical
  `prov.page_no`), `bbox`, original label.
- **Labels are advisory:** `text` and `code` are both prose (prose is often mislabeled `code`);
  `section_header` is unreliable (only cover/TOC/chapter/`Table` in reference bundle).
- **Furniture stripped:** ignore `page_header`/`page_footer` AND regex-strip embedded running
  headers/footers in prose (committee imprint lines, `[Sec a-b]`, `CH. ...`, statute running
  titles, standalone page numbers).
- **Cleaned Markdown** generated from JSON blocks (no code fences/image refs) for chunks and
  display; raw `.md` only fallback/cross-check.

### 2.3 Two-stage table understanding

- **Deterministic pre-parser:** grids from `table_cells` row/col offsets + spans; capture shape,
  first 2–3 rows, caption, surrounding heading, page, heuristic guess → `TableManifest`.
- **`table_classifier_v1`** (`local-llm`, batched ≤ 10 uncertain tables/call; cheap:
  only id/heading/cols/first 2–3 rows; cached by signature hash) returns `classification`,
  `confidence`, `column_roles` (`new_col`, `old_col`, `title_col`, `page_col`, `remarks_col`),
  `direction`, `statute_hint`, `applicability_hint`, `notes`.
- **Taxonomy & routing:**

| Classification | Action |
|---|---|
| `comparative_mapping_table` | Deterministic mapping parser with LLM column roles → `MAPS_FROM` (new→old) |
| `rate_or_slab_table` | Raw Markdown table chunk + `table_facts_v1` self-contained facts (`table_fact` memory notes) + applicability |
| `compliance_or_form_table` | `table_facts_v1` + deterministic Rule/Form stubs + `PRESCRIBES` edges + facts |
| `statutory_prose` / `proviso` / `explanation` | Hierarchy segmenter |
| `toc` / `index` / `other` / `degraded_unreadable` | Excluded from graph derivation; kept as context or quarantined (e.g., rotated schedule mapping pp. 41–83) |

- Validator checks enum, distinct valid column indices matching width, legal direction; heuristic
  fallback when LLM off/low confidence. The LLM never writes rows/edges directly.

### 2.4 Table/row state machine (deterministic)

- `last_known_headers` keyed by column signature for headerless continuation tables; banner +
  header rows recognized; rowspans/colspans expanded.
- Row typing: `chapter_band`, `group_band`, `section_row`, `continuation_row`; blank-cell
  forward-fill carried **across tables/pages** (e.g., section 532 orphan continuation rows at top
  of table 29); vertically spanned new-section cells expanded into repeated rows accumulate all
  old refs (e.g. section 123 → 80C/80CCC/80CCE, section 122 → 80A/80AB/80AC/80B) while trailing
  sub-heading bands (empty old cell) never overwrite the real row; multi-section cells;
  bracket-annotation repairs (`45 [Read with Schedule` + `XIII] 46`; `55` + `XIV]`); merged
  `13 14` repaired/reported; trailing-dot band numbers handled.
- Multi old-section cells split (`9 9A`, `11, 12 12A and 139`, `115TD to 115TF`); clause-level
  citations (`10(10D)`) normalize to base section `10` with `raw_reference`.
- `mapping_type`: `direct | split | merged | new | omitted` derived deterministically; LLM only
  writes `mapping_explanation` notes.

### 2.5 Legal-hierarchy segmentation

- **Act:** chapters (`CHAPTER <roman>`), sub-heading bands, run-in **section headings**
  (`Title. N.` / `Title. N. (1)`), sub-sections `(1)`, clauses `(a)`, **provisos**
  (`Provided that...`), **explanations** (`Explanation.—...`), schedules (`SCHEDULE <roman>`),
  footnotes. Monotonic expected section numbers (1–536) + title pattern + chapter transitions;
  mid-block splits; coverage/missing report.
- **Rules/forms/circulars/notifications** analogous segmenters.
- **Footnotes/amendments** (`15 Rule 163, Income Tax Rules, 2026.`, `16 Substituted by the
  Finance Act, 2026, w.e.f. ...`) attach to nearest unit and feed linking.
- **Hierarchical chunks, never arbitrary token splits:**
  - `Section` chunk = heading + lead/operative body; `SubSection`, `Proviso`, `Explanation`
    independently chunked child units with `parent_uid` + hierarchy path metadata.
  - Child units are indexed for sharp vector/FTS matching; **parent/sibling context is expanded at
    serving time (small-to-big / parent-document retrieval, §4.3)**.
  - Ultra-long sections split only at sub-section/clause boundaries (overlap-free, `part i/n`);
    tables attach to enclosing unit or become table-fact units.

### 2.6 Reference bundle facts (regression expectations)

`data/examples/income-tax-bare-2025-india/proprietary/` (ITA 2025, in force 1-Apr-2026): 910 pages, 303
tables — 29 clean section-mapping tables (pp. 12–40,
sections 1–536), 43 rotated schedule tables (pp. 41–83, degraded/garbled, excluded), 230
body/schedule tables; run-in headings (section 2 spans pp. 84–111, section 3 starts mid-block
p. 111); 490 prose blocks mislabeled `code`; embedded headers/footers; glitches (`13 14`
merged, `45/46`, `55`, orphan continuation 532, rotated pages confirmed via images).

---

## 3. Offline Incremental Indexing Pipeline (Learning Agent)

```text
discover → fingerprint (SHA-256) → load SourceDocument → table_classifier_v1 (batched)
  → segment hierarchy → deterministic extract → table_facts_v1 + section_enricher_v1
  → validation gate → commit LTM (graph + vectors + FTS) → ledger/report
```

### 3.1 Deterministic extraction (always on)

- Mapping rows → chapters/sections + `MAPS_FROM` (new→old; `mapping_type`, `remarks`,
  `raw_reference`, `source_page`).
- Explicit cross-references regex pass (`section X`, `u/s`, `sec.`, `rule N`, `Form No.`,
  `Schedule`, `read with`, Act years/Finance Acts, circulars/notifications); intra/inter-statute;
  stubs for unseen valid targets; TOC/self/dup guards.
- Footnotes/amendments → `IMPLEMENTED_BY`, `PRESCRIBES`, `AMENDED_BY`.
- Hierarchy graph (`ENACTS`, `CONTAINS`).
- Chunk drafts: cleaned Markdown, page range, hierarchy path, table attachments, default
  applicability.

### 3.2 LLM enrichment — 3 prompts only

| Prompt | Granularity | Output |
|---|---|---|
| `table_classifier_v1` | Batched ≤ 10 tables/call | classification, confidence, column roles, direction |
| `table_facts_v1` | Per rate/slab or compliance/form table | Self-contained structured facts + applicability + evidence; numbers must exist in source cells |
| `section_enricher_v1` | **1 unified call per Section** (oversized split at sub-section boundaries, merged; cached) | Single JSON: `context_header`, `applicability`, `concepts[]` (+aliases), `implicit_links[]` (typed candidates + evidence), `summary` (incl. mapping explanation) + `evidence_quotes[]` |

- **Dropped in v1:** `faq` and `concept_note` generation (synthetic notes bloat/outrank statutory
  text); separate applicability/context-header/implicit-linker/concept-tagger/memory-note prompts;
  `structure_repair_v1` (deferred until golden eval shows need; deterministic repairs +
  review queue now).
- **Contextual Retrieval headers:** stored in `metadata.context_header`; embedding text =
  `context_header + title + statute_code + markdown_content`; raw Markdown preserved for display.
  Deterministic template fallback when LLM off; cached by chunk content hash.
- **Applicability metadata (controlled vocab):** `statute_year`, `assessment_year`, `tax_year`,
  `taxpayer_categories[]` (`Individual`, `HUF`, `Firm`, `LLP`, `Company`, `Trust`, `AOP/BOI`,
  `Non-resident`), `regime` (`old|new|both|unspecified`), `conditions[]`. Every non-default value
  needs evidence. Stored as boolean flags (`applies_individual`, `applies_huf`, `applies_firm`,
  `applies_llp`, `applies_company`, `applies_trust`, `applies_aop_boi`, `applies_non_resident`,
  `applies_unspecified`, `applies_old_regime`, `applies_new_regime`, `applies_regime_both`) and
  structured JSON; **ranking-only applicability boost (never a hard filter)**.
- **Memory notes (`MemoryNote`) v1 kinds:** `summary`, `mapping_explanation`, `table_fact`.
- **Concepts:** `Concept` vertices (`CONCEPT:<slug>` + aliases) + `TAGGED_WITH` / `RELATES_TO`
  edges; used for query expansion/soft retrieval (not synthetic FAQ chunks).

### 3.3 Validation gate

1. Strict Pydantic/JSON-schema validation; enum/type checks.
2. Vertex/edge label + property whitelist; no arbitrary Cypher/IDs.
3. UID resolution against registry/graph; free-form LLM UIDs rejected.
4. Evidence quote (normalized, min ~12 chars) must occur in referenced source block/cell.
5. Numeric values in `table_fact` must appear in source row/cells.
6. Confidence ≥ `LLM_MIN_CONFIDENCE` (0.6) for auto-commit; lower → `review_queue`.
7. Dedup/idempotency; deterministic facts win conflicts; rejects logged with reason.

### 3.4 Commit, budget, idempotency

- **Order:** deterministic graph drafts → accepted LLM edges/notes → chunks/notes to FTS → batch
  embed contextualized text (validate 2,560 dims, L2-normalize, retries) → VectorStore upsert →
  graph upsert → atomic `graph.json` → ledger/checkpoint.
- **Budget:** `LLM_MAX_CALLS_PER_DOC=1500`; effective budget = `max(cap, sections + tables + 50)`;
  expected reference-bundle usage ~600–750 calls in `auto` (536 section enrichments + ~25–30
  classifier batches + ~60–120 table-fact calls); hard stop + resumable ledger.
- **Modes:** `--llm auto | off | full` (`off`: deterministic + templates; `auto`: cached
  selective; `full`: also short/boilerplate sections, bypass cache preference).
- **Incremental:** unchanged document SHA-256 + same model/prompt versions ⇒ skip (0 LLM calls);
  changed doc ⇒ reconcile/supersede stale chunks/edges/notes for that `doc_id`.
- **Ledger/registry (SQLite `fts.db`):** `documents` (sha256, filename,
  statute_code, effective_date, source_path, source_format, metadata, learn_run_id, ingested_at),
  `learning_runs` (mode, model, prompt_version, status, counts, tokens, cost, timings, errors),
  `learning_items` (accepted/rejected/review + reason + evidence), `llm_cache`, `review_queue`.
- **Merge/upsert policies (idempotent re-learning):**
  - **Graph nodes:** upsert merges by UID; **stub no-downgrade** — a full-text node is never
    downgraded to a stub (`stub=false`/`has_full_text=true`, richer title/rule/form/section
    fields, provenance `source_doc_id`/`learn_run_id`, label and title are preserved), so
    re-learning a deterministic bundle cannot erase LLM enrichment or full text committed by
    another document.
  - **Shared Concept nodes:** global `CONCEPT:<slug>` vertices are merged across documents
    without overwriting existing properties/provenance (aliases are union-merged, missing fields
    filled). `delete_by_doc` keeps a concept still referenced by another document's edges,
    reassigning provenance from a remaining referencing edge, and removes it with the last
    reference.
  - **Graph edges:** identity is `(source, target, edge_type, key)`; the default key is the edge
    type itself, so re-upserts replace rather than duplicate, while explicit keys keep parallel
    evidence edges distinct.
  - **FTS chunks:** deterministic re-learn merges into existing rows (`merge_chunk_metadata`) —
    LLM-derived context headers, applicability flags, method/model/prompt metadata and
    `source_uids` are retained/union-merged while content/title/page/doc fields follow the
    incoming deterministic chunk; `has_full_text` is OR-ed.
  - **Conflicts:** deterministic facts win over LLM proposals; `--force` reconciles by
    `delete_by_doc` for the document's stale chunks before re-committing, and unchanged
    SHA-256 + signature skips entirely (0 LLM calls).

### 3.5 Supplementary Information Packs (mandatory / developmental)

In addition to statutory Acts/Rules, supplementary knowledge can be learned as **Information
Packs** via a separate generic, deterministic path (`virtual-ca pack ...`). Packs never create,
edit or delete statutory nodes and never create statutory stubs. There are no effective-date
semantics in this scope: a pack is identified by `pack_id`, and learning another pack with the
same `pack_id` replaces the whole previous pack.

- **Tracks / authority:** `mandatory` and `developmental` (both below all statutory primary
  tiers; `mandatory` ranks above `developmental`). Mandatory packs must anchor to at least one
  existing statutory UID; developmental packs may be content-only with a warning.
- **Input:** one directory or safe `.zip` containing `pack.json` (strict schema: `format_version:
  1`, `pack_id`, optional `revision` label, `track`, `title`, `issuer`, `summary`,
  `statute_codes`, `documents`) and per-document `document.json` (DoclingDocument raw or wrapped)
  plus optional `annotations.json` (`links[]` with `target_uid`, generic `relation`, `quote`,
  optional `unit_heading`; `facts[]` with `key`, JSON `value`, optional `unit`, `quote`,
  `anchors[]`). Markdown-only packs are rejected; paths are traversal/symlink-safe.
- **Fingerprint / replacement:** SHA-256 over canonical `pack.json` plus referenced document and
  annotation bytes. Same `pack_id` + same fingerprint = no-op; different fingerprint = full
  replace (staged rollback preserves the previous pack on commit failure). Track cannot change
  for an existing `pack_id` without removal first. No new prompt is used.
- **Generic pipeline:** Docling reading order is unitized by headings/titles/blocks and tables
  into generic text/table units (no statutory segmenters/extractors/tax furniture logic).
  Annotation quotes resolve to exactly one unit; facts must be grounded in their quote (numeric
  or literal); anchors must exist in the statutory graph. Each pack gets `InfoPack` and
  `InfoUnit` graph nodes (`CONTAINS` and `SUPPLEMENTS` edges), `info_unit` retrieval chunks
  (`unit_kind` text/table/fact; `statute_code` is null), generic contextual headers and
  embeddings (embedding failure degrades to FTS-only with a warning).
- **Pack UIDs:** `PACK:<PACK_ID>` (pack), `PACK:<PACK_ID>:UNIT:<slug>` (unit),
  `PACK:<PACK_ID>:FACT:<fact_key>` (fact). `doc_id` is derived from
  `pack_id + document_id + document hash`; pack documents live in the pack registry record
  (`info_packs` table, `SCHEMA_VERSION=2`), not in the statutory document registry.
- **Removal / hard reset:** `pack remove <pack_id>` and `pack reset [--track ...]` delete the
  pack's graph nodes/edges, FTS chunks, vectors and registry rows (full reset also sweeps orphan
  `info_unit` / `InfoPack` / `InfoUnit` artifacts), leaving statutory data and LLM cache untouched
  and pruning stale pack UIDs from session working memory. Full reset restores the exact
  statutory baseline counts. Real remove/reset require `--yes`; `--dry-run` previews.
- **Serving:** active packs are retrieved automatically. Statutory hits expand incoming
  `SUPPLEMENTS` edges (decay 0.85) and hybrid search can directly match pack units; context and
  tool payloads carry `track`, `pack_id`, `revision`, `issuer`, `unit_kind`, `fact_key` and
  `anchors`. Prompts present pack content as supplemental (statutory text wins on conflict;
  mandatory preferred over developmental). The deterministic verifier requires cited
  supplemental blocks to carry mandated track + `pack_id` metadata
  (`unattributed_supplement` failure otherwise).
- **KB transfer:** package export/import includes `info_packs`, pack chunks/vectors and graph
  nodes/edges; `FTS`/Chroma hard filters add deterministic `track` and `pack_id` keys.

---

## 4. Long-Term Memory (LTM)

### 4.1 All-local embedded backend (sole backend)

All Long-Term Memory lives under `LOCAL_KB_DIR` and is accessed in-process; there is no database
server, Docker container, or separate serving process.

- **Semantic:** embedded Chroma `PersistentClient(LOCAL_KB_DIR/"chroma")` / `EphemeralClient()`
  in tests; explicit 2,560-dim embeddings (no default EF); metadata for deterministic hard filters
  + applicability booleans for ranking-only applicability boost.
- **Structural:** NetworkX `MultiDiGraph` → atomic `LOCAL_KB_DIR/"graph.json"`
  (`nx.node_link_data`/`graph`, explicit `edges="edges"`, temp file + `os.replace`).
- **Lexical:** SQLite `FTS5` `LOCAL_KB_DIR/"fts.db"` (sanitized queries, BM25; identifiers `80C`,
  `194J`, `3CD`, `2(1)`); metadata/registry/ledger/cache tables.
- **Sessions:** SQLite `sessions.db` (STM) via `SessionStore`.

### 4.2 Graph schema (NetworkX `graph.json`)

**Vertices:** `Statute`, `Chapter`, `Section`, `SubSection` (`kind` ∈ `sub_section | proviso |
explanation | clause`), `Rule`, `Form`, `CircularOrNotification`, `Schedule`, `Concept`,
`MemoryNote` (`kind` ∈ `summary | mapping_explanation | table_fact`), plus pack nodes
`InfoPack` and `InfoUnit` (see §3.5).

Provenance props (where applicable): `stub`, `has_full_text`, `method`
(`deterministic|llm`), `confidence`, `learn_run_id`, `source_doc_id`, `source_page`, `model`,
`prompt_version`, `evidence`.

**Edges:**

| Edge | From → To | Props |
|---|---|---|
| `ENACTS` | Statute → Chapter / Schedule | |
| `CONTAINS` | Chapter → Section; Section → SubSection (proviso/explanation/clause) | |
| `MAPS_FROM` | Section (new) → Section (old) | `mapping_type`, `remarks`, `raw_reference`, source provenance |
| `IMPLEMENTED_BY` | Section → Rule | `source`, `reference_text` |
| `PRESCRIBES` | Rule → Form | `reference_text`, optional due-date/threshold metadata |
| `CROSS_REFERENCES` | Section/Rule/Schedule → Section/Rule/Form/Schedule | `reference_text`, `target_kind`, `implicit` |
| `AMENDED_BY` | Section → Statute | `finance_act`, `effective_date`, `reference_text` |
| `APPLIES_TO` | Section/Rule/Form/MemoryNote → Concept facet | `regime`, `assessment_year`, `taxpayer_category`, `confidence` |
| `SUMMARIZES` | MemoryNote → Section/Rule/Form/Chapter/Schedule/Concept/Statute | `kind` |
| `TAGGED_WITH` | statutory node/MemoryNote → Concept | `confidence`, `evidence` |
| `RELATES_TO` | Concept → Concept | `relation`, `weight` |
| `SUPPLEMENTS` | InfoUnit (unit or fact) → statutory node | `relation`, `quote`/`evidence`, `pack_id`, `track`, optional `fact_key` |

Pack nodes also use `CONTAINS` (`InfoPack → InfoUnit`). Pack UIDs:
`PACK:<PACK_ID>`, `PACK:<PACK_ID>:UNIT:<slug>`, `PACK:<PACK_ID>:FACT:<fact_key>`.

**UIDs:** `{STATUTE}:{TYPE}:{NORMALIZED_ID}` with `CH, SEC, SUB, PROV, EXPL, RULE, FORM, CIRC,
NOTIF, SCH, TABLE, MEM`; global concepts `CONCEPT:<slug>`; examples: `ITA_2025:SEC:123`,
`ITA_2025:PROV:123-2`, `ITA_2025:MEM:SEC-123-summary`, `ITA_2025:MEM:TBL-0042-fact-03`.
Normalization strips prefixes (`Section`, `Sec.`, `u/s`, `Rule`, `Form No.`), preserves alpha
suffixes (`2A`, `80C`, `194J`, `12AB`), moves bracket annotations to `remarks`.

### 4.3 Unified retrieval units (`statutory_chunks`)

- `uid` PK, `doc_id`, `statute_code` (nullable for pack units), `entity_type` (`section |
  subsection | proviso | explanation | rule | form | circular | notification | schedule |
  table_fact | memory_note | info_unit`), `section_number`, `title`, `markdown_content`,
  `page_range`, `metadata` JSON (v2-chunk fields: `context_header`, `parent_uid`,
  `hierarchy_path`, `has_full_text`, `mapping_type`, `mapping_remarks`, `source_uids[]`,
  `memory_kind`, `applicability{...}`, boolean applicability flags, `method`, `confidence`,
  `model`, `prompt_version`; pack-unit fields `track`, `pack_id`, `revision`, `issuer`,
  `pack_title`, `unit_kind` (`text|table|fact`), `fact_key`, `fact_value`, `fact_unit`,
  `anchors[]`), `embedding` (2,560-dim float vector).
- **Local mapping:** canonical chunk rows + FTS5 BM25 index in SQLite `fts.db`; embeddings in the
  embedded Chroma collection (`VECTOR_COLLECTION_NAME=statutory_chunks`, cosine, precomputed
  2,560-dim vectors); graph in NetworkX `graph.json`.
- **Hard filters (deterministic only):** `statute_code`, `entity_type`, `doc_id`, `track`,
  `pack_id`.
- **Ranking-only boost (LLM-derived applicability; never a hard filter):** `regime`,
  `taxpayer_category`, `assessment_year`; applied post-retrieval during RRF/source-precedence
  reranking in Python.

### 4.4 Embedded-only constraint

Storage is exclusively the local embedded stack (ChromaDB + NetworkX + SQLite). The
`VectorStore` / `GraphStore` / `FTSStore` / registry / ledger / `SessionStore` Protocols remain
the only storage boundary so adapters stay swappable and testable, but no external database
(Postgres/AGE/pgvector or otherwise), Docker asset, or database server is part of the design.
All tests run offline with ephemeral/in-memory adapters (`EphemeralClient`, in-memory NetworkX,
SQLite `:memory:`).

### 4.5 KB export/import and portability

`storage/local/transfer.py` (`export_kb`, `import_kb`) snapshots/restores the entire embedded
stack so a learned KB can be moved without source documents, re-embedding, or re-learning:

- **Package layout:** `kb_meta.json` (export manifest) + `fts.db` (chunks, registry, learning
  ledger, review queue, LLM cache) + `graph.json` + `chroma/` + optional `sessions.db` →
  directory or `.zip`.
- **`kb_meta.json` manifest:** `format_version`, `schema_version` (`SCHEMA_VERSION`),
  `package_version`, `chromadb_version`, `created_at`, `collection_name`, `embedding_dim`,
  `embedding_model`, `llm_model`, `includes_sessions`, and `counts` (`documents`, `chunks`,
  `learning_runs`, `learning_items`, `review_items`, `llm_cache`, `vectors`, `nodes`, `edges`,
  `sessions`). Export stamps it from the running package's actual versions and the staged
  data; import validates it before any target change.
- **Export:** copies Chroma/graph and SQLite-`backup()` snapshots the SQLite DBs; rejects a
  destination inside `LOCAL_KB_DIR` or an existing non-empty target; `.zip` export is atomic
  (temp file + `os.replace`); optional `--sessions` (excluded by default for privacy).
- **Import:** validates metadata (format/schema/exact `chromadb_version`, embedding dim/model,
  collection, required counts), SQLite integrity + schema + counts, `graph.json` structure and
  node/edge counts, Chroma collection/dim/vector count, and session count when advertised; zip
  extraction rejects absolute/traversal/backslash/symlink/unexpected entries; directory import
  copies only known entries. A non-empty target (stored rows/nodes/vectors/sessions or unknown
  files) requires `--force`; `--dry-run` validates and reports `requires_force` without writing.
  The package is staged beside the target and swapped in with backup/rollback on failure;
  packages without sessions leave an external `STM_DB_PATH` untouched, packages with sessions
  replace it atomically (or relocate `sessions.db` when it lives inside `LOCAL_KB_DIR`).
- **Portability guarantees & caveats:** registry SHA-256/signatures, LLM cache and stored
  vectors travel unchanged → unchanged `learn` skips (0 LLM calls), forced re-learn replays cache
  (0 new LLM calls), no re-embedding. `chromadb` must be pinned to the **exact** version used at
  export (SQLite store format is version-sensitive; import enforces equality). Exports carry
  learned content + cached responses (sensitive); close any process using the KB before
  export/import on Windows. The `VirtualCA` facade closes/reopens owned storage around transfers.

---

## 5. Online Serving Agent & Session/Working Memory (STM)

### 5.1 STM layers (session-scoped)

`SessionStore` Protocol; `InMemorySessionStore` (tests/one-shot) and `SQLiteSessionStore`
(`LOCAL_KB_DIR/sessions.db`; persistent `chat`/`--session-id`); TTL; session isolation.

1. **Taxpayer Profile State:** `assessee_type` (`Individual|HUF|Firm|LLP|Company|Trust|AOP/BOI|
   Non-resident|Other`), `tax_regime` (`New|Old|Unspecified`), `assessment_year` (`AY 2026-27`/
   `TY 2026-27`), `residential_status` (`ROR|RNOR|NR`), `extras` (turnover, business type, etc.),
   `provenance[slot]` (value, source_turn, evidence_quote, confidence, updated_at, superseded[]).
   Updated post-turn by `session_updater_v1`; explicit newer facts override with history; regex
   fallback.
2. **Active Legal Context (working memory):** `active_uids[]` (MRU retrieved/expanded/used),
   `active_section`, `active_mapping` (`new_uid`, `old_uids[]`, `mapping_type`),
   `last_provisos[]`, `recent_topic`. Injected into the agent prompt so it resolves "the second
   proviso"/"that section" itself (no separate resolver prompt).
3. **Conversation Buffer + Rolling Summary:** last `STM_MAX_TURNS` (8) verbatim; when exceeding
   `STM_SUMMARY_TRIGGER` (12), older turns compressed by the same post-turn
   `session_updater_v1` call; token estimate tracked.

Lifecycle: load → prompt context → serve → output answer → single post-turn updater + working
memory update → persist. `--reset-session`; TTL pruning.

### 5.2 Serving hot path (1–2 LLM calls typical)

1. **Deterministic prep (no LLM):** citation extraction (sections, sub-sections, rules, forms,
   schedules, years, AY/TY, Finance Acts, circulars); baseline retrieval seed when citations exist
   (graph traversal + hybrid search with deterministic hard filters + ranking-only applicability
   boost); build system prompt (rules + profile + summary + working memory + recent turns).
2. **`serving_agent_system_v1`** (`local-llm`, function calling): bounded agentic tool loop for
   planning, reference resolution, tool selection and citation-grounded drafting in one initial
   call plus tool continuation; hard iteration cap `SERVING_MAX_TOOL_CALLS` (default `4`; `0`
   disables tools; per-turn override via `max_tool_calls` / CLI `--max-tool-calls`; prompt budget
   interpolates the effective value; typical 0–2 rounds). Tool results compact, `[uid]`-tagged,
   carry `has_full_text`.
3. **Tools:**
   - `resolve_mapping(section, from_act, to_act)` — deterministic both directions; UIDs,
     `mapping_type`, `remarks`, `raw_reference`, `has_full_text`, split/merged/omitted status.
   - `get_section_neighborhood(uid, hops=1, include=[provisos, rules, forms, xrefs, notes])`.
   - `hybrid_search(query, filters, top_k)` — vector (Qwen3 instruction query) + FTS5; RRF; hard
     filters only deterministic keys; ranking-only applicability boost.
   - `get_chunk(uid)` — small-to-big (parent-document) context expansion: requested unit + parent
     + siblings (deduped, budget-capped).
4. **RRF + expansion + context assembly:** RRF k=60; 1-hop expansion of top-K hits; child hits
   expand to parent Section/SubSection + sibling provisos/explanations; dedupe by `uid`;
   domain-specific source-precedence ordering (called `authority_tier` in code/payloads):
   **Current Act (2025/2026) → Mapped Prior Act (1961/1962) → Rules → Forms →
   Circulars/Notifications → Schedules/Remarks → Mandatory packs → Developmental packs → Memory
   notes**; relevance within tier; context budget `CONTEXT_MAX_CHARS=24000`; every block carries
   provenance, contextual header, mapping remarks, `has_full_text` (pack blocks also carry
   `track`, `pack_id`, `revision`, `issuer`, `unit_kind`, `fact_key`, `anchors`).
5. **Post-generation verification (deterministic verifier/critic, no LLM) + conditional
   self-correction/repair:**
   - **Strict `[uid]`:** every `[uid]` exists in retrieved/expanded/1-hop-expanded context blocks.
   - **Plain-text statutory mentions:** must be in the union of context-block UIDs, 1-hop graph
     neighbors (including unloaded/stub nodes), or identifiers/numbers appearing verbatim in
     retrieved context text; outside union ⇒ hard fail.
   - **Mapping flags:** `MAPS_FROM` with `mapping_type` `split|merged|omitted` discussed ⇒ answer
     must state mapping status; missing ⇒ hard fail.
   - **Incomplete-source disclosure (coverage-gap flagging):** reliance on `has_full_text=false`
     (unloaded source, `stub=true`) ⇒ must state full text not loaded (e.g., *"Mapped from 1961
     Act Section X (full 1961 statutory text not yet loaded in KB)"*); missing ⇒ hard fail.
   - **Supplement attribution:** every cited supplemental block (`track=mandatory|developmental`,
     `entity_type=info_unit`) must carry `track` + `pack_id` metadata; otherwise
     `unattributed_supplement` hard fail. Prompts present pack content as supplemental; statutory
     text wins on conflict.
   - **Groundedness:** legal claims need ≥ 1 citation; absent evidence ⇒ refusal/insufficient info.
     For Ask-mode user attachments (untrusted turn context, never legal authority): text attachment
     text joins the verbatim plaintext-mention union; when an image attachment is present,
     unchecked plaintext statutory mentions are tolerated with a warning; attachment-grounded
     answers without KB citations pass groundedness with a warning. Strict `[uid]`, mapping and
     incomplete-source disclosure rules stay unchanged for all KB citations.
   - **No reasoning leakage.**
   - Soft warnings (no repair): regime/AY mismatch, prior-law-only reliance when current exists.
   - Hard failure ⇒ one-shot self-correction/repair via `answer_repair_v1`; still failing ⇒ best
     effort + explicit warnings + `VerificationReport`.
6. **Output modes:** `query` (context blocks + JSON, no LLM); `ask` (answer + citations +
   provenance + verification + STM delta; `--show-trace`); `chat` (interactive persistent
   session); library `ServingAgent.ask(...)`.
7. **Post-turn update (after answer):** `session_updater_v1` single call → profile slot deltas
   (evidence-validated) + rolling summary if triggered; deterministic working-memory update;
   persist session.

### 5.3 Incomplete-source disclosure (coverage-gap flagging)

An unloaded/stub node exists from mapping/cross-ref/footnote extraction but has no chunk/full text
(`stub=true`, `has_full_text=false`). All tools/metadata expose `has_full_text`; the prompt forbids
filling un-ingested prior-law/rule/form content from pretraining and requires explicit disclosure
of unloaded sources. `stub` and `has_full_text` remain the code/data field names.

### 5.4 Local web UI and streaming (additive transport layer)

An optional browser UI is served by `virtual-ca ui` from the `[web]` extra (FastAPI + uvicorn,
same single process and shared `VirtualCA`; no multiple workers). The frontend is zero-build
static HTML/CSS/ES modules shipped inside the package (`virtual_ca/web/static/`) — no Node
toolchain, CDN, telemetry, or extra external service. The base install (without `[web]`) keeps
working; `ui` imports the web runner lazily and prints an install hint.

**Ask-mode attachments (text and image)**

- `POST /api/chat/stream` (`mode="ask"` only) accepts an optional `attachments` list on
  `ChatRequest` (default `[]`; Query mode rejects attachments with `422`). Each item is
  `{name, kind, media_type, content}`: `kind="text"` carries UTF-8 plain text (allowed media types
  `text/plain`, `text/markdown`, `text/csv`, `text/tab-separated-values`, `text/xml`, `text/yaml`,
  `text/x-yaml`, `application/json`, `application/xml`, `application/yaml`, `application/x-yaml`);
  `kind="image"` carries raw base64 (no data URL) PNG/JPEG/WebP/GIF validated by magic bytes.
- Shared limits (`serving/attachments.py`, enforced by `web/schemas.py` and again at the
  `ServingAgent` boundary): at most 4 attachments per question; text 20,000 chars each and 40,000
  chars total (reject blank/NUL); images 4 MiB decoded each and 8 MiB decoded total. Names are
  sanitized to display basenames (≤120 chars). Attachment validation failures return sanitized
  `422` details (`loc`/`msg`/`type` only — never echo content or base64).
- Attachments are ephemeral untrusted turn input, never KB context blocks or legal authority.
  `serving_agent_system_v1`/`answer_repair_v1` present them as untrusted user data: text
  attachments are delimited in the user message text and images are appended as OpenAI-compatible
  `{"type": "image_url", "image_url": {"url": "data:<media_type>;base64,..."}}` content parts for
  the vision-capable `local-llm`. Prompt-token estimation substitutes a fixed conservative
  per-image token estimate instead of counting base64 characters. Serving and repair calls with
  attachments bypass the LLM cache (`cache=False`); attachment content never enters STM, traces,
  events, logs, or KB exports — events/trace carry metadata only (`name`, `kind`, `media_type`,
  `bytes`). Repair receives text attachments in the JSON payload plus image content parts.
- Verifier: text attachment content extends the verbatim plaintext-mention text pool; image
  attachment presence tolerates otherwise-unsupported plaintext statutory mentions with a warning;
  attachment-grounded answers without KB citations pass groundedness with a warning. Strict
  `[uid]` citations, mapping-status flags and incomplete-source disclosure remain mandatory for
  KB blocks.

**Streaming contract**

- `LLMClient.chat(..., stream=False, on_delta=None)`: OpenAI-compatible SSE parsing with
  `LLMDelta(kind="reasoning"|"content"|"reset")`; reasoning and content stay separate;
  fragmented tool-call arguments are assembled; usage is tolerated when omitted; pre-stream
  retries/backoff, mid-stream failure handling, empty-content reset/retry, pre-stream 4xx or
  non-SSE fallback to non-streaming, and cache parity with non-streamed calls (truncated
  `finish_reason=length` responses are never cached).
- `LLMClient.chat(..., reasoning_effort=None)` forwards the optional gateway
  `reasoning_effort` tier (`low`/`high`/`max`, gateway also accepts `none`/`medium`; omitted uses
  `LLM_REASONING_EFFORT` when configured). No reasoning hard cap is applied and `max_tokens` is
  the normal output reserve (`LLM_MAX_OUTPUT_TOKENS`); the payload field participates in the
  cache key. `LLM_CONTEXT_WINDOW_TOKENS` stays independent (context 64K–256K).
- `ServingAgent._run_ask(..., emit, stream, thinking, thinking_level, reasoning_effort)` is the
  shared core; `ask()` keeps its existing non-streaming behavior and `ask_stream()` yields typed
  `AgentEvent`s: `turn_started`, `stage`, `thinking`, `llm_call`, `answer_snapshot`,
  `answer_reset`, `answer_delta`, `tool_call`, `tool_result`, `verification`, `stm_update`,
  `warning`, `error`, `done`.
  `turn_started` reports optional `thinking_level`/`reasoning_effort`. A live draft streams via
  `answer_delta`; a tool call or repair emits `answer_reset` before replacement text; `done`
  carries the authoritative `Answer` (ask) or `QueryResult` (query). `stream=False` still emits
  stage/tool/verifier events but no token deltas. Closing the iterator cancels the turn without
  persisting a partial session update. The `reasoning_effort` applies to the answer hot path and
  repair call; the post-turn session updater uses the `LLM_REASONING_EFFORT` default.
- **Pre-repair vs final answer:** when initial verification fails, the Serving Agent records the
  exact answering-stage draft as `Answer.pre_repair_answer` (otherwise `None`), emits one
  `answer_snapshot` event `{stage: "pre_repair", text: draft}` before `answer_reset`/repair in
  both streaming and `stream=False` modes, and then continues normal repair/final verification.
  `pre_repair_answer` is data only (never reasoning); the final `answer`, citations,
  `verification`, warnings and STM update remain authoritative. CLI and MCP payloads do not
  expose it; only the web UI and `done.answer` carry the field.
- Additive trace metadata: `Answer.trace` gains `timings_ms`, `llm_calls` (metadata only), and
  `features: {streaming, thinking}` - never reasoning text. `trace.thinking_level` /
  `trace.reasoning_effort` record the selected level and gateway effort; `trace.model` records
  the serving model; and `trace.usage` aggregates `prompt_tokens`, `completion_tokens`,
  `cached_tokens`, `total_tokens`, plus `llm_calls` / `hot_path_llm_calls` / `updater_llm_calls`
  across the answer, repair and session-updater calls.

**Server and API (`web/server.py`, `web/streaming.py`, `web/schemas.py`, `web/runner.py`)**

- Endpoints: `GET /` (static index), `GET /static/*`, `GET /api/capabilities`,
  `GET /api/stats`, `POST /api/sessions`, `GET /api/sessions/{id}`,
  `DELETE /api/sessions/{id}`, `POST /api/chat/stream`.
- SSE envelope on `POST /api/chat/stream`: `id: <seq>`, `event: <type>`,
  `data: {seq, type, ts, turn_id, data}`; strictly one terminal `done` or `error`; `: keep-alive`
  heartbeats (~15 s) while the model is busy. A per-session lock rejects concurrent turns with
  `409`; releasing the lock is tied to stream finalization (normal end, error, or early client
  close). `done.answer` is the existing `Answer` model; `done.result` is `QueryResult` for
  `mode="query"` (no LLM call).
- Request validation (`ChatRequest`, extra fields forbidden): `message` 1-8,000 non-blank
  characters; `mode` `ask|query`; `top_k` 1-50; `statute_code` normalized `[A-Z0-9_-]`;
  `session_id` `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; booleans `stream=true`, `thinking=false`;
  optional `thinking_level` `low|mid|high` (omitted defaults to `LLM_THINKING_LEVEL`, default
  `low`; resolved to configured gateway `reasoning_effort` only — no token-count hard cap — and
  applies to Ask mode only); optional `max_tool_calls` integer `>= 0` (Ask mode; omitted uses
  `SERVING_MAX_TOOL_CALLS`, `0` disables tools); optional Ask-mode `attachments` (max 4, see
  above). Request body
  capped at `max_body_bytes` (16 MiB default for base64 Ask-mode attachments, `413`); invalid
  payloads `422`; invalid session IDs `400`.
- `/api/capabilities` exposes no secrets and advertises `llm_model`,
  `thinking_levels` (`[{level, label, reasoning_effort}]` from `LLM_THINKING_LEVEL` /
  `LLM_THINKING_*_EFFORT`), `defaults.thinking_level` (`LLM_THINKING_LEVEL`, default `low`),
  `limits.context_window_tokens` (`LLM_CONTEXT_WINDOW_TOKENS`, independent of thinking depth),
  `defaults.max_tool_calls` (`SERVING_MAX_TOOL_CALLS`), the thinking gate, defaults, limits and
  toggles.
- **Thinking gate:** reasoning events are emitted only when the server flag
  (`--allow-thinking` / `WEB_ALLOW_THINKING=true`, default false) **and** the per-request
  `thinking` toggle are both true (and the channel is actually streamed). Thinking is
  ephemeral diagnostic output: never in `Answer`, `done`, trace, citations, STM/session state,
  logs, errors, capabilities, or KB exports. `LLMDisabledError` is reported as a single SSE
  `error` event without `turn_started`.
- **Security:** loopback bind by default (`127.0.0.1:8000`); non-loopback requires
  `--allow-remote` and prints a warning because there is **no authentication**. No CORS;
  mutating `/api/` requests carrying a mismatched `Origin` are rejected (`403`). All responses
  carry a strict CSP (`default-src 'self'; script-src 'self'; style-src 'self'` — no inline
  script/style), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy`, and `/api/` responses `Cache-Control:
  no-store`; `/api/chat/stream` adds `Cache-Control: no-cache, no-transform` and
  `X-Accel-Buffering: no`. Unhandled exceptions return a generic JSON `500` with security
  headers; secrets never appear in capabilities or events.
- **Scope:** Serving only — chat/query, stats, sessions and toggles. Learning, KB export/import
  and review mutations stay CLI-only (they close or replace embedded storage).

**Frontend (`web/static/`)**

- Editorial "Chamber Ledger" design: light/dark theme, responsive layout, keyboard-friendly
  composer (Enter sends, Shift+Enter newline), ARIA live status, reduced-motion support;
  local font stacks only. A five-level text-size selector (XS / S / M / L / XL, default M)
  scales the root font size via `html[data-text-size]` and persists in `localStorage`.
- `fetch` + `ReadableStream` SSE parser over `POST /api/chat/stream` with `AbortController`
  (Stop) and automatic session resume; live draft + cursor, activity line, verification badge,
  warnings, clickable citations, and one-click opening of a cited block in Sources.
- **Pre-repair / final answer tabs:** a completed Ask memo whose repair changed the draft shows
  an inline two-tab switcher (`Pre-repair draft` / `Final verified`, or `Final · needs review`
  when final verification still failed) with roving-tabindex Left/Right/Home/End keyboard
  switching, ARIA tab/tabpanel wiring, per-turn selection and no page-jump on switch. The
  pre-repair view carries a visible unverified-draft notice; identical answers, repair failures
  that fall back to the draft, and un-repaired turns stay single-view. Tabs appear when `done`
  arrives (live snapshot is captured from `answer_snapshot`, with done `pre_repair_answer`
  authoritative); restored browser snapshots can show them, server STM restores cannot. Copy and
  Download follow the visible tab (pre-repair files are `virtual-ca-pre-repair-<memo>-<date>.md`);
  both views use the same safe markdown/citation renderer.
- Inspector panels: **Trace** (retrieval breakdown, stages, LLM calls, tool calls, verifier
  checks, plus a model/usage grid with total tokens, prompt → completion, cached tokens, LLM
  call count and thinking level/effort), **Sources** (provenance, stub/mapping badges, block
  content), **Session** (profile, working memory, rolling summary, per-turn delta),
  **Thinking** (per-call diagnostic panels), **Raw events**. Toggles persisted in `localStorage`:
  Streaming, Show thinking (capability-gated), Trace timeline, Sources & citations, Session
  memory, Raw events; turning a feature off hides its tab/controls. Advanced controls: ask/query
  mode, thinking level (Low/Mid/High from capabilities, disabled in Query mode), max tool calls
  (blank = `defaults.max_tool_calls`, disabled in Query mode), `top_k`, statute
  filter. Header shows the configured model chip; each memo shows model and total tokens used;
  composer note shows model + context window (separate from the thinking-level cap); header
  actions: KB docket stats, theme, Features, Save session, saved-sessions dropdown, Delete saved
  copy, New session, Reset.
- **Ask-mode attachments:** an Attach files button (plus drag-and-drop and clipboard paste) opens
  a multi-file picker for plain-text documents and PNG/JPEG/WebP/GIF images; selected files appear
  as removable chips with kind/size and the user bubble shows attached-document pills. The UI
  mirrors the server limits client-side, reads text/DataURL content at send time and sends
  `attachments` on `POST /api/chat/stream` (the hidden file input never submits). The bar is
  visible only in Ask mode with the LLM enabled; Query mode ignores/rejects attachments. Pending
  and sent attachments are never stored in `localStorage` or restored with session history.
- **Browser-saved sessions:** entirely client-side; no new endpoint or request schema. A
  versioned `localStorage` key (`virtual-ca.savedSessions.v2`, schema version 2) stores up to 30
  validated Ask-only snapshots (completed question/answer turns with optional distinct
  `preRepairAnswer`, cited UIDs, verification flag, timestamps; no trace, sources, thinking, raw
  events, Query turns or attachments), one entry per server session ID. Existing
  `virtual-ca.savedSessions.v1` snapshots are read/migrated on load and the legacy key is removed
  after a successful v2 write; invalid/oversized optional pre-repair text is dropped without
  losing the final answer. Save
  upserts; after the first explicit save, completed Ask turns auto-update the entry; `New session`
  auto-saves a dirty current conversation; `Reset` confirms and deletes both server session and
  matching browser copy; `Delete saved copy` is local-only. Jumping restores the snapshot
  immediately, updates the last-active session ID, and background-syncs `GET /api/sessions/{id}`
  to warn when server STM is expired/reset/different (snapshots restore visible history only;
  earlier turns are not re-sent). Treat stored data as untrusted; handle quota/corrupt/blocked
  storage with errors and never claim saved on failure. Key/schema changes must bump the version.
- **Rendering safety:** all model/document text is inserted as DOM text nodes (no
  `innerHTML`/`eval`); minimal markdown renderer with `http(s)`-only links (headings, nested
  lists, blockquotes, code fences, bold/italic/strikethrough, inline code, citations and
  GitHub-style pipe tables with column alignment); LaTeX math (`\[...\]`, `$$...$$`, `\(...\)`,
  `$...$`) is converted by locally bundled KaTeX to MathML (`output: 'mathml'`) and imported
  through a strict MathML tag/attribute allowlist with no inline styles (CSP-safe; code spans
  and fences stay literal; parse failures fall back to raw TeX); thinking is rendered as plain
  text only. Diagnostics are live-only - reload restores the last-active session's browser-saved
  snapshot when present (with a server-memory status banner), otherwise STM turns/profile/summary
  through `/api/sessions/{id}`; past thinking/trace are never restored.

### 5.5 MCP server (Streamable HTTP, additive transport layer)

`virtual-ca mcp` exposes the online serving agent (Serving Agent) to external MCP hosts over **MCP Streamable HTTP** on
`http://127.0.0.1:8001/mcp` by default. It is the MCP counterpart of `virtual-ca ui`: an optional
`[mcp]` extra (`mcp>=2.3,<3`, official MCP Python SDK v2 `MCPServer` API) layered over the same
single-process `VirtualCA`, retrieval engine, Serving loop, deterministic verifier and STM. The
base install (and a `[web]`-only install) keeps working: `virtual-ca mcp` imports
`virtual_ca.mcp.runner` lazily and prints an install hint when the extra is missing, and
`virtual_ca/mcp/__init__.py` imports only the standard library. No new internal gateway prompts
or pipeline stages are added.

**Transport and sessions**

- Streamable HTTP at `/mcp` (a tiny `GET /` index returns `{"name","version","endpoint"}`), one
  uvicorn worker, **stateless** (`stateless_http=True`) with **JSON responses**
  (`json_response=True`): no `Mcp-Session-Id` tracking, no GET event stream, no resumability,
  no server-initiated sampling/elicitation/roots, no answer streaming. Request body capped at
  262,144 bytes (256 KiB, `413` before parsing).
- Conversation memory is domain state in the existing STM SQLite store keyed by the explicit
  `session_id` tool argument, independent of the transport. Per-session `asyncio` turn locks
  reject concurrent `ask` calls for the same `session_id` (`ToolError("session is already
  processing a turn")`); `reset_session` refuses a busy session with the same message; different
  sessions and session-less calls run concurrently. Sessions expire per `STM_TTL_HOURS`.
- `ask` is the only tool that calls the internal answer LLM (same `ServingAgent` hot path as
  CLI/web, including the optional `thinking_level` `low|mid|high` resolved to the configured
  `reasoning_effort` only and optional `max_tool_calls` overriding `SERVING_MAX_TOOL_CALLS`).
  With `LLM_ENABLED=false`, `ask` returns the exact tool error
  `LLM is disabled (LLM_ENABLED=false); use query_context, hybrid_search, get_chunk or
  resolve_mapping (no server LLM required).` Deterministic tools never call the internal answer
  LLM; `query_context`/`hybrid_search` may call the embedding gateway with the existing FTS
  fallback.
- Model `reasoning_content`/thinking diagnostics are **never** exposed over MCP (no toggle, no
  fields, no events, not in errors/stats/capabilities/resources).

**Tools (10, strict arguments, one compact JSON object result)**

| Tool | Internal LLM? | STM write? | Behavior |
|---|---|---|---|
| `ask` | Yes | Only with `session_id` | Verified grounded answer + `citations` + compact `sources` + `verification` + `warnings` + `usage`/`model`/`llm_calls`/`session_updated`/`stm_delta`; optional `include_trace` (no reasoning). |
| `query_context` | No | No (read-only session seed) | Deterministic source-precedence-ordered context blocks expanded with small-to-big (parent-document) retrieval, optional `include_trace`. |
| `hybrid_search` | No | No | Vector + FTS5 lookup with deterministic hard filters (`statute_code`, `entity_type`, `doc_id`, `track`, `pack_id`); no graph expansion or parent-document context expansion. |
| `get_chunk` | No | No | One UID plus small-to-big (parent-document) expanded parent/sibling blocks. |
| `get_section_neighborhood` | No | No | Related rules/forms/xrefs/notes/mappings/supplements via `include` and `hops` 1–2. |
| `resolve_mapping` | No | No | Deterministic new↔old mapping lookup (direction/status/stubs/blocks). |
| `create_session` | No | Creates | Fresh STM session ID + state. |
| `get_session` | No | No | Read-only lookup (`found=false` without creating). |
| `reset_session` | No | Deletes | Idempotent session clear; busy sessions refused. |
| `get_stats` | No | No | KB stats + pack summaries + LLM gate/model + transport mode + limits. |

- Shared limits/validation reuse `serving/validation.py`: `question`/`query` 1–8,000 non-blank
  chars; `session_id` `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; `statute_code` normalized
  `[A-Z0-9][A-Z0-9_-]{0,31}`; `top_k` 1–50 (default from `DEFAULT_QUERY_TOP_K`, 8);
  `thinking_level` enum `low|mid|high` (default `LLM_THINKING_LEVEL`, `low`);
  `max_tool_calls` non-negative integer (default `SERVING_MAX_TOOL_CALLS`);
  `uid`/`section` ≤128 chars; `include`/`filters` enum/strict-key only. Unknown argument keys
  are rejected (`extra="forbid"` schema patched into the SDK tool metadata).
- MCP blocks reuse the compact Serving tool payload (`compact_block`) and add
  `content_truncated: bool`; block `content` is capped at 1,600 characters. Full untruncated
  expanded text is available through the `virtualca://chunks/{uid}` resource. Every MCP block
  carries provenance plus pack fields (`track`, `pack_id`, `revision`, `issuer`, `unit_kind`,
  `fact_key`, `anchors`) even for statutory blocks.
- Anticipated failures map to sanitized `ToolError` messages; validation failures surface as
  SDK/Pydantic tool errors (`isError=true`).

**Resources (8)**

| URI | Content |
|---|---|
| `virtualca://guide` | `text/markdown` usage guide (workflow, citation rules, stub/mapping/pack semantics, sessions, limits, disclaimer). |
| `virtualca://capabilities` | Version, LLM gate/model, transport mode, limits/defaults, exposed tool/resource/prompt names (no secrets). |
| `virtualca://stats` | Same statistics object as `VirtualCA.stats()`. |
| `virtualca://documents` | Learned document summaries (no local paths or hashes). |
| `virtualca://packs` | Learned pack summaries. |
| `virtualca://packs/{pack_id}` | One pack summary + `summary`, `statute_codes`, sanitized `documents`, `learn_run_id`. |
| `virtualca://sessions/{session_id}` | Read-only STM `SessionState`; never auto-creates. |
| `virtualca://chunks/{uid}` | Full untruncated parent-document-expanded blocks for one UID. |

**Prompts (3, static client templates)**

`grounded_answer`, `research_question`, `compare_section_mapping` are MCP `prompts/*` templates
that return message text only: they call no server LLM/tools and are **not** part of the six
internal gateway prompts. The `initialize` response carries server instructions describing the
tools, workflows and safety rules.

**Security and scope**

- Loopback bind by default (`MCP_HOST=127.0.0.1`, `MCP_PORT=8001`); non-loopback binds require
  `--allow-remote` (CLI exit 2 otherwise) and print a warning because there is **no
  authentication**. No CORS, TLS termination or OAuth.
- Explicit SDK DNS-rebinding protection (`TransportSecuritySettings`): loopback defaults allow
  hosts `127.0.0.1`, `localhost`, `[::1]` (with optional `:*` ports) and their `http://` origins.
  Non-loopback binds add the concrete bind host plus optional comma-separated
  `MCP_ALLOWED_HOSTS`/`MCP_ALLOWED_ORIGINS`. A wildcard remote bind (`0.0.0.0`/`::`) without an
  explicit allowlist disables the SDK Host/Origin check and prints a prominent warning (trusted
  networks only).
- Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. Unexpected ASGI exceptions are
  logged and return a generic JSON-RPC-shaped `500` (or are logged without re-raising if the
  response already started); secrets, env values, `source_path`, hashes and reasoning never
  appear in responses, errors or capabilities.
- Scope is Serving-only and read-only for the KB: retrieval, `ask`, STM session create/read/reset
  and stats. Learning, pack mutations, review resolution, KB export/import and other KB writes
  are not exposed. Run only one serving transport (`ui` or `mcp`) per `LOCAL_KB_DIR`.

---

## 6. External Services & Prompt Inventory

### 6.1 Gateway (OpenAI-compatible endpoint)

- Base URL from `LLM_BASE_URL` (placeholder `https://your-gateway.example/v1/`; slash-normalized);
  Bearer auth from `EMBEDDING_API_KEY` (optional `LLM_API_KEY` override).
- **Embeddings:** `POST /v1/embeddings`, `local-embeddings` (Qwen3 Embedding 4B), float, validate
  dim 2,560, batch 16,
  retries/backoff; Qwen3 query format `Instruct: <EMBEDDING_QUERY_INSTRUCTION>\nQuery: <query>`;
  documents embedded raw with contextual header prepended (no instruction).
- **LLM:** `POST /v1/chat/completions`, `local-llm`; live-verified: gateway metadata reports
  393,216 context, `function_calling`, `reasoning`, `structured_output`, JSON mode; returns
  `content` + `reasoning_content` (reasoning excluded from memory/answers; usage tracked; empty
  `content` handled with budget retry). Optional streaming uses the same endpoint with SSE:
  content/reasoning deltas and fragmented tool calls are assembled into the same `LLMResponse`;
  cache keys and parity match the non-streaming path; gateways that ignore `stream` fall back
  transparently.
- Structured calls: temperature 0, JSON mode/schema + Pydantic; tools with validated args;
  timeouts/retries/concurrency semaphore (`LLM_CONCURRENCY=2`); token/cost accounting; content-hash
  cache key = SHA-256(`model` + `prompt_version` + canonical request) in `llm_cache`; prompt
  version registry. Optional web Ask-mode text/image attachments are sent as OpenAI-compatible
  multipart user content (`text` parts + `image_url` data URLs) to the vision-capable `local-llm`;
  those serving/repair calls bypass the cache, and prompt-token estimation uses a fixed per-image
  token estimate instead of base64 characters.

### 6.2 Prompt inventory — 6 prompts total

| Prompt | Side | When | Output |
|---|---|---|---|
| `table_classifier_v1` | Learning | Batched ≤ 10 uncertain tables | classification, confidence, column roles, direction |
| `table_facts_v1` | Learning | Per rate/slab/compliance/form table | self-contained facts + applicability + evidence |
| `section_enricher_v1` | Learning | 1 unified call/Section | context header + applicability + concepts + implicit links + summary + evidence |
| `serving_agent_system_v1` | Serving | Hot path (1–2 calls incl. tool continuation) | tool calls or final cited answer (includes reference resolution/planning) |
| `session_updater_v1` | Serving | Post-turn (after answer) | profile slot deltas + rolling summary if triggered |
| `answer_repair_v1` | Serving | Only on hard verifier failure (once) | self-corrected/repair draft |

Deferred: `structure_repair_v1`, FAQ/concept-note generation. The streaming API and local web UI
add **no prompts and no pipeline stages** - they reuse the same six prompts and Serving loop
(`serving_agent_system_v1` and `answer_repair_v1` gained Ask-mode attachment rules, without a new
prompt). Information Pack learning (§3.5) is deterministic and adds no prompt; the six
serving/learning prompts above remain the total inventory. The MCP server (§5.5) also adds no
internal prompt or pipeline stage: its three MCP prompts (`grounded_answer`, `research_question`,
`compare_section_mapping`) are static client-side templates returned by `prompts/get` that never
call the gateway, so the internal inventory stays at six. MCP does not expose web attachments.

---

## 7. Configuration

All via pydantic-settings; `.env` git-ignored; no hardcoded URLs/keys; no `DOCLING_*`.

| Group | Variables |
|---|---|
| Storage (all-local embedded) | `LOCAL_KB_DIR=./.local_kb`, `VECTOR_COLLECTION_NAME=statutory_chunks` |
| Documents | `DOCUMENTS_DIR=./data/examples` |
| Embeddings | `EMBEDDING_API_URL=https://your-gateway.example/v1/embeddings`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL=local-embeddings`, `EMBEDDING_DIM=2560`, `EMBEDDING_BATCH_SIZE=16`, `EMBEDDING_TIMEOUT_SECONDS=120`, `EMBEDDING_MAX_RETRIES=3`, `EMBEDDING_QUERY_INSTRUCTION` |
| LLM | `LLM_BASE_URL=https://your-gateway.example/v1`, `LLM_MODEL=local-llm`, `LLM_API_KEY` (blank → `EMBEDDING_API_KEY`), `LLM_ENABLED=true`, `LLM_TIMEOUT_SECONDS=180`, `LLM_MAX_RETRIES=3`, `LLM_MAX_OUTPUT_TOKENS=4096`, `LLM_CONTEXT_WINDOW_TOKENS=262144`, `LLM_TEMPERATURE=0`, `LLM_CONCURRENCY=2`, `LLM_CACHE_ENABLED=true`, `LLM_MIN_CONFIDENCE=0.6`, `LLM_MAX_CALLS_PER_DOC=1500` |
| LLM thinking levels | `LLM_THINKING_LEVEL=low`, `LLM_THINKING_LOW_EFFORT=low` / `LLM_THINKING_MID_EFFORT=high` / `LLM_THINKING_HIGH_EFFORT=max` (gateway `reasoning_effort` only; no token-count hard cap), `LLM_REASONING_EFFORT=low` (unbudgeted learning/updater; blank restores model default) |
| Learning | `LEARN_LLM_MODE=auto` |
| STM | `STM_MAX_TURNS=8`, `STM_SUMMARY_TRIGGER=12`, `STM_DB_PATH=./.local_kb/sessions.db`, `STM_TTL_HOURS=72` |
| Retrieval/Serving | `VECTOR_TOP_N=30`, `FTS_TOP_N=30`, `RRF_K=60`, `GRAPH_MAX_HOPS=2`, `EXPANSION_TOP_K=5`, `DEFAULT_QUERY_TOP_K=8`, `CONTEXT_MAX_CHARS=24000`, `SERVING_MAX_TOOL_CALLS=4` |
| Web UI (optional `[web]` extra) | `WEB_HOST=127.0.0.1`, `WEB_PORT=8000`, `WEB_ALLOW_THINKING=false` |
| MCP server (optional `[mcp]` extra) | `MCP_HOST=127.0.0.1`, `MCP_PORT=8001`, `MCP_ALLOWED_HOSTS` (blank), `MCP_ALLOWED_ORIGINS` (blank) |
| Logging | `LOG_LEVEL=INFO` |

---

## 8. CLI & Library

```text
virtual-ca learn <bundle-or-dir> [--statute CODE] [--llm auto|off|full] [--force]
                                 [--dry-run] [--limit-sections N] [--report PATH]
virtual-ca query "<question>" [--top-k N] [--json] [--statute CODE] [--session-id ID]
virtual-ca ask   "<question>" [--top-k N] [--max-tool-calls N] [--json]
                                 [--session-id ID] [--show-trace]
virtual-ca chat  [--session-id ID] [--new-session] [--reset-session]
                                 [--max-tool-calls N]
virtual-ca stats [--json]
virtual-ca review [--json]
virtual-ca export-kb <dest-dir-or.zip> [--sessions|--no-sessions] [--json]
virtual-ca import-kb <source-dir-or.zip> [--force] [--dry-run] [--json]
virtual-ca pack validate <dir-or-zip> [--json]
virtual-ca pack learn <dir-or-zip> [--dry-run] [--report PATH] [--json]
virtual-ca pack list [--track mandatory|developmental] [--json]
virtual-ca pack show <pack_id> [--json]
virtual-ca pack remove <pack_id> [--yes] [--dry-run] [--json]
virtual-ca pack reset [--track mandatory|developmental] [--yes] [--dry-run] [--json]
virtual-ca ui [--host HOST] [--port PORT] [--open] [--allow-thinking] [--allow-remote]
virtual-ca mcp [--host HOST] [--port PORT] [--allow-remote]
```

Library: `VirtualCA(config)` → `.learn()`, `.query()`, `.ask()`, `.ask_stream()`, `.session()`,
`.reset_session()`, `.stats()`, `.export_kb()`, `.import_kb()`, `.validate_pack()`,
`.learn_pack()`, `.list_packs()`, `.get_pack()`, `.remove_pack()`, `.reset_packs()`, plus the
read-only Serving helpers `.get_session()`, `.list_documents()`, `.hybrid_search()`,
`.get_chunk()`, `.section_neighborhood()` and `.resolve_mapping()` used by the MCP tools;
`.ask()`/`.ask_stream()` accept optional `thinking_level` (`low|mid|high`, resolved via settings
to gateway `reasoning_effort` only) or explicit `reasoning_effort`; direct `LearningAgent`,
`ServingAgent`, `PackAgent` for tests.
`--json` = Pydantic-serialized responses.
`ui` requires the optional `[web]` extra and serves the static browser app; non-loopback hosts
need `--allow-remote`. `mcp` requires the optional `[mcp]` extra (`mcp>=2.3,<3`) and serves MCP
Streamable HTTP at `/mcp` (default `http://127.0.0.1:8001/mcp`); non-loopback hosts need
`--allow-remote`; `create_mcp_app`/`create_mcp_server` are importable from `virtual_ca.mcp.server`
for embedding/tests.

---

## 9. Testing & Verification

- **Unit tests offline:** loader shapes/furniture/reading order; table classification + row state
  machine (section 532 carry-over, bracket repairs, degraded exclusion); segmentation (run-in,
  provisos/explanations, schedules/rules/forms); normalization/UIDs; mapping types; cross-refs +
  footnotes; validator (schema/UID/evidence/numeric/confidence); LLM client (`MockTransport`:
  JSON mode, `reasoning_content`, empty content, retries, cache, tool parse, batching ≤ 10);
  local storage contracts (`EphemeralClient`, in-memory NX, SQLite `:memory:`);
  RRF + ranking-only applicability boost (no hard LLM filters); small-to-big (parent-document)
  context expansion; tools `has_full_text`; STM
  slots/override/reference resolution/rolling summary/session isolation; deterministic verifier/
  critic (strict `[uid]`, union plain-text check, mapping flags, incomplete-source disclosure);
  conditional self-correction/repair only on hard failure; hot-path call count ≤ 2 LLM calls.
- **Streaming + local web UI tests:** `MockTransport` SSE streaming (content/reasoning deltas,
  fragmented tool calls, usage tolerance, `[DONE]`/malformed frames, pre-stream retry, mid-stream
  failure, empty-content reset/retry, cache parity, non-SSE fallback); `ServingAgent.ask_stream`
  event order/parity, thinking gate + absence from `Answer`/trace/session, cancellation without
  partial STM save; SSE envelope sequencing/single terminal/heartbeat/early close; FastAPI app
  (capabilities incl. `llm_model`/thinking levels/context window, stats, session CRUD, query SSE,
  ask SSE with/without thinking, `stream=False`, thinking-level default/override + updater
  exclusion, token totals/model trace, validation/limits, Origin guard `403`, busy lock `409`,
  generic `500`, static assets/CSP/no inline script or event handlers, 5-level text-size and
  Low/Mid/High thinking-level markup); LLM client reasoning-effort payload and cache-key tests;
  `ServingAgent` effort forwarding, token-usage totals and validation; CLI
  `ui` parser/gates/lazy-extra hint/runner wiring; runner loopback gate, browser-open thread and
  bind-failure paths.
- **MCP server tests:** SDK client round-trip over in-process ASGI and real loopback uvicorn
  (`initialize`, `tools/list` annotations + strict schemas, `resources/list|templates|read`,
  `prompts/list|get`); all 10 tools incl. `ask` with/without session, `query_context`,
  `hybrid_search` filters, parent-document-expanded `get_chunk`, neighborhood, mapping direction/status, session
  create/get/reset/busy locks, `get_stats`; LLM-disabled exact error; content cap +
  `content_truncated` + full chunk resource; resources (guide/capabilities/stats/documents/packs/
  pack detail sanitized/session/chunk) and static prompts; transport security (loopback
  Host/Origin allowlists, `--allow-remote` gate + warning, extra allowlists, wildcard warning),
  421 Host / 403 Origin / 413 body / index / security headers / stateless JSON; guard middleware
  generic 500 + already-started responses; CLI `mcp` parser/gates/lazy-extra hint; runner banner,
  bind failure, shutdown close; `VirtualCA` read-only helper facade tests.
- **Reference bundle regression (local, skipped if absent):** 910 pages, 303 tables, 29 mapping
  tables, 43 degraded, 536/536 sections or reported misses, glitch repairs, section 2/3 boundaries.
- **Golden eval (`tests/eval/`):** 34 synthetic queries + 27 reference-bundle
  queries + 5 multi-turn scripts (10 turns); metrics report in `tests/eval/eval_report.json`:
  Hit@8 **1.000** (synthetic 34/34, reference 27/27), MRR (0.919 / 0.909), mapping-pair recall
  **1.000** (9/9 / 17/17), citation resolution **100%**, unsupported claim rate **0%**,
  mapping-flag completeness **100%**, incomplete-source (`stub_disclosure_accuracy`) disclosure
  **100%**, STM slot accuracy **100%**,
  table classification accuracy **100%**, learning calls/tokens/cost/latency recorded;
  query p50 ~17 ms synthetic / ~63 ms reference (< 1 s gate).
- **Live integration (`scripts/integration_check.py`):** `/models` + `local-llm`
  chat + JSON + forced tool-call + streaming smoke; embeddings 2,560 dims; mini auto-learn on the
  hierarchy fixture → query + streamed `ask_stream` with live LLM (draft matches verified answer,
  verification + citation resolution + session) → stats; MCP Streamable HTTP smoke on an
  ephemeral loopback port via the official SDK client (skipped when `[mcp]` is absent or
  `--skip-mcp`): `tools/list`, `get_stats`, `query_context`, verified `ask` + STM session
  persistence/reset, capabilities resource; optional real bundle learn via `--real-bundle`;
  non-zero exit on failure; keys never printed (redacted errors). A separate live MCP smoke test
  (`tests/integration/test_live_mcp.py`) is gated on `VIRTUAL_CA_LIVE=1`.

---

## 10. Implementation Status

All components described in this document are implemented and verified:

- Config, Pydantic models, storage Protocols, and local embedded adapters (ChromaDB, NetworkX,
  SQLite FTS5, registry/ledger/LLM cache, sessions) with contract test suites.
- Embeddings + LLM clients (retry/cache/JSON/tools), offline post-Docling bundle loader, table
  pre-parser, hierarchy segmenter, deterministic extractors, and UID normalization.
- Offline incremental indexing pipeline / Learning Agent (`table_classifier_v1`, `table_facts_v1`,
  `section_enricher_v1`), validation gate, contextual embeddings + LTM commit, review queue,
  budget/cache/idempotency, `learn` CLI.
- Online serving agent / Serving Agent + STM (deterministic prep, RRF + ranking-only applicability
  boost + expansion + small-to-big (parent-document) context expansion + source-precedence
  ordering, tools, deterministic verifier/critic + conditional self-correction/repair,
  `session_updater_v1`, `query`/`ask`/`chat`/`stats` CLI, `VirtualCA` facade).
- Golden evaluation (synthetic + reference bundle, multi-turn scripts, table/learning metrics)
  and live integration script (`scripts/integration_check.py`); failure-driven retrieval/FTS/
  context/table-heuristic tuning; all evaluation gates pass.
- KB export/import (`export-kb` / `import-kb`, `VirtualCA.export_kb` / `.import_kb`,
  `storage/local/transfer.py`) with `kb_meta.json` validation, atomic swap/rollback, session
  handling, and round-trip guarantee tests (stats/query parity, learn skip, cache reuse).
- Local web UI + streaming (`virtual-ca ui`, `[web]` extra FastAPI + uvicorn, zero-build static
  frontend, SSE bridge, thinking/trace/sources/session/raw toggles, five-level persisted text
  size, model/token usage readouts (`llm_model`, `trace.usage`, `trace.model`), independent
  Low/Mid/High thinking levels mapped to gateway `reasoning_effort` (no token-count hard cap;
  context window separate), `ServingAgent.ask_stream`, `VirtualCA.ask_stream`, streaming
  `LLMClient.chat`, CLI/live integration checks).
- MCP server (`virtual-ca mcp`, optional `[mcp]` extra, official MCP Python SDK v2 `MCPServer`,
  Streamable HTTP stateless JSON at `/mcp`, 10 Serving-only tools, 8 resources, 3 static prompt
  templates, strict argument schemas, 1,600-char block cap + full chunk resource, per-session
  turn locks, DNS-rebinding allowlist + `--allow-remote` gate, shared validation helpers,
  integration smoke and live test).

Storage remains all-local embedded (ChromaDB + NetworkX + SQLite); there is no
Postgres/AGE/pgvector or external database/serving daemon. The optional `virtual-ca ui` and
`virtual-ca mcp` commands are additive in-package transports that run in-process against the same
embedded KB (one serving process at a time per `LOCAL_KB_DIR`).

---

## 11. Official Technical References

- OpenAI-compatible Chat Completions API: <https://platform.openai.com/docs/api-reference/chat>
- Qwen3-Embedding-4B model card: <https://huggingface.co/Qwen/Qwen3-Embedding-4B>
- ChromaDB Python client: <https://docs.trychroma.com/reference/python/client>
- SQLite FTS5: <https://www.sqlite.org/fts5.html>
- NetworkX JSON graph (node-link): <https://networkx.org/documentation/stable/reference/readwrite/json_graph.html>
- Model Context Protocol (MCP) documentation: <https://modelcontextprotocol.io/docs/getting-started/intro>
- GraphRAG (Microsoft Research): <https://microsoft.github.io/graphrag/>
- ReAct (reasoning + acting with tools): <https://arxiv.org/abs/2210.03629>
- Reciprocal Rank Fusion (Cormack, Clarke & Büttcher, SIGIR 2009): <https://doi.org/10.1145/1571941.1572114>
