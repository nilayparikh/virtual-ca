"""CLI tests for ``virtual-ca pack ...`` commands and learn/pack guards."""

from __future__ import annotations

import io
import json
from pathlib import Path

from tests.unit.packs.helpers import (
    ALL_EXAMPLES,
    HRA_V1,
    HRA_V2,
    add_all_example_anchors,
    make_lexical_embeddings,
    make_pack_settings,
    make_pack_storage,
)
from virtual_ca.cli import build_parser, run_learn_command, run_pack_command


def _args(cli_args: list[str]) -> object:
    return build_parser().parse_args(cli_args)


async def _run(
    cli_args: list[str],
    settings: object,
    storage: object,
    *,
    with_embeddings: bool = True,
) -> tuple[int, str, str, object]:
    args = _args(cli_args)
    out, err = io.StringIO(), io.StringIO()
    embeddings = make_lexical_embeddings(settings) if with_embeddings else None  # type: ignore[arg-type]
    code = await run_pack_command(
        args,  # type: ignore[arg-type]
        settings,  # type: ignore[arg-type]
        storage,  # type: ignore[arg-type]
        embeddings=embeddings,
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue(), args


def test_pack_cli_parser() -> None:
    parser = build_parser()
    validate = parser.parse_args(["pack", "validate", "some-pack", "--json"])
    assert validate.command == "pack"
    assert validate.pack_command == "validate"
    assert validate.path == Path("some-pack")
    assert validate.json is True

    learn = parser.parse_args(["pack", "learn", "p.zip", "--dry-run", "--report", "r.json"])
    assert learn.pack_command == "learn"
    assert learn.dry_run is True
    assert learn.report == Path("r.json")

    list_args = parser.parse_args(["pack", "list", "--track", "developmental"])
    assert list_args.pack_command == "list"
    assert list_args.track == "developmental"

    show = parser.parse_args(["pack", "show", "HRA_EXEMPTION", "--json"])
    assert show.pack_id == "HRA_EXEMPTION"

    remove = parser.parse_args(["pack", "remove", "HRA_EXEMPTION", "--yes", "--dry-run"])
    assert remove.pack_command == "remove"
    assert remove.yes
    assert remove.dry_run

    reset = parser.parse_args(["pack", "reset", "--track", "mandatory", "--yes"])
    assert reset.pack_command == "reset"
    assert reset.track == "mandatory"
    assert reset.yes


async def test_pack_validate_all_examples_json_and_errors(tmp_path: Path) -> None:
    settings = make_pack_settings()
    storage = make_pack_storage(tmp_path, "cli-validate")
    add_all_example_anchors(storage)
    for path in ALL_EXAMPLES:
        code, out, err, _ = await _run(["pack", "validate", str(path), "--json"], settings, storage)
        assert code == 0, err
        payload = json.loads(out)
        assert payload["status"] == "valid"
        assert payload["errors"] == []
        assert payload["pack_id"]
    # Validation checked anchors against the KB.
    bad = tmp_path / "bad-pack"
    bad.mkdir()
    (bad / "pack.json").write_text("{}", encoding="utf-8")
    code, out, err, _ = await _run(["pack", "validate", str(bad)], settings, storage)
    assert code == 2
    assert "invalid pack.json" in err
    assert storage.fts.count() == 0
    storage.close()


async def test_pack_learn_list_show_remove_reset_flow(tmp_path: Path) -> None:
    settings = make_pack_settings()
    storage = make_pack_storage(tmp_path, "cli-flow")
    add_all_example_anchors(storage)

    # dry-run does not write
    code, out, err, _ = await _run(["pack", "learn", str(HRA_V1), "--dry-run"], settings, storage)
    assert code == 0, err
    assert "dry-run: would learn pack HRA_EXEMPTION [mandatory] rev v1 (add new pack)" in out
    assert "embeddings: 0" in out
    assert storage.packs.count() == 0

    # learn v1, then replacement v2 with report file
    report_path = tmp_path / "reports" / "hra-v2.json"
    code, out, err, _ = await _run(["pack", "learn", str(HRA_V1)], settings, storage)
    assert code == 0
    assert "learned pack HRA_EXEMPTION" in out
    code, out, err, _ = await _run(
        ["pack", "learn", str(HRA_V2), "--report", str(report_path)], settings, storage
    )
    assert code == 0, err
    assert "replaced previous pack" in out
    assert report_path.is_file()
    report_payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert report_payload["revision"] == "v2"
    assert report_payload["replaced"] is True

    # unchanged re-learn is skipped
    code, out, err, _ = await _run(["pack", "learn", str(HRA_V2)], settings, storage)
    assert code == 0
    assert "skipped pack HRA_EXEMPTION" in out

    # add a developmental pack and list/show
    code, _out, err, _ = await _run(
        ["pack", "learn", "data/examples/packs/developmental/06-rebate-marginal-relief"],
        settings,
        storage,
    )
    assert code == 0, err
    code, out, err, _ = await _run(["pack", "list", "--json"], settings, storage)
    assert code == 0, err
    listed = json.loads(out)
    assert {item["pack_id"] for item in listed} == {
        "HRA_EXEMPTION",
        "REBATE_MARGINAL_RELIEF",
    }
    code, out, err, _ = await _run(["pack", "list", "--track", "developmental"], settings, storage)
    assert code == 0
    assert "REBATE_MARGINAL_RELIEF [developmental]" in out
    assert "HRA_EXEMPTION" not in out

    code, out, err, _ = await _run(["pack", "show", "HRA_EXEMPTION", "--json"], settings, storage)
    assert code == 0, err
    shown = json.loads(out)
    assert shown["revision"] == "v2"
    assert shown["fact_count"] == 3

    code, out, err, _ = await _run(["pack", "show", "HRA_EXEMPTION"], settings, storage)
    assert code == 0, err
    assert "pack_id: HRA_EXEMPTION" in out
    assert "revision: v2" in out
    assert "hra.rent_receipt_threshold = 150000 INR" in out
    assert "ITR_2026:RULE:205" in out

    code, out, err, _ = await _run(["pack", "show", "MISSING_PACK"], settings, storage)
    assert code == 1
    assert "pack not found" in err

    # remove requires --yes; dry-run works without it
    code, out, err, _ = await _run(["pack", "remove", "REBATE_MARGINAL_RELIEF"], settings, storage)
    assert code == 2
    assert "without --yes" in err
    code, out, err, _ = await _run(
        ["pack", "remove", "REBATE_MARGINAL_RELIEF", "--dry-run"], settings, storage
    )
    assert code == 0
    assert "dry-run: would remove pack REBATE_MARGINAL_RELIEF" in out
    code, out, err, _ = await _run(
        ["pack", "remove", "REBATE_MARGINAL_RELIEF", "--yes", "--json"], settings, storage
    )
    assert code == 0, err
    assert json.loads(out)["status"] == "removed"
    code, out, err, _ = await _run(
        ["pack", "remove", "REBATE_MARGINAL_RELIEF", "--yes"], settings, storage
    )
    assert code == 1
    assert "pack not found" in err

    # reset requires --yes; dry-run previews; real reset clears packs
    code, out, err, _ = await _run(["pack", "reset"], settings, storage)
    assert code == 2
    assert "without --yes" in err
    code, out, err, _ = await _run(["pack", "reset", "--dry-run", "--json"], settings, storage)
    assert code == 0, err
    preview = json.loads(out)
    assert preview["dry_run"] is True
    assert preview["packs_removed"] == 1
    assert preview["chunks_removed"] == 8
    assert storage.packs.count() == 1
    code, out, err, _ = await _run(["pack", "reset", "--yes"], settings, storage)
    assert code == 0, err
    assert "reset information packs (all tracks)" in out
    assert "packs: 1" in out
    code, out, err, _ = await _run(
        ["pack", "list", "--json"], settings, storage, with_embeddings=False
    )
    assert code == 0
    assert json.loads(out) == []
    assert storage.fts.count() == 0
    assert storage.vector.count() == 0
    storage.close()


async def test_learn_command_rejects_pack_and_pack_command_requires_subcommand(
    tmp_path: Path,
) -> None:
    settings = make_pack_settings()
    storage = make_pack_storage(tmp_path, "cli-guards")
    args = build_parser().parse_args(["learn", str(HRA_V1), "--llm", "off"])
    code = await run_learn_command(args, settings, storage)
    assert code == 2

    code, _out, err, _ = await _run(["pack"], settings, storage)
    assert code == 2
    assert "subcommand is required" in err

    # pack learn rejects a directory that is not a pack
    code, _out, err, _ = await _run(["pack", "learn", str(tmp_path)], settings, storage)
    assert code == 2
    assert "pack.json" in err
    storage.close()
