# Income-tax Act, 2025 — bare Act

Tracked zipped Docling bundle (unzip before learning):

- `Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip` — contains
  `Income_Tax_Act_2025_as_amended_by_FA_Act_2026.json` (DoclingDocument JSON, ~14.0 MB raw;
  processed from `Income_Tax_Act_2025_as_amended_by_FA_Act_2026.pdf`) and `metadata.json` (`ITA_2025`,
  effective 2026-04-01).

The extracted files are git-ignored. Extract in place:

```powershell
Expand-Archive data/examples/income-tax-bare-2025-india/act/Income_Tax_Act_2025_as_amended_by_FA_Act_2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/act -Force
```

Then run:

```powershell
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/act/
```

See [Data availability](../../../../README.md#data-availability) for licensing and redistribution
notes.
