"""Storage factory wiring the local embedded backend from settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from virtual_ca.config import Settings
from virtual_ca.storage.local.chroma import ChromaVectorStore
from virtual_ca.storage.local.fts import SQLiteFTSStore
from virtual_ca.storage.local.ledger import SQLiteLearningLedger
from virtual_ca.storage.local.llm_cache import SQLiteLLMCache
from virtual_ca.storage.local.networkx import NetworkXGraphStore
from virtual_ca.storage.local.packs import SQLitePackRegistry
from virtual_ca.storage.local.registry import SQLiteDocumentRegistry
from virtual_ca.storage.local.sessions import SQLiteSessionStore
from virtual_ca.storage.local.sqlite_db import SQLiteDatabase
from virtual_ca.storage.protocols import (
    DocumentRegistry,
    FTSStore,
    GraphStore,
    LearningLedger,
    LLMCache,
    PackRegistry,
    SessionStore,
    VectorStore,
)


@dataclass
class Storage:
    """All storage components for one backend, with deterministic teardown."""

    vector: VectorStore
    graph: GraphStore
    fts: FTSStore
    registry: DocumentRegistry
    ledger: LearningLedger
    llm_cache: LLMCache
    sessions: SessionStore
    packs: PackRegistry
    _closers: list[Callable[[], None]] = field(default_factory=list, repr=False)

    def close(self) -> None:
        """Close/flush underlying resources exactly once."""
        closers, self._closers = self._closers, []
        for closer in closers:
            closer()


def create_local_storage(
    kb_dir: Path | str,
    *,
    sessions_db_path: Path | str | None = None,
    chroma_client: Any = None,
    collection_name: str = "statutory_chunks",
    embedding_dim: int = 2560,
) -> Storage:
    """Build the local backend (Chroma + NetworkX + SQLite FTS/metadata/sessions)."""
    root = Path(kb_dir)
    root.mkdir(parents=True, exist_ok=True)
    if chroma_client is None:
        import chromadb

        chroma_client = chromadb.PersistentClient(path=str(root / "chroma"))
    vector = ChromaVectorStore(
        chroma_client, collection_name=collection_name, expected_dim=embedding_dim
    )
    graph = NetworkXGraphStore(root / "graph.json")
    db = SQLiteDatabase(root / "fts.db")
    fts = SQLiteFTSStore(db)
    registry = SQLiteDocumentRegistry(db)
    ledger = SQLiteLearningLedger(db)
    llm_cache = SQLiteLLMCache(db)
    packs = SQLitePackRegistry(db)
    session_path = Path(sessions_db_path) if sessions_db_path is not None else root / "sessions.db"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    sessions = SQLiteSessionStore(session_path)
    return Storage(
        vector=vector,
        graph=graph,
        fts=fts,
        registry=registry,
        ledger=ledger,
        llm_cache=llm_cache,
        sessions=sessions,
        packs=packs,
        _closers=[sessions.close, db.close, graph.close, vector.close],
    )


def create_storage(settings: Settings) -> Storage:
    """Build the all-local embedded storage stack from settings.

    Storage is always in-process: ChromaDB (vectors), NetworkX (``graph.json``),
    SQLite FTS5/metadata/ledger/cache (``fts.db``) and SQLite sessions (``sessions.db``).
    No database server, Docker, or separate serving process is involved.
    """
    settings.local_kb_dir.mkdir(parents=True, exist_ok=True)
    return create_local_storage(
        settings.local_kb_dir,
        sessions_db_path=settings.session_db_path,
        collection_name=settings.vector_collection_name,
        embedding_dim=settings.embedding_dim,
    )
