# Income-tax Rules, 2026

Tracked zipped Docling bundle (unzip before learning):

- `En-Notified-IT-Rules-2026-20-03-2026.zip` — contains
  `En-Notified-IT-Rules-2026-20-03-2026.json` (DoclingDocument JSON, ~47.6 MB raw; processed from
  `En-Notified-IT-Rules-2026-20-03-2026.pdf`) and `metadata.json` (`ITR_2026`, effective 2026-03-20).

The extracted files are git-ignored. Extract in place:

```powershell
Expand-Archive data/examples/income-tax-bare-2025-india/rules/En-Notified-IT-Rules-2026-20-03-2026.zip -DestinationPath data/examples/income-tax-bare-2025-india/rules -Force
```

Then run:

```powershell
.\.venv\Scripts\virtual-ca.exe learn data/examples/income-tax-bare-2025-india/rules/
```

See [Data availability](../../../../README.md#data-availability) for licensing and redistribution
notes.
