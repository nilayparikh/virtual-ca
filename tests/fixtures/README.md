# Test fixtures

Tracked, synthetic fixtures used by offline tests live here:

- `docling_sections.json` — raw `DoclingDocument` v1.12.0 payload: shuffled `body.children`
  reading order (a `group` + direct refs + duplicate refs + a `pictures` ref), run-in section
  headings (`Title. N. (1)`) incl. a `code`-mislabeled block, embedded running furniture
  (committee imprint lines, `[Sec 1-3]`, `CH. I`, running title), standalone page number,
  a caption text block, and a multi-page comparative mapping table pair (banner + header rows,
  blank-cell continuation rows with orphan carry-over cells on the next page), `pages` dict.
- `docling_wrapped.json` — docling-serve-style wrapper: `json_content` as a JSON **string**
  plus `md_content`.
- `markdown_only.md` — Markdown fallback: ATX headings, pipe table, `![Image](...)` ref.
- `metadata.json` — statute manifest with an unknown key (`custom_field`) that the loader
  stores in `BundleMetadata.extra`.
- `docling_mapping_glitches.json` — mapping tables with the reference-bundle repair patterns:
  banner/header rows, chapter band (`[1-3]` + `CHAPTER I-PRELIMINARY`), sub-heading band,
  `9 [Read with Schedule I]`, merged `13 14`, bracket wraps (`45 [Read with Schedule` +
  `XIII] 46`, bare `XIV]`), orphan 532 continuation across tables, and a rotated/garbled
  table that must be flagged `degraded_unreadable`.
- `docling_hierarchy.json` — chapter line, a section with sub-sections/clauses/proviso/
  explanation, and `Rule 163` + `Finance Act, 2026` footnote blocks for the extractors.
- `docling_bare_act.json` — bare-gov-act layout: `CHAPTER I` + title line, separated
  `section_header` titles before `N. (1)` body blocks, a numbered amendment footnote, and an
  ordinal schedule heading (`THE FIRST SCHEDULE`).
- `docling_rules.json` — rules layout: run-in `N. Title.-` rule units, a definitions rule, a
  cross-reference to an Act section, and a `FORM NO. 3CD` heading with an attached table.
  Loaded with `ITR_2026`/`rules` metadata in tests (the shared `metadata.json` is Act metadata).

Do not commit real statutory PDFs or extracted full-text dumps here.
Place real source bundles in `data/examples/` instead (git-ignored); the
`tests/integration/test_reference_bundle.py` regression skips when they are absent.
