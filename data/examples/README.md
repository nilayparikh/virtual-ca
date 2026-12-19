# Example document bundles

> **Archive only — not maintained.** This repository is a scoped-down proof of concept disclosed
> as-is for learning and reuse; there is no support or update commitment.

No document data is distributed with this repository: source documents are not redistributed due
to infringement concerns, and the maintainers are not authorized to distribute training data
sources. Place your own **eligible** offline post-Docling processed document bundles here for
Learning. No PDF conversion or docling-serve is run by this project.

## Recommended bundle layout

```text
data/examples/<bundle-name>/
├── <Document>.json        # required: DoclingDocument JSON (raw or wrapped job result)
├── <Document>.md          # optional: Markdown export (fallback / cross-check)
├── metadata.json          # optional manifest (recommended when naming is ambiguous)
└── artifacts/             # optional page images / pictures (not parsed; provenance only)
```

Example bundle name: `income-tax-act-2025-india/` (post-Docling bundle for the Indian Income-tax
Act, 2025) — supply your own eligible copy.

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

Everything in this folder is git-ignored except this README and `.gitkeep`.
Do not place credentials, API keys, or personal data here.
