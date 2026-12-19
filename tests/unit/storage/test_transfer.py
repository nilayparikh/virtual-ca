"""Round-trip, validation and error-path tests for KB export/import."""

from __future__ import annotations

import json
import shutil
import sqlite3
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import chromadb
import pytest

from tests.unit.learning.helpers import make_embeddings, make_llm
from tests.unit.learning.test_enrichment import build_enrichment_doc, default_handler
from tests.unit.transfer_helpers import (
    DIM,
    learn_enrichment_kb,
    make_kb_settings,
    query_snapshot,
    update_meta,
)
from virtual_ca import __version__
from virtual_ca.config import Settings
from virtual_ca.learning.agent import LearningAgent
from virtual_ca.models import Chunk, GraphNode, SessionState
from virtual_ca.storage.factory import create_storage
from virtual_ca.storage.local import transfer as transfer_module
from virtual_ca.storage.local.sessions import SQLiteSessionStore
from virtual_ca.storage.local.transfer import (
    KB_META_FILENAME,
    KBTransferError,
    export_kb,
    import_kb,
)

CHUNK_UID = "ITA_2025:SEC:15"


def make_simple_chunk(uid: str = CHUNK_UID) -> Chunk:
    return Chunk(
        uid=uid,
        doc_id="doc-transfer",
        statute_code="ITA_2025",
        entity_type="section",
        section_number="15",
        title="Deductions",
        markdown_content="Section 15 allows a deduction claimed in the prescribed form.",
        page_range=(86, 86),
    )


def build_sync_package(
    base: Path,
    *,
    session_ids: Sequence[str] = (),
    sessions_path: Path | None = None,
) -> tuple[Path, Settings]:
    settings = make_kb_settings(base / "src_kb", sessions_path=sessions_path)
    storage = create_storage(settings)
    try:
        chunk = make_simple_chunk()
        storage.fts.index_chunks([chunk])
        vector = [0.0] * DIM
        vector[0] = 1.0
        storage.vector.upsert([chunk], [vector])
        storage.graph.upsert_node(
            GraphNode(uid=CHUNK_UID, label="Section", properties={"title": "Deductions"})
        )
        storage.graph.flush()
        for session_id in session_ids:
            storage.sessions.save(
                SessionState(session_id=session_id, rolling_summary=f"summary-{session_id}")
            )
    finally:
        storage.close()
    package = base / "pkg"
    export_kb(settings, package, include_sessions=bool(session_ids))
    return package, settings


def copy_pkg(template: Path, tmp_path: Path, name: str = "pkg") -> Path:
    destination = tmp_path / name
    shutil.copytree(template, destination)
    return destination


def rewrite_meta(package: Path, mutate: Any) -> None:
    meta_path = package / KB_META_FILENAME
    data = json.loads(meta_path.read_text(encoding="utf-8"))
    mutate(data)
    meta_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------- round trips


async def test_directory_roundtrip_preserves_kb_and_cache(tmp_path: Path) -> None:
    src_settings, source_report = await learn_enrichment_kb(
        tmp_path / "src_kb", session_ids=("sess-default",)
    )
    assert source_report.counts["chunks"] > 0
    assert source_report.counts["embeddings"] == source_report.counts["chunks"]
    assert source_report.counts["llm_cache_hits"] == 0

    source_blocks, source_stats = await query_snapshot(src_settings)
    assert source_blocks
    assert source_stats["vectors"] == source_stats["chunks"]

    package = tmp_path / "exported-kb"
    exported = export_kb(src_settings, package)

    assert exported.format == "directory"
    assert exported.includes_sessions is False
    assert exported.meta.format_version == 1
    assert exported.meta.schema_version == 1
    assert exported.meta.package_version == __version__
    assert exported.meta.chromadb_version == str(chromadb.__version__)
    assert exported.meta.embedding_dim == DIM
    assert exported.meta.collection_name == "stat_chunks"
    assert exported.meta.embedding_model == src_settings.embedding_model
    assert exported.meta.llm_model == src_settings.llm_model
    assert exported.meta.counts["documents"] == 1
    assert exported.meta.counts["vectors"] == source_stats["vectors"]
    assert exported.meta.counts["nodes"] == source_stats["nodes"]
    assert exported.meta.counts["edges"] == source_stats["edges"]
    assert exported.meta.counts["llm_cache"] > 0
    assert exported.meta.counts["sessions"] == 0
    assert exported.size_bytes > 0
    assert exported.warnings == []

    assert (package / KB_META_FILENAME).is_file()
    assert (package / "fts.db").is_file()
    assert (package / "graph.json").is_file()
    assert (package / "chroma" / "chroma.sqlite3").is_file()
    assert not (package / "sessions.db").exists()
    stored_meta = json.loads((package / KB_META_FILENAME).read_text(encoding="utf-8"))
    assert stored_meta["counts"]["chunks"] == source_stats["chunks"]

    dst_settings = make_kb_settings(tmp_path / "dst_kb")
    imported = import_kb(dst_settings, package)
    assert imported.imported is True
    assert imported.dry_run is False
    assert imported.requires_force is False
    assert imported.replaced_existing is False
    assert imported.includes_sessions is False
    assert imported.counts == exported.meta.counts
    assert imported.meta == exported.meta
    assert imported.warnings == []

    target_blocks, target_stats = await query_snapshot(dst_settings)
    assert target_stats == source_stats
    assert target_blocks == source_blocks

    # Sessions were excluded by default; opening the target starts empty sessions.
    storage = create_storage(dst_settings)
    try:
        assert storage.sessions.load("sess-default") is None
    finally:
        storage.close()

    # Unchanged bundle skips (0 LLM calls, no embeddings), forced re-learn serves
    # every LLM response from the imported cache (0 new calls).
    storage = create_storage(dst_settings)
    try:
        skip_calls: list[dict[str, Any]] = []
        skip_embeds: list[list[str]] = []
        skip_agent = LearningAgent(
            storage,
            settings=dst_settings,
            llm=make_llm(dst_settings, default_handler, cache=storage.llm_cache, calls=skip_calls),
            embeddings=make_embeddings(dst_settings, calls=skip_embeds),
        )
        unchanged = await skip_agent.learn_document(
            build_enrichment_doc(), run_id="run-after-import", mode="auto"
        )
        assert unchanged.status == "unchanged"
        assert unchanged.run_id == "run-transfer"
        assert skip_calls == []
        assert skip_embeds == []
        assert storage.ledger.get_run("run-after-import") is None

        forced_calls: list[dict[str, Any]] = []
        forced_agent = LearningAgent(
            storage,
            settings=dst_settings,
            llm=make_llm(
                dst_settings, default_handler, cache=storage.llm_cache, calls=forced_calls
            ),
            embeddings=make_embeddings(dst_settings),
        )
        forced = await forced_agent.learn_document(
            build_enrichment_doc(), run_id="run-forced", mode="auto", force=True
        )
        assert forced.status == "completed"
        assert forced.llm_calls == 0
        assert forced.llm_cache_hits == 5
        assert forced.budget_used == 0
        assert forced_calls == []
        assert storage.fts.count() == source_stats["chunks"]
        assert storage.vector.count() == source_stats["vectors"]
    finally:
        storage.close()


async def test_zip_roundtrip_with_sessions(tmp_path: Path) -> None:
    src_settings, _ = await learn_enrichment_kb(
        tmp_path / "src_kb", session_ids=("sess-a", "sess-b")
    )
    archive = tmp_path / "kb-export.zip"
    exported = export_kb(src_settings, archive, include_sessions=True)

    assert exported.format == "zip"
    assert exported.includes_sessions is True
    assert exported.meta.includes_sessions is True
    assert exported.meta.counts["sessions"] == 2
    assert archive.is_file()
    assert exported.size_bytes == archive.stat().st_size
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
    assert KB_META_FILENAME in names
    assert "sessions.db" in names
    assert "fts.db" in names
    assert "graph.json" in names
    assert any(name.startswith("chroma/") for name in names)

    dst_settings = make_kb_settings(tmp_path / "dst_kb")
    imported = import_kb(dst_settings, archive)
    assert imported.imported is True
    assert imported.format == "zip"
    assert imported.includes_sessions is True
    assert imported.meta.counts["sessions"] == 2

    storage = create_storage(dst_settings)
    try:
        session_a = storage.sessions.load("sess-a")
        session_b = storage.sessions.load("sess-b")
        assert session_a is not None
        assert session_a.rolling_summary == "summary-sess-a"
        assert session_b is not None
        assert session_b.rolling_summary == "summary-sess-b"
    finally:
        storage.close()

    # Without include_sessions, the zip omits sessions.db entirely.
    archive_plain = tmp_path / "kb-plain.zip"
    exported_plain = export_kb(src_settings, archive_plain)
    assert exported_plain.includes_sessions is False
    assert exported_plain.meta.counts["sessions"] == 0
    with zipfile.ZipFile(archive_plain) as zf:
        assert "sessions.db" not in set(zf.namelist())


# -------------------------------------------------------- import target rules


def test_import_force_dry_run_and_empty_target(tmp_path: Path) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    package = copy_pkg(template, tmp_path)

    # Fresh target directory that does not exist yet: no --force needed.
    dst_settings = make_kb_settings(tmp_path / "fresh_kb")
    imported = import_kb(dst_settings, package)
    assert imported.imported is True
    assert imported.requires_force is False
    assert imported.replaced_existing is False

    # A freshly initialised empty KB can be replaced without --force.
    empty_settings = make_kb_settings(tmp_path / "empty_kb")
    empty_storage = create_storage(empty_settings)
    empty_storage.close()
    empty_import = import_kb(empty_settings, package)
    assert empty_import.imported is True
    assert empty_import.requires_force is False
    assert empty_import.replaced_existing is True
    storage = create_storage(empty_settings)
    try:
        assert storage.vector.count() == 1
        assert storage.fts.count() == 1
    finally:
        storage.close()

    # Non-empty target: dry-run validates and reports requires_force without mutation.
    target = tmp_path / "occupied_kb"
    target.mkdir()
    marker = target / "notes.txt"
    marker.write_text("keep me", encoding="utf-8")
    occupied_settings = make_kb_settings(target)
    with pytest.raises(KBTransferError, match="force"):
        import_kb(occupied_settings, package)
    assert marker.read_text(encoding="utf-8") == "keep me"

    preview = import_kb(occupied_settings, package, dry_run=True)
    assert preview.dry_run is True
    assert preview.imported is False
    assert preview.requires_force is True
    assert preview.replaced_existing is False
    assert marker.read_text(encoding="utf-8") == "keep me"

    # --force atomically replaces the whole target directory.
    replaced = import_kb(occupied_settings, package, force=True)
    assert replaced.imported is True
    assert replaced.requires_force is True
    assert replaced.replaced_existing is True
    assert not marker.exists()
    storage = create_storage(occupied_settings)
    try:
        assert storage.fts.count() == 1
        assert storage.vector.count() == 1
        assert storage.graph.stats()["nodes"] == 1
    finally:
        storage.close()


def test_dry_run_on_fresh_target_does_not_create_target(tmp_path: Path) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    package = copy_pkg(template, tmp_path)
    dst_settings = make_kb_settings(tmp_path / "dry_kb")
    report = import_kb(dst_settings, package, dry_run=True)
    assert report.dry_run is True
    assert report.imported is False
    assert report.requires_force is False
    assert not dst_settings.local_kb_dir.exists()


def test_import_existing_target_with_learned_content_requires_force(tmp_path: Path) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    package = copy_pkg(template, tmp_path)
    dst_settings = make_kb_settings(tmp_path / "content_kb")
    storage = create_storage(dst_settings)
    try:
        storage.graph.upsert_node(GraphNode(uid="ITA_2025:SEC:99", label="Section"))
        storage.graph.flush()
    finally:
        storage.close()
    with pytest.raises(KBTransferError, match="force"):
        import_kb(dst_settings, package)
    report = import_kb(dst_settings, package, dry_run=True)
    assert report.requires_force is True


# ------------------------------------------------------------- session handling


async def test_import_sessions_external_and_nested_paths(tmp_path: Path) -> None:
    external_src = tmp_path / "external" / "src_sessions.db"
    src_settings, _ = await learn_enrichment_kb(
        tmp_path / "src_kb",
        session_ids=("sess-ext",),
        sessions_path=external_src,
    )
    assert external_src.is_file()
    with_sessions_pkg = tmp_path / "with-sessions.zip"
    export_kb(src_settings, with_sessions_pkg, include_sessions=True)
    without_sessions_pkg = tmp_path / "without-sessions"
    export_kb(src_settings, without_sessions_pkg)

    # External target session path: imported sessions replace the old database.
    external_dst = tmp_path / "external" / "dst_sessions.db"
    old_store = SQLiteSessionStore(external_dst)
    old_store.save(SessionState(session_id="old-session", rolling_summary="old"))
    old_store.close()
    dst_settings = make_kb_settings(tmp_path / "dst_external_kb", sessions_path=external_dst)
    imported = import_kb(dst_settings, with_sessions_pkg)
    assert imported.imported is True
    assert imported.includes_sessions is True
    store = SQLiteSessionStore(external_dst)
    try:
        imported_session = store.load("sess-ext")
        assert imported_session is not None
        assert imported_session.rolling_summary == "summary-sess-ext"
        assert store.load("old-session") is None
    finally:
        store.close()
    assert not list((tmp_path / "external").glob("*.import-*"))
    assert not list((tmp_path / "external").glob(".dst_sessions.db.backup-*"))

    # Package without sessions leaves an external target session store untouched.
    external_dst2 = tmp_path / "external" / "dst_sessions2.db"
    keep_store = SQLiteSessionStore(external_dst2)
    keep_store.save(SessionState(session_id="keep-session", rolling_summary="keep"))
    keep_store.close()
    dst_settings2 = make_kb_settings(tmp_path / "dst_external_kb2", sessions_path=external_dst2)
    imported2 = import_kb(dst_settings2, without_sessions_pkg)
    assert imported2.includes_sessions is False
    keep = SQLiteSessionStore(external_dst2)
    try:
        kept = keep.load("keep-session")
        assert kept is not None
        assert kept.rolling_summary == "keep"
    finally:
        keep.close()

    # Nested session path inside the target KB directory is relocated correctly.
    nested_settings = make_kb_settings(
        tmp_path / "nested_kb", sessions_path=tmp_path / "nested_kb" / "state" / "sessions.db"
    )
    imported_nested = import_kb(nested_settings, with_sessions_pkg)
    assert imported_nested.imported is True
    assert (tmp_path / "nested_kb" / "state" / "sessions.db").is_file()
    nested_storage = create_storage(nested_settings)
    try:
        nested_session = nested_storage.sessions.load("sess-ext")
        assert nested_session is not None
        assert nested_session.rolling_summary == "summary-sess-ext"
    finally:
        nested_storage.close()


# ------------------------------------------------------------------- export errors


def test_export_error_paths(tmp_path: Path) -> None:
    missing_settings = make_kb_settings(tmp_path / "missing_kb")
    with pytest.raises(KBTransferError, match="not found"):
        export_kb(missing_settings, tmp_path / "out")

    settings = make_kb_settings(tmp_path / "src_kb")
    storage = create_storage(settings)
    storage.close()
    # Incomplete KB (no graph.json) is rejected.
    with pytest.raises(KBTransferError, match="incomplete"):
        export_kb(settings, tmp_path / "out")

    _package, source_settings = build_sync_package(tmp_path / "built")

    # Destination inside the KB directory is rejected.
    with pytest.raises(KBTransferError, match="outside"):
        export_kb(source_settings, source_settings.local_kb_dir / "nested")

    # Existing non-empty directory is rejected.
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(KBTransferError, match="not empty"):
        export_kb(source_settings, occupied)

    # Existing zip file is rejected.
    existing_zip = tmp_path / "existing.zip"
    existing_zip.write_bytes(b"zip")
    with pytest.raises(KBTransferError, match="not empty"):
        export_kb(source_settings, existing_zip)

    # An existing empty directory is replaced.
    empty_dest = tmp_path / "empty-dest"
    empty_dest.mkdir()
    report = export_kb(source_settings, empty_dest)
    assert report.format == "directory"
    assert (empty_dest / KB_META_FILENAME).is_file()
    assert (empty_dest / "chroma").is_dir()


def test_export_missing_sessions_warns_and_failed_zip_export_cleans_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_kb_settings(tmp_path / "src_kb", sessions_path=tmp_path / "removed_sessions.db")
    storage = create_storage(settings)
    try:
        chunk = make_simple_chunk()
        storage.fts.index_chunks([chunk])
        storage.vector.upsert([chunk], [[1.0] + [0.0] * (DIM - 1)])
        storage.graph.upsert_node(GraphNode(uid=CHUNK_UID, label="Section"))
        storage.graph.flush()
    finally:
        storage.close()
    # Remove the sessions DB created by create_storage to simulate an export with
    # sessions requested on a KB that has never persisted sessions.
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{settings.session_db_path}{suffix}").unlink(missing_ok=True)

    exported = export_kb(settings, tmp_path / "pkg.zip", include_sessions=True)
    assert exported.includes_sessions is False
    assert exported.meta.counts["sessions"] == 0
    assert any("sessions database not found" in warning for warning in exported.warnings)

    with zipfile.ZipFile(tmp_path / "pkg.zip") as zf:
        assert "sessions.db" not in set(zf.namelist())
        assert KB_META_FILENAME in set(zf.namelist())

    dest = tmp_path / "race.zip"

    def failing_write_zip(source_dir: Path, destination: Path) -> None:
        del source_dir, destination
        raise KBTransferError("simulated write failure")

    monkeypatch.setattr(transfer_module, "_write_zip", failing_write_zip)
    with pytest.raises(KBTransferError, match="simulated write failure"):
        export_kb(settings, dest)
    assert not dest.exists()
    assert not list(tmp_path.glob(".race.zip.*.tmp"))


# -------------------------------------------------------------- validation errors


@pytest.fixture
def valid_package(tmp_path: Path) -> Path:
    package, _ = build_sync_package(tmp_path / "template")
    return package


def test_import_rejects_missing_or_invalid_source(tmp_path: Path, valid_package: Path) -> None:
    settings = make_kb_settings(tmp_path / "kb")
    with pytest.raises(KBTransferError, match="does not exist"):
        import_kb(settings, tmp_path / "nope")
    plain = tmp_path / "plain.txt"
    plain.write_text("not a package", encoding="utf-8")
    with pytest.raises(KBTransferError, match=r"not a directory or .zip"):
        import_kb(settings, plain)

    empty_pkg = tmp_path / "empty_pkg"
    empty_pkg.mkdir()
    with pytest.raises(KBTransferError, match=r"missing kb_meta.json"):
        import_kb(settings, empty_pkg)

    bad_json = copy_pkg(valid_package, tmp_path, "bad_json")
    (bad_json / KB_META_FILENAME).write_text("{not json", encoding="utf-8")
    with pytest.raises(KBTransferError, match=r"invalid kb_meta.json"):
        import_kb(settings, bad_json)


def test_import_rejects_meta_version_dim_and_collection_mismatches(
    tmp_path: Path, valid_package: Path
) -> None:
    settings = make_kb_settings(tmp_path / "kb")

    future_format = copy_pkg(valid_package, tmp_path, "future_format")
    update_meta(future_format, format_version=2)
    with pytest.raises(KBTransferError, match="format_version"):
        import_kb(settings, future_format)

    future_schema = copy_pkg(valid_package, tmp_path, "future_schema")
    update_meta(future_schema, schema_version=99)
    with pytest.raises(KBTransferError, match="schema_version"):
        import_kb(settings, future_schema)

    wrong_chroma = copy_pkg(valid_package, tmp_path, "wrong_chroma")
    update_meta(wrong_chroma, chromadb_version="0.0.0")
    with pytest.raises(KBTransferError, match="ChromaDB version mismatch"):
        import_kb(settings, wrong_chroma)

    bad_shape = copy_pkg(valid_package, tmp_path, "bad_shape")
    update_meta(bad_shape, format_version="not-an-int")
    with pytest.raises(KBTransferError, match="format_version"):
        import_kb(settings, bad_shape)

    malformed = copy_pkg(valid_package, tmp_path, "malformed")
    update_meta(malformed, embedding_model="")
    with pytest.raises(KBTransferError, match=r"invalid kb_meta.json"):
        import_kb(settings, malformed)

    dim_settings = make_kb_settings(tmp_path / "kb_dim", embedding_dim=DIM * 2)
    with pytest.raises(KBTransferError, match="embedding dimension mismatch"):
        import_kb(dim_settings, valid_package)

    collection_settings = make_kb_settings(
        tmp_path / "kb_collection", vector_collection_name="other_chunks"
    )
    with pytest.raises(KBTransferError, match="vector collection mismatch"):
        import_kb(collection_settings, valid_package)

    missing_count = copy_pkg(valid_package, tmp_path, "missing_count")
    rewrite_meta(missing_count, lambda meta: meta["counts"].pop("chunks"))
    with pytest.raises(KBTransferError, match="missing counts"):
        import_kb(settings, missing_count)

    negative_count = copy_pkg(valid_package, tmp_path, "negative_count")
    rewrite_meta(negative_count, lambda meta: meta["counts"].update({"chunks": -1}))
    with pytest.raises(KBTransferError, match="negative counts"):
        import_kb(settings, negative_count)


def test_import_rejects_corrupt_counts_and_components(tmp_path: Path, valid_package: Path) -> None:
    settings = make_kb_settings(tmp_path / "kb")

    fts_count = copy_pkg(valid_package, tmp_path, "fts_count")
    rewrite_meta(fts_count, lambda meta: meta["counts"].update({"chunks": 99}))
    with pytest.raises(KBTransferError, match="kb_meta count mismatch for chunks"):
        import_kb(settings, fts_count)

    graph_count = copy_pkg(valid_package, tmp_path, "graph_count")
    rewrite_meta(graph_count, lambda meta: meta["counts"].update({"nodes": 99}))
    with pytest.raises(KBTransferError, match="graph count mismatch"):
        import_kb(settings, graph_count)

    vector_count = copy_pkg(valid_package, tmp_path, "vector_count")
    rewrite_meta(vector_count, lambda meta: meta["counts"].update({"vectors": 99}))
    with pytest.raises(KBTransferError, match="vector count mismatch"):
        import_kb(settings, vector_count)

    corrupt_graph = copy_pkg(valid_package, tmp_path, "corrupt_graph")
    (corrupt_graph / "graph.json").write_text("not json", encoding="utf-8")
    with pytest.raises(KBTransferError, match=r"invalid graph.json"):
        import_kb(settings, corrupt_graph)

    missing_chroma = copy_pkg(valid_package, tmp_path, "missing_chroma")
    shutil.rmtree(missing_chroma / "chroma")
    with pytest.raises(KBTransferError, match="Chroma directory is missing"):
        import_kb(settings, missing_chroma)

    # Chroma vectors are dimension 8; a package claiming dim 16 fails the Chroma check.
    chroma_dim_settings = make_kb_settings(tmp_path / "kb_chroma_dim", embedding_dim=DIM * 2)
    chroma_dim = copy_pkg(valid_package, tmp_path, "chroma_dim")
    update_meta(chroma_dim, embedding_dim=DIM * 2)
    with pytest.raises(KBTransferError, match="embedding dimension mismatch"):
        import_kb(chroma_dim_settings, chroma_dim)

    # Corrupt SQLite fts.db in a directory source fails during staging snapshot.
    corrupt_fts_dir = copy_pkg(valid_package, tmp_path, "corrupt_fts_dir")
    (corrupt_fts_dir / "fts.db").write_bytes(b"not a sqlite database")
    with pytest.raises(KBTransferError, match="cannot snapshot SQLite"):
        import_kb(settings, corrupt_fts_dir)

    # Corrupt fts.db inside a zip is caught by integrity/schema validation.
    corrupt_zip = tmp_path / "corrupt-fts.zip"
    with zipfile.ZipFile(corrupt_zip, "w") as zf:
        for path in sorted(valid_package.rglob("*")):
            if path.is_file():
                arcname = path.relative_to(valid_package).as_posix()
                if arcname == "fts.db":
                    zf.writestr(arcname, "not a sqlite database")
                else:
                    zf.write(path, arcname=arcname)
    with pytest.raises(KBTransferError, match=r"invalid fts.db|SQLite|database"):
        import_kb(settings, corrupt_zip)

    # Missing required fts schema table (valid SQLite but wrong schema).
    blank_db = tmp_path / "blank.db"
    conn = sqlite3.connect(str(blank_db))
    conn.execute("CREATE TABLE unrelated (x INTEGER)")
    conn.commit()
    conn.close()
    wrong_schema = copy_pkg(valid_package, tmp_path, "wrong_schema")
    shutil.copy2(blank_db, wrong_schema / "fts.db")
    with pytest.raises(KBTransferError, match="schema version"):
        import_kb(settings, wrong_schema)


def test_import_warns_on_version_and_model_differences(tmp_path: Path, valid_package: Path) -> None:
    settings = make_kb_settings(tmp_path / "kb")

    # Embedding model defines the vector space: a mismatch is rejected, not warned.
    wrong_embed = copy_pkg(valid_package, tmp_path, "wrong_embed")
    update_meta(wrong_embed, embedding_model="other-embed")
    with pytest.raises(KBTransferError, match="embedding model mismatch"):
        import_kb(settings, wrong_embed)
    assert not settings.local_kb_dir.exists()

    package = copy_pkg(valid_package, tmp_path)
    update_meta(
        package,
        package_version="0.0.1",
        llm_model="other-llm",
    )
    report = import_kb(settings, package)
    assert report.imported is True
    joined = " ".join(report.warnings)
    assert "0.0.1" in joined
    assert "other-llm" in joined
    assert len(report.warnings) == 2


# ------------------------------------------------------------------ zip safety


def test_zip_rejects_unsafe_entries_and_bad_archives(tmp_path: Path) -> None:
    settings = make_kb_settings(tmp_path / "kb")

    def write_zip(name: str, entries: dict[str, bytes]) -> Path:
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as zf:
            for arcname, payload in entries.items():
                zf.writestr(arcname, payload)
        return path

    traversal = write_zip("traversal.zip", {"../evil.txt": b"x"})
    with pytest.raises(KBTransferError, match="unsafe zip entry path"):
        import_kb(settings, traversal)

    absolute = write_zip("absolute.zip", {"/etc/evil": b"x"})
    with pytest.raises(KBTransferError, match="unsafe zip entry path"):
        import_kb(settings, absolute)

    # zipfile normalizes backslashes to "/" on Windows; either way the entry is
    # confined to chroma/ and the package is rejected for missing metadata.
    backslash = tmp_path / "backslash.zip"
    with zipfile.ZipFile(backslash, "w") as zf:
        zf.writestr(zipfile.ZipInfo("chroma\\evil"), b"x")
    with pytest.raises(KBTransferError, match=r"unsafe zip entry path|missing kb_meta.json"):
        import_kb(settings, backslash)

    unexpected = write_zip("unexpected.zip", {"evil.txt": b"x"})
    with pytest.raises(KBTransferError, match="unexpected KB package entry"):
        import_kb(settings, unexpected)

    symlink_path = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink_path, "w") as zf:
        info = zipfile.ZipInfo("chroma/link")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, b"target")
    with pytest.raises(KBTransferError, match="unsafe zip symlink"):
        import_kb(settings, symlink_path)

    # A corrupt zip-looking archive is not recognized as a zip and is rejected.
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"this is not a zip archive")
    with pytest.raises(KBTransferError, match=r"not a directory or .zip|invalid zip"):
        import_kb(settings, broken)


# ------------------------------------------------------------- rollback behavior


def test_import_swap_failure_restores_existing_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    package = copy_pkg(template, tmp_path)
    target = tmp_path / "occupied_kb"
    target.mkdir()
    marker = target / "marker.txt"
    marker.write_text("old-state", encoding="utf-8")
    settings = make_kb_settings(target)

    real_replace = transfer_module.os.replace

    def flaky_replace(src: Any, dst: Any) -> None:
        src_path = Path(src)
        dst_path = Path(dst)
        if (
            dst_path.resolve() == target.resolve()
            and ".import-" in src_path.name
            and src_path.is_dir()
        ):
            raise OSError("simulated lock")
        real_replace(src, dst)

    monkeypatch.setattr(transfer_module.os, "replace", flaky_replace)
    with pytest.raises(KBTransferError, match="cannot replace target KB"):
        import_kb(settings, package, force=True)

    assert marker.read_text(encoding="utf-8") == "old-state"
    leftovers = [
        path.name
        for path in tmp_path.iterdir()
        if ".import-" in path.name or ".backup-" in path.name or ".failed-" in path.name
    ]
    assert leftovers == []


def test_import_keeps_staging_cleanup_on_validation_failure(tmp_path: Path) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    bad = copy_pkg(template, tmp_path, "bad")
    (bad / "graph.json").unlink()
    settings = make_kb_settings(tmp_path / "kb")
    with pytest.raises(KBTransferError, match=r"graph.json is missing"):
        import_kb(settings, bad)
    assert not settings.local_kb_dir.exists()
    leftovers = [
        path.name
        for path in tmp_path.iterdir()
        if ".import-" in path.name
        or ".backup-" in path.name
        or ".failed-" in path.name
        or ".tmp" in path.name
    ]
    assert leftovers == []


# ------------------------------------------------- additional edge/error coverage


def test_stage_directory_import_rejects_nonfile_meta(tmp_path: Path, valid_package: Path) -> None:
    bad = copy_pkg(valid_package, tmp_path, "bad_meta_dir")
    (bad / KB_META_FILENAME).unlink()
    (bad / KB_META_FILENAME).mkdir()
    settings = make_kb_settings(tmp_path / "kb")
    with pytest.raises(KBTransferError, match=r"not a regular file"):
        import_kb(settings, bad)


def test_import_rejects_target_file_and_session_path_alias(
    tmp_path: Path, valid_package: Path
) -> None:
    target_file = tmp_path / "kb_file"
    target_file.write_text("x", encoding="utf-8")
    with pytest.raises(KBTransferError, match=r"target KB path exists and is not a directory"):
        import_kb(make_kb_settings(target_file), valid_package)

    alias_dir = tmp_path / "alias_kb"
    with pytest.raises(KBTransferError, match=r"STM_DB_PATH must not equal LOCAL_KB_DIR"):
        import_kb(make_kb_settings(alias_dir, sessions_path=alias_dir), valid_package)


def test_import_rejects_meta_shape_schema_and_chroma_corruption(
    tmp_path: Path, valid_package: Path
) -> None:
    settings = make_kb_settings(tmp_path / "kb")

    non_object = copy_pkg(valid_package, tmp_path, "non_object")
    (non_object / KB_META_FILENAME).write_text("[]", encoding="utf-8")
    with pytest.raises(KBTransferError, match=r"expected a JSON object"):
        import_kb(settings, non_object)

    missing_tables = copy_pkg(valid_package, tmp_path, "missing_tables")
    fts = missing_tables / "fts.db"
    fts.unlink()
    conn = sqlite3.connect(str(fts))
    conn.execute("PRAGMA user_version = 1")
    conn.execute("CREATE TABLE chunks (uid TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(KBTransferError, match=r"missing required tables"):
        import_kb(settings, missing_tables)

    no_sqlite = copy_pkg(valid_package, tmp_path, "no_sqlite")
    (no_sqlite / "chroma" / "chroma.sqlite3").unlink()
    with pytest.raises(KBTransferError, match=r"missing chroma.sqlite3"):
        import_kb(settings, no_sqlite)

    corrupt_chroma = copy_pkg(valid_package, tmp_path, "corrupt_chroma")
    (corrupt_chroma / "chroma" / "chroma.sqlite3").write_bytes(b"garbage")
    with pytest.raises(KBTransferError, match=r"Chroma"):
        import_kb(settings, corrupt_chroma)

    no_collection = copy_pkg(valid_package, tmp_path, "no_collection")
    client = chromadb.PersistentClient(path=str(no_collection / "chroma"))
    try:
        client.delete_collection("stat_chunks")
    finally:
        client.close()
    with pytest.raises(KBTransferError, match=r"Chroma collection 'stat_chunks' not found"):
        import_kb(settings, no_collection)


def test_import_session_metadata_and_corruption_checks(tmp_path: Path) -> None:
    session_template, _ = build_sync_package(tmp_path / "session_src", session_ids=("s1",))
    assert (session_template / "sessions.db").is_file()
    settings = make_kb_settings(tmp_path / "kb")

    mismatch = copy_pkg(session_template, tmp_path, "session_mismatch")
    rewrite_meta(mismatch, lambda meta: meta["counts"].update({"sessions": 5}))
    with pytest.raises(KBTransferError, match=r"kb_meta count mismatch for sessions"):
        import_kb(settings, mismatch)

    missing = copy_pkg(session_template, tmp_path, "session_missing")
    (missing / "sessions.db").unlink()
    with pytest.raises(KBTransferError, match=r"sessions.db is missing"):
        import_kb(settings, missing)

    missing_table = copy_pkg(session_template, tmp_path, "session_missing_table")
    table_db = missing_table / "sessions.db"
    table_db.unlink()
    conn = sqlite3.connect(str(table_db))
    conn.execute("CREATE TABLE unrelated (x INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(KBTransferError, match=r"missing required table: sessions"):
        import_kb(settings, missing_table)

    corrupt_zip = tmp_path / "session-corrupt.zip"
    with zipfile.ZipFile(corrupt_zip, "w") as zf:
        for path in sorted(session_template.rglob("*")):
            if path.is_file():
                arcname = path.relative_to(session_template).as_posix()
                if arcname == "sessions.db":
                    zf.writestr(arcname, "not sqlite")
                else:
                    zf.write(path, arcname=arcname)
    with pytest.raises(KBTransferError, match=r"invalid sessions.db"):
        import_kb(settings, corrupt_zip)

    plain_template, _ = build_sync_package(tmp_path / "plain_src")
    unadvertised = copy_pkg(plain_template, tmp_path, "session_unadvertised")
    shutil.copy2(session_template / "sessions.db", unadvertised / "sessions.db")
    dst_settings = make_kb_settings(tmp_path / "unadvertised_kb")
    imported = import_kb(dst_settings, unadvertised)
    assert imported.imported is True
    assert imported.includes_sessions is False
    storage = create_storage(dst_settings)
    try:
        assert storage.sessions.load("s1") is None
    finally:
        storage.close()


def test_import_target_state_anomalies_require_force(tmp_path: Path) -> None:
    template, _ = build_sync_package(tmp_path / "source")
    package = copy_pkg(template, tmp_path)
    states = tmp_path / "states"
    states.mkdir()

    def preview(target: Path) -> bool:
        settings = make_kb_settings(
            target,
            sessions_path=tmp_path / "external_sessions" / f"{target.name}.db",
        )
        return import_kb(settings, package, dry_run=True).requires_force

    corrupt_fts = states / "corrupt_fts"
    corrupt_fts.mkdir()
    (corrupt_fts / "fts.db").write_bytes(b"bad")
    assert preview(corrupt_fts) is True

    with_rows = states / "with_rows"
    with_rows.mkdir()
    shutil.copy2(template / "fts.db", with_rows / "fts.db")
    assert preview(with_rows) is True

    corrupt_graph = states / "corrupt_graph"
    corrupt_graph.mkdir()
    (corrupt_graph / "graph.json").write_text("{bad", encoding="utf-8")
    assert preview(corrupt_graph) is True

    with_graph = states / "with_graph"
    with_graph.mkdir()
    shutil.copy2(template / "graph.json", with_graph / "graph.json")
    assert preview(with_graph) is True

    corrupt_chroma = states / "corrupt_chroma"
    (corrupt_chroma / "chroma").mkdir(parents=True)
    (corrupt_chroma / "chroma" / "chroma.sqlite3").write_bytes(b"bad")
    assert preview(corrupt_chroma) is True

    with_vectors = states / "with_vectors"
    shutil.copytree(template / "chroma", with_vectors / "chroma")
    assert preview(with_vectors) is True

    with_sessions = states / "with_sessions"
    with_sessions.mkdir()
    session_store = SQLiteSessionStore(with_sessions / "sessions.db")
    session_store.save(SessionState(session_id="s", rolling_summary="x"))
    session_store.close()
    assert preview(with_sessions) is True

    corrupt_sessions = states / "corrupt_sessions"
    corrupt_sessions.mkdir()
    (corrupt_sessions / "sessions.db").write_bytes(b"bad")
    assert preview(corrupt_sessions) is True

    empty_dir = states / "empty"
    empty_dir.mkdir()
    assert preview(empty_dir) is False


def test_export_validation_failures_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _template, src_settings = build_sync_package(tmp_path / "src")

    bad_dim = src_settings.model_copy(update={"embedding_dim": DIM * 2})
    dim_dest = tmp_path / "dim-pkg"
    with pytest.raises(KBTransferError, match=r"source vector dimension"):
        export_kb(bad_dim, dim_dest)
    assert not dim_dest.exists()
    assert not list(tmp_path.glob(".dim-pkg.export-*.tmp"))

    real_copytree = transfer_module.shutil.copytree

    def failing_copytree(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(src).name == "chroma":
            raise OSError("copy boom")
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(transfer_module.shutil, "copytree", failing_copytree)
    with pytest.raises(KBTransferError, match=r"cannot copy Chroma store"):
        export_kb(src_settings, tmp_path / "copy-fail")
    monkeypatch.setattr(transfer_module.shutil, "copytree", real_copytree)
    assert not (tmp_path / "copy-fail").exists()
    assert not list(tmp_path.glob(".copy-fail.export-*.tmp"))

    fail_zip = tmp_path / "replace-fail.zip"
    real_replace = transfer_module.os.replace

    def failing_replace(src: Any, dst: Any) -> None:
        if Path(dst) == fail_zip:
            raise OSError("replace boom")
        real_replace(src, dst)

    monkeypatch.setattr(transfer_module.os, "replace", failing_replace)
    with pytest.raises(KBTransferError, match=r"export to .* failed"):
        export_kb(src_settings, fail_zip)
    assert not fail_zip.exists()
    assert not list(tmp_path.glob(".replace-fail.zip.*.tmp"))
    assert not list(tmp_path.glob(".replace-fail.zip.export-*.tmp"))
