"""Build generic pack graph nodes, edges and retrieval units from loaded packs."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from virtual_ca.models import (
    Chunk,
    ChunkMetadata,
    GraphEdge,
    GraphNode,
    InfoPackRecord,
    utcnow,
)
from virtual_ca.packs.loader import LoadedPack, LoadedPackDocument
from virtual_ca.packs.models import (
    TARGET_UID_PATTERN,
    PackDocumentSummary,
    PackFact,
    PackManifest,
    PackReport,
    PackValidationError,
)
from virtual_ca.packs.unitizer import (
    GenericUnit,
    build_document_units,
    normalize_pack_text,
)

AnchorChecker = Callable[[str], bool]


@dataclass
class PackBuild:
    """In-memory artifacts for one validated pack (before storage commit)."""

    loaded: LoadedPack
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    documents: list[PackDocumentSummary] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unit_count: int = 0
    fact_count: int = 0
    table_count: int = 0
    anchor_count: int = 0


def pack_uid(pack_id: str) -> str:
    return f"PACK:{pack_id}"


def fact_uid(pack_id: str, fact_key: str) -> str:
    return f"PACK:{pack_id}:FACT:{fact_key}"


def _context_header(manifest: PackManifest, label: str) -> str:
    revision = f" rev {manifest.revision}" if manifest.revision else ""
    return f"{manifest.title} | {manifest.track} pack {manifest.pack_id}{revision} | {label}"


def _format_fact_value(fact: PackFact) -> str:
    if isinstance(fact.value, str):
        text = fact.value
    else:
        text = json.dumps(fact.value, ensure_ascii=False, sort_keys=True)
    if fact.unit:
        text = f"{text} {fact.unit}"
    return text


def fact_grounded(fact: PackFact) -> bool:
    """Return True when ``fact.value`` is grounded in ``fact.quote``."""
    quote = normalize_pack_text(fact.quote)
    value = fact.value
    if isinstance(value, bool):
        return ("true" if value else "false") in quote
    if isinstance(value, (int, float)):
        number = int(value) if isinstance(value, float) and value.is_integer() else value
        token = str(number)
        normalized_quote = unicodedata.normalize("NFKC", fact.quote).replace(",", "")
        pattern = r"(?<![0-9.])" + re.escape(token) + r"(?![0-9]|\.\d)"
        return re.search(pattern, normalized_quote) is not None
    if isinstance(value, str):
        token = normalize_pack_text(value)
        return bool(token) and token in quote
    token = normalize_pack_text(json.dumps(value, ensure_ascii=False, sort_keys=True))
    return bool(token) and token in quote


def _resolve_unit(
    units: list[GenericUnit],
    *,
    quote: str,
    unit_heading: str | None,
) -> tuple[GenericUnit | None, str | None]:
    normalized_quote = normalize_pack_text(quote)
    if not normalized_quote:
        return None, "quote is empty after normalization"
    candidates = units
    if unit_heading is not None:
        normalized_heading = normalize_pack_text(unit_heading)
        candidates = [
            unit for unit in candidates if normalize_pack_text(unit.heading) == normalized_heading
        ]
        if not candidates:
            return None, f"unit_heading {unit_heading!r} not found"
    matches = [unit for unit in candidates if normalized_quote in unit.search_text]
    if not matches:
        return None, f"quote not found in any unit: {quote!r}"
    if len(matches) > 1:
        headings = ", ".join(repr(unit.heading) for unit in matches[:4])
        return None, f"quote matches {len(matches)} units ({headings}); add unit_heading"
    return matches[0], None


def _anchor_error(uid: str, anchor_exists: AnchorChecker | None) -> str | None:
    if not re.fullmatch(TARGET_UID_PATTERN, uid):
        return f"invalid anchor UID {uid!r}"
    if anchor_exists is not None and not anchor_exists(uid):
        return f"statutory anchor not found: {uid}"
    return None


def _unit_metadata(
    manifest: PackManifest,
    unit: GenericUnit,
    *,
    anchors: list[str],
) -> ChunkMetadata:
    return ChunkMetadata(
        context_header=_context_header(manifest, unit.heading),
        hierarchy_path=[manifest.title, unit.heading],
        has_full_text=True,
        track=manifest.track,
        pack_id=manifest.pack_id,
        revision=manifest.revision,
        issuer=manifest.issuer,
        pack_title=manifest.title,
        unit_kind=unit.unit_kind,
        anchors=list(dict.fromkeys(anchors)),
        method="deterministic",
    )


def _fact_metadata(
    manifest: PackManifest,
    fact: PackFact,
) -> ChunkMetadata:
    return ChunkMetadata(
        context_header=_context_header(manifest, f"fact {fact.key}"),
        hierarchy_path=[manifest.title, f"fact {fact.key}"],
        has_full_text=True,
        track=manifest.track,
        pack_id=manifest.pack_id,
        revision=manifest.revision,
        issuer=manifest.issuer,
        pack_title=manifest.title,
        unit_kind="fact",
        fact_key=fact.key,
        fact_value=fact.value,
        fact_unit=fact.unit,
        anchors=list(fact.anchors),
        method="deterministic",
    )


def _info_unit_node(
    *,
    uid: str,
    manifest: PackManifest,
    doc_id: str,
    title: str,
    unit_kind: str,
    page: int | None,
    anchors: list[str],
    run_id: str,
    extra: dict[str, Any] | None = None,
) -> GraphNode:
    properties: dict[str, Any] = {
        "pack_id": manifest.pack_id,
        "track": manifest.track,
        "revision": manifest.revision,
        "title": title,
        "unit_kind": unit_kind,
        "anchors": list(anchors),
        "source_doc_id": doc_id,
        "has_full_text": True,
        "stub": False,
        "method": "deterministic",
        "learn_run_id": run_id,
    }
    if page is not None:
        properties["source_page"] = page
    if extra:
        properties.update(extra)
    return GraphNode(uid=uid, label="InfoUnit", properties=properties)


def build_pack(
    loaded: LoadedPack,
    *,
    run_id: str,
    anchor_exists: AnchorChecker | None = None,
) -> PackBuild:
    """Validate annotations and build nodes/edges/chunks for a loaded pack.

    Validation errors are collected in ``PackBuild.errors``; callers must not
    commit when non-empty. Use :func:`build_validated_pack` to raise directly.
    """
    manifest = loaded.manifest
    pack_node_uid = pack_uid(manifest.pack_id)
    build = PackBuild(loaded=loaded)
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    chunks: list[Chunk] = []
    documents: list[PackDocumentSummary] = []
    unit_anchors: dict[str, list[str]] = {}
    fact_chunks_info: list[tuple[PackFact, GenericUnit, LoadedPackDocument]] = []
    all_anchor_uids: set[str] = set()
    seen_fact_keys: set[str] = set()
    link_count = 0
    seen_unit_ids: dict[str, int] = {}

    def add_error(where: str, message: str) -> None:
        build.errors.append(f"{where}: {message}")

    for doc in loaded.documents:
        where = f"document {doc.ref.document_id}"
        units = build_document_units(
            doc.docling,
            pack_id=manifest.pack_id,
            document_title=doc.ref.title,
            used_ids=seen_unit_ids,
        )
        table_count = sum(1 for unit in units if unit.unit_kind == "table")
        if not units:
            add_error(where, "no content units found in Docling document")
            continue
        for unit in units:
            unit_anchors.setdefault(unit.uid, [])

        # --- links -----------------------------------------------------
        for link_index, link in enumerate(doc.annotations.links):
            anchor_problem = _anchor_error(link.target_uid, anchor_exists)
            if anchor_problem is not None:
                add_error(where, f"link[{link_index}] {anchor_problem}")
                continue
            matched_unit, problem = _resolve_unit(
                units, quote=link.quote, unit_heading=link.unit_heading
            )
            if matched_unit is None:
                add_error(where, f"link[{link_index}] -> {link.target_uid}: {problem}")
                continue
            unit_anchors[matched_unit.uid].append(link.target_uid)
            all_anchor_uids.add(link.target_uid)
            link_count += 1
            edges.append(
                GraphEdge(
                    source_uid=matched_unit.uid,
                    target_uid=link.target_uid,
                    edge_type="SUPPLEMENTS",
                    key=f"link:{link_index}:{link.relation}",
                    properties={
                        "pack_id": manifest.pack_id,
                        "track": manifest.track,
                        "revision": manifest.revision,
                        "relation": link.relation,
                        "quote": link.quote,
                        "evidence": link.quote,
                        "source_doc_id": doc.doc_id,
                        "method": "deterministic",
                        "learn_run_id": run_id,
                    },
                )
            )

        # --- facts -----------------------------------------------------
        doc_fact_count = 0
        for fact_index, fact in enumerate(doc.annotations.facts):
            fact_where = f"{where} fact[{fact_index}] {fact.key}"
            if fact.key in seen_fact_keys:
                add_error(fact_where, "duplicate fact key across pack documents")
                continue
            seen_fact_keys.add(fact.key)
            anchor_problems: list[str] = []
            for anchor in fact.anchors:
                problem = _anchor_error(anchor, anchor_exists)
                if problem is not None:
                    anchor_problems.append(problem)
            if anchor_problems:
                for problem in anchor_problems:
                    add_error(fact_where, problem)
                continue
            if not fact_grounded(fact):
                add_error(
                    fact_where,
                    f"value {fact.value!r} is not grounded in quote {fact.quote!r}",
                )
                continue
            matched_unit, problem = _resolve_unit(
                units, quote=fact.quote, unit_heading=fact.unit_heading
            )
            if matched_unit is None:
                add_error(fact_where, problem or "quote did not resolve to one unit")
                continue
            fact_chunks_info.append((fact, matched_unit, doc))
            all_anchor_uids.update(fact.anchors)
            doc_fact_count += 1
            for anchor in fact.anchors:
                edges.append(
                    GraphEdge(
                        source_uid=fact_uid(manifest.pack_id, fact.key),
                        target_uid=anchor,
                        edge_type="SUPPLEMENTS",
                        key=f"fact:{fact.key}:{anchor}",
                        properties={
                            "pack_id": manifest.pack_id,
                            "track": manifest.track,
                            "revision": manifest.revision,
                            "relation": "supplements",
                            "fact_key": fact.key,
                            "quote": fact.quote,
                            "evidence": fact.quote,
                            "source_doc_id": doc.doc_id,
                            "method": "deterministic",
                            "learn_run_id": run_id,
                        },
                    )
                )

        # --- unit nodes/chunks -----------------------------------------
        for unit in units:
            anchors = list(dict.fromkeys(unit_anchors.get(unit.uid, [])))
            page = unit.page_range[0] if unit.page_range is not None else None
            nodes.append(
                _info_unit_node(
                    uid=unit.uid,
                    manifest=manifest,
                    doc_id=doc.doc_id,
                    title=unit.heading,
                    unit_kind=unit.unit_kind,
                    page=page,
                    anchors=anchors,
                    run_id=run_id,
                    extra={"heading": unit.heading},
                )
            )
            chunks.append(
                Chunk(
                    uid=unit.uid,
                    doc_id=doc.doc_id,
                    statute_code=None,
                    entity_type="info_unit",
                    section_number=None,
                    title=unit.heading,
                    markdown_content=unit.markdown,
                    page_range=unit.page_range,
                    metadata=_unit_metadata(manifest, unit, anchors=anchors),
                )
            )
            edges.append(
                GraphEdge(
                    source_uid=pack_node_uid,
                    target_uid=unit.uid,
                    edge_type="CONTAINS",
                    key="CONTAINS",
                    properties={
                        "pack_id": manifest.pack_id,
                        "source_doc_id": doc.doc_id,
                        "learn_run_id": run_id,
                    },
                )
            )

        documents.append(
            PackDocumentSummary(
                document_id=doc.ref.document_id,
                title=doc.ref.title,
                doc_id=doc.doc_id,
                docling_sha256=doc.docling_sha256,
                annotations_sha256=doc.annotations_sha256,
                unit_count=len(units),
                fact_count=doc_fact_count,
                table_count=table_count,
            )
        )

    # --- fact nodes/chunks --------------------------------------------
    for fact, unit, doc in fact_chunks_info:
        uid = fact_uid(manifest.pack_id, fact.key)
        content = f'{fact.key} = {_format_fact_value(fact)}\nEvidence: "{fact.quote}"'
        page_range = unit.page_range
        nodes.append(
            _info_unit_node(
                uid=uid,
                manifest=manifest,
                doc_id=doc.doc_id,
                title=f"Fact: {fact.key}",
                unit_kind="fact",
                page=page_range[0] if page_range is not None else None,
                anchors=fact.anchors,
                run_id=run_id,
                extra={
                    "fact_key": fact.key,
                    "fact_value": fact.value,
                    "fact_unit": fact.unit,
                    "quote": fact.quote,
                },
            )
        )
        chunks.append(
            Chunk(
                uid=uid,
                doc_id=doc.doc_id,
                statute_code=None,
                entity_type="info_unit",
                section_number=None,
                title=f"Fact: {fact.key}",
                markdown_content=content,
                page_range=page_range,
                metadata=_fact_metadata(manifest, fact),
            )
        )
        edges.append(
            GraphEdge(
                source_uid=pack_node_uid,
                target_uid=uid,
                edge_type="CONTAINS",
                key="CONTAINS",
                properties={
                    "pack_id": manifest.pack_id,
                    "source_doc_id": doc.doc_id,
                    "learn_run_id": run_id,
                },
            )
        )

    # --- track-level anchor policy ------------------------------------
    if manifest.track == "mandatory" and not all_anchor_uids:
        add_error(
            "pack",
            "mandatory pack must anchor to at least one existing statutory UID",
        )
    if manifest.track == "developmental" and not all_anchor_uids:
        build.warnings.append(
            "developmental pack has no statutory anchors; it will be searchable as content only"
        )

    build.unit_count = sum(1 for chunk in chunks if chunk.metadata.unit_kind != "fact")
    build.fact_count = sum(1 for chunk in chunks if chunk.metadata.unit_kind == "fact")
    build.table_count = sum(1 for chunk in chunks if chunk.metadata.unit_kind == "table")
    build.anchor_count = len(all_anchor_uids)

    # --- pack node (inserted first) -----------------------------------
    pack_node = GraphNode(
        uid=pack_node_uid,
        label="InfoPack",
        properties={
            "pack_id": manifest.pack_id,
            "track": manifest.track,
            "title": manifest.title,
            "revision": manifest.revision,
            "issuer": manifest.issuer,
            "summary": manifest.summary,
            "fingerprint": loaded.fingerprint,
            "manifest_sha256": loaded.manifest_sha256,
            "statute_codes": manifest.statute_codes,
            "documents": [summary.model_dump(mode="json") for summary in documents],
            "unit_count": build.unit_count,
            "fact_count": build.fact_count,
            "anchor_count": build.anchor_count,
            "has_full_text": True,
            "stub": False,
            "method": "deterministic",
            "learn_run_id": run_id,
        },
    )
    nodes.insert(0, pack_node)

    package_nodes: dict[str, GraphNode] = {}
    for node in nodes:
        package_nodes[node.uid] = node
    build.nodes = list(package_nodes.values())
    build.edges = edges
    build.chunks = chunks
    build.documents = documents
    build.counts = {
        "documents": len(documents),
        "units": build.unit_count,
        "tables": build.table_count,
        "facts": build.fact_count,
        "links": link_count,
        "anchors": build.anchor_count,
        "nodes": len(build.nodes),
        "edges": len(build.edges),
        "chunks": len(build.chunks),
    }
    return build


def build_validated_pack(
    loaded: LoadedPack,
    *,
    run_id: str,
    anchor_exists: AnchorChecker | None = None,
) -> PackBuild:
    """Build a pack and raise :class:`PackValidationError` on any error."""
    build = build_pack(loaded, run_id=run_id, anchor_exists=anchor_exists)
    if build.errors:
        raise PackValidationError(build.errors)
    return build


def build_info_pack_record(build: PackBuild, *, run_id: str) -> InfoPackRecord:
    """Create the registry record for a validated build."""
    manifest = build.loaded.manifest
    return InfoPackRecord(
        pack_id=manifest.pack_id,
        track=manifest.track,
        title=manifest.title,
        revision=manifest.revision,
        issuer=manifest.issuer,
        summary=manifest.summary,
        fingerprint=build.loaded.fingerprint,
        manifest_sha256=build.loaded.manifest_sha256,
        statute_codes=list(manifest.statute_codes),
        documents=[summary.model_dump(mode="json") for summary in build.documents],
        unit_count=build.unit_count,
        fact_count=build.fact_count,
        anchor_count=build.anchor_count,
        chunk_uids=[chunk.uid for chunk in build.chunks],
        node_uids=[node.uid for node in build.nodes],
        learn_run_id=run_id,
        learned_at=utcnow(),
    )


def build_validation_report(build: PackBuild, *, status: str = "valid") -> PackReport:
    """Create a report model from a built (possibly invalid) pack."""
    manifest = build.loaded.manifest
    return PackReport(
        pack_id=manifest.pack_id,
        track=manifest.track,
        revision=manifest.revision,
        title=manifest.title,
        fingerprint=build.loaded.fingerprint,
        status=status,  # type: ignore[arg-type]
        counts=dict(build.counts),
        warnings=list(build.warnings),
        errors=list(build.errors),
        documents=list(build.documents),
    )


__all__ = [
    "AnchorChecker",
    "PackBuild",
    "build_info_pack_record",
    "build_pack",
    "build_validated_pack",
    "build_validation_report",
    "fact_grounded",
    "fact_uid",
    "pack_uid",
]
