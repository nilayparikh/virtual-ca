# PLAN.md - Information Packs for Mandatory and Developmental Learning

Status: **implemented** - all five slices below are complete (see §12 Implementation results).
No effective-date semantics are included; pack identity and replacement are scoped by `pack_id`.

Related documents: `ARCHITECTURE.md`, `AGENTS.md`, `data/examples/packs/README.md`.

## 1. Goal and locked decisions

Add two supplementary learning tracks on top of the existing statutory track:

| Track | Purpose |
|---|---|
| **Mandatory** | Scoped, authoritative operating instructions/procedures that sit below statute/rules and above developmental guidance. |
| **Developmental** | Fast-moving operational detail (rates, rebates, slabs, schedules, examples) that can change several times a year. |

Locked decisions from the planning discussion:

1. **Whole-pack replacement only.** Each pack has an explicit `pack_id`; learning another pack
   with the same `pack_id` replaces the previous pack completely. There are no per-item patches.
2. **No effective-date semantics in this scope.** No `effective_from`, `effective_to`,
   `supersedes` lists, or `as_of` queries. Pack content is current once learned.
3. **Pack identity is the scope.** Multiple mandatory/developmental packs coexist by `pack_id`.
   A pack update is `pack learn <new-dir>` with the same `pack_id`; it replaces the old one.
4. **Separate `pack` CLI area.** Statutory learning stays on `virtual-ca learn`; packs use
   `virtual-ca pack ...`.
5. **Packs are supplementary.** They must never create, edit, or delete statutory nodes/chunks.
   They attach to existing statutory UIDs through `SUPPLEMENTS` edges. Missing statutory anchors
   are rejected; pack learning never creates statutory stubs.
6. **Mandatory packs must anchor** to at least one statutory node. Developmental packs may have
   no anchor for v1, with a warning.
7. **Hard reset.** A single command forgets all mandatory/developmental learned content and
   returns the KB to the statutory-only baseline.
8. **Simple, deterministic-first generic pipeline.** No new LLM prompt is required for v1. The
   pack supplies `annotations.json` links and facts. A generic enrichment prompt can be added
   later without changing the pack contract.

Out of scope for this plan: date/version history, legal supersession semantics, automatic
statutory amendment detection, pack-driven changes to statutory law, delta packs, and web UI
mutation controls.

## 2. Tracks, authority and non-negotiable boundaries

### 2.1 Track responsibilities

| Track | Learned through | Domain code | Anchor requirement | Role |
|---|---|---|---|---|
| `statutory` | Existing `learn` + `LearningAgent` | Existing hardcoded parsers/segmenters/extractors/tax prompts | n/a | Primary law; unchanged |
| `mandatory` | `pack learn` (`track: "mandatory"`) | None; data-driven | At least one valid statutory anchor | Scoped mandatory operational guidance |
| `developmental` | `pack learn` (`track: "developmental"`) | None; data-driven | Recommended; warning if absent | Fast-changing operational guidance |

### 2.2 Serving authority order

```text
current_act -> prior_act -> rules -> forms -> circulars -> schedules
-> mandatory -> developmental -> memory
```

Existing statutory tiers keep their relative order. Both pack tracks rank below all statutory
primary content and above derived memory notes. If mandatory and developmental packs overlap on a
topic, both may be retrieved, but mandatory is ranked higher and the answer should prefer it
unless the statutory text says otherwise.

### 2.3 Boundaries

- Statutory content is the source of truth. If a supplemental pack conflicts with statutory text,
  the answer follows the statutory text and discloses the discrepancy.
- A document that itself changes the law (an Act, Rule, or legally operative statutory instrument)
  belongs on the statutory path, not in a pack.
- The generic path knows only generic concepts: manifest, Docling blocks/headings/tables, units,
  links, facts, anchors, tracks, pack IDs, hashes, reset. It contains no tax section names, HRA
  rules, slabs, forms, rates, or tax-specific prompts.
- Statutory `--force` re-learning must not remove statutory nodes still referenced by pack
  `SUPPLEMENTS` edges.
- Removing/updating a pack removes its own nodes/edges/chunks/vectors only. It never removes
  statutory anchors or other packs.

## 3. Pack format

One directory or `.zip` = one pack revision.

```text
data/examples/packs/mandatory/01-hra-exemption/
├── pack.json
└── documents/
    └── hra-guidance/
        ├── document.json        # DoclingDocument raw or wrapped
        └── annotations.json     # optional: statutory links + structured facts
```

- `document.json` is authoritative and required. Markdown-only packs are not accepted in v1.
- `document.md` may be present for display, but is not the parsing source.
- Paths in `pack.json` are relative to the pack root. Absolute paths, `..`, symlinks, and
  unexpected zip entries are rejected (same safety posture as KB import).

### 3.1 `pack.json`

Required fields:

| Field | Meaning |
|---|---|
| `format_version` | Pack schema version; starts at `1`. |
| `pack_id` | Stable uppercase identifier (`[A-Z][A-Z0-9_]{2,63}`), e.g. `HRA_EXEMPTION`. Identity of the learned pack. |
| `track` | `mandatory` or `developmental`. `statutory` is rejected. Track cannot change for an existing `pack_id`; remove the pack first or use a new ID. |
| `title` | Display/search title. |
| `documents` | Non-empty list of document entries. |

Optional/audit fields: `revision` (human label such as `v1` or `v2`; not used for resolution),
`issuer`, `summary`, `statute_codes`.

Each document entry:

| Field | Meaning |
|---|---|
| `document_id` | Unique within the pack; lowercase slug. |
| `title` | Document title for provenance/display. |
| `docling` | Relative path to Docling JSON. |
| `annotations` | Optional relative path to `annotations.json`. |

There are no effective dates, supersession lists, or release-status fields. `revision` is only a
label. Stability comes from the **pack fingerprint**: SHA-256 over canonical `pack.json` plus
referenced document/annotation bytes.

- Same `pack_id` + same fingerprint: no-op.
- Same `pack_id` + different fingerprint: replace the whole pack.
- `pack_id` is immutable as an identity; content under it is replaceable.

### 3.2 `annotations.json`

Optional per-document sidecar; replaces domain hardcoding with declarative data:

```json
{
  "links": [
    {
      "target_uid": "ITA_2025:SEC:19",
      "relation": "supplements",
      "quote": "deducting tax on salary"
    }
  ],
  "facts": [
    {
      "key": "hra.rent_receipt_threshold",
      "value": 100000,
      "unit": "INR",
      "quote": "the rent paid during the tax year exceeds ₹100,000",
      "anchors": ["ITR_2026:RULE:205", "ITR_2026:FORM:124"]
    }
  ]
}
```

- `links[].quote` is normalized and must resolve to exactly one generic unit in the document.
  The link becomes an `InfoUnit -SUPPLEMENTS-> statutory anchor` edge with evidence.
- Optional `unit_heading` can disambiguate if the quote appears in multiple units.
- `target_uid` must already exist in the statutory graph. Missing targets are validation errors.
- `relation` uses a generic, bounded vocabulary: `supplements`, `operationalizes`, `elaborates`,
  `references`, `example`, `deadline`, `rate`, `exception`, `other`.
- `facts[]` entries carry a stable pack-local `key`, a JSON `value`, optional `unit`, a `quote`
  that must exist in the document, and optional `anchors`.
- Fact values must be grounded in the quote/source unit (number must appear; literal string must
  appear after normalization). Duplicate fact keys within one pack are an error.
- Same fact keys across pack revisions are expected (for example `rebate.max_amount_individual`
  changing between revisions). Replacement makes the old fact disappear.
- No annotations file is valid for a developmental pack (content-only, no anchors, warning). A
  mandatory pack without at least one valid link/fact anchor is rejected.

## 4. Generic learning pipeline

### 4.1 Steps

```text
read pack.json
-> validate schema, paths, tracks, document entries, duplicates
-> hash manifest + referenced files = pack fingerprint
-> if existing pack has same fingerprint: skip
-> load each DoclingDocument with generic mode
-> build generic units from Docling outline/headings/blocks/tables
-> resolve annotations links/facts against units
-> validate anchors against existing statutory graph, quotes and numeric/literal grounding
-> build pack graph nodes/edges + retrieval units
-> stage embeddings and storage changes
-> replace existing pack (or insert new pack)
-> update pack registry + ledger/report
```

Generic loader/unitizer must not use statutory filename inference, tax-specific furniture regexes,
statutory segmenters, mapping parsers, cross-reference extractors, or statutory prompts.

### 4.2 Generic unitization

- Units are grouped by Docling heading structure (`title`, `section_header`, headings). Each unit
  includes its heading path and body blocks; tables are rendered to Markdown and attached or
  emitted as a table unit.
- Documents without usable headings fall back to generic paragraph/list/table grouping with a size
  cap; no domain rules.
- Unit UIDs are deterministic from the pack ID, heading slug, and ordinal:
  `PACK:<PACK_ID>:UNIT:<slug>`.
- Fact UIDs are deterministic from the pack ID and fact key:
  `PACK:<PACK_ID>:FACT:<fact.key>`.
- Pack UID: `PACK:<PACK_ID>`.
- Pack document `doc_id` is derived from `pack_id + document_id + document hash` and namespaced so
  it cannot collide with statutory document IDs.

### 4.3 Graph and retrieval model

New graph labels:

- Nodes: `InfoPack` (one per `pack_id`), `InfoUnit` (text/table units and facts with
  `unit_kind="fact"`).
- Edges:
  - `InfoPack -CONTAINS-> InfoUnit`
  - `InfoUnit -SUPPLEMENTS-> statutory node` (properties: `relation`, evidence quote, fact key if
    any, provenance)

Suggested metadata on `InfoPack` / `InfoUnit` / chunks:

- `track`, `pack_id`, `revision`, `title`, `issuer`, `unit_kind`
  (`text|table|fact`), `fact_key`, `anchors[]`, `source_doc_id`, `source_page`,
  `has_full_text`, `method="deterministic"`, `learn_run_id`.
- Pack units do **not** get a fake `statute_code`. Make `statute_code` optional for pack units;
  `statute_codes` in the manifest and anchor edges carry statutory association.

New retrieval entity type: `info_unit`. Chunks use the existing unified FTS + Chroma path with
generic contextual embedding text (`pack title + track + heading path + content`). Embedding
failure degrades to FTS-only, consistent with statutory behaviour.

Fact units are also indexed as `info_unit` chunks (`unit_kind="fact"`, `fact_key`), enabling both
exact-value lookup and semantic retrieval.

### 4.4 Replacement and staging

- Validate and build all new artifacts before touching current data.
- Existing pack (`pack_id` present): remove its old graph nodes/edges, chunks, vectors, registry
  rows, and pack-owned ledger rows, then insert the new pack. Implement rollback/compensation so a
  failure preserves the old pack or leaves no partial pack; never leave a half-replaced pack.
- Track mismatch with the same `pack_id`: reject before mutation.
- Re-learning the same fingerprint: skip with zero writes.
- `pack remove <pack_id>` applies the same cleanup without inserting a replacement.
- All operations are idempotent and safe to re-run.

### 4.5 LLM use

- v1: **no LLM prompt**. Units, links, facts, embeddings and graph edges are deterministic from
  Docling + annotations.
- Future optional: one generic prompt (for example `pack_enricher_v1`) to propose summaries, tags,
  candidate links or facts, validated against existing statutory anchors and source evidence. This
  would move the prompt inventory from 6 to 7 and must not reuse tax-specific prompts.

## 5. CLI design

Recommended option: a dedicated `pack` command group. It keeps the statutory pipeline and generic
pipeline explicit, avoids overloading `learn`, and gives reset/remove a clear home.

```text
virtual-ca pack validate <dir-or-zip> [--json]
virtual-ca pack learn    <dir-or-zip> [--dry-run] [--report PATH] [--json]
virtual-ca pack list     [--track mandatory|developmental] [--json]
virtual-ca pack show     <pack_id> [--json]
virtual-ca pack remove   <pack_id> [--yes] [--dry-run] [--json]
virtual-ca pack reset    [--track mandatory|developmental] [--yes] [--dry-run] [--json]
```

| Command | Behaviour |
|---|---|
| `pack validate` | Offline schema/path/quote/fingerprint checks; anchor checks when a KB is available. Never writes. |
| `pack learn` | Validates, embeds, commits; same `pack_id` replaces old pack. `--dry-run` prints the plan, replacement target, anchors, units/facts and warnings without writing. |
| `pack list` | Lists learned packs with track, revision, fingerprint, unit/fact counts, anchors, learned run. |
| `pack show` | Shows one pack's manifest summary, documents, linked anchors, fact keys/values, provenance. |
| `pack remove` | Removes one pack's learned artifacts; requires `--yes` unless `--dry-run`; statutory content untouched. |
| `pack reset` | Hard reset: removes all packs (or only one track with `--track`), returning to the statutory baseline. `--dry-run` shows removals; `--yes` required for real reset. |

Guards:

- `learn` rejects pack manifests/directories and points to `pack learn`.
- `pack learn` rejects ordinary statutory bundles.
- `pack reset` and `pack remove` refuse to run without `--yes` in non-interactive contexts.
- Reset is repeatable and reports zero removals when already clean.

Suggested demo sequence:

```text
virtual-ca pack learn data/examples/packs/mandatory/01-hra-exemption
virtual-ca pack learn data/examples/packs/mandatory/02-hra-exemption-revision   # replaces HRA_EXEMPTION
virtual-ca pack list
virtual-ca pack reset --yes                                                    # back to statutory-only
```

## 6. Serving behaviour

- All learned packs are active; there is no `as_of` or active-date resolution.
- Hybrid retrieval searches statutory units and `info_unit` chunks. Top statutory hits also expand
  incoming `SUPPLEMENTS` edges to pull relevant supplemental units. Reserve bounded context slots
  for mandatory/developmental blocks so they are not crowded out by statutory text.
- Context blocks carry and display: pack title, track (`mandatory` / `developmental`), pack ID,
  revision, issuer, anchors, facts, and `supplemental` labelling.
- Prompt guidance: statutory text is authoritative; supplements explain/operationalize it; never
  present pack content as statute; if pack content conflicts with statute, follow the statute and
  disclose the discrepancy.
- Deterministic verifier:
  - every cited pack UID must exist in retrieved context;
  - pack citations must be attributable to a learned pack (pack metadata present);
  - statutory citations/mapping/stub checks remain unchanged;
  - anchors that are statutory stubs keep the existing stub-disclosure rule.
- `stats` reports statutory vs pack counts (packs, units, facts by track).
- A pack update/remove/reset invalidates stale pack UIDs in STM working memory: retrieval and
  session updates ignore removed UIDs instead of failing or citing stale references.

## 7. Storage, schema and KB transfer impact

- `models.py`: add track/alias types, manifest/annotation/report models, `info_unit` entity type,
  `InfoPack`/`InfoUnit` labels, `SUPPLEMENTS` edge label, context metadata fields, optional
  `statute_code` for pack chunks, authority tiers `mandatory`/`developmental`.
- `storage/protocols.py` + local adapters: add pack registry/protocol operations (list/get/upsert
  pack, remove/reset by track or pack ID); FTS queries by `track`, `pack_id`, `entity_type`;
  vector metadata fields. Do not change statutory storage contracts.
- SQLite `fts.db`: add `info_packs` table (pack_id PK, track, revision, title, issuer, fingerprint,
  manifest_sha256, learn_run_id, counts/chunk/node UIDs, metadata, learned_at). Pack documents are
  recorded inside the pack record (not as statutory `documents` rows), so the document count stays
  statutory-only. v1 pack learning is deterministic and does not write learning-ledger or LLM-cache
  rows; reset removes the pack registry rows plus all pack graph/FTS/vector artifacts. Schema
  version bumped to 2 for KB transfer.
- NetworkX: add `InfoPack`/`InfoUnit` nodes and `CONTAINS`/`SUPPLEMENTS` edges. `delete_by_doc` and
  pack cleanup must preserve statutory nodes referenced by packs and never delete anchors.
- KB export/import: include pack tables; validate counts for packs/info units; `kb_meta.json`
  counts extended. Exported KB carries learned packs; `pack reset` works after import.
- Web UI is optional follow-up; context metadata can surface pack/track badges without new server
  endpoints.

## 8. Example packs

All examples live under `data/examples/packs/` and are **synthetic/illustrative test fixtures**,
not statements of law. Their statutory anchors are real UIDs from the current local statutory KB
(`ITA_2025`, `ITR_2026`), so they can be learned and validated once the feature exists.

| # | Directory | `pack_id` | Track | Anchors (examples) | Tests |
|---|---|---|---|---|---|
| 1 | `mandatory/01-hra-exemption/` | `HRA_EXEMPTION` | mandatory | `ITA_2025:SEC:19`, `ITA_2025:SEC:392`, `ITR_2026:RULE:205`, `ITR_2026:FORM:124` | Base mandatory procedure, links, facts, threshold fact |
| 2 | `mandatory/02-hra-exemption-revision/` | `HRA_EXEMPTION` | mandatory | same anchors | Whole-pack replacement: v2 changes facts/rates; old v1 must disappear |
| 3 | `mandatory/03-efiling-return-procedure/` | `EFILING_RETURN_PROCEDURE` | mandatory | `ITA_2025:SEC:263`, `ITR_2026:RULE:164`, `ITR_2026:RULE:168`, `ITR_2026:RULE:332`, `ITR_2026:RULE:333` | Procedural checklist, multiple rule links, deadline fact |
| 4 | `mandatory/04-tds-salary-compliance/` | `TDS_SALARY_COMPLIANCE` | mandatory | `ITA_2025:SEC:392`, `ITA_2025:SEC:395`, `ITA_2025:SEC:397`, `ITR_2026:RULE:215`, `ITR_2026:RULE:219`, `ITR_2026:FORM:130`, `ITR_2026:FORM:138` | Compliance procedure, forms-as-facts, quarterly statements |
| 5 | `developmental/05-tax-slab-introduction/` | `TAX_SLAB_STRUCTURE` | developmental | `ITA_2025:SEC:4`, `ITA_2025:SEC:202` | New slab introduction, Docling table, multiple numeric facts |
| 6 | `developmental/06-rebate-marginal-relief/` | `REBATE_MARGINAL_RELIEF` | developmental | `ITA_2025:SEC:155`, `ITA_2025:SEC:156` | Rebate and marginal-relief values, fact keys designed for updates |
| 7 | `developmental/07-advance-tax-instalments/` | `ADVANCE_TAX_INSTALMENTS` | developmental | `ITA_2025:SEC:404`, `ITA_2025:SEC:408`, `ITA_2025:SEC:424`, `ITA_2025:SEC:425` | Fast-moving schedule, four instalment facts, multi-anchor links |

Coverage: 7 pack directories, 6 unique pack IDs, 4 mandatory pack examples (3 IDs, with HRA v1/v2)
and 3 developmental packs. The HRA pair demonstrates replacement by `pack_id`; all packs together
exercise `pack list`, reset-to-baseline, anchors, tables, facts, and source quotes.

## 9. Testing and acceptance criteria

### 9.1 Pack contract and loader tests

- Valid examples: all 7 directories pass `pack validate`; all anchors exist in the reference KB.
- Manifest/field validation: unknown fields, bad `pack_id`, statutory track rejected, duplicate
  document IDs, missing files, wrong paths, zip traversal/symlink rejection, bad fingerprint.
- Annotations: missing/non-unique quote, missing anchor, bad relation, wrong numeric/literal fact
  value, duplicate fact key, mandatory pack with no anchor (reject), developmental without anchor
  (warn and commit).
- Docling table units and headings are chunked without statutory/tax-specific code paths.
- Domain-neutrality proof: a non-tax synthetic pack is learned with the same code and succeeds
  without source changes.

### 9.2 Replacement, reset and invariants

- Same `pack_id` + same fingerprint = no-op (0 writes).
- Same `pack_id` + changed fingerprint = old units/facts/edges absent, new present, statutory
  counts unchanged.
- Same `pack_id` + changed track rejected.
- `pack remove` removes only that pack; `pack reset` removes all packs; `pack reset --track`
  removes only that track.
- After reset: zero `InfoPack`/`InfoUnit` nodes, zero pack chunks/vectors, zero pack registry rows;
  statutory node/edge/chunk/vector counts match pre-pack baseline exactly.
- Statutory `--force` re-learn after packs are loaded preserves pack edges and anchor nodes.
- Failed replacement/rollback leaves previous pack usable and no partial pack data.
- KB export/import round-trip preserves packs, facts, links and reset behaviour.

### 9.3 Serving/evaluation tests

- Query/ask retrieves both tracks, ranks statutory > mandatory > developmental > memory, and emits
  pack labels/provenance in context blocks.
- Statutory anchor hit pulls in the relevant supplemental unit; anchor stub keeps stub disclosure.
- Supplement citation exists/attributed; no fake statute code appears.
- After HRA v2, queries return v2 facts and no v1 facts.
- After reset, same query is answered from statutory content only (or refuses if not derivable).
- Existing statutory tests/golden eval remain unchanged when no packs are loaded; with packs loaded,
  existing statutory gates remain green.

## 10. Implementation slices

| Slice | Deliverable | Exit check |
|---|---|---|
| **1. Pack contracts + validation** | Pydantic `pack.json`/annotations/report models, generic pack loader/unitizer, anchor/quote/fact validators, `pack validate`, examples validation tests | All 7 example packs validate against reference KB; invalid cases fail clearly |
| **2. Storage + generic commit** | `InfoPack`/`InfoUnit` graph labels/edges, `info_unit` chunks/vectors/FTS, `info_packs` registry, fingerprint/replacement/staging, `pack learn/list/show` | HRA v1 learn; HRA v2 replaces v1; non-tax pack works |
| **3. Removal/reset + invariants** | `pack remove`, `pack reset` (`--track`, `--yes`, `--dry-run`), cleanup sweep, rollback tests, statutory force-relearn test, KB transfer/schema bump | Reset restores exact statutory baseline counts; repeated reset is a no-op |
| **4. Serving integration** | Authority tiers, anchor expansion, pack context labels, prompt/verifier updates, `stats`, stale STM handling | Eval cases for both tracks, replacement, reset, and unchanged statutory baseline |
| **5. Docs + optional follow-ups** | Update `ARCHITECTURE.md`, `README.md`, `docs/LEARNING.md`, `docs/SERVING.md`, `docs/CONFIGURATION.md`, `AGENTS.md`; optional generic LLM prompt and UI badges | Full suite + lint + mypy + golden eval green |

## 11. Demo / verification flow

The pre-implementation review steps are complete. To exercise the feature now:

```powershell
.\.venv\Scripts\virtual-ca.exe pack validate data/examples/packs/mandatory/01-hra-exemption
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/01-hra-exemption
.\.venv\Scripts\virtual-ca.exe pack learn data/examples/packs/mandatory/02-hra-exemption-revision
.\.venv\Scripts\virtual-ca.exe pack list
.\.venv\Scripts\virtual-ca.exe pack show HRA_EXEMPTION
.\.venv\Scripts\virtual-ca.exe ask "What is the illustrative non-metro HRA rate?"
.\.venv\Scripts\virtual-ca.exe pack reset --yes
.\.venv\Scripts\virtual-ca.exe pack list
```

The final demo step should show `HRA_EXEMPTION` replaced by revision `v2` (45% non-metro,
150,000 evidence threshold) and then completely gone after reset, with statutory counts unchanged.
The generic LLM enrichment prompt and web UI pack badges remain optional follow-ups (not required
for the core feature).

## 12. Implementation results

- **Models/contracts:** `PackTrack`/`LearningTrack`, `PackRelation`, `InfoUnitKind`, `info_unit`
  entity type, `InfoPack`/`InfoUnit` node labels, `SUPPLEMENTS` edge, `mandatory`/`developmental`
  authority tiers, pack metadata on `ChunkMetadata`/`ContextBlock`, optional nullable
  `statute_code` for pack units, deterministic `track`/`pack_id` hard filters, `InfoPackRecord`.
- **Generic pack modules:** `src/virtual_ca/packs/` — `models.py`, `paths.py`, `loader.py`,
  `unitizer.py`, `builder.py`, `agent.py`. No tax-specific logic is used for pack parsing.
- **Storage:** `SQLitePackRegistry` + `info_packs` table (`SCHEMA_VERSION=2`), FTS/Chroma pack
  fields and filters, graph cleanup/protection helpers, KB export/import includes `info_packs`.
- **CLI/facade:** `virtual-ca pack validate|learn|list|show|remove|reset`; `VirtualCA` methods
  `.validate_pack/.learn_pack/.list_packs/.get_pack/.remove_pack/.reset_packs`; `learn` rejects
  pack directories.
- **Serving:** supplements expand from statutory anchors, authority ordering is
  `statutory tiers -> mandatory -> developmental -> memory`, context/tool payloads expose pack
  metadata, prompts identify supplemental blocks, verifier checks supplement attribution, and
  pack updates/removals prune stale STM working-memory UIDs.
- **Tests/examples:** 7 tracked example packs (6 unique IDs) validate and learn; tests cover
  replacement/rollback, embedding degradation, remove/reset by track/full, orphan sweep, anchor
  protection, KB export/import round-trip, retrieval/authority/rendering/tools, verifier
  attribution, and CLI flows. Full-suite verification recorded in `AGENTS.md`.
