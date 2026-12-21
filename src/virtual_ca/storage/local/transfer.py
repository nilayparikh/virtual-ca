"""Local KB export/import: portable snapshot of the embedded storage stack.

An exported package contains the complete all-local knowledge base so a target
machine can serve and re-learn without copying source documents or re-embedding:

- ``chroma/`` — ChromaDB persistent store with precomputed vectors
- ``graph.json`` — NetworkX ``MultiDiGraph`` (atomic node-link format)
- ``fts.db`` — SQLite FTS5 chunks + registry + learning ledger + LLM cache
- ``sessions.db`` — optional STM session store (excluded by default)
- ``kb_meta.json`` — format/schema/package/ChromaDB versions, embedding dim,
  collection name and counts, validated before import

Packages can be a directory or a ``.zip`` archive. Import validates every
component (SQLite integrity + schema + counts, graph structure, Chroma
collection/dimension/count, metadata dimensions/versions), stages the package
next to the target, requires ``force=True`` to replace a KB that already has
content, and swaps the target directory atomically with rollback on failure.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

import chromadb
import networkx as nx
from pydantic import Field, ValidationError

from virtual_ca import __version__
from virtual_ca.config import Settings
from virtual_ca.models import _Model, utcnow
from virtual_ca.storage.local.sqlite_db import SCHEMA_VERSION

KB_META_FILENAME = "kb_meta.json"
KB_META_FORMAT_VERSION = 1

CORE_COUNT_KEYS: tuple[str, ...] = (
    "documents",
    "chunks",
    "vectors",
    "nodes",
    "edges",
    "learning_runs",
    "learning_items",
    "review_items",
    "llm_cache",
    "info_packs",
    "sessions",
)

_FTS_TABLES: dict[str, str] = {
    "documents": "documents",
    "chunks": "chunks",
    "learning_runs": "learning_runs",
    "learning_items": "learning_items",
    "review_items": "review_queue",
    "llm_cache": "llm_cache",
    "info_packs": "info_packs",
}

_REQUIRED_FTS_TABLES = frozenset(
    {
        "chunks",
        "chunks_fts",
        "documents",
        "learning_runs",
        "learning_items",
        "review_queue",
        "llm_cache",
        "info_packs",
    }
)

_ALLOWED_PACKAGE_ENTRIES = frozenset(
    {KB_META_FILENAME, "fts.db", "graph.json", "chroma", "sessions.db"}
)

# Entries a freshly initialised empty local KB may contain; any other entry or
# any stored row/node/vector/session marks the target as non-empty.
_EMPTY_KB_ENTRIES = frozenset(
    {
        "chroma",
        "fts.db",
        "fts.db-wal",
        "fts.db-shm",
        "fts.db-journal",
        "graph.json",
        "sessions.db",
        "sessions.db-wal",
        "sessions.db-shm",
        "sessions.db-journal",
        "kb_meta.json",
    }
)


class KBTransferError(RuntimeError):
    """Raised when a KB export or import cannot be completed safely."""


class KBMeta(_Model):
    """Portable ``kb_meta.json`` stamp written by export and validated on import."""

    format_version: int = KB_META_FORMAT_VERSION
    schema_version: int = SCHEMA_VERSION
    package_version: str = Field(min_length=1)
    chromadb_version: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=utcnow)
    collection_name: str = Field(min_length=1)
    embedding_dim: int = Field(gt=0)
    embedding_model: str = Field(min_length=1)
    llm_model: str = Field(min_length=1)
    includes_sessions: bool = False
    counts: dict[str, int] = Field(default_factory=dict)


class KBExportReport(_Model):
    """Outcome of ``export_kb`` / ``virtual-ca export-kb``."""

    source: str
    destination: str
    format: Literal["directory", "zip"]
    includes_sessions: bool = False
    meta: KBMeta
    size_bytes: int = 0
    warnings: list[str] = Field(default_factory=list)


class KBImportReport(_Model):
    """Outcome of ``import_kb`` / ``virtual-ca import-kb``."""

    source: str
    target: str
    format: Literal["directory", "zip"]
    dry_run: bool = False
    imported: bool = False
    replaced_existing: bool = False
    requires_force: bool = False
    includes_sessions: bool = False
    meta: KBMeta
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


# --------------------------------------------------------------- SQLite helpers


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _integrity_ok(conn: sqlite3.Connection, label: str) -> None:
    rows = conn.execute("PRAGMA integrity_check").fetchall()
    messages = [str(row[0]) for row in rows]
    if messages != ["ok"]:
        preview = "; ".join(messages[:3])
        raise KBTransferError(f"{label} failed SQLite integrity_check: {preview}")


def _sqlite_backup(source: Path, destination: Path) -> None:
    """Write a consistent snapshot of a (possibly open) SQLite database."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    src: sqlite3.Connection | None = None
    dst: sqlite3.Connection | None = None
    try:
        src = sqlite3.connect(str(source))
        dst = sqlite3.connect(str(destination))
        src.backup(dst)
    except (OSError, sqlite3.DatabaseError) as exc:
        raise KBTransferError(f"cannot snapshot SQLite database {source}: {exc}") from exc
    finally:
        if dst is not None:
            dst.close()
        if src is not None:
            src.close()


def _read_fts_counts(path: Path) -> dict[str, int]:
    """Validate the FTS/metadata SQLite database and return row counts."""
    if not path.is_file():
        raise KBTransferError(f"fts.db is missing: {path}")
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        _integrity_ok(conn, "fts.db")
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            raise KBTransferError(
                f"unsupported fts.db schema version {version} (expected {SCHEMA_VERSION})"
            )
        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        missing = sorted(_REQUIRED_FTS_TABLES - names)
        if missing:
            raise KBTransferError(f"fts.db is missing required tables: {', '.join(missing)}")
        return {
            key: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for key, table in _FTS_TABLES.items()
        }
    except sqlite3.DatabaseError as exc:
        raise KBTransferError(f"invalid fts.db {path}: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _read_sessions_count(path: Path) -> int:
    """Validate a sessions SQLite database and return its session count."""
    if not path.is_file():
        raise KBTransferError(f"sessions.db is missing: {path}")
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(path)
        _integrity_ok(conn, "sessions.db")
        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        if "sessions" not in names:
            raise KBTransferError("sessions.db is missing required table: sessions")
        return int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
    except sqlite3.DatabaseError as exc:
        raise KBTransferError(f"invalid sessions.db {path}: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


# ------------------------------------------------------------ graph / vector


def _read_graph_counts(path: Path) -> tuple[int, int]:
    """Validate ``graph.json`` and return ``(nodes, edges)``."""
    if not path.is_file():
        raise KBTransferError(f"graph.json is missing: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        graph = nx.node_link_graph(data, edges="edges", directed=True, multigraph=True)
    except Exception as exc:
        raise KBTransferError(f"invalid graph.json {path}: {exc}") from exc
    if not isinstance(graph, nx.MultiDiGraph) or not graph.is_directed():
        raise KBTransferError(f"graph.json {path} does not contain a directed multigraph")
    return int(graph.number_of_nodes()), int(graph.number_of_edges())


def _inspect_chroma(
    chroma_dir: Path,
    collection_name: str,
    *,
    expected_dim: int | None = None,
    expected_count: int | None = None,
) -> tuple[int, int | None]:
    """Open Chroma at *chroma_dir*, validate collection/count/dim, return stats."""
    if not chroma_dir.is_dir():
        raise KBTransferError(f"Chroma directory is missing: {chroma_dir}")
    if not (chroma_dir / "chroma.sqlite3").is_file():
        raise KBTransferError(f"Chroma store is missing chroma.sqlite3: {chroma_dir}")
    client: Any = None
    try:
        client = chromadb.PersistentClient(path=str(chroma_dir))
        try:
            collection = client.get_collection(name=collection_name)
        except Exception as exc:
            raise KBTransferError(
                f"Chroma collection {collection_name!r} not found in {chroma_dir}: {exc}"
            ) from exc
        count = int(collection.count())
        if expected_count is not None and count != expected_count:
            raise KBTransferError(
                f"kb_meta vector count mismatch: meta={expected_count}, chroma={count}"
            )
        detected_dim: int | None = None
        if count > 0:
            try:
                result = collection.get(limit=1, include=["embeddings"])
                embeddings = result.get("embeddings")
                if embeddings is not None and len(embeddings) > 0:
                    first = embeddings[0]
                    if hasattr(first, "tolist"):
                        first = first.tolist()
                    detected_dim = len(first)
            except Exception as exc:
                raise KBTransferError(
                    f"cannot read Chroma vector dimension from {chroma_dir}: {exc}"
                ) from exc
        if expected_dim is not None and detected_dim is not None and detected_dim != expected_dim:
            raise KBTransferError(
                f"embedding dimension mismatch: kb_meta={expected_dim}, chroma={detected_dim}"
            )
        return count, detected_dim
    except KBTransferError:
        raise
    except Exception as exc:
        raise KBTransferError(f"invalid Chroma store {chroma_dir}: {exc}") from exc
    finally:
        if client is not None:
            with suppress(Exception):
                client.close()


# ---------------------------------------------------------------- validation


def _validate_package(settings: Settings, staging: Path) -> tuple[KBMeta, list[str]]:
    """Validate an extracted package in *staging* against settings and its meta."""
    meta_path = staging / KB_META_FILENAME
    if not meta_path.is_file():
        raise KBTransferError(f"invalid KB package: missing {KB_META_FILENAME}")
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KBTransferError(f"invalid {KB_META_FILENAME}: {exc}") from exc
    if not isinstance(raw, dict):
        raise KBTransferError(f"invalid {KB_META_FILENAME}: expected a JSON object")
    if raw.get("format_version") != KB_META_FORMAT_VERSION:
        raise KBTransferError(
            f"unsupported KB export format_version {raw.get('format_version')!r} "
            f"(expected {KB_META_FORMAT_VERSION})"
        )
    try:
        meta = KBMeta.model_validate(raw)
    except ValidationError as exc:
        raise KBTransferError(f"invalid {KB_META_FILENAME}: {exc}") from exc
    if meta.schema_version != SCHEMA_VERSION:
        raise KBTransferError(
            f"unsupported KB schema_version {meta.schema_version} (expected {SCHEMA_VERSION})"
        )
    current_chroma = str(chromadb.__version__)
    if meta.chromadb_version != current_chroma:
        raise KBTransferError(
            f"ChromaDB version mismatch: package was exported with {meta.chromadb_version}, "
            f"current is {current_chroma}"
        )
    if meta.embedding_dim != settings.embedding_dim:
        raise KBTransferError(
            f"embedding dimension mismatch: package={meta.embedding_dim}, "
            f"settings={settings.embedding_dim}"
        )
    if meta.collection_name != settings.vector_collection_name:
        raise KBTransferError(
            f"vector collection mismatch: package={meta.collection_name!r}, "
            f"settings={settings.vector_collection_name!r}"
        )
    if meta.embedding_model != settings.embedding_model:
        raise KBTransferError(
            f"embedding model mismatch: package={meta.embedding_model!r}, "
            f"settings={settings.embedding_model!r}"
        )
    missing_keys = [key for key in CORE_COUNT_KEYS if key not in meta.counts]
    if missing_keys:
        raise KBTransferError(
            f"invalid {KB_META_FILENAME}: missing counts {', '.join(missing_keys)}"
        )
    if any(int(value) < 0 for value in meta.counts.values()):
        raise KBTransferError(f"invalid {KB_META_FILENAME}: negative counts")

    fts_counts = _read_fts_counts(staging / "fts.db")
    for key, actual in fts_counts.items():
        expected = int(meta.counts[key])
        if actual != expected:
            raise KBTransferError(
                f"kb_meta count mismatch for {key}: meta={expected}, fts.db={actual}"
            )
    nodes, edges = _read_graph_counts(staging / "graph.json")
    if nodes != int(meta.counts["nodes"]) or edges != int(meta.counts["edges"]):
        raise KBTransferError(
            "kb_meta graph count mismatch: "
            f"meta=({meta.counts['nodes']} nodes, {meta.counts['edges']} edges), "
            f"graph.json=({nodes} nodes, {edges} edges)"
        )
    _inspect_chroma(
        staging / "chroma",
        meta.collection_name,
        expected_dim=meta.embedding_dim,
        expected_count=int(meta.counts["vectors"]),
    )

    warnings: list[str] = []
    if meta.package_version != __version__:
        warnings.append(
            f"KB was exported with virtual-ca {meta.package_version} (current {__version__})"
        )
    if meta.llm_model != settings.llm_model:
        warnings.append(
            f"KB was exported with LLM model {meta.llm_model!r} "
            f"(current settings use {settings.llm_model!r})"
        )
    sessions_path = staging / "sessions.db"
    if meta.includes_sessions:
        sessions_count = _read_sessions_count(sessions_path)
        expected_sessions = int(meta.counts["sessions"])
        if sessions_count != expected_sessions:
            raise KBTransferError(
                "kb_meta count mismatch for sessions: "
                f"meta={expected_sessions}, sessions.db={sessions_count}"
            )
    elif sessions_path.exists():
        # Do not carry unadvertised sessions into the target.
        sessions_path.unlink()
    return meta, warnings


def _build_meta(settings: Settings, staging: Path, includes_sessions: bool) -> KBMeta:
    """Compute and validate counts while assembling an export package."""
    fts_counts = _read_fts_counts(staging / "fts.db")
    nodes, edges = _read_graph_counts(staging / "graph.json")
    vectors, detected_dim = _inspect_chroma(staging / "chroma", settings.vector_collection_name)
    if detected_dim is not None and detected_dim != settings.embedding_dim:
        raise KBTransferError(
            f"source vector dimension {detected_dim} does not match configured "
            f"EMBEDDING_DIM {settings.embedding_dim}"
        )
    session_count = 0
    if includes_sessions:
        session_count = _read_sessions_count(staging / "sessions.db")
    counts: dict[str, int] = {
        **fts_counts,
        "vectors": vectors,
        "nodes": nodes,
        "edges": edges,
        "sessions": session_count,
    }
    return KBMeta(
        format_version=KB_META_FORMAT_VERSION,
        schema_version=SCHEMA_VERSION,
        package_version=__version__,
        chromadb_version=str(chromadb.__version__),
        created_at=utcnow(),
        collection_name=settings.vector_collection_name,
        embedding_dim=settings.embedding_dim,
        embedding_model=settings.embedding_model,
        llm_model=settings.llm_model,
        includes_sessions=includes_sessions,
        counts=counts,
    )


# ------------------------------------------------------------------- export


def _directory_size(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _write_zip(source_dir: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(destination.parent), prefix=f".{destination.name}.", suffix=".tmp"
    )
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(source_dir.rglob("*")):
                if path.is_file():
                    archive.write(path, arcname=path.relative_to(source_dir).as_posix())
        if destination.exists():
            raise KBTransferError(f"export destination already exists: {destination}")
        os.replace(tmp_name, destination)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def export_kb(
    settings: Settings,
    destination: Path | str,
    *,
    include_sessions: bool = False,
) -> KBExportReport:
    """Export the local KB (or a ``.zip`` archive) without modifying the source."""
    source = Path(settings.local_kb_dir)
    dest = Path(destination)
    warnings: list[str] = []

    if not source.is_dir():
        raise KBTransferError(f"local KB directory not found: {source}")
    required = [source / "fts.db", source / "graph.json", source / "chroma"]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise KBTransferError(f"local KB at {source} is incomplete; missing: {', '.join(missing)}")
    source_resolved = source.resolve()
    dest_resolved = dest.resolve()
    if dest_resolved == source_resolved or source_resolved in dest_resolved.parents:
        raise KBTransferError(
            f"export destination {dest} must be outside the local KB directory {source}"
        )
    if dest.exists() and not (dest.is_dir() and not any(dest.iterdir())):
        raise KBTransferError(f"export destination already exists and is not empty: {dest}")
    dest_parent = dest_resolved.parent
    dest_parent.mkdir(parents=True, exist_ok=True)
    archive_format: Literal["directory", "zip"] = (
        "zip" if dest.suffix.lower() == ".zip" else "directory"
    )
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=f".{dest.name}.export-", suffix=".tmp", dir=str(dest_parent))
    )
    chroma_wal = source / "chroma" / "chroma.sqlite3-wal"
    if chroma_wal.is_file() and chroma_wal.stat().st_size > 0:
        warnings.append(
            "source Chroma store has a non-empty WAL file; close any process using "
            "the KB before exporting for a consistent snapshot"
        )
    try:
        assert staging is not None
        _sqlite_backup(source / "fts.db", staging / "fts.db")
        shutil.copy2(source / "graph.json", staging / "graph.json")
        try:
            shutil.copytree(source / "chroma", staging / "chroma")
        except OSError as exc:
            raise KBTransferError(
                f"cannot copy Chroma store from {source / 'chroma'}: {exc}; "
                "close any process/storage using this KB before exporting"
            ) from exc

        sessions_included = False
        if include_sessions:
            session_source = Path(settings.session_db_path)
            if session_source.is_file():
                _sqlite_backup(session_source, staging / "sessions.db")
                sessions_included = True
            else:
                warnings.append(
                    f"sessions database not found at {session_source}; exported without sessions"
                )

        meta = _build_meta(settings, staging, sessions_included)
        meta_path = staging / KB_META_FILENAME
        meta_path.write_text(
            json.dumps(meta.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        size_bytes = _directory_size(staging)

        if archive_format == "zip":
            if dest.exists():
                raise KBTransferError(f"export destination already exists: {dest}")
            _write_zip(staging, dest)
            size_bytes = dest.stat().st_size
        else:
            if dest.exists():
                if any(dest.iterdir()):
                    raise KBTransferError(
                        f"export destination already exists and is not empty: {dest}"
                    )
                dest.rmdir()
            os.replace(staging, dest)
            staging = None
        return KBExportReport(
            source=str(source),
            destination=str(dest),
            format=archive_format,
            includes_sessions=sessions_included,
            meta=meta,
            size_bytes=size_bytes,
            warnings=warnings,
        )
    except KBTransferError:
        raise
    except OSError as exc:
        raise KBTransferError(f"export to {dest} failed: {exc}") from exc
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


# ------------------------------------------------------------------- import


def _stage_directory_import(src: Path, staging: Path) -> None:
    """Copy only the known KB package entries from *src* into *staging*.

    Copying specific entries avoids recursing when the source directory is an
    ancestor of the target/staging paths and keeps unrelated files out of the KB.
    SQLite databases are snapshotted (safe even if a WAL file is present).
    """
    meta_src = src / KB_META_FILENAME
    if meta_src.is_file():
        shutil.copy2(meta_src, staging / KB_META_FILENAME)
    elif meta_src.exists():
        raise KBTransferError(f"invalid {KB_META_FILENAME} in {src}: not a regular file")
    fts_src = src / "fts.db"
    if fts_src.is_file():
        _sqlite_backup(fts_src, staging / "fts.db")
    graph_src = src / "graph.json"
    if graph_src.is_file():
        shutil.copy2(graph_src, staging / "graph.json")
    chroma_src = src / "chroma"
    if chroma_src.is_dir():
        try:
            shutil.copytree(chroma_src, staging / "chroma")
        except OSError as exc:
            raise KBTransferError(f"cannot read Chroma store from {chroma_src}: {exc}") from exc
    sessions_src = src / "sessions.db"
    if sessions_src.is_file():
        _sqlite_backup(sessions_src, staging / "sessions.db")


def _extract_zip_safely(archive_path: Path, destination: Path) -> None:
    """Extract a zip package to *destination*, rejecting traversal/symlinks."""
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            for info in infos:
                name = info.filename
                if not name or "\\" in name:
                    raise KBTransferError(f"unsafe zip entry path: {name!r}")
                posix = PurePosixPath(name)
                win = PureWindowsPath(name)
                if (
                    not posix.parts
                    or posix.is_absolute()
                    or win.is_absolute()
                    or win.drive
                    or any(part == ".." for part in posix.parts)
                ):
                    raise KBTransferError(f"unsafe zip entry path: {name!r}")
                if posix.parts[0] not in _ALLOWED_PACKAGE_ENTRIES:
                    raise KBTransferError(f"unexpected KB package entry: {name!r}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise KBTransferError(f"unsafe zip symlink entry: {name!r}")
            root = destination.resolve()
            for info in infos:
                relative = Path(*PurePosixPath(info.filename).parts)
                target_path = (destination / relative).resolve()
                if target_path != root and root not in target_path.parents:
                    raise KBTransferError(f"unsafe zip entry path: {info.filename!r}")
                if info.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                    continue
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target_path.open("wb") as output:
                    shutil.copyfileobj(source, output)
    except zipfile.BadZipFile as exc:
        raise KBTransferError(f"invalid zip archive {archive_path}: {exc}") from exc
    except OSError as exc:
        raise KBTransferError(f"cannot extract zip archive {archive_path}: {exc}") from exc


def _target_requires_force(target: Path, settings: Settings) -> bool:
    """Return True when *target* holds learned content, extra files or anomalies."""
    if not target.exists():
        return False
    if not target.is_dir():
        raise KBTransferError(f"target KB path exists and is not a directory: {target}")
    entries = list(target.iterdir())
    if not entries:
        return False
    if any(entry.name not in _EMPTY_KB_ENTRIES for entry in entries):
        return True
    fts_path = target / "fts.db"
    if fts_path.exists():
        try:
            counts = _read_fts_counts(fts_path)
        except KBTransferError:
            return True
        if any(counts.values()):
            return True
    graph_path = target / "graph.json"
    if graph_path.exists():
        try:
            nodes, edges = _read_graph_counts(graph_path)
        except KBTransferError:
            return True
        if nodes or edges:
            return True
    chroma_path = target / "chroma"
    if chroma_path.exists():
        try:
            vectors, _ = _inspect_chroma(chroma_path, settings.vector_collection_name)
        except KBTransferError:
            return True
        if vectors:
            return True
    sessions_path = target / "sessions.db"
    if sessions_path.exists():
        try:
            if _read_sessions_count(sessions_path):
                return True
        except KBTransferError:
            return True
    return False


def _session_files(path: Path) -> list[Path]:
    return [
        path,
        Path(f"{path}-wal"),
        Path(f"{path}-shm"),
        Path(f"{path}-journal"),
    ]


def _backup_session_files(path: Path) -> Path | None:
    existing = [candidate for candidate in _session_files(path) if candidate.exists()]
    if not existing:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = Path(tempfile.mkdtemp(prefix=f".{path.name}.backup-", dir=str(path.parent)))
    moved: list[Path] = []
    try:
        for candidate in existing:
            os.replace(candidate, backup_dir / candidate.name)
            moved.append(candidate)
    except OSError:
        for original in moved:
            saved = backup_dir / original.name
            if saved.exists():
                with suppress(OSError):
                    os.replace(saved, original)
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    return backup_dir


def _restore_session_files(backup_dir: Path, path: Path) -> None:
    for candidate in _session_files(path):
        if candidate.exists():
            candidate.unlink()
    for saved in backup_dir.iterdir():
        os.replace(saved, path.parent / saved.name)
    shutil.rmtree(backup_dir, ignore_errors=True)


def import_kb(
    settings: Settings,
    source: Path | str,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> KBImportReport:
    """Validate and atomically import a KB package into ``LOCAL_KB_DIR``."""
    src = Path(source)
    if not src.exists():
        raise KBTransferError(f"import source does not exist: {src}")
    if src.is_dir():
        fmt: Literal["directory", "zip"] = "directory"
    elif src.is_file() and zipfile.is_zipfile(src):
        fmt = "zip"
    else:
        raise KBTransferError(f"import source is not a directory or .zip archive: {src}")

    target = Path(settings.local_kb_dir).resolve()
    if target.exists() and not target.is_dir():
        raise KBTransferError(f"target KB path exists and is not a directory: {target}")
    session_target = Path(settings.session_db_path).resolve()
    if session_target == target:
        raise KBTransferError("STM_DB_PATH must not equal LOCAL_KB_DIR")
    session_inside_target = session_target.is_relative_to(target)

    target.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(
        tempfile.mkdtemp(prefix=f".{target.name}.import-", suffix=".tmp", dir=str(target.parent))
    )
    staged_external_sessions: Path | None = None
    try:
        assert staging is not None
        if fmt == "directory":
            _stage_directory_import(src, staging)
        else:
            _extract_zip_safely(src, staging)

        meta, warnings = _validate_package(settings, staging)
        requires_force = _target_requires_force(target, settings)
        if requires_force and not force and not dry_run:
            raise KBTransferError(
                f"target KB directory {target} is not empty; use --force (force=True) to replace it"
            )
        if dry_run:
            return KBImportReport(
                source=str(src),
                target=str(target),
                format=fmt,
                dry_run=True,
                imported=False,
                replaced_existing=False,
                requires_force=requires_force,
                includes_sessions=meta.includes_sessions,
                meta=meta,
                counts=dict(meta.counts),
                warnings=warnings,
            )

        if meta.includes_sessions:
            packaged_sessions = staging / "sessions.db"
            if session_inside_target:
                relative = session_target.relative_to(target)
                inside_destination = staging / relative
                if inside_destination.resolve() != packaged_sessions.resolve():
                    inside_destination.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(packaged_sessions, inside_destination)
            else:
                session_target.parent.mkdir(parents=True, exist_ok=True)
                staged_external_sessions = session_target.parent / (
                    f".{session_target.name}.import-{uuid.uuid4().hex}.tmp"
                )
                os.replace(packaged_sessions, staged_external_sessions)

        target_existed = target.exists()
        kb_backup: Path | None = None
        session_backup: Path | None = None
        swapped = False
        try:
            if target_existed:
                kb_backup = target.parent / (f".{target.name}.backup-{uuid.uuid4().hex}")
                os.replace(target, kb_backup)
            os.replace(staging, target)
            staging = None
            swapped = True
            if (
                not session_inside_target
                and meta.includes_sessions
                and staged_external_sessions is not None
            ):
                session_backup = _backup_session_files(session_target)
                os.replace(staged_external_sessions, session_target)
                staged_external_sessions = None
        except BaseException as exc:
            if session_backup is not None and session_backup.exists():
                with suppress(OSError):
                    _restore_session_files(session_backup, session_target)
                session_backup = None
            if swapped:
                with suppress(OSError):
                    if target.exists():
                        failed = target.parent / (f".{target.name}.failed-{uuid.uuid4().hex}")
                        os.replace(target, failed)
                        shutil.rmtree(failed, ignore_errors=True)
                if kb_backup is not None and kb_backup.exists():
                    with suppress(OSError):
                        os.replace(kb_backup, target)
            elif kb_backup is not None and kb_backup.exists():
                # Target was moved aside but the swap did not complete.
                with suppress(OSError):
                    os.replace(kb_backup, target)
            if staged_external_sessions is not None and staged_external_sessions.exists():
                with suppress(OSError):
                    staged_external_sessions.unlink()
                staged_external_sessions = None
            if isinstance(exc, KBTransferError):
                raise
            if isinstance(exc, OSError):
                raise KBTransferError(
                    f"cannot replace target KB {target}: {exc}; close any process "
                    "using the KB before importing"
                ) from exc
            raise
        else:
            if kb_backup is not None:
                try:
                    shutil.rmtree(kb_backup)
                except OSError as exc:
                    warnings.append(f"could not remove old KB backup {kb_backup}: {exc}")
            if session_backup is not None:
                shutil.rmtree(session_backup, ignore_errors=True)
        return KBImportReport(
            source=str(src),
            target=str(target),
            format=fmt,
            dry_run=False,
            imported=True,
            replaced_existing=target_existed,
            requires_force=requires_force,
            includes_sessions=meta.includes_sessions,
            meta=meta,
            counts=dict(meta.counts),
            warnings=warnings,
        )
    except KBTransferError:
        raise
    except OSError as exc:
        raise KBTransferError(f"import from {src} failed: {exc}") from exc
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if staged_external_sessions is not None and staged_external_sessions.exists():
            with suppress(OSError):
                staged_external_sessions.unlink()
