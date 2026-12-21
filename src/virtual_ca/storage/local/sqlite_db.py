"""Shared SQLite connection, schema and serialization helpers (local backend).

``fts.db`` holds the lexical index + canonical chunks and the metadata tables
(``documents``, ``learning_runs``, ``learning_items``, ``review_queue``,
``llm_cache``). Sessions live in a separate ``sessions.db``.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chunks (
    uid TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    statute_code TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    section_number TEXT,
    title TEXT NOT NULL,
    markdown_content TEXT NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    metadata_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_statute_code ON chunks(statute_code);
CREATE INDEX IF NOT EXISTS idx_chunks_entity_type ON chunks(entity_type);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    uid UNINDEXED,
    title,
    context_header,
    markdown_content,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    statute_code TEXT NOT NULL,
    effective_date TEXT,
    source_path TEXT NOT NULL,
    source_format TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    learn_run_id TEXT,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_runs (
    run_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    model TEXT,
    prompt_version TEXT,
    status TEXT NOT NULL,
    counts_json TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_learning_runs_doc_id ON learning_runs(doc_id);

CREATE TABLE IF NOT EXISTS learning_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    item_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    evidence TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_learning_items_run_id ON learning_items(run_id);

CREATE TABLE IF NOT EXISTS review_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    doc_id TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    item_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolution TEXT
);
CREATE INDEX IF NOT EXISTS idx_review_queue_status ON review_queue(status);

CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS info_packs (
    pack_id TEXT PRIMARY KEY,
    track TEXT NOT NULL,
    title TEXT NOT NULL,
    revision TEXT,
    issuer TEXT,
    summary TEXT,
    fingerprint TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    statute_codes_json TEXT NOT NULL,
    documents_json TEXT NOT NULL,
    unit_count INTEGER NOT NULL DEFAULT 0,
    fact_count INTEGER NOT NULL DEFAULT 0,
    anchor_count INTEGER NOT NULL DEFAULT 0,
    chunk_uids_json TEXT NOT NULL,
    node_uids_json TEXT NOT NULL,
    learn_run_id TEXT,
    learned_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_info_packs_track ON info_packs(track);
"""


def dt_to_iso(value: datetime) -> str:
    """Serialize a datetime as timezone-aware UTC ISO-8601."""
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat()


def iso_to_dt(value: str) -> datetime:
    """Parse an ISO-8601 datetime into a timezone-aware UTC datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def date_to_iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def iso_to_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value is not None else None


def json_dumps(value: Any) -> str:
    """Canonical compact JSON serialization (sorted keys, UTF-8 friendly)."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)


def json_loads(value: str) -> Any:
    return json.loads(value)


class SQLiteDatabase:
    """Thread-safe shared SQLite connection for the local metadata store."""

    def __init__(self, path: Path | str) -> None:
        self.path = path if isinstance(path, str) else str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(_SCHEMA_SQL)
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version < SCHEMA_VERSION:
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield the connection inside an atomic transaction (commit/rollback)."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Yield the connection for reads under the connection lock."""
        with self._lock:
            yield self._conn

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True
