"""SQLite-backed registry for learned mandatory/developmental information packs."""

from __future__ import annotations

import sqlite3

from virtual_ca.models import InfoPackRecord, PackTrack
from virtual_ca.storage.local.sqlite_db import (
    SQLiteDatabase,
    dt_to_iso,
    iso_to_dt,
    json_dumps,
    json_loads,
)


def _row_to_record(row: sqlite3.Row) -> InfoPackRecord:
    return InfoPackRecord(
        pack_id=row["pack_id"],
        track=row["track"],
        title=row["title"],
        revision=row["revision"],
        issuer=row["issuer"],
        summary=row["summary"],
        fingerprint=row["fingerprint"],
        manifest_sha256=row["manifest_sha256"],
        statute_codes=json_loads(row["statute_codes_json"]),
        documents=json_loads(row["documents_json"]),
        unit_count=int(row["unit_count"]),
        fact_count=int(row["fact_count"]),
        anchor_count=int(row["anchor_count"]),
        chunk_uids=json_loads(row["chunk_uids_json"]),
        node_uids=json_loads(row["node_uids_json"]),
        learn_run_id=row["learn_run_id"],
        learned_at=iso_to_dt(row["learned_at"]),
        metadata=json_loads(row["metadata_json"]),
    )


class SQLitePackRegistry:
    """Stores one active record per ``pack_id`` in ``fts.db``."""

    def __init__(self, db: SQLiteDatabase) -> None:
        self._db = db

    def upsert(self, record: InfoPackRecord) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO info_packs (
                    pack_id, track, title, revision, issuer, summary, fingerprint,
                    manifest_sha256, statute_codes_json, documents_json, unit_count,
                    fact_count, anchor_count, chunk_uids_json, node_uids_json,
                    learn_run_id, learned_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pack_id) DO UPDATE SET
                    track = excluded.track,
                    title = excluded.title,
                    revision = excluded.revision,
                    issuer = excluded.issuer,
                    summary = excluded.summary,
                    fingerprint = excluded.fingerprint,
                    manifest_sha256 = excluded.manifest_sha256,
                    statute_codes_json = excluded.statute_codes_json,
                    documents_json = excluded.documents_json,
                    unit_count = excluded.unit_count,
                    fact_count = excluded.fact_count,
                    anchor_count = excluded.anchor_count,
                    chunk_uids_json = excluded.chunk_uids_json,
                    node_uids_json = excluded.node_uids_json,
                    learn_run_id = excluded.learn_run_id,
                    learned_at = excluded.learned_at,
                    metadata_json = excluded.metadata_json
                """,
                (
                    record.pack_id,
                    record.track,
                    record.title,
                    record.revision,
                    record.issuer,
                    record.summary,
                    record.fingerprint,
                    record.manifest_sha256,
                    json_dumps(record.statute_codes),
                    json_dumps(record.documents),
                    record.unit_count,
                    record.fact_count,
                    record.anchor_count,
                    json_dumps(record.chunk_uids),
                    json_dumps(record.node_uids),
                    record.learn_run_id,
                    dt_to_iso(record.learned_at),
                    json_dumps(record.metadata),
                ),
            )

    def get(self, pack_id: str) -> InfoPackRecord | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM info_packs WHERE pack_id = ?", (pack_id,)).fetchone()
        return _row_to_record(row) if row is not None else None

    def list(self, track: PackTrack | None = None) -> list[InfoPackRecord]:
        with self._db.read() as conn:
            if track is None:
                rows = conn.execute("SELECT * FROM info_packs ORDER BY pack_id ASC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM info_packs WHERE track = ? ORDER BY pack_id ASC",
                    (track,),
                ).fetchall()
        return [_row_to_record(row) for row in rows]

    def delete(self, pack_id: str) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM info_packs WHERE pack_id = ?", (pack_id,))
            return cursor.rowcount > 0

    def count(self) -> int:
        with self._db.read() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM info_packs").fetchone()
        return int(row["n"])

    def clear(self) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM info_packs")
