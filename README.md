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
  See [docs/LEARNING.md](docs/LEARNING.md).
- **Serving Agent** — answers questions over the local knowledge base using hybrid retrieval
  (vector + keyword + knowledge graph), short-term memory for multi-turn sessions, a bounded
  tool-using LLM loop, and deterministic self-verification of citations, mapping flags and
  stub disclosures. See [docs/SERVING.md](docs/SERVING.md).
- **All-local embedded storage** — ChromaDB (vectors), NetworkX (graph), SQLite FTS5
  (keyword search) and SQLite sessions live under `LOCAL_KB_DIR`; no database server, Docker,
  or separate serving process is required. The embeddings/LLM gateway is the only network
  dependency.
- **Local web UI (optional)** — `virtual-ca ui` serves the browser app on a chosen port
  (loopback by default) with streamed answers, toggleable thinking diagnostics and trace,
  sources/citations, session memory, raw events, a five-level text-size selector, configured
  model + token usage readouts, and thinking-budget presets. It is shipped as static assets
  inside the package: no Node build, CDN, or external service. See [docs/WEB_UI.md](docs/WEB_UI.md).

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
#    Optional: include the web UI dependencies (FastAPI + uvicorn)
python -m pip install -e ".[dev,web]"

# 3. Create your local environment file (never commit .env)
Copy-Item .env.example .env
#    -> edit endpoints and fill in EMBEDDING_API_KEY (and optionally LLM_API_KEY)
```

Without the `[web]` extra the CLI, Learning Agent, Serving Agent and `ask_stream()` library
API all work; only `virtual-ca ui` needs `.[web]` (or `pip install -e ".[web]"`).

Verify the CLI:

```powershell
.\.venv\Scripts\virtual-ca.exe --version
```

## Configuration

All settings are read from environment variables or `.env`. Set the endpoints to your own
OpenAI-compatible gateway. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for the key-variable
reference table, [`.env.example`](.env.example) for the complete commented list, and
[ARCHITECTURE.md §7](ARCHITECTURE.md#7-configuration) for the grouped full settings.

> Storage is always the local embedded stack; there is no `STORAGE_BACKEND`, `DATABASE_URL`, or
> `POSTGRES_*` configuration.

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

To run the project, supply your own **eligible** dataset — documents you are licensed and
authorized to use. See [Prepare documents](#prepare-documents).

## Prepare documents

Place your eligible offline post-Docling bundles under `data/examples/` (git-ignored), or point
`DOCUMENTS_DIR` elsewhere. Bundle layout (see
[data/examples/README.md](data/examples/README.md) for the optional `metadata.json` example):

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

```powershell
# Learn using the default mode from LEARN_LLM_MODE (auto)
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/act/
```

See [docs/LEARNING.md](docs/LEARNING.md) for all learning options (`--statute`, `--llm
off|auto|full`, `--dry-run`, `--limit-sections`, `--report`, `--force`), `review`, modes,
validation/budget/idempotency behavior, and the Python API.

## Run the Serving Agent

```powershell
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?"
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?"
```

See [docs/SERVING.md](docs/SERVING.md) for `stats`, `query`/`ask`/`chat` options, the ask/chat
pipeline and verification flow, Python API, and the `VirtualCA` facade.

## Local web UI (optional)

`virtual-ca ui` serves an all-local browser UI for the Serving Agent: streamed answers, clickable
citations, trace/sources/session/thinking/raw-events panels, persisted feature toggles,
five-level text size, model/token accounting, and thinking-budget presets. See
[docs/WEB_UI.md](docs/WEB_UI.md) for commands, flags, feature details, safety/scope, and the
streaming library contract.

## Export and import the knowledge base

Move a fully learned local KB to another machine (or take a backup) as a portable directory or
`.zip` package with no source documents and **no re-embedding** via `export-kb` / `import-kb`.
See [docs/KB_TRANSFER.md](docs/KB_TRANSFER.md) for commands, package contents and manifest,
import validation and atomic swap, guarantees, caveats, and the Python facade.

## Tests & benchmarks

Current snapshot: **544 passed, 2 live-skipped**; coverage **90%**; golden eval **all 17 gates
pass**; `ruff` check/format and strict `mypy` clean. See [BENCHMARK.md](BENCHMARK.md) for full
test, coverage, golden-eval, real-bundle learning results, methodology, and verification commands.

## Official references

See [ARCHITECTURE.md §11](ARCHITECTURE.md#11-official-technical-references) for official
references (OpenAI-compatible Chat Completions API, Qwen3-Embedding-4B, ChromaDB Python client,
SQLite FTS5, NetworkX JSON graph).

## License

This project is licensed under the **MIT License**. See [LICENSE.md](LICENSE.md) for the full
license text, or read the canonical license at <https://opensource.org/licenses/mit>.

The MIT License applies to the code and artifacts in this repository. Archive and
not-maintained status describe the project's maintenance posture only; they do not limit the
rights granted by the license.

Copyright © 2026 Nilay Parikh.
