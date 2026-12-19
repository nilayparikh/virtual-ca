# Run the Learning Agent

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
