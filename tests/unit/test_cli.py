"""Tests for the ``learn`` and ``review`` CLI commands against injected settings/storage."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import chromadb
import pytest

from tests.unit.learning.helpers import make_embeddings
from tests.unit.transfer_helpers import learn_enrichment_kb, make_kb_settings
from virtual_ca.cli import (
    build_parser,
    run_export_kb_command,
    run_import_kb_command,
    run_learn_command,
    run_review_command,
)
from virtual_ca.config import Settings
from virtual_ca.models import ReviewItem
from virtual_ca.storage.factory import Storage, create_local_storage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DIM = 8


def make_storage(tmp_path: Path, name: str = "cli_learn") -> Storage:
    return create_local_storage(
        tmp_path / "kb",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=name,
        embedding_dim=DIM,
    )


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"_env_file": None, "embedding_dim": DIM}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_learn_parser_defaults() -> None:
    args = build_parser().parse_args(["learn", str(FIXTURES / "docling_hierarchy.json")])
    assert args.command == "learn"
    assert args.llm is None  # falls back to LEARN_LLM_MODE in the runner
    assert args.force is False
    assert args.dry_run is False
    assert args.statute is None
    assert args.limit_sections is None
    assert args.report is None


def test_learn_dry_run_via_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    storage = make_storage(tmp_path)
    args = build_parser().parse_args(
        ["learn", str(FIXTURES / "docling_hierarchy.json"), "--llm", "off", "--dry-run"]
    )
    settings = make_settings()
    code = asyncio.run(run_learn_command(args, settings, storage))
    assert code == 0
    assert storage.registry.count() == 0  # dry-run commits nothing
    assert storage.vector.count() == 0
    out = capsys.readouterr().out
    assert "status dry_run" in out
    assert "sections: 2" in out
    storage.close()


def test_learn_uses_settings_llm_mode_and_writes_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = make_storage(tmp_path, "cli_report")
    settings = make_settings(learn_llm_mode="off")
    report_path = tmp_path / "reports" / "learn_report.json"
    args = build_parser().parse_args(
        [
            "learn",
            str(FIXTURES / "docling_hierarchy.json"),
            "--report",
            str(report_path),
            "--limit-sections",
            "1",
        ]
    )
    embeddings = make_embeddings(settings)
    code = asyncio.run(run_learn_command(args, settings, storage, embeddings=embeddings))
    assert code == 0
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["status"] == "completed"
    assert data[0]["counts"]["sections"] == 2
    assert storage.registry.count() == 1
    assert "report written to" in capsys.readouterr().out
    storage.close()


def test_review_command_lists_pending_items(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = make_storage(tmp_path, "cli_review")
    storage.ledger.add_review_item(
        ReviewItem(
            run_id="run-1",
            doc_id="doc-1",
            stage="table_facts",
            item_id="#/tables/1-fact-1",
            reason="low confidence 0.40 < 0.60",
            payload={"title": "bad"},
        )
    )
    args = build_parser().parse_args(["review"])
    assert run_review_command(args, storage) == 0
    out = capsys.readouterr().out
    assert "pending" not in out  # printed as item line, not empty message
    assert "table_facts" in out
    assert "low confidence" in out

    json_args = build_parser().parse_args(["review", "--json"])
    assert run_review_command(json_args, storage) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["item_id"] == "#/tables/1-fact-1"
    storage.close()


def test_export_import_kb_parser_defaults_and_flags() -> None:
    parser = build_parser()

    export_args = parser.parse_args(["export-kb", "out"])
    assert export_args.command == "export-kb"
    assert export_args.destination == Path("out")
    assert export_args.sessions is False
    assert export_args.json is False

    sessions_args = parser.parse_args(["export-kb", "out.zip", "--sessions", "--json"])
    assert sessions_args.sessions is True
    assert sessions_args.json is True

    no_sessions_args = parser.parse_args(["export-kb", "out", "--no-sessions"])
    assert no_sessions_args.sessions is False

    with pytest.raises(SystemExit):
        parser.parse_args(["export-kb", "out", "--sessions", "--no-sessions"])

    import_args = parser.parse_args(["import-kb", "pkg"])
    assert import_args.command == "import-kb"
    assert import_args.source == Path("pkg")
    assert import_args.force is False
    assert import_args.dry_run is False
    assert import_args.json is False

    flagged = parser.parse_args(["import-kb", "pkg.zip", "--force", "--dry-run", "--json"])
    assert flagged.force is True
    assert flagged.dry_run is True
    assert flagged.json is True


async def test_export_and_import_kb_commands(tmp_path: Path) -> None:
    src_settings, _ = await learn_enrichment_kb(tmp_path / "src_kb", session_ids=("cli-sess",))
    package = tmp_path / "pkg.zip"

    # JSON export (sessions excluded by default).
    out, err = io.StringIO(), io.StringIO()
    export_args = build_parser().parse_args(["export-kb", str(package), "--json"])
    assert run_export_kb_command(export_args, src_settings, out=out, err=err) == 0
    payload = json.loads(out.getvalue())
    assert payload["format"] == "zip"
    assert payload["includes_sessions"] is False
    assert payload["meta"]["counts"]["chunks"] > 0
    assert err.getvalue() == ""

    # Text export with --sessions.
    package_sessions = tmp_path / "pkg-sessions"
    out, err = io.StringIO(), io.StringIO()
    sessions_args = build_parser().parse_args(["export-kb", str(package_sessions), "--sessions"])
    assert run_export_kb_command(sessions_args, src_settings, out=out, err=err) == 0
    assert "sessions=included" in out.getvalue()
    assert "chunks:" in out.getvalue()
    assert err.getvalue() == ""

    # Text import into a fresh target.
    dst_settings = make_kb_settings(tmp_path / "dst_kb")
    import_args = build_parser().parse_args(["import-kb", str(package_sessions)])
    out, err = io.StringIO(), io.StringIO()
    assert run_import_kb_command(import_args, dst_settings, out=out, err=err) == 0
    assert "imported KB at" in out.getvalue()
    assert "sessions=included" in out.getvalue()
    assert "documents: 1" in out.getvalue()
    assert err.getvalue() == ""

    # Import onto a non-empty target fails without --force (exit 2).
    out, err = io.StringIO(), io.StringIO()
    assert run_import_kb_command(import_args, dst_settings, out=out, err=err) == 2
    assert "virtual-ca import-kb: error:" in err.getvalue()
    assert "force" in err.getvalue()

    # JSON dry-run reports requires_force without mutation.
    dry_args = build_parser().parse_args(["import-kb", str(package), "--dry-run", "--json"])
    out, err = io.StringIO(), io.StringIO()
    assert run_import_kb_command(dry_args, dst_settings, out=out, err=err) == 0
    dry_payload = json.loads(out.getvalue())
    assert dry_payload["dry_run"] is True
    assert dry_payload["imported"] is False
    assert dry_payload["requires_force"] is True
    assert dry_payload["includes_sessions"] is False
    assert err.getvalue() == ""

    # --force replaces the non-empty target.
    force_args = build_parser().parse_args(["import-kb", str(package), "--force"])
    out, err = io.StringIO(), io.StringIO()
    assert run_import_kb_command(force_args, dst_settings, out=out, err=err) == 0
    assert "replaced KB at" in out.getvalue()
    assert "sessions=excluded" in out.getvalue()

    # Text dry-run over a non-empty target mentions --force.
    dry_text_args = build_parser().parse_args(["import-kb", str(package), "--dry-run"])
    out, err = io.StringIO(), io.StringIO()
    assert run_import_kb_command(dry_text_args, dst_settings, out=out, err=err) == 0
    assert "dry-run: package" in out.getvalue()
    assert "pass --force" in out.getvalue()

    # Error paths return 2 with a redacted message on stderr.
    missing_settings = make_kb_settings(tmp_path / "missing_kb")
    out, err = io.StringIO(), io.StringIO()
    bad_export = build_parser().parse_args(["export-kb", str(tmp_path / "out")])
    assert run_export_kb_command(bad_export, missing_settings, out=out, err=err) == 2
    assert "virtual-ca export-kb: error:" in err.getvalue()

    out, err = io.StringIO(), io.StringIO()
    bad_import = build_parser().parse_args(["import-kb", str(tmp_path / "nope")])
    assert run_import_kb_command(bad_import, dst_settings, out=out, err=err) == 2
    assert "virtual-ca import-kb: error:" in err.getvalue()
