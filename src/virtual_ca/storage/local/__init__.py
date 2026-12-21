"""Local embedded backend (ChromaDB, NetworkX, SQLite FTS5 + metadata/sessions)."""

from virtual_ca.storage.local.chroma import ChromaVectorStore
from virtual_ca.storage.local.fts import SQLiteFTSStore, sanitize_fts_query
from virtual_ca.storage.local.ledger import SQLiteLearningLedger
from virtual_ca.storage.local.llm_cache import SQLiteLLMCache
from virtual_ca.storage.local.networkx import GraphPersistenceError, NetworkXGraphStore
from virtual_ca.storage.local.packs import SQLitePackRegistry
from virtual_ca.storage.local.registry import SQLiteDocumentRegistry
from virtual_ca.storage.local.sessions import InMemorySessionStore, SQLiteSessionStore
from virtual_ca.storage.local.sqlite_db import SQLiteDatabase
from virtual_ca.storage.local.transfer import (
    KB_META_FILENAME,
    KBExportReport,
    KBImportReport,
    KBMeta,
    KBTransferError,
    export_kb,
    import_kb,
)

__all__ = [
    "KB_META_FILENAME",
    "ChromaVectorStore",
    "GraphPersistenceError",
    "InMemorySessionStore",
    "KBExportReport",
    "KBImportReport",
    "KBMeta",
    "KBTransferError",
    "NetworkXGraphStore",
    "SQLiteDatabase",
    "SQLiteDocumentRegistry",
    "SQLiteFTSStore",
    "SQLiteLLMCache",
    "SQLiteLearningLedger",
    "SQLitePackRegistry",
    "SQLiteSessionStore",
    "export_kb",
    "import_kb",
    "sanitize_fts_query",
]
