# Virtual CA — Continuous Learning Agent for Tax & Regulatory Knowledge

Virtual CA is a self-hosted, offline-document **Learning + Serving** GraphRAG backend for Indian
Income Tax statutes: the **Indian Income-tax Act, 2025 / Income-tax Rules, 2026** and the historical
**Indian Income-tax Act, 1961 / Income-tax Rules, 1962** and Finance Acts. It is a worked example of a
**Continuous Learning Agent** — an agent built for continuously changing domains such as finance,
compliance, tax, and law, where new rules, laws, or guidelines can be learned on the fly and
applied immediately.

The Learning Agent turns each new eligible document bundle into structured, validated local
memory (knowledge graph + vectors + full-text search); the Serving Agent draws on that memory on
the very next question — no retraining or redeployment — so answers reflect the newly learned
material with citations and deterministic verification.

> **Project notices**
>
> - **Archive only — not maintained.** This repository is a scoped-down proof of concept derived
>   from original work, disclosed as-is so others can learn from, extend, reuse, and benefit from
>   it. There is no support, roadmap, or update commitment; issues and pull requests may not be
>   reviewed.
> - **Educational use only — not for production or real-life reliance.** Provided under the
>   [MIT License](LICENSE.md) "as is", without warranty of any kind. It does not provide legal,
>   tax, or professional advice; always verify against official statutory sources and consult a
>   qualified professional before relying on any output.
> - **Reduced, hardcoded reference implementation.** Commercially sensitive code and practices
>   were removed and replaced with hardcoded simplifications, especially around LLM-based graph
>   construction and enrichment in the Learning Agent. Validation is now static/deterministic;
>   originally it was implemented with a custom LoRA based on IBM Granite Guardian. Other
>   adjustments keep the example lightweight and easy to learn. The hardcoding is intentional, not
>   a production defect.

## Continuous Learning Agent

Finance, compliance, tax, and law do not stand still: rates change, rules are amended, circulars
and notifications arrive, and old provisions give way to new ones. A **Continuous Learning Agent**
is an agent that remains useful in such an environment by converting new, authoritative material
into durable knowledge as it arrives and applying that knowledge immediately to subsequent work —
without retraining the underlying model or rebuilding the system.

Virtual CA demonstrates this pattern in an educational, self-contained form:

1. **Learn continuously** — the Learning Agent ingests new offline post-Docling document bundles
   (statutes, rules, Finance Acts, circulars, notifications), reconstructs statutory structure
   (sections, sub-sections, provisos, explanations, schedules, tables, comparative mappings),
   and validates LLM-assisted enrichment. Bundles are fingerprinted for idempotency; changed
   model/prompt versions or `--force` reconcile stale knowledge.
2. **Remember locally** — learned knowledge is committed to long-term memory in embedded,
   in-process storage: a knowledge graph (NetworkX), a vector index (ChromaDB), and a BM25
   full-text index (SQLite FTS5), together with provenance and applicability metadata.
3. **Apply immediately** — the Serving Agent queries that same memory on the next question.
   Newly learned sections, mappings, and rules are available at once through hybrid retrieval
   and graph expansion, with citations, stub disclosure (`has_full_text=false`), and
   deterministic self-verification.
4. **Stay grounded** — deterministic parsing owns structure and facts; every LLM proposal must
   pass schema, UID, evidence-quote, and numeric validation gates. Rejected or low-confidence
   items go to a review queue instead of entering the knowledge base.

The loop is domain-agnostic: supply another eligible corpus (a different jurisdiction, financial
regulation, or compliance framework) and the agent can continuously learn and apply it. The
project remains strictly an educational and research example — not a production compliance system
or a substitute for professional advice.

## What it does

- **Learning Agent** — reads offline post-Docling document bundles, reconstructs statutory
  structure (sections, sub-sections, provisos, explanations, schedules, tables, mappings),
  uses an LLM for validated enrichment (table classification/facts, contextual headers,
  applicability, concepts, summaries), and commits long-term memory to the local knowledge base.
- **Serving Agent** — answers questions over the local knowledge base using hybrid retrieval
  (vector + keyword + knowledge graph), short-term memory for multi-turn sessions, a bounded
  tool-using LLM loop, and deterministic self-verification of citations, mapping flags and
  stub disclosures.
- **All-local embedded storage** — ChromaDB (vectors), NetworkX (graph), SQLite FTS5
  (keyword search) and SQLite sessions live under `LOCAL_KB_DIR`; no database server, Docker,
  or separate serving process is required. The embeddings/LLM gateway is the only network
  dependency.

## Prerequisites

- Python **3.10+**
- Your own eligible document bundles in offline post-Docling format (see **Data availability**)
- Network access to an OpenAI-compatible gateway providing embeddings and chat completions,
  configured in `.env`
- No database server, Docker, or separate serving process is required

## Installation

```powershell
# 1. Create / activate the virtualenv
.\.venv\Scripts\Activate.ps1

# 2. Install the package in editable mode with dev extras
python -m pip install -e ".[dev]"

# 3. Create your local environment file (never commit .env)
Copy-Item .env.example .env
#    -> edit endpoints and fill in EMBEDDING_API_KEY (and optionally LLM_API_KEY)
```

Verify the CLI:

```powershell
.\.venv\Scripts\virtual-ca.exe --version
```

## Configuration

All settings are read from environment variables or `.env`. See `.env.example` for the complete,
commented list. Set the endpoints to your own OpenAI-compatible gateway:

| Variable | Default / placeholder | Notes |
|---|---|---|
| `LOCAL_KB_DIR` | `./.local_kb` | Local embedded storage: Chroma store, `graph.json`, `fts.db`, `sessions.db` |
| `DOCUMENTS_DIR` | `./data/examples` | Offline post-Docling bundles for the Learning Agent |
| `EMBEDDING_API_URL` | `https://your-gateway.example/v1/embeddings` | Your OpenAI-compatible embeddings endpoint |
| `EMBEDDING_MODEL` | `qwen3-embedding-4b` | Sent as `model` |
| `EMBEDDING_DIM` | `2560` | Validated on every embedding response |
| `EMBEDDING_API_KEY` | _(secret)_ | Gateway key: `Authorization: Bearer <key>`; never commit |
| `LLM_BASE_URL` | `https://your-gateway.example/v1` | Your OpenAI-compatible chat base URL |
| `LLM_MODEL` | `qwen3.8-flash-next` | Learning + Serving reasoning model |
| `LLM_API_KEY` | _(blank)_ | Optional override; falls back to `EMBEDDING_API_KEY` |
| `LLM_MAX_CALLS_PER_DOC` | `1500` | Learning call budget guard (scales with sections + tables) |
| `LEARN_LLM_MODE` | `auto` | Default learning mode: `auto` / `off` / `full` |
| `STM_MAX_TURNS` / `STM_SUMMARY_TRIGGER` | `8` / `12` | Session buffer size / rolling summary trigger |
| `STM_DB_PATH` / `STM_TTL_HOURS` | `./.local_kb/sessions.db` / `72` | SQLite session store / expiry |

> Replace the placeholder URLs with your actual gateway endpoint. Storage is always the local
> embedded stack; there is no `STORAGE_BACKEND`, `DATABASE_URL`, or `POSTGRES_*` configuration.

## Data availability

**No proprietary document data is distributed with this repository** — we have not disclosed any
proprietary material that we do not have the right to distribute, and the raw processed bundles
are not committed here. Due to the size of the raw processed data (tens of MB per document) and
redistribution constraints, the Docling JSON bundles are skipped and remain git-ignored; only
tracked layout READMEs and a `.gitkeep` placeholder describe the expected folders under
`data/examples/income-tax-bare-2025-india/` (`act/`, `rules/`, `proprietary/`).

Interested in the processed files for a **strictly non-commercial** purpose? Reach out to the
maintainer (open an issue or contact [@nilayparikh](https://github.com/nilayparikh)) — happy to
hear case-by-case on merit about releasing processed files to individuals.

To run the project, make the agent learn from your own **eligible** dataset — documents you are
licensed and authorized to use, such as official statutes, rules, circulars, or other
public-domain/appropriately licensed material. Place the offline post-Docling bundles under
`data/examples/` (or another `DOCUMENTS_DIR`) and run the Learning Agent to build your local
knowledge base.

## Prepare documents

Place your own eligible offline post-Docling bundles under `data/examples/` (git-ignored), or
point `DOCUMENTS_DIR` at another location. Bundle layout:

```text
data/examples/<bundle-name>/
├── <Document>.json            # DoclingDocument JSON (raw or wrapped result)
├── <Document>.md              # optional Markdown export
├── metadata.json              # optional statute metadata manifest
└── artifacts/                 # optional page images (not parsed)
```

The repository reserves this example tree (only layout docs/placeholders are tracked; raw data
stays ignored):

```text
data/examples/income-tax-bare-2025-india/
├── act/                       # Income-tax Act, 2025 bare Act (README tracked; data skipped)
├── rules/                     # Income-tax Rules, 2026 (README tracked; data skipped)
└── proprietary/               # local normalized reference bundle (.gitkeep tracked; data ignored)
```

Accepted inputs are raw `DoclingDocument` JSON, docling-serve-style wrapped results
(`document.json_content` / `md_content`), and Markdown-only bundles. No Docling service is called.

**Bundle hygiene note:** the reference bundle used during development was normalized to a single
`bundle.json` + `metadata.json` (front/back matter, publication furniture, and page images were
removed by a one-off script now kept under the git-ignored `.archive/`; the loader itself has no
sanitization logic). Local source archives (`.zip`), original PDFs, and other unused extraction
outputs also live under the git-ignored `.archive/`. When you prepare your own bundles, keep only
what learning needs — the Docling JSON, optional Markdown/metadata, and ignore `artifacts/` page
images — and do not commit bulky archives or third-party source files.

## Run the Learning Agent

The Learning Agent ingests one bundle (or a directory of bundles) into the local knowledge base:

```powershell
# Learn using the default mode from LEARN_LLM_MODE (auto)
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/act/

# Explicit statute override and LLM mode
.\.venv\Scripts\virtual-ca.exe learn <bundle> --statute ITA_2025 --llm auto

# Deterministic only + dry run (no commit, no LLM calls)
.\.venv\Scripts\virtual-ca.exe learn <bundle> --llm off --dry-run

# Full enrichment (bypasses LLM cache), cap sections processed, write a JSON report
.\.venv\Scripts\virtual-ca.exe learn <bundle> --llm full --limit-sections 20 --report learn.json

# Re-learn an already-ingested bundle (reconciles stale content; cached LLM calls are reused)
.\.venv\Scripts\virtual-ca.exe learn <bundle> --force

# Inspect pending rejected / low-confidence proposals
.\.venv\Scripts\virtual-ca.exe review --json
```

**Learning modes:**

- `off` — deterministic extraction, template context headers and embeddings only.
- `auto` — batched `table_classifier_v1`, `table_facts_v1` for rate/slab and compliance/form
  tables, unified `section_enricher_v1` per section (short/boilerplate sections skipped).
- `full` — enrich all sections and bypass the LLM response cache.

Every LLM proposal passes schema, column-role, UID, evidence and numeric validation gates;
rejected or low-confidence items go to the review queue and never enter the knowledge base.
Unchanged bundles are skipped automatically (0 LLM calls); `--force` or a model/prompt change
reconciles stale graph/vector/FTS content idempotently. The per-document call budget is
`max(LLM_MAX_CALLS_PER_DOC, sections + tables + 50)`; budget exhaustion or gateway failures stop
gracefully and resume from cache on the next run.

**Run the Learning Agent from Python:**

```python
import asyncio
from virtual_ca.app import VirtualCA


async def main() -> None:
    async with VirtualCA() as app:
        reports = await app.learn(
            "data/examples/income-tax-bare-2025-india/act/",
            statute_override="ITA_2025",
            mode="auto",
        )
        for report in reports:
            print(report.doc_id, report.status, report.counts)


asyncio.run(main())
```

## Run the Serving Agent

The Serving Agent queries the local knowledge base. Check the knowledge base first:

```powershell
.\.venv\Scripts\virtual-ca.exe stats --json
```

**Context retrieval only (no LLM):**

```powershell
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?"
.\.venv\Scripts\virtual-ca.exe query "mapping for section 20" --statute ITA_2025 --top-k 8
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?" --json
```

**Grounded answer with citations and verification (LLM):**

```powershell
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?"
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?" --show-trace
.\.venv\Scripts\virtual-ca.exe ask "I am an individual. What about the second proviso?" --session-id client-1 --json
```

**Interactive multi-turn chat (persistent session with short-term memory):**

```powershell
.\.venv\Scripts\virtual-ca.exe chat --session-id client-1
.\.venv\Scripts\virtual-ca.exe chat --new-session
.\.venv\Scripts\virtual-ca.exe chat --session-id client-1 --reset-session
```

- `query` returns provenance-rich context blocks only and never calls the LLM.
- `ask` returns a grounded answer with `[uid]` citations and a verification report; it persists
  session state only when `--session-id` is supplied.
- `chat` keeps a persistent session (profile slots, working memory, conversation summary); type
  `exit` to quit or `reset` to clear the session.

**What happens on `ask` / `chat`:** deterministic citation extraction and hybrid retrieval seed
→ bounded tool loop (`resolve_mapping`, `get_section_neighborhood`, `hybrid_search`,
`get_chunk`; typical 1–2 LLM calls) → RRF fusion + soft applicability boost + graph expansion +
small-to-big hydration + authority-ordered context → deterministic verification (strict `[uid]`
citations, plain-text mentions, split/merged/omitted mapping flags, stub `has_full_text=false`
disclosure, groundedness) → one-shot answer repair only on hard failure → grounded answer with
citations and `VerificationReport`. A single post-turn call updates taxpayer profile slots and
the rolling summary; working memory is updated deterministically.

**Run the Serving Agent from Python:**

```python
import asyncio
from virtual_ca.app import VirtualCA


async def main() -> None:
    async with VirtualCA() as app:
        result = await app.query("What does section 15 say?", top_k=8)
        print(f"{len(result.blocks)} context blocks")

        answer = await app.ask(
            "What deduction applies under section 15?",
            session_id="client-1",
        )
        print(answer.answer)
        print("verified:", answer.verification.passed)
        print("citations:", [citation.uid for citation in answer.citations])

        state = app.session("client-1")
        print("session turns:", len(state.turns))
        print(app.stats())


asyncio.run(main())
```

The `VirtualCA` facade exposes `.learn()`, `.query()`, `.ask()`, `.session()`,
`.reset_session()`, `.stats()`, `.export_kb()`, `.import_kb()` and `.close()` (or use
`async with VirtualCA() as app:`). `export_kb`/`import_kb` require `VirtualCA` to own its storage.
For automation, `LearningAgent` and `ServingAgent` are also available directly under
`virtual_ca.learning.agent` and `virtual_ca.serving.agent`.

## Export and import the knowledge base

You can move a fully learned local KB to another machine (or take a backup) as a portable
directory or `.zip` package — no source documents needed on the target and **no re-embedding**:

```powershell
# Export the local KB (sessions excluded by default)
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup/
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup.zip --no-sessions --json

# Include STM sessions (privacy: contains conversation/profile data)
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup.zip --sessions

# Validate a package and preview target state without importing
.\.venv\Scripts\virtual-ca.exe import-kb kb-backup.zip --dry-run --json

# Import into the configured LOCAL_KB_DIR (an existing non-empty KB needs --force)
.\.venv\Scripts\virtual-ca.exe import-kb kb-backup.zip --force
```

**What the package contains:** the export manifest `kb_meta.json` (format/schema/package/
ChromaDB versions, collection name, embedding dimension/model, LLM model, counts), `chroma/`
(stored vectors), `graph.json`, `fts.db` (chunks + FTS5, document registry, learning ledger,
review queue, LLM response cache), optional `sessions.db` when `--sessions` is passed, and
nothing else.

The manifest is a simple JSON file recording the configuration expected at import time:

```json
{
  "format_version": 1,
  "schema_version": 1,
  "package_version": "0.1.0",
  "chromadb_version": "1.5.9",
  "created_at": "2026-12-19T00:00:00Z",
  "collection_name": "statutory_chunks",
  "embedding_dim": 2560,
  "embedding_model": "qwen3-embedding-4b",
  "llm_model": "qwen3.8-flash-next",
  "includes_sessions": false,
  "counts": {
    "documents": 3,
    "chunks": 13909,
    "learning_runs": 5,
    "learning_items": 2654,
    "review_items": 383,
    "llm_cache": 1201,
    "vectors": 13909,
    "nodes": 15768,
    "edges": 16318,
    "sessions": 0
  }
}
```

**Import behavior:** the package is validated first (`kb_meta.json` versions/dimensions/
collection/embedding model/counts, SQLite integrity + schema + counts, graph structure/counts,
Chroma collection/dimension/vector count, session counts); a mismatch in format/schema,
`chromadb` version, embedding dimension/model, or collection name rejects the package before the
target is touched, while package-version or LLM-model differences are reported as warnings.
Importing into a target that already has content requires `--force` (`--dry-run` reports
`requires_force` without modifying anything). The package is staged next to the target and
swapped in atomically, with rollback if the swap fails. A package exported without sessions does
not overwrite an external `STM_DB_PATH`; one exported with sessions replaces it atomically (or
relocates `sessions.db` when `STM_DB_PATH` lives inside `LOCAL_KB_DIR`).

**Guarantees:** the document registry (SHA-256 + run signatures), LLM response cache and stored
vectors travel unchanged, so an unchanged `learn` skips with 0 LLM calls, a forced re-learn replays
cached responses with 0 new LLM calls, and serving/query results match the source KB without
re-embedding.

**Caveats:**

- **Pin `chromadb` to the exact same version** on both machines — the stored Chroma SQLite
  format is not guaranteed portable across versions, and import rejects a version mismatch.
- The export carries learned statutory content and cached LLM responses even without sessions —
  treat it as sensitive data; `--sessions` adds profile/conversation data, so it is excluded by
  default.
- **Close any app/storage/process using the KB before exporting or importing** (especially on
  Windows, where open files can block copy/rename); the facade closes and reopens its own storage
  for you.
- The export destination must be outside `LOCAL_KB_DIR` and empty or not yet existing.
- On the Python facade: `await app.export_kb("kb-backup.zip", include_sessions=False)` and
  `await app.import_kb("kb-backup.zip", force=True, dry_run=False)` return typed
  `KBExportReport` / `KBImportReport` models (raise `KBTransferError` on failure).

## Tests & benchmarks

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m tests.eval.runner --reference --report tests/eval/eval_report.json
```

- **Tests:** **435 passed, 2 skipped** (437 collected; the 2 skips are live-gateway tests gated on
  `VIRTUAL_CA_LIVE=1`); `ruff` check/format and strict `mypy` are clean.
- **Golden eval:** all **17 gates pass** — synthetic retrieval **Hit@8 1.000 (34/34)**, reference
  ITA_2025 bundle **Hit@8 0.963 (26/27)** with **mapping-pair recall 1.000 (17/17)**, and gov
  Income-tax Rules 2026 / Forms / Schedules **Hit@8 1.000 (13/13)**; sub-200 ms p95 retrieval in
  the offline 64-dim lexical-embedding proxy.
- **Real-bundle learning:** proprietary ITA_2025 reference bundle **536/536 mapping rows**
  (43 rotated tables safely excluded, **0 rejected**), bare Act **536/536 sections** and 16
  schedules (**0 rejected**), and Rules 2026 **333 rules / 138 forms** (deterministic core
  0 rejected; `--llm auto` enrichment: **2,169 accepted** proposals → 1,039 table facts and 320
  rule summaries, with **357 rejected / 26 review** proposals gated before commit in a 383-item
  review queue — 292 output-token truncations plus evidence-quote, schema and identifier
  validation failures; nothing unvalidated is committed).

**Why these benchmarks perform well on legal and complex structured documents:** deterministic
parsing owns statutory structure (mappings, sections, rules, provisos/explanations, nested clauses,
forms) and excludes degraded tables rather than guessing; Small-to-Big child retrieval hydrates
parent sections and siblings; hybrid vector + BM25 FTS5 + RRF retrieval adds title boosts,
deterministic citation seeds (section/rule/form/schedule), mapping-aware dual seeds and typed graph
expansion; contextual LLM enrichment stays behind schema/UID/evidence/numeric validation gates; and
deterministic verification enforces citations, mapping flags and honest stub disclosure. That
structure-aware hybrid GraphRAG design — not dense similarity alone — is why exact legal identifiers,
crosswalks, provisos and rule/form lookups stay accurate even with a tiny offline embedder.

See [BENCHMARK.md](BENCHMARK.md) for the full test, evaluation, real-bundle learning breakdown,
commands and methodology.

## Official references

- OpenAI-compatible Chat Completions API: <https://platform.openai.com/docs/api-reference/chat>
- Qwen3-Embedding-4B: <https://huggingface.co/Qwen/Qwen3-Embedding-4B>
- ChromaDB Python client: <https://docs.trychroma.com/reference/python/client>
- SQLite FTS5: <https://www.sqlite.org/fts5.html>
- NetworkX JSON graph (node-link): <https://networkx.org/documentation/stable/reference/readwrite/json_graph.html>

## License

This project is licensed under the **MIT License**. See [LICENSE.md](LICENSE.md) for the full
license text, or read the canonical license at <https://opensource.org/license/mit>.

The MIT License applies to the code and artifacts in this repository. Archive and
not-maintained status describe the project's maintenance posture only; they do not limit the
rights granted by the license.

Copyright © 2026 Nilay Parikh.
