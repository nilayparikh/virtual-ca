"""Shared helpers for Information Pack tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import chromadb

from tests.unit.serving.helpers import (
    DIM,
    lexical_vector,
    make_lexical_embeddings,
    make_settings,
)
from virtual_ca.config import Settings
from virtual_ca.models import GraphNode
from virtual_ca.packs.agent import PackAgent
from virtual_ca.packs.loader import load_pack
from virtual_ca.storage.factory import Storage, create_local_storage

PACK_EXAMPLES = Path(__file__).resolve().parents[3] / "data" / "examples" / "packs"

HRA_V1 = PACK_EXAMPLES / "mandatory" / "01-hra-exemption"
HRA_V2 = PACK_EXAMPLES / "mandatory" / "02-hra-exemption-revision"
EFILING = PACK_EXAMPLES / "mandatory" / "03-efiling-return-procedure"
TDS = PACK_EXAMPLES / "mandatory" / "04-tds-salary-compliance"
SLAB = PACK_EXAMPLES / "developmental" / "05-tax-slab-introduction"
REBATE = PACK_EXAMPLES / "developmental" / "06-rebate-marginal-relief"
ADVANCE = PACK_EXAMPLES / "developmental" / "07-advance-tax-instalments"

ALL_EXAMPLES = [HRA_V1, HRA_V2, EFILING, TDS, SLAB, REBATE, ADVANCE]


def make_pack_settings(**overrides: object) -> Settings:
    return make_settings(**overrides)


def make_pack_storage(tmp_path: Path, name: str = "packs") -> Storage:
    return create_local_storage(
        tmp_path / f"kb_{name}",
        chroma_client=chromadb.EphemeralClient(),
        collection_name=f"packs_{name}_{abs(hash(str(tmp_path))) % 10**9}",
        embedding_dim=DIM,
    )


def make_pack_agent(
    storage: Storage,
    settings: Settings,
    *,
    fail_embeddings: bool = False,
) -> PackAgent:
    embeddings = make_lexical_embeddings(settings, fail=fail_embeddings)
    return PackAgent(storage, settings=settings, embeddings=embeddings)


def pack_anchor_uids(path: Path) -> set[str]:
    loaded = load_pack(path)
    anchors: set[str] = set()
    for document in loaded.documents:
        for link in document.annotations.links:
            anchors.add(link.target_uid)
        for fact in document.annotations.facts:
            anchors.update(fact.anchors)
    return anchors


def anchor_label(uid: str) -> str:
    if ":RULE:" in uid:
        return "Rule"
    if ":FORM:" in uid:
        return "Form"
    if ":SCH:" in uid:
        return "Schedule"
    return "Section"


def add_anchor_nodes(
    storage: Storage,
    uids: set[str] | list[str],
    *,
    doc_id: str = "statutory-base",
) -> None:
    nodes = [
        GraphNode(
            uid=uid,
            label=anchor_label(uid),  # type: ignore[arg-type]
            properties={
                "title": f"Statutory anchor {uid}",
                "stub": False,
                "has_full_text": True,
                "source_doc_id": doc_id,
                "method": "deterministic",
            },
        )
        for uid in sorted(uids)
    ]
    if nodes:
        storage.graph.upsert_nodes(nodes)
        storage.graph.flush()


def add_all_example_anchors(storage: Storage) -> set[str]:
    anchors: set[str] = set()
    for path in ALL_EXAMPLES:
        anchors.update(pack_anchor_uids(path))
    add_anchor_nodes(storage, anchors)
    return anchors


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make_docling_document(name: str, sections: list[tuple[str, list[str]]]) -> dict[str, Any]:
    texts: list[dict[str, Any]] = []
    children: list[dict[str, str]] = []
    for heading, paragraphs in sections:
        for label, text in [("section_header", heading), *[("text", p) for p in paragraphs]]:
            ref = f"#/texts/{len(texts)}"
            texts.append(
                {
                    "self_ref": ref,
                    "label": label,
                    "text": text,
                    "prov": [{"page_no": 1}],
                }
            )
            children.append({"$ref": ref})
    return {
        "schema_name": "DoclingDocument",
        "version": "1.12.0",
        "name": name,
        "body": {"children": children},
        "texts": texts,
    }


def make_simple_pack(
    root: Path,
    *,
    pack_id: str,
    track: str,
    title: str = "Widget operations pack (illustrative)",
    doc_text: str = "All widget requests must be logged in the operations register.",
    link_uid: str = "WIDGET_2026:SEC:1",
    annotations: dict[str, Any] | None = None,
) -> Path:
    doc_dir = root / "documents" / "widget-guide"
    write_json(
        doc_dir / "document.json",
        make_docling_document(
            title,
            [
                ("Procedure", [doc_text]),
            ],
        ),
    )
    write_json(
        doc_dir / "annotations.json",
        annotations
        if annotations is not None
        else {
            "links": [
                {
                    "target_uid": link_uid,
                    "relation": "supplements",
                    "quote": "widget requests must be logged",
                }
            ],
            "facts": [
                {
                    "key": "widget.register_name",
                    "value": "operations register",
                    "quote": "must be logged in the operations register",
                    "anchors": [link_uid],
                }
            ],
        },
    )
    write_json(
        root / "pack.json",
        {
            "format_version": 1,
            "pack_id": pack_id,
            "revision": "v1",
            "track": track,
            "title": title,
            "issuer": "Illustrative test fixture",
            "documents": [
                {
                    "document_id": "widget-guide",
                    "title": title,
                    "docling": "documents/widget-guide/document.json",
                    "annotations": "documents/widget-guide/annotations.json",
                }
            ],
        },
    )
    return root


__all__ = [
    "ADVANCE",
    "ALL_EXAMPLES",
    "DIM",
    "EFILING",
    "HRA_V1",
    "HRA_V2",
    "PACK_EXAMPLES",
    "REBATE",
    "SLAB",
    "TDS",
    "add_all_example_anchors",
    "add_anchor_nodes",
    "anchor_label",
    "lexical_vector",
    "make_docling_document",
    "make_pack_agent",
    "make_pack_settings",
    "make_pack_storage",
    "make_simple_pack",
    "pack_anchor_uids",
    "write_json",
]
