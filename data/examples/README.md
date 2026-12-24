# Example document bundles

Offline post-Docling bundles live here. The Act and Rules bundles are distributed as tracked
`.zip` archives; extracted raw files stay git-ignored. See the root README for:

- [Data availability](../../README.md#data-availability) — what is distributed (zipped Docling
  JSON for the Income-tax Act, 2025 and Income-tax Rules, 2026) and what remains local.
- [Prepare documents](../../README.md#prepare-documents) — bundle layout, accepted inputs,
  reserved example tree, and bundle hygiene.

## Tracked Docling bundles

- [`income-tax-bare-2025-india/act/`](income-tax-bare-2025-india/act/README.md) —
  `Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip` (DoclingDocument JSON + `metadata.json`,
  `ITA_2025`, effective 2026-04-01).
- [`income-tax-bare-2025-india/rules/`](income-tax-bare-2025-india/rules/README.md) —
  `En-Notified-IT-Rules-2026-20-03-2026.zip` (DoclingDocument JSON + `metadata.json`, `ITR_2026`,
  effective 2026-03-20).

Unzip each archive in place before running `learn`:

```powershell
Expand-Archive data/examples/income-tax-bare-2025-india/act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/act -Force
Expand-Archive data/examples/income-tax-bare-2025-india/rules/En-Notified-IT-Rules-2026-20-03-2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/rules -Force
```

The `income-tax-bare-2025-india/proprietary/` bundle is not distributed and remains a tracked
placeholder only.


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
keys, personal data, or extracted raw bundle files; only the tracked Docling `.zip` archives under
`income-tax-bare-2025-india/{act,rules}/` are distributed.
