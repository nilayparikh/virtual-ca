# Export and import the knowledge base

You can move a fully learned local KB to another machine (or take a backup) as a portable
directory or `.zip` package — no source documents needed on the target and **no re-embedding**:

```powershell
# Export the local KB (sessions excluded by default)
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup/
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup.zip --no-sessions --json

# Include STM sessions (privacy: contains conversation/profile data)
.\.venv\Scripts\virtual-ca.exe export-kb kb-backup.zip --sessions

# Validate a package and preview target state without importing
.\.venv\Scripts\virtual-ca.exe import-kb kb-backup.zip --dry-run --json

# Import into the configured LOCAL_KB_DIR (an existing non-empty KB needs --force)
.\.venv\Scripts\virtual-ca.exe import-kb kb-backup.zip --force
```

**What the package contains:** the export manifest `kb_meta.json` (format/schema/package/
ChromaDB versions, collection name, embedding dimension/model, LLM model, counts), `chroma/`
(stored vectors), `graph.json`, `fts.db` (chunks + FTS5, document registry, learning ledger,
review queue, LLM response cache, mandatory/developmental pack registry), optional `sessions.db`
when `--sessions` is passed, and nothing else. Learned information packs, their graph
nodes/edges and vectors travel with the KB; `pack reset` works after import.

The manifest is a simple JSON file recording the configuration expected at import time:

```json
{
  "format_version": 1,
  "schema_version": 2,
  "package_version": "0.1.0",
  "chromadb_version": "1.5.9",
  "created_at": "2026-12-19T00:00:00Z",
  "collection_name": "statutory_chunks",
  "embedding_dim": 2560,
  "embedding_model": "qwen3-embedding-4b",
  "llm_model": "qwen3.8-flash-next",
  "includes_sessions": false,
  "counts": {
    "documents": 3,
    "chunks": 13909,
    "learning_runs": 5,
    "learning_items": 2654,
    "review_items": 383,
    "llm_cache": 1201,
    "info_packs": 0,
    "vectors": 13909,
    "nodes": 15768,
    "edges": 16318,
    "sessions": 0
  }
}
```

**Import behavior:** the package is validated first (`kb_meta.json` versions/dimensions/
collection/embedding model/counts, SQLite integrity + schema + counts, graph structure/counts,
Chroma collection/dimension/vector count, session counts); a mismatch in format/schema,
`chromadb` version, embedding dimension/model, or collection name rejects the package before the
target is touched, while package-version or LLM-model differences are reported as warnings.
Importing into a target that already has content requires `--force` (`--dry-run` reports
`requires_force` without modifying anything). The package is staged next to the target and
swapped in atomically, with rollback if the swap fails. A package exported without sessions does
not overwrite an external `STM_DB_PATH`; one exported with sessions replaces it atomically (or
relocates `sessions.db` when `STM_DB_PATH` lives inside `LOCAL_KB_DIR`).

**Guarantees:** the document registry (SHA-256 + run signatures), LLM response cache and stored
vectors travel unchanged, so an unchanged `learn` skips with 0 LLM calls, a forced re-learn replays
cached responses with 0 new LLM calls, and serving/query results match the source KB without
re-embedding.

**Caveats:**

- **Pin `chromadb` to the exact same version** on both machines — the stored Chroma SQLite
  format is not guaranteed portable across versions, and import rejects a version mismatch.
- The export carries learned statutory content and cached LLM responses even without sessions —
  treat it as sensitive data; `--sessions` adds profile/conversation data, so it is excluded by
  default.
- **Close any app/storage/process using the KB before exporting or importing** (especially on
  Windows, where open files can block copy/rename); the facade closes and reopens its own storage
  for you.
- The export destination must be outside `LOCAL_KB_DIR` and empty or not yet existing.
- On the Python facade: `await app.export_kb("kb-backup.zip", include_sessions=False)` and
  `await app.import_kb("kb-backup.zip", force=True, dry_run=False)` return typed
  `KBExportReport` / `KBImportReport` models (raise `KBTransferError` on failure).
