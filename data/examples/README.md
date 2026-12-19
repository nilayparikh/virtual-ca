# Example document bundles

> **Archive only — not maintained.** This repository is a scoped-down proof of concept disclosed
> as-is for learning and reuse; there is no support or update commitment.

**No proprietary document data is distributed with this repository** — we have not disclosed any
proprietary material that we do not have the right to distribute. Raw processed data is skipped
here due to its size (tens of MB per document); the JSON bundles under
`income-tax-bare-2025-india/` stay git-ignored. Place your own **eligible** offline post-Docling
processed document bundles here for Learning. No PDF conversion or docling-serve is run by this
project.

Interested in the processed files for a **strictly non-commercial** purpose? Reach out to the
maintainer (open an issue or contact [@nilayparikh](https://github.com/nilayparikh)) — happy to
hear case-by-case on merit about releasing processed files to individuals.

## Recommended bundle layout

```text
data/examples/<bundle-name>/
├── <Document>.json        # required: DoclingDocument JSON (raw or wrapped job result)
├── <Document>.md          # optional: Markdown export (fallback / cross-check)
├── metadata.json          # optional manifest (recommended when naming is ambiguous)
└── artifacts/             # optional page images / pictures (not parsed; provenance only)
```

Reserved example tree (only layout docs/placeholders are tracked):

```text
data/examples/income-tax-bare-2025-india/
├── act/                   # Income-tax Act, 2025 bare Act (README tracked; processed data skipped)
├── rules/                 # Income-tax Rules, 2026 (README tracked; processed data skipped)
└── proprietary/           # normalized reference bundle (.gitkeep tracked; data git-ignored)
```

Example custom bundle name: `my-bundle/` (supply your own eligible post-Docling bundle, e.g. for
the Indian Income-tax Act, 2025).

## Optional `metadata.json`

```json
{
  "statute_code": "ITA_2025",
  "statute_name": "Income-tax Act, 2025",
  "year": 2025,
  "status": "in_force",
  "effective_from": "2026-04-01",
  "doc_type": "act_document",
  "mapping_direction": "new_to_old"
}
```

If omitted, statute code/name/effective date are inferred from the filename, `origin.filename`
and cover/TOC text (CLI `--statute` overrides). Suggested naming for future bundles:
`ITR_2026/`, `ITA_1961/`, `ITR_1962/`.

## Accepted inputs

- Raw DoclingDocument JSON (`schema_name: "DoclingDocument"`, v1.x)
- Docling Serve-style result JSON (`{"document": {"json_content": "...", "md_content": "..."}}`)
- Markdown-only bundle (reduced structure confidence)
- Multiple documents in one bundle

Local source archives (`.zip`), original PDFs, and one-off scripts are kept outside this folder
under the repo-root `.archive/` (git-ignored), so this folder only holds the JSON/Markdown and
`metadata.json` files the loader reads.

Everything under `data/examples/` is git-ignored except this README, the layout notes
`act/README.md` and `rules/README.md`, and `.gitkeep` placeholders. Raw processed data remains
skipped due to its size.
Do not place credentials, API keys, or personal data here.
