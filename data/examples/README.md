# Example document bundles

Local offline post-Docling bundles live here (git-ignored). See the root README for:

- [Data availability](../../README.md#data-availability) — what is not distributed and how to
  request processed files.
- [Prepare documents](../../README.md#prepare-documents) — bundle layout, accepted inputs,
  reserved example tree, and bundle hygiene.

## Information Pack examples

Tracked synthetic test fixtures for mandatory/developmental learning live in
[`packs/`](packs/README.md) (7 packs, 6 unique `pack_id`s). See
[`docs/LEARNING.md`](../../docs/LEARNING.md#mandatory-and-developmental-information-packs) for the
pack format, generic learning pipeline, CLI, and hard-reset behavior. These fixtures are illustrative
only and are not legal or tax advice.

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

If omitted, statute code, name, and effective date are inferred from the filename,
`origin.filename`, and cover/TOC text (CLI `--statute` overrides). Do not commit credentials, API
keys, personal data, or source archives.
