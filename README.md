# Virtual CA

Virtual CA is a self-hosted, **agentic RAG** backend for Indian Income Tax statutes with
**deterministic orchestration**: offline incremental indexing, online agentic retrieval, bounded
tool use, citation-grounded answers, deterministic verification, and human-in-the-loop review.
It covers the Income-tax Act, 2025 / Income-tax Rules, 2026 and the historical Income-tax Act,
1961 / Income-tax Rules, 1962 and Finance Acts.

The **offline incremental indexing pipeline** (called the Learning Agent in this repository)
turns offline post-Docling document bundles into local, validated **long-term memory** (knowledge
graph + vectors + full-text search). It updates the index without retraining model weights. The
**online serving agent** answers from that memory on the next question with hybrid retrieval,
citations, a bounded tool loop, a deterministic verifier and one-shot self-correction/repair.

> **Educational reference release.** A simplified, self-contained implementation shared for
> learning and reuse of patterns and practices. Provided "as is" under the
> [MIT License](LICENSE.md), for educational and research use only — not for production or
> real-life legal/tax decisions, and not a substitute for professional advice. See
> [ARCHITECTURE.md](ARCHITECTURE.md) for the design contract.

## What it does

- **Offline incremental indexing pipeline (Learning Agent)** — loads offline post-Docling bundles
  (Docling JSON, wrapped JSON, or Markdown), reconstructs statutory structure (sections,
  sub-sections, provisos, explanations, schedules, tables, comparative mappings), uses
  validated LLM enrichment, and commits long-term memory. Rejected or low-confidence proposals
  enter a human-in-the-loop (HITL) review queue. See [docs/LEARNING.md](docs/LEARNING.md).
- **Information Packs** — supplementary mandatory and developmental material learned through a
  separate generic, deterministic, data-driven path (`virtual-ca pack ...`), anchored to existing
  statutory UIDs and replaceable as a whole by `pack_id`. See
  [docs/LEARNING.md](docs/LEARNING.md#mandatory-and-developmental-information-packs).
- **Online serving agent (Serving Agent)** — agentic retrieval over hybrid GraphRAG (dense
  vector + BM25/FTS5 + graph) with reciprocal rank fusion (RRF), small-to-big (parent-document)
  context expansion, session/working memory, a bounded agentic tool loop (hard `max_tool_calls`
  cap), citation-grounded generation, and a deterministic verifier with one-shot self-correction/
  repair. Explicitly discloses incomplete sources (`has_full_text=false`). See
  [docs/SERVING.md](docs/SERVING.md).
- **All-local embedded storage** — ChromaDB (vectors), NetworkX (graph), SQLite FTS5 (keyword
  search) and SQLite sessions under `LOCAL_KB_DIR`. No database server, Docker, or separate serving
  process; the embeddings/LLM gateway is the only network dependency.
- **Optional transports** — local web UI (`virtual-ca ui`, [docs/WEB_UI.md](docs/WEB_UI.md),
  including Ask-mode text/image attachments for the vision-capable LLM, agent tracing and a
  read-only `/graph` explorer) and MCP server (`virtual-ca mcp`, [docs/MCP.md](docs/MCP.md)) for
  MCP tool integration. Both are Serving-only and bind loopback by default.
- **KB export/import** — move a learned KB as a directory or `.zip` with no re-embedding. See
  [docs/KB_TRANSFER.md](docs/KB_TRANSFER.md).

## Prerequisites

- Python 3.10+
- Your own eligible offline post-Docling document bundles ([Prepare documents](#prepare-documents))
- An OpenAI-compatible gateway for embeddings and chat completions, configured in `.env`

## Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install base + dev extras
python -m pip install -e ".[dev]"
# Optional transports:
# python -m pip install -e ".[dev,web]"   # local web UI
# python -m pip install -e ".[dev,mcp]"   # MCP server

Copy-Item .env.example .env
# Edit .env: set EMBEDDING_API_URL, LLM_BASE_URL, EMBEDDING_API_KEY (optionally LLM_API_KEY)
.\.venv\Scripts\virtual-ca.exe --version
```

`virtual-ca ui` needs the `[web]` extra; `virtual-ca mcp` needs `[mcp]`. Each prints an install
hint if its extra is missing. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) and
[`.env.example`](.env.example) for all settings. Storage is always the local embedded stack under
`LOCAL_KB_DIR`; there are no `STORAGE_BACKEND`, `DATABASE_URL`, or `POSTGRES_*` settings.

## Quick start

The tracked Docling JSON bundles for the Income-tax Act, 2025 and Income-tax Rules, 2026 ship as
`.zip` archives; extract them once (see [Prepare documents](#prepare-documents)), then learn:

```powershell
# 0. Extract the tracked example bundles (extracted files are git-ignored)
Expand-Archive data/examples/income-tax-bare-2025-india/act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/act -Force
Expand-Archive data/examples/income-tax-bare-2025-india/rules/En-Notified-IT-Rules-2026-20-03-2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/rules -Force

# 1. Learn statutory documents (default mode comes from LEARN_LLM_MODE, normally auto)
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/act/
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/rules/

# Optional: learn a supplementary information pack (its statutory anchors must exist in the KB)
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption

# 2. Inspect the knowledge base
.\.venv\Scripts\virtual-ca.exe stats
.\.venv\Scripts\virtual-ca.exe review

# 3. Serve
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?"                  # context only, no LLM
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?"     # grounded answer
.\.venv\Scripts\virtual-ca.exe chat --session-id client-1                         # multi-turn, with STM

# Optional transports (run only one per LOCAL_KB_DIR)
.\.venv\Scripts\virtual-ca.exe ui --port 8000
.\.venv\Scripts\virtual-ca.exe mcp
```

Learning modes are `off`, `auto` and `full`; see [docs/LEARNING.md](docs/LEARNING.md) for flags,
validation, budgets and the Python API. For pack commands, layout, examples and replacement/reset
behavior, see
[docs/LEARNING.md](docs/LEARNING.md#mandatory-and-developmental-information-packs) and
[`data/examples/packs/README.md`](data/examples/packs/README.md). For `query`/`ask`/`chat`,
sessions and verification, see [docs/SERVING.md](docs/SERVING.md).

## Data availability

**Compressed Docling bundles for the Income-tax Act, 2025 and Income-tax Rules, 2026 are
distributed with this repository** as tracked `.zip` archives (JSON + `metadata.json`):

- [`act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip`](data/examples/income-tax-bare-2025-india/act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip)
  — Income-tax Act, 2025 (`ITA_2025`, effective 2026-04-01; ~1.1 MB, 14.0 MB JSON inside).
- [`rules/En-Notified-IT-Rules-2026-20-03-2026.zip`](data/examples/income-tax-bare-2025-india/rules/En-Notified-IT-Rules-2026-20-03-2026.zip)
  — Income-tax Rules, 2026 (`ITR_2026`, effective 2026-03-20; ~2.8 MB, 47.6 MB JSON inside). See
  the bundle READMEs ([act](data/examples/income-tax-bare-2025-india/act/README.md),
  [rules](data/examples/income-tax-bare-2025-india/rules/README.md)) for extraction commands.

Extract them in place before learning; the extracted `.json` files stay git-ignored. The
`proprietary/` bundle is **not** distributed (only a tracked placeholder remains). These files are
provided for educational and research use under the repository's [MIT License](LICENSE.md), from
publicly notified Indian tax legislation processed offline with Docling; verify against the official
gazette text before relying on them.

To run the project with other material, supply your own **eligible** dataset (documents you are
licensed and authorized to use). See [Prepare documents](#prepare-documents).

## Prepare documents

Place your eligible offline post-Docling bundles under `data/examples/` (git-ignored), or point
`DOCUMENTS_DIR` elsewhere. See [data/examples/README.md](data/examples/README.md) for the optional
`metadata.json` example.

```text
data/examples/<bundle-name>/
├── <Document>.json            # DoclingDocument JSON (raw or wrapped result)
├── <Document>.md              # optional Markdown export
├── metadata.json              # optional statute metadata
└── artifacts/                 # optional page images (not parsed)
```

Accepted inputs are raw `DoclingDocument` JSON, docling-serve-style wrapped results
(`document.json_content` / `md_content`), and Markdown-only bundles for statutory learning. No
Docling service is called.

The tracked synthetic fixtures under [`data/examples/packs/`](data/examples/packs/README.md) are
illustrative only. The tracked Docling `.zip` archives under
[`data/examples/income-tax-bare-2025-india/`](data/examples/income-tax-bare-2025-india/act/README.md)
(`act/`, `rules/`) are the distributed example bundles; unzip them in place before learning. Keep
only what learning needs; do not commit extracted raw bundles, extra archives, API keys or
third-party source files.

## Documentation

- [docs/LEARNING.md](docs/LEARNING.md) — statutory learning, Information Packs, review queue, Python API
- [docs/SERVING.md](docs/SERVING.md) — retrieval, `query`/`ask`/`chat`, verification, STM, Python API
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — environment variables
- [docs/WEB_UI.md](docs/WEB_UI.md) — optional local web UI
- [docs/MCP.md](docs/MCP.md) — optional MCP server
- [docs/KB_TRANSFER.md](docs/KB_TRANSFER.md) — KB export/import
- [ARCHITECTURE.md](ARCHITECTURE.md) — authoritative design contract
- [BENCHMARK.md](BENCHMARK.md) — tests, golden eval and benchmarks

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

See [BENCHMARK.md](BENCHMARK.md) for verification commands, golden eval and results.

## License

MIT License — see [LICENSE.md](LICENSE.md) or <https://opensource.org/license/mit>.

Copyright © 2026 Nilay Parikh.
