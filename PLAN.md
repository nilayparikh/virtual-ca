# PLAN.md — Bundle cleanup, gov-doc onboarding, learning improvements, KB export/import

> Progress tracker at the top; detailed plan below. Update the tracker as each step completes.

## Progress tracker

### Phase 0 — Sanitize the proprietary reference bundle (one-off, hardcoded, loader untouched)

- [x] Write one-off `sanitize_bundle.py` (hardcoded, stdlib-only; now kept in `.archive\income-tax-act-2025-india\`)
- [x] Dry-run report produced and reviewed
- [x] Apply: `bundle.json` + `metadata.json` written; originals moved to `.sanitize-backup\`
- [x] Self-verification: structure, ref resolution, blocklist scan, loader smoke-test
- [x] **User validates `bundle.json` (approved 2026-12-18)**
- [x] Purge `.sanitize-backup\` (`--purge-backup`) — done, originals deleted
- [x] Move original `data\examples\income-tax-act-2025-india\Income-Tax-Act-2025.zip` to `.archive\income-tax-act-2025-india\` — done
- [x] Re-learn from normalized bundle on fresh `.local_kb`; re-run reference regression
- [x] **Data trim (2026-12-19):** moved all local `.zip` archives + source PDFs (not in zips) to
      git-ignored repo-root `.archive/`; removed `.dclx`/`.html`/`.md` files verified byte-identical
      inside the archived zips; moved `sanitize_bundle.py` to `.archive/`; `data/examples/` now holds
      only runtime JSONs + `metadata.json` + README (~72 MB vs ~1.9 GB) and stays git-ignored.
      Verification: reference/gov integration 7 passed, full suite 435 passed / 2 skipped, golden
      eval all 17 gates pass
- [x] **Bundle layout & disclosure (2026-12-19):** renamed the reference bundle to
      `data\examples\income-tax-bare-2025-india\proprietary\` and updated all consumer paths; added
      tracked `act\README.md`, `rules\README.md`, `proprietary\.gitkeep` while keeping raw processed
      data git-ignored (`.gitignore` allows only those placeholders); root README states raw data is
      skipped due to size and offers strictly non-commercial case-by-case release; sub-READMEs link
      to it instead of duplicating the notice
- [x] **README cleanup (2026-12-19):** root `README.md` single-sources data availability, bundle
      layout, and benchmark summary (links to `BENCHMARK.md`); `data/examples/README.md`,
      `act/README.md`, `rules/README.md`, and `tests/fixtures/README.md` link to canonical sections
      instead of repeating them

**Phase 0 verification results (2026-12-18):**

- Applied stats: 4,328 source texts → **1,933 kept** (58 dropped with front/back-matter pages
  1–11 + 910, 649 furniture-layer, 29 ignored labels, 1,258 furniture-only/empty); 303 tables →
  **302 kept** (only the p11 author table dropped); 10 pictures and all 910 page-image URIs removed.
- Loader smoke test: `bundle.json` + `metadata.json` load cleanly (1 doc, ITA_2025, 2,235 blocks,
  pages 12–908, no warnings).
- **Byte parity:** per-page blocks (text + table grids) vs the original file's loader output —
  890 pages compared, **0 mismatches**.
- **Learning parity (deterministic dry-run, temp KB, no LLM/embeddings):** original vs sanitized
  produce **identical counts** — 536 mappings, 566 `MAPS_FROM`, 43 degraded tables, 30 chapters,
  16 schedules, 493 anchored sections, 3,973 chunks, 4,989 nodes, 7,248 edges, 0 rejected.
- Blocklist scan on `bundle.json`/`metadata.json`: **zero** hits for publisher/institution/author/
  committee/footer terms; statutory exceptions intact (`Income-tax Act, 2025` as the law's name,
  `Chartered Accountants Act, 1949` on p700).
- Output dir now contains only `bundle.json`, `metadata.json`, `sanitize_bundle.py`, and
  `.sanitize-backup\` (originals; purged only after approval).

### Phase 1 — Add bare gov docs (act + rules)

- [x] `metadata.json` for `income-tax-bare-2025-india\act` (ITA_2025) and `...\rules` (ITR_2026)
- [x] Gazette/gov furniture patterns: **not needed** — all 17 (act) / 2,445 (rules) furniture-layer
      blocks carry `page_header`/`page_footer` labels the loader already skips; body-layer scans
      show no gazette/`Contd.` leakage (only legitimate "Official Gazette" statutory prose)
- [x] Reference consumers updated to the normalized bundle (`bundle.json` + `metadata.json`):
      `tests/integration/test_reference_bundle.py`, `tests/eval/reference.py`,
      `scripts/{learn_reference_bundle,probe_reference_bundle,integration_check}.py`
      (fallback to the raw filename kept for non-normalized checkouts); expectations adjusted for
      302 tables (p11 dropped) and 232 tables_classified
- [x] Deterministic learn of the normalized proprietary bundle committed to a **fresh `.local_kb`**:
      536 mappings, 566 `MAPS_FROM`, 43 degraded, 3,973 chunks, 4,989 nodes, 7,248 edges,
      3,968/3,973 embeddings (5 oversized chunks exceed the gateway's 32k-token batch — batching
      fix in Phase 2), query smoke-test OK (80C → `ITA_2025:SEC:123`). LLM enrichment deferred to
      Phase 2 (prompt rework) to avoid double spend
- [x] Baseline measurement (dry-run, temp KB) — **act: 341/536 sections**; **rules: 8 units**
      (section-centric parser; rule parsing + bare-act title-stitch are Phase 2 work, so act/rules
      are NOT committed to the KB yet)
- [x] Regression: 369 unit+integration tests pass, reference golden eval all 16 gates pass,
      ruff/mypy clean
- [x] Learn act (deterministic) + rules after Phase 2 segmentation/extractor work — 3 documents
      committed in `.local_kb` (see live results under Phase 2)

### Phase 2 — Learning-module improvements

- [x] Segmentation: bare-act title-stitch + `N. Title` headers; rules units; ordinal schedules; FORM NO. detection
- [x] Extractors: Rule/Form vertices; footnote regex variants; cross-statute default targets
- [x] Stub no-downgrade protection in `NetworkXGraphStore.upsert_node`
- [x] Chunk metadata-preserving merge in `storage/local/fts.py`
- [x] `section_enricher_v1` generalized for rules (prompt version bump)
- [x] Serving: rule/form neighborhood + stub wording checks
- [x] Tests: new fixtures + unit tests + integration regression + eval additions (Hit@8 ≥ 0.90 gate)

**Phase 2 verification results (2026-12-18):**

- **Segmentation/extraction:** bare gov Act segments **536/536 sections**, 22 chapters, 16 schedules
  (bare-act title-stitch, `N. Title` headers, ordinal schedules `THE FIRST SCHEDULE` → `SCH I`);
  Notified Rules 2026 segments **333 rules + 138 forms** (rules region ends at first `FORM NO.`,
  form descriptions/table attachments, 0 missing-coverage warnings). Deterministic dry-run: Act
  **7,577 chunks / 7,670 nodes / 10,000 edges**; Rules **4,179 chunks / 4,446 nodes / 5,301 edges**;
  0 rejected. Proprietary reference bundle: 493 anchored sections, **536/536 mappings**, 566 `MAPS_FROM`,
  **43 degraded tables excluded**, 3,973 chunks, 4,989 nodes, 7,248 edges, 0 rejected.
- **Invariants:** `NetworkXGraphStore.upsert_node` stub no-downgrade;
  `SQLiteFTSStore.index_chunks` metadata-preserving merge (`merge_chunk_metadata`);
  `resolve_sub_units` duplicate-safe UIDs (0 duplicate/dangling groups on act/rules/reference bundle);
  generalized `section_enricher_v1` (`unit_kind`); dynamic embedding request batching
  (`EMBEDDING_CHARS_PER_TOKEN=3`, `EMBEDDING_MAX_REQUEST_TOKENS=30_000`, oversized truncation,
  order preserved) fixing the 3,968/3,973 reference-bundle embedding shortfall; serving verifier treats loaded
  rule/form chunks as full-text and discloses only genuinely missing stubs.
- **Tests/eval:** **410 passed, 2 skipped** (live-gateway gate); coverage **90%**; ruff
  check/format + mypy strict clean. Golden eval: **all 17 gates pass** — synthetic Hit@8 **1.000
  (34/34)** MRR 0.919, reference ITA_2025 Hit@8 **0.963 (26/27)** MRR 0.890 mapping-pair recall
  **1.000 (17/17)**, gov rules/forms/schedules Hit@8 **1.000 (13/13)** MRR 0.769; max p95
  116.5 ms. New fixtures `docling_bare_act.json` / `docling_rules.json`; integration regression
  7 passed.
- **Live `.local_kb`:** 3 documents committed in order proprietary bundle → bare Act → Rules 2026:
  **13,909 chunks = 13,909 vectors, 15,768 nodes, 16,318 edges** — 536 sections, 333 rules,
  138 forms, 16 schedules, 1,039 table facts, 1,359 memory notes, 1,175 unique concepts.
  Proprietary bundle and bare Act learned deterministically (`--llm off`, 0 rejected); Rules
  `--llm auto` initial pass made **1,198 LLM calls** (1,591,543 prompt / 3,841,775 completion
  tokens, ~$2.16), then hit a commit bug building table-fact targets with `ITR_2026:SEC:*`
  instead of `ITR_2026:RULE:*`; fixed `_accept_table_fact` + evidence lookup (regression test
  added) and retried `--force`: all 1,198 responses replayed from cache (0 new LLM calls) and
  committed — **2,169 accepted / 357 rejected / 26 review** (383-item queue), 8 table-attachment
  size-cap warnings. Query (`ITR_2026` Rule 30 full-text blocks) and grounded `ask` (Rule 43 →
  Form No. 24 verified with citations) smoke tests passed.

### Phase 3 — KB export/import

- [x] `kb_meta.json` stamp (format/schema/package/chromadb versions, embedding dim/model, counts)
- [x] CLI `export-kb` / `import-kb` + facade methods + `storage/local/transfer.py`
- [x] Round-trip tests (stats/query parity, learn-skip, forced re-learn cache reuse, error paths)

**Phase 3 verification results (2026-12-19):**

- **Surface:** `storage/local/transfer.py` (`KBMeta`, `KBExportReport`, `KBImportReport`,
  `KBTransferError`, `export_kb`, `import_kb`); `VirtualCA.export_kb` / `VirtualCA.import_kb`
  (owned storage only — closes serving/storage, reopens in `finally`); CLI
  `export-kb <dir-or-zip> [--sessions|--no-sessions] [--json]` (default excludes sessions) and
  `import-kb <dir-or-zip> [--force] [--dry-run] [--json]`.
- **Package:** `kb_meta.json` + `fts.db` (chunks, registry, ledger, review queue, LLM cache) +
  `graph.json` + `chroma/` + optional `sessions.db`. Directory and `.zip` outputs; zip export is
  atomic (temp file + `os.replace`); destination must be outside the KB and empty/absent.
- **Validation & import:** validates `kb_meta.json` (format/schema/ChromaDB version, embedding
  dim/model/collection, required counts), `fts.db` integrity/schema/counts, `graph.json`
  structure and node/edge counts, Chroma store/collection/dimension/vector count, and session
  counts; rejects non-empty target without `--force` (dry-run reports `requires_force`); zip
  extraction rejects traversal/absolute/backslash/symlink/unexpected entries; directory import
  copies only known entries with SQLite `backup()` snapshots. Stages beside target, swaps
  atomically with backup restore on failure and cleanup of staging/temp files. Manifest
  mismatches on embedding model reject before target changes; package-version/LLM-model
  differences are reported as warnings.
- **Sessions:** excluded by default; `--sessions` includes `sessions.db`. Importing a package
  without sessions leaves an external session DB untouched; a package with sessions replaces it
  atomically (or relocates `sessions.db` when `STM_DB_PATH` is inside `LOCAL_KB_DIR`).
- **Guarantees (tested):** stats/query parity after round trip (directory and zip); unchanged
  `learn` skips (0 LLM calls); forced re-learn reuses exported LLM cache (0 new LLM calls).
- **Live gate check (2026-12-19, real `.local_kb`, 358.2 MB export):** export stamped
  `kb_meta.json` with actual runtime versions (`chromadb 1.5.9`, `package 0.1.0`, schema/format
  `1`, collection `statutory_chunks`, dim `2560`, models `qwen3-embedding-4b` /
  `qwen3.8-flash-next`) and counts (3 documents, 13,909 chunks/vectors, 15,768 nodes, 16,318
  edges, 1,201 LLM cache, 383 review items, 0 sessions); mutating manifest
  `chromadb_version` → `0.0.0` was rejected before target creation; real import opened cleanly
  with matching stats (3 documents, 536 sections, 333 rules, 138 forms, 16 schedules, 13,909
  vectors) and cleaned up temp artifacts.
- **Tests:** +21 transfer tests (`tests/unit/storage/test_transfer.py`, including edge/error
  coverage) + shared helpers (`tests/unit/transfer_helpers.py`) + facade and CLI tests. Full
  suite **435 passed, 2 skipped**, coverage **90%**; ruff check/format + mypy strict clean;
  golden eval all 17 gates pass (`overall_passed=True`).

### Phase 4 — Docs

- [x] `README.md` (export/import usage + caveats + bundle-cleanup note), `ARCHITECTURE.md` (merge policies, export/import/portability), `AGENTS.md` (progress log + layout + commands)

---

## Phase 0 — Sanitize the proprietary reference bundle (one-off, hardcoded, local, loader untouched)

**Script:** `.archive\income-tax-act-2025-india\sanitize_bundle.py` — moved from the bundle dir
to the git-ignored repo-root `.archive/` during the 2026-12-19 data trim (its path constants still
reflect the original location). The loader scans only top-level `*.json` (excluding
`metadata.json`), so the script is never picked up by learning. **No sanitization or conditional
logic is added to the loader or any runtime code.**

**Commands:**

```text
python sanitize_bundle.py                  # dry-run report
python sanitize_bundle.py --apply          # write bundle.json + metadata.json; originals -> .sanitize-backup\
python sanitize_bundle.py --verify         # re-run checks on existing bundle.json
python sanitize_bundle.py --purge-backup   # delete .sanitize-backup\ (post-approval)
python sanitize_bundle.py --purge-original-zip  # delete ../Income-Tax-Act-2025.zip
```

**Hardcoded rules (this source only):**

1. Drop blocks on pages **1–11** and **910** (cover, copyright, forewords, prefaces, author table
   `#/tables/0`, back-cover contact page).
2. Drop all `content_layer == "furniture"` blocks and `page_header`/`page_footer` labels.
3. Strip residual publication tokens in retained text blocks (committee/imprint lines, running-title
   `Income-tax Act, 2025 [Sec …]`, `[Sec …]` brackets, standalone `CH. …` lines, page-number
   lines) using the same patterns the loader's `furniture.py` applies, so **at-rest text == what
   learning already consumed**; drop blocks that become empty. Table cells are only scrubbed of
   exact provenance tokens if present (cells are otherwise untouched to avoid corrupting mapping
   grids).
4. Metadata surgery: `name → "bundle"`; `origin → {"mimetype": "application/pdf"}` (drop
   `filename` + `binary_hash`); delete every `pages[*].image` URI/hash; remove all `pictures`;
   flatten `groups` into `body.children` reading order and reindex `self_ref`/`$ref`.
5. Write `metadata.json` so statute inference is intact after renaming:
   `{"statute_code": "ITA_2025", "statute_name": "Income-tax Act, 2025", "year": 2025,
   "status": "in_force", "doc_type": "act_document"}`.
6. Replace `Income-Tax-Act-2025.json` with neutral **`bundle.json`**; move `.md`, `.html`,
   `.doctags`, `.dclx` (and any `artifacts\`) to `.sanitize-backup\` (deleted only after user
   approval via `--purge-backup`).
7. Self-verify: JSON reparses; refs resolve; zero blocklist hits (publisher/institution/committee
   names, author names, contact emails/domains, imprint codes, city/imprint lines, `CA. `,
   edition/foreword/preface lines); whitelisted statutory exceptions reported (`chartered
   accountant` p700, `Income-tax Act, 2025` as the law's own name).
8. **Separate traceability item:** the original `Income-Tax-Act-2025.zip` is now moved to
   `.archive\income-tax-act-2025-india\` (git-ignored, outside `data/examples/`) during the
   2026-12-19 data trim.

Post-approval: reload with fresh `.local_kb` (doc_id/sha changes) and re-run the reference
regression to confirm 536/536 mappings, 566 `MAPS_FROM`, 43 degraded tables, chunk/node/edge
counts unchanged.

## Phase 1 — Add the bare gov docs

Facts verified: bare act = Docling v1.12.0, 686 pages, 9,502 texts, 170 tables, 0 pictures,
separate `section_header` title blocks + run-in numbers, `CHAPTER I` + title next block, ordinal
schedules, 296 amendment footnotes, **no mapping tables**. Rules = 976 pages, 14,943 texts, 850
tables, 17 pictures, rule titles as `section_header` `N. Title` blocks, gazette furniture
(`THE GAZETTE OF INDIA : EXTRAORDINARY` ×402, `[PART II-SEC. 3(i)]` ×403, Hindi ×409), 471
`FORM NO.` hits. Current filename-based metadata inference **fails for both** (underscores /
`IT-Rules-2026`).

1. `metadata.json` per dir (act: ITA_2025; rules: ITR_2026) so learning works now; improve
   `formats._STATUTE_PATTERNS` for underscore/`IT-Rules` filenames as part of Phase 2.
2. Furniture patterns for gazette/`(Contd. on page N)`/ministry lines (cleanup, not sanitization).
3. Learn order (fresh `.local_kb`):
   `learn data\examples\income-tax-bare-2025-india\proprietary --llm auto` →
   `learn ...\act --llm off` → `learn ...\rules --llm auto`.
   Proprietary reference bundle first (mappings + enrichment), bare act second (authoritative
   text, deterministic, metadata-preserving merge keeps enrichment/mapping metadata), rules third
   (fills Rule/Form stubs with full text).

## Phase 2 — Learning-module improvements (accuracy-first, domain hardcoding allowed)

- **Segmentation** (`documents/segmentation.py`): unit kind `section`|`rule`; bare-act title from
  preceding `section_header` block when `N. (1)` leads a block; `N. Title` section_header blocks
  as candidates; chapter title stitching; ordinal schedule detection (`THE FIRST SCHEDULE` →
  `SCH I` …); FORM NO. detection → form units; domain profile (ITA_2025 sections 1–536 expected;
  ITR_2026 rules expected derived monotonic with coverage report).
- **Extractors** (`learning/extractors.py`): Rule vertices (`rule_no`, `CONTAINS` sub-units via
  `split_sub_units`); footnote regex variants (`Substituted for "…" by …`, `Inserted by`,
  `Renumbered as`); per-statute default cross-ref targets (rule text → ITA_2025 sections);
  **stub no-downgrade** in `NetworkXGraphStore.upsert_node` (never `has_full_text` true→false /
  `stub` false→true; keep better title; update provenance).
- **Commit merge** (`storage/local/fts.py`): deterministic chunk upsert over LLM-enriched chunk
  keeps enrichment + mapping metadata while replacing content/title/page/doc fields.
- **Enrichment**: `section_enricher_v1` gains `unit_kind` (version bump → one-time re-learn).
- **Serving**: analyzer already handles rules/forms/schedules; add rule-aware neighborhood and
  verify stub wording only fires for genuinely missing text (e.g. ITR_1962).
- **Tests/eval**: synthetic gov-act + rules fixtures; unit tests for new paths; integration
  regression on real dirs; eval cases for rule/form/schedule retrieval; Hit@8 ≥ 0.90 gate.

## Phase 3 — KB export/import (no learning on target machine)

- Export surface: `chroma\`, `graph.json`, `fts.db` (chunks + registry + ledger + LLM cache +
  review queue), `sessions.db` (optional), plus `kb_meta.json` stamp (schema/package/chromadb
  versions, embedding dim, counts).
- CLI: `virtual-ca export-kb <dir-or-zip> [--no-sessions] [--json]`; `virtual-ca import-kb
  <dir-or-zip> [--force] [--dry-run] [--json]`; facade methods on `VirtualCA`.
- Import: validate meta + sqlite integrity + graph.json + chroma structure + dim match →
  require `--force` for non-empty target → stage + atomic swap → reopen.
- Guarantee: registry sha/signatures travel ⇒ `learn` skips as unchanged; LLM cache travels ⇒
  forced re-learn costs 0 LLM calls; vectors are stored Chroma SQLite ⇒ nothing re-embedded.
- Caveats: pin chromadb exact version for portability; export carries learned content + cached
  responses (privacy); sessions excluded by default; close app before export/import (Windows locks).
- Tests: round-trip (stats parity, query parity, learn-skip, cache-hit on forced learn) + error paths.

## Phase 4 — Docs

`README.md` (export/import + bundle-cleanup note), `ARCHITECTURE.md` (merge policies, portability),
`AGENTS.md` (progress log + layout + commands).

## Risks & mitigations

| Risk | Mitigation |
|---|---|
| Bare act overwrites proprietary-bundle enrichment/mapping metadata | metadata-preserving chunk merge |
| Re-learning one bundle re-stubs real Rule/Form nodes | stub no-downgrade upsert |
| Rules segmentation misses odd headers (`Table`, `Illustration`, `FORM OF VERIFICATION`) | monotonic expected sequence + coverage report; iterate on real data |
| Cleanup changes doc_id ⇒ old KB stale | fresh `.local_kb` (or `--force`); regression re-run |
| Chroma copy not portable | exact chromadb version pin + `kb_meta.json` validation + round-trip tests |
| Original proprietary zip/pdfs keep traceability | explicit delete/move step (Phase 0, user decision) |

## Execution order

Phase 0 → user approval gate → Phase 1 → Phase 2 → Phase 3 → Phase 4.
