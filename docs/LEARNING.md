# Run the offline indexing pipeline (Learning Agent)

The offline incremental indexing pipeline (called the Learning Agent in this repository) ingests
one bundle (or a directory of bundles) into the local knowledge base. First unzip the tracked
Docling bundles in place (see [`data/examples/README.md`](../data/examples/README.md)); the
extracted JSON stays git-ignored. It updates the index — graph, vectors and full-text search —
incrementally without retraining model weights:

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
rejected or low-confidence items go to the human-in-the-loop (HITL) review queue and never enter
the knowledge base.
Unchanged bundles are skipped automatically (0 LLM calls); `--force` or a model/prompt change
reconciles stale graph/vector/FTS content idempotently. The per-document call budget is
`max(LLM_MAX_CALLS_PER_DOC, sections + tables + 50)`; budget exhaustion or gateway failures stop
gracefully and resume from cache on the next run.

**Run the offline indexing pipeline (Learning Agent) from Python:**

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

## Mandatory and developmental information packs

Use packs for supplementary knowledge that is **not** statutory text: mandatory operating
procedures (scoped below Acts/Rules and above developmental guidance) and fast-moving
developmental guidance (rates, rebates, slabs, schedules). `learn` remains statutory-only; pack
learning is a separate generic, deterministic path:

```powershell
# Validate a pack directory or .zip without writing to the KB
.\.venv\Scripts\virtual-ca.exe pack validate data/examples/packs/mandatory/01-hra-exemption

# Learn a new pack, or replace the existing pack with the same pack_id
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption --dry-run
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/02-hra-exemption-revision --report pack.json

# Inspect learned packs
.\.venv\Scripts\virtual-ca.exe pack list --track developmental
.\.venv\Scripts\virtual-ca.exe pack show HRA_EXEMPTION --json

# Remove one pack, or hard-reset all mandatory/developmental learning
.\.venv\Scripts\virtual-ca.exe pack remove REBATE_MARGINAL_RELIEF --dry-run
.\.venv\Scripts\virtual-ca.exe pack remove REBATE_MARGINAL_RELIEF --yes
.\.venv\Scripts\virtual-ca.exe pack reset --dry-run
.\.venv\Scripts\virtual-ca.exe pack reset --yes
.\.venv\Scripts\virtual-ca.exe pack reset --track developmental --yes
```

**Pack layout** (one directory or `.zip` = one pack; see
[`data/examples/packs/README.md`](../data/examples/packs/README.md) for seven tracked fixtures):

```text
<pack-dir>/
├── pack.json                 # pack_id, track (mandatory|developmental), title, documents
└── documents/<document-id>/
    ├── document.json         # DoclingDocument raw or wrapped
    └── annotations.json      # optional: statutory links + structured facts
```

`pack.json` (`format_version`, `pack_id`, `track`, `title` and `documents` are required;
`revision`, `issuer`, `summary` and `statute_codes` are optional audit/display fields; unknown
fields are rejected):

```json
{
  "format_version": 1,
  "pack_id": "HRA_EXEMPTION",
  "revision": "v2",
  "track": "mandatory",
  "title": "HRA exemption and salary-TDS claim procedure (illustrative, revision v2)",
  "issuer": "Virtual CA illustrative examples",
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

`annotations.json` links generic document units to existing statutory UIDs and declares
evidence-grounded facts:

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

Relations use a generic vocabulary (`supplements`, `operationalizes`, `elaborates`, `references`,
`example`, `deadline`, `rate`, `exception`, `other`). Optional `unit_heading` on a link/fact
disambiguates a quote that appears in more than one unit.

- `pack_id` is the identity (`[A-Z][A-Z0-9_]{2,63}`). Learning a pack with an existing `pack_id`
  **replaces** the whole previous pack (old graph nodes, chunks, vectors and facts are removed);
  there are no effective dates, `supersedes` lists or per-item patches. `revision` is only a
  display/audit label. Track cannot change for an existing `pack_id` without removing it first.
- Packs never create or modify statutory nodes or create statutory stubs. Links/fact anchors must
  target existing statutory UIDs; `links[].quote` must resolve to exactly one generic unit. Fact
  values must be grounded in their quote (numeric or literal); duplicate fact keys are rejected.
  Mandatory packs require at least one valid statutory anchor; developmental packs without anchors
  are allowed with a warning.
- Pack units use the `PACK:<PACK_ID>:UNIT:<slug>` UID namespace and entity type `info_unit`;
  facts use `PACK:<PACK_ID>:FACT:<key>`. Pack chunks have no fake `statute_code`; metadata carries
  `track`, `pack_id`, `revision`, `issuer`, `pack_title`, `unit_kind` (`text|table|fact`),
  `fact_key`, `fact_value`, `fact_unit` and `anchors`. Graph nodes use `InfoPack` / `InfoUnit`
  with `CONTAINS` and `SUPPLEMENTS` edges.
- Same fingerprint is a no-op; a validation or commit failure leaves the previous pack intact
  (commit rollback). Embedding failures degrade to FTS-only with a warning.
- `pack reset --yes` forgets all mandatory/developmental packs (or one `--track`), including graph
  nodes/edges, chunks, vectors and pack registry records, restoring exact statutory-only baseline
  counts. Statutory documents, chunks, vectors, nodes, edges and LLM cache are untouched. A full
  reset also sweeps orphan pack artifacts and prunes stale pack UIDs from session working memory.
- Pack learning writes no learning-ledger rows and no LLM cache entries; pack documents are stored
  in the pack registry record (`info_packs` in `fts.db`), so the statutory document count stays
  unchanged. KB export/import (`schema_version=2`) carries pack data.
- Serving behavior: packs are active automatically after learning. Hybrid search matches pack
  units and statutory hits expand incoming `SUPPLEMENTS` edges. Source-precedence ordering (the
  domain-specific `authority_tier` field) is statutory tiers (current Act → prior Act → rules → forms →
  circulars → schedules) → mandatory → developmental → memory. Supplemental blocks are labelled in
  context/tool payloads and prompts treat them as supplementary (statutory text wins on conflict).
  The verifier rejects cited supplemental blocks without mandatory/developmental track + `pack_id`
  metadata (`unattributed_supplement`). See [SERVING.md](SERVING.md).

**Python API:**

```python
async with VirtualCA() as app:
    app.validate_pack("data/examples/packs/developmental/06-rebate-marginal-relief")
    report = await app.learn_pack("data/examples/packs/developmental/06-rebate-marginal-relief")
    print(report.status, report.counts)
    print(app.list_packs())
    print(app.get_pack("REBATE_MARGINAL_RELIEF"))
    app.remove_pack("REBATE_MARGINAL_RELIEF")
    app.reset_packs()  # hard reset back to statutory-only
```
