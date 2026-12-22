# Virtual CA — Continuous Learning Agent for Tax & Regulatory Knowledge

Virtual CA is a self-hosted, offline-document **Learning + Serving** GraphRAG backend for Indian
Income Tax statutes: the **Indian Income-tax Act, 2025 / Income-tax Rules, 2026** and the historical
**Indian Income-tax Act, 1961 / Income-tax Rules, 1962** and Finance Acts. It is a reference
release of a **Continuous Learning Agent** — the pattern behind a production agent that learns
new rules, laws, and guidelines on the fly and applies them immediately.

The main version of this agent runs in production. This repository shares a simplified,
self-contained reference implementation for patterns and practices: the Learning Agent turns each
new eligible document bundle into structured, validated local memory (knowledge graph + vectors
+ full-text search); the Serving Agent draws on that memory on the very next question — no
retraining or redeployment — so answers reflect the newly learned material with citations and
deterministic verification.

> **Reference release for patterns & practices**
>
> This repository is a simplified, self-contained reference release shared so others can learn
> from, extend, and reuse its patterns. It is provided as-is, with no support, roadmap, or update
> commitment; issues and pull requests may not be reviewed.
>
> **Educational use only — not for production or real-life reliance.** Provided under the
> [MIT License](LICENSE.md) "as is", without warranty of any kind. It does not provide legal,
> tax, or professional advice; always verify against official statutory sources and consult a
> qualified professional before relying on any output.
>
> **Simplified implementation.** The production version keeps additional proprietary components;
> this release replaces them with simpler deterministic choices (especially around LLM-based
> graph construction, enrichment, and validation) so the patterns stay lightweight and easy to
> learn.

## Continuous Learning Agent

Finance, compliance, tax, and law do not stand still: rates change, rules are amended, circulars
and notifications arrive, and old provisions give way to new ones. A **Continuous Learning Agent**
is an agent that remains useful in such an environment by converting new, authoritative material
into durable knowledge as it arrives and applying that knowledge immediately to subsequent work —
without retraining the underlying model or rebuilding the system.

This reference release demonstrates the pattern in a self-contained form:

1. **Learn continuously** — the Learning Agent ingests new offline post-Docling document bundles
   (statutes, rules, Finance Acts, circulars, notifications), reconstructs statutory structure
   (sections, sub-sections, provisos, explanations, schedules, tables, comparative mappings),
   and validates LLM-assisted enrichment. It also learns supplementary **mandatory** and
   **developmental** Information Packs for scoped procedures and fast-moving guidance. Bundles
   are fingerprinted for idempotency; changed model/prompt versions or `--force` reconcile stale
   statutory knowledge, while re-learning a pack with the same `pack_id` replaces it.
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
5. **Keep statute and supplements separate** — statutory law is the source of truth. Mandatory
   and developmental packs are learned through a generic, data-driven path, attach to existing
   statutory anchors, never modify statutory content, and can be replaced by `pack_id` or
   hard-reset back to the statutory-only baseline.

The loop is domain-agnostic: supply another eligible corpus (a different jurisdiction, financial
regulation, or compliance framework) and the agent can continuously learn and apply it. This
reference release is shared for patterns and practices — not as a production compliance system
or a substitute for professional advice.

## What it does

- **Learning Agent (statutory)** — reads offline post-Docling document bundles, reconstructs
  statutory structure (sections, sub-sections, provisos, explanations, schedules, tables,
  mappings), uses an LLM for validated enrichment (table classification/facts, contextual
  headers, applicability, concepts, summaries), and commits long-term memory to the local
  knowledge base. See [docs/LEARNING.md](docs/LEARNING.md).
- **Information Packs (mandatory & developmental)** — data-driven supplementary packs (Docling
  JSON + optional links/facts) learned through a separate generic, deterministic path, anchored
  to existing statutory UIDs. A pack is identified by `pack_id`; learning another pack with the
  same ID replaces the whole previous pack, and `pack reset` forgets all pack learning back to
  the statutory-only baseline. See
  [Mandatory and developmental learning packs](#mandatory-and-developmental-learning-packs).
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
- **MCP server (optional)** — `virtual-ca mcp` exposes the same Serving-only knowledge base over
  **MCP Streamable HTTP** (`http://127.0.0.1:8001/mcp` by default) for MCP-capable clients, with
  10 tools, 8 resources and 3 static prompt templates. See [docs/MCP.md](docs/MCP.md).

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
#    Optional: include the web UI and/or MCP server dependencies
python -m pip install -e ".[dev,web]"
python -m pip install -e ".[dev,mcp]"

# 3. Create your local environment file (never commit .env)
Copy-Item .env.example .env
#    -> edit endpoints and fill in EMBEDDING_API_KEY (and optionally LLM_API_KEY)
```

Without the optional extras the CLI, Learning Agent, Serving Agent and `ask_stream()` library
API all work; `virtual-ca ui` needs `.[web]` and `virtual-ca mcp` needs `.[mcp]` (each prints an
install hint when its extra is missing).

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
(`document.json_content` / `md_content`), and Markdown-only bundles for statutory learning. No
Docling service is called.

**Information pack fixtures** (tracked, synthetic, illustrative only — not legal or tax advice)
live under [`data/examples/packs/`](data/examples/packs/README.md): seven mandatory/developmental
packs (six unique `pack_id`s) covering HRA, e-filing, TDS, income-tax slabs, rebate/marginal
relief and advance-tax instalments. Their statutory anchors are real UIDs from the current
statutory KB (`ITA_2025` / `ITR_2026`), so learn at least one statutory bundle first. Pack
directories or `.zip` archives can also be stored anywhere else and passed directly to the
`pack` commands.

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

`learn` is the **statutory** learning path (Acts, Rules, Finance Acts, circulars, notifications).
See [docs/LEARNING.md](docs/LEARNING.md) for all learning options (`--statute`, `--llm
off|auto|full`, `--dry-run`, `--limit-sections`, `--report`, `--force`), `review`, modes,
validation/budget/idempotency behavior, and the Python API. Supplementary mandatory and
developmental material uses the separate `pack` path described next; `learn` rejects pack
directories.

## Mandatory and developmental learning packs

Beyond statutory law, Virtual CA has two supplementary learning tracks:

| Track | Learned with | What belongs here | Statutory anchor rule |
|---|---|---|---|
| **Statutory** | `virtual-ca learn` | Acts, Rules, Finance Acts, circulars, notifications (existing hardcoded legal pipeline) | Existing statutory pipeline |
| **Mandatory** | `virtual-ca pack learn` with `track: "mandatory"` | Scoped, authoritative operating procedures/instructions below statute/rules and above developmental guidance | At least one existing statutory UID |
| **Developmental** | `virtual-ca pack learn` with `track: "developmental"` | Fast-moving operational guidance: rates, rebates, slabs, schedules, thresholds, examples | Recommended; content-only packs are allowed with a warning |

Packs use a **generic, deterministic, data-driven pipeline** with no tax-specific parsing logic and
no LLM prompt (the prompt inventory stays at six). Code owns generic mechanics only — loading,
Docling heading/table unitization, evidence/grounding validation, graph/vector/FTS writes,
replacement and reset. The pack files own all domain meaning: anchors, relations, facts and
content. Packs are supplementary and **never create, edit or delete statutory nodes or create
statutory stubs**. Statutory text always remains the source of truth.

### Pack commands

```powershell
# Validate a pack directory or .zip (no writes, checks anchors against the KB)
.\.venv\Scripts\virtual-ca.exe pack validate data/examples/packs/mandatory/01-hra-exemption

# Learn a pack, or replace the previous pack with the same pack_id
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption --dry-run
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/02-hra-exemption-revision --report pack.json

# Inspect learned packs
.\.venv\Scripts\virtual-ca.exe pack list
.\.venv\Scripts\virtual-ca.exe pack list --track developmental --json
.\.venv\Scripts\virtual-ca.exe pack show HRA_EXEMPTION

# Remove one pack, or hard-reset all mandatory/developmental learning
.\.venv\Scripts\virtual-ca.exe pack remove REBATE_MARGINAL_RELIEF --dry-run
.\.venv\Scripts\virtual-ca.exe pack remove REBATE_MARGINAL_RELIEF --yes
.\.venv\Scripts\virtual-ca.exe pack reset --dry-run
.\.venv\Scripts\virtual-ca.exe pack reset --yes
.\.venv\Scripts\virtual-ca.exe pack reset --track developmental --yes
```

| Command | Behavior |
|---|---|
| `pack validate <dir-or-zip> [--json]` | Validates manifest, paths, Docling JSON, annotations, quotes, fact grounding and statutory anchors. Never writes. |
| `pack learn <dir-or-zip> [--dry-run] [--report PATH] [--json]` | Validates, embeds and commits the pack. Same fingerprint = skipped; changed content with the same `pack_id` replaces the whole pack. `--dry-run` reports the plan without writing. |
| `pack list [--track ...] [--json]` | Lists learned packs with track, revision label, title, unit/fact/anchor/chunk counts. |
| `pack show <pack_id> [--json]` | Shows the pack record, documents, fingerprint, run metadata and grounded facts with anchors. |
| `pack remove <pack_id> [--yes] [--dry-run] [--json]` | Removes one pack's learned artifacts. Requires `--yes` unless `--dry-run`. |
| `pack reset [--track ...] [--yes] [--dry-run] [--json]` | Hard reset: forgets all packs, or only one track, and returns to the statutory-only baseline. Requires `--yes` unless `--dry-run`. |

`virtual-ca learn` rejects pack directories and points to `pack learn`; `pack learn` rejects
ordinary statutory bundles. Pack directories need a loaded statutory KB containing the anchor
UIDs (learn statutory bundles first).

### Pack layout

```text
<pack-dir>/
├── pack.json                 # required: identity, track, title, documents
└── documents/<document-id>/
    ├── document.json         # required: DoclingDocument (raw or wrapped)
    └── annotations.json      # optional: statutory links + structured facts
```

A directory or `.zip` is one pack. Zip members, manifest paths and symlinks are validated for
traversal/escape safety. Markdown-only documents are rejected; the Docling JSON is the parsing
source.

`pack.json` (illustrative example from `data/examples/packs/mandatory/02-hra-exemption-revision`):

```json
{
  "format_version": 1,
  "pack_id": "HRA_EXEMPTION",
  "revision": "v2",
  "track": "mandatory",
  "title": "HRA exemption and salary-TDS claim procedure (illustrative, revision v2)",
  "issuer": "Virtual CA illustrative examples",
  "summary": "Replacement HRA procedure: higher evidence threshold and revised non-metro rate for testing whole-pack replacement.",
  "statute_codes": ["ITA_2025", "ITR_2026"],
  "documents": [
    {
      "document_id": "hra-operational-guidance",
      "title": "HRA exemption claim procedure (illustrative) - v2",
      "docling": "documents/hra-operational-guidance/document.json",
      "annotations": "documents/hra-operational-guidance/annotations.json"
    }
  ]
}
```

`annotations.json` links content to existing statutory UIDs and declares evidence-grounded facts:

```json
{
  "links": [
    {
      "target_uid": "ITA_2025:SEC:19",
      "relation": "supplements",
      "quote": "house rent allowance claims before deducting tax on salary"
    }
  ],
  "facts": [
    {
      "key": "hra.rent_receipt_threshold",
      "value": 150000,
      "unit": "INR",
      "quote": "the rent paid during the tax year exceeds ₹150,000",
      "anchors": ["ITR_2026:RULE:205", "ITR_2026:FORM:124"]
    }
  ]
}
```

**Pack rules and lifecycle:**

- `pack_id` is the identity (`[A-Z][A-Z0-9_]{2,63}`). `revision` is only a display/audit label.
  There are **no effective dates, `supersedes` lists, or per-item patch semantics**.
- **Fingerprint and replacement:** SHA-256 over canonical `pack.json` plus referenced document and
  annotation bytes. Same `pack_id` + same fingerprint is a no-op; different content replaces the
  whole previous pack (old graph nodes/edges, chunks, vectors and facts are removed). Track cannot
  change for an existing `pack_id` without removing it first. Validation happens before mutation;
  commit failure rolls back to the previous pack.
- **Anchors:** `links[].target_uid` and `facts[].anchors[]` must already exist in the statutory
  graph (pack learning never creates statutory stubs). `links[].quote` must occur in exactly one
  generic document unit (optional `unit_heading` disambiguates). Relations use a generic
  vocabulary: `supplements`, `operationalizes`, `elaborates`, `references`, `example`, `deadline`,
  `rate`, `exception`, `other`.
- **Facts:** `key` is stable across revisions (for example `hra.rent_receipt_threshold`), `value`
  is JSON-serializable, and the value must be grounded in `quote` (numeric or literal). Duplicate
  fact keys within a pack are rejected. Mandatory packs need at least one valid anchor;
  developmental packs with no anchors load as content-only with a warning.
- **Generic unitization:** titles/headings group text units; Docling tables become separate
  Markdown table units; evidence quotes must resolve to a single unit. No statutory segmenters,
  extractors, tax prompts or hardcoded domain rules run in this path.
- **Retrieval units:** packs produce `InfoPack` and `InfoUnit` graph nodes (`CONTAINS` from pack
  to units; `SUPPLEMENTS` from units/facts to statutory anchors) and `info_unit` chunks with a
  null `statute_code`, metadata `track`, `pack_id`, `revision`, `issuer`, `unit_kind`
  (`text|table|fact`), `fact_key`, `fact_value`, `fact_unit` and `anchors`. UIDs are
  `PACK:<PACK_ID>` (pack), `PACK:<PACK_ID>:UNIT:<slug>` (units) and
  `PACK:<PACK_ID>:FACT:<key>` (facts).
- **Embeddings:** contextual embedding text is generic (`context_header + title + markdown`).
  If embedding fails, the pack still commits to graph/FTS with a warning and remains searchable
  lexically; re-learning with working embeddings replaces it.
- **Hard reset:** `pack reset` deletes pack graph nodes/edges, chunks, vectors, registry records
  (and pack-owned metadata); the full reset also sweeps orphan pack artifacts. Statutory
  documents, chunks, vectors, nodes, edges and LLM cache are untouched. Stale pack UIDs are pruned
  from STM working memory on replacement/remove/reset. A full reset restores exact
  statutory-baseline counts; repeating it is a no-op.
- **KB transfer:** `info_packs` and all pack graph/FTS/vector data travel in `export-kb` /
  `import-kb` packages (`SCHEMA_VERSION=2`); `pack reset` works after import.
- **Serving:** learned packs are active automatically. Hybrid retrieval matches pack units
  directly and statutory hits expand incoming `SUPPLEMENTS` edges. Context/tool payloads expose
  pack metadata and prompts present pack blocks as supplemental (never statute). Authority order
  is: current Act → prior Act → rules → forms → circulars → schedules → **mandatory** →
  **developmental** → memory notes. The deterministic verifier rejects a cited supplemental block
  that lacks mandatory/developmental track + `pack_id` metadata (`unattributed_supplement`).
  If pack guidance conflicts with statutory text, answers follow the statute and disclose the
  discrepancy; `virtual-ca query` returns the same labelled blocks without an LLM.

### Included example packs

Seven synthetic fixtures are tracked under [`data/examples/packs/`](data/examples/packs/README.md)
(illustrative only, not legal or tax advice):

| Fixture | `pack_id` | Track | Demonstrates |
|---|---|---|---|
| `mandatory/01-hra-exemption/` | `HRA_EXEMPTION` (v1) | mandatory | Procedure, four statutory links, three facts including a ₹100,000 threshold |
| `mandatory/02-hra-exemption-revision/` | `HRA_EXEMPTION` (v2) | mandatory | **Whole-pack replacement**: threshold 150,000 and non-metro rate 45% replace v1's 100,000 / 40% |
| `mandatory/03-efiling-return-procedure/` | `EFILING_RETURN_PROCEDURE` | mandatory | Filing sequence, e-verification window, multiple rule anchors |
| `mandatory/04-tds-salary-compliance/` | `TDS_SALARY_COMPLIANCE` | mandatory | Payroll TDS checklist, Form 138/Form 130 facts, correction links |
| `developmental/05-tax-slab-introduction/` | `TAX_SLAB_STRUCTURE` | developmental | New slab table (Docling table unit) with three numeric facts |
| `developmental/06-rebate-marginal-relief/` | `REBATE_MARGINAL_RELIEF` | developmental | Rebate amount and marginal-relief threshold |
| `developmental/07-advance-tax-instalments/` | `ADVANCE_TAX_INSTALMENTS` | developmental | Fast-changing schedule with four rate facts and interest links |

Quick demo — HRA v1 → v2 replacement, then hard reset:

```powershell
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/02-hra-exemption-revision
.\.venv\Scripts\virtual-ca.exe pack show HRA_EXEMPTION       # revision v2; threshold 150000; non-metro 45%
.\.venv\Scripts\virtual-ca.exe ask "What is the illustrative non-metro HRA rate?"

.\.venv\Scripts\virtual-ca.exe pack reset --yes              # forget all mandatory/developmental learning
.\.venv\Scripts\virtual-ca.exe pack list                     # no learned information packs
.\.venv\Scripts\virtual-ca.exe stats                         # statutory counts unchanged
```

### Python API

```python
import asyncio
from virtual_ca.app import VirtualCA


async def main() -> None:
    async with VirtualCA() as app:
        app.validate_pack("data/examples/packs/mandatory/01-hra-exemption")
        report = await app.learn_pack("data/examples/packs/mandatory/01-hra-exemption")
        print(report.status, report.counts)

        await app.learn_pack("data/examples/packs/mandatory/02-hra-exemption-revision")
        print(app.list_packs())
        print(app.get_pack("HRA_EXEMPTION"))

        app.remove_pack("HRA_EXEMPTION")  # or app.reset_packs()
        app.reset_packs()  # hard reset to statutory-only


asyncio.run(main())
```

See [docs/LEARNING.md](docs/LEARNING.md) for pack-learning details, [docs/SERVING.md](docs/SERVING.md)
for retrieval/verification behavior, [`data/examples/packs/README.md`](data/examples/packs/README.md)
for the fixtures, and [`ARCHITECTURE.md §3.5`](ARCHITECTURE.md#35-supplementary-information-packs-mandatory--developmental)
for the design contract and demo flow.

## Run the Serving Agent

```powershell
.\.venv\Scripts\virtual-ca.exe query "What does section 15 say?"
.\.venv\Scripts\virtual-ca.exe ask "What deduction applies under section 15?"
```

When mandatory/developmental packs are learned, `query`, `ask` and `chat` retrieve them
automatically alongside statutory content, labelled with `track`, `pack_id`, `revision`,
`issuer` and `anchors`; supplemental blocks rank below all statutory primary tiers and above
derived memory notes. `virtual-ca stats` reports pack counts by track. See
[docs/SERVING.md](docs/SERVING.md) for `stats`, `query`/`ask`/`chat` options, the ask/chat
pipeline and verification flow, pack handling, Python API, and the `VirtualCA` facade.

## Local web UI (optional)

`virtual-ca ui` serves an all-local browser UI for the Serving Agent: streamed answers, clickable
citations, trace/sources/session/thinking/raw-events panels, persisted feature toggles,
five-level text size, model/token accounting, and thinking-budget presets. See
[docs/WEB_UI.md](docs/WEB_UI.md) for commands, flags, feature details, safety/scope, and the
streaming library contract.

## MCP server (optional)

`virtual-ca mcp` exposes the Serving Agent over **MCP Streamable HTTP** on
`http://127.0.0.1:8001/mcp` by default (loopback only unless `--allow-remote`). MCP-capable
clients get read-only retrieval and grounded-answer tools (`ask`, `query_context`,
`hybrid_search`, `get_chunk`, `get_section_neighborhood`, `resolve_mapping`), session tools,
`get_stats`, resources for the guide/capabilities/stats/documents/packs/sessions/full chunks, and
three static prompt templates. It is Serving-only, uses no new internal prompts, and never
exposes model reasoning. See [docs/MCP.md](docs/MCP.md) for installation, client configuration,
tool/resource/prompt reference, workflows, security and troubleshooting.

```powershell
# One-time: install the optional MCP dependencies
.\.venv\Scripts\python.exe -m pip install -e ".[mcp]"

# Serve on loopback (defaults: MCP_HOST=127.0.0.1, MCP_PORT=8001)
.\.venv\Scripts\virtual-ca.exe mcp
```

> Run only one serving process per `LOCAL_KB_DIR`: do not run `virtual-ca ui` and
> `virtual-ca mcp` simultaneously against the same knowledge base.

## Export and import the knowledge base

Move a fully learned local KB to another machine (or take a backup) as a portable directory or
`.zip` package with no source documents and **no re-embedding** via `export-kb` / `import-kb`.
Learned information packs — registry, graph nodes/edges, chunks, facts and vectors — travel with
the package (KB schema version 2), and `pack reset` works after import. See
[docs/KB_TRANSFER.md](docs/KB_TRANSFER.md) for commands, package contents and manifest, import
validation and atomic swap, guarantees, caveats, and the Python facade.

## Tests & benchmarks

Current snapshot: **682 passed, 3 live-skipped** (including MCP server and integration smoke
tests); golden eval **all 17 gates pass**; `ruff` check/format and strict `mypy` clean (73 source
files). See [BENCHMARK.md](BENCHMARK.md) for earlier test, coverage, golden-eval, real-bundle
learning results, methodology, and verification commands.

## Official references

See [ARCHITECTURE.md §11](ARCHITECTURE.md#11-official-technical-references) for official
references (OpenAI-compatible Chat Completions API, Qwen3-Embedding-4B, ChromaDB Python client,
SQLite FTS5, NetworkX JSON graph).

## License

This project is licensed under the **MIT License**. See [LICENSE.md](LICENSE.md) for the full
license text, or read the canonical license at <https://opensource.org/licenses/mit>.

The MIT License applies to the code and artifacts in this repository.

Copyright © 2026 Nilay Parikh.
