# Example document bundles

Local offline post-Docling bundles live here (git-ignored). See the root README for:

- [Data availability](../../README.md#data-availability) — what is not distributed and how to
  request processed files.
- [Prepare documents](../../README.md#prepare-documents) — bundle layout, accepted inputs,
  reserved example tree, and bundle hygiene.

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
