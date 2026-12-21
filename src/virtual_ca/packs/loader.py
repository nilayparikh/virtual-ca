"""Safe pack directory/zip loading, manifest validation and content fingerprinting."""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from virtual_ca.documents.formats import unwrap_docling
from virtual_ca.packs.models import (
    PackAnnotations,
    PackDocumentRef,
    PackLoadError,
    PackManifest,
)
from virtual_ca.packs.paths import validate_relative_path, validate_zip_member_name

_FINGERPRINT_DOMAIN = b"virtual-ca-info-pack-v1\0"


class _PackSource:
    """Read files from a pack directory or safe zip archive."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._root: Path | None = None
        self._zip: zipfile.ZipFile | None = None
        self._names: set[str] = set()
        if path.is_dir():
            self._root = path.resolve()
            return
        if not path.is_file():
            raise PackLoadError(f"pack path does not exist: {path}")
        if not zipfile.is_zipfile(path):
            raise PackLoadError(f"pack must be a directory or .zip archive: {path}")
        try:
            archive = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise PackLoadError(f"cannot open pack archive {path}: {exc}") from exc
        try:
            for info in archive.infolist():
                if info.is_dir():
                    try:
                        validate_zip_member_name(info.filename.rstrip("/") + "/")
                    except ValueError as exc:
                        raise PackLoadError(
                            f"unsafe archive directory {info.filename!r}: {exc}"
                        ) from exc
                    dir_first = info.filename.rstrip("/").split("/", 1)[0]
                    if dir_first not in ("documents",):
                        raise PackLoadError(f"unexpected archive entry: {info.filename!r}")
                    continue
                try:
                    safe = validate_relative_path(info.filename.rstrip("/"))
                except ValueError as exc:
                    raise PackLoadError(f"unsafe archive entry {info.filename!r}: {exc}") from exc
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise PackLoadError(f"archive entry is a symlink: {info.filename!r}")
                first = safe.split("/", 1)[0]
                if first not in ("pack.json", "README.md", "documents"):
                    raise PackLoadError(f"unexpected archive entry: {info.filename!r}")
                self._names.add(safe)
        except Exception:
            archive.close()
            raise
        self._zip = archive

    def read_bytes(self, relative_path: str) -> bytes:
        safe = validate_relative_path(relative_path)
        if self._zip is not None:
            if safe not in self._names:
                raise PackLoadError(f"missing pack file: {safe}")
            try:
                return self._zip.read(safe)
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                raise PackLoadError(f"cannot read pack file {safe}: {exc}") from exc
        assert self._root is not None
        raw_target = self._root / safe
        try:
            resolved = raw_target.resolve()
            resolved.relative_to(self._root)
        except (OSError, ValueError) as exc:
            raise PackLoadError(f"pack path escapes the pack directory: {safe}") from exc
        if raw_target.is_symlink():
            raise PackLoadError(f"pack path must not be a symlink: {safe}")
        if not resolved.is_file():
            raise PackLoadError(f"missing pack file: {safe}")
        try:
            return resolved.read_bytes()
        except OSError as exc:
            raise PackLoadError(f"cannot read pack file {safe}: {exc}") from exc

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def __enter__(self) -> _PackSource:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


@dataclass(frozen=True)
class LoadedPackDocument:
    """A validated document entry with parsed Docling JSON and annotations."""

    ref: PackDocumentRef
    doc_id: str
    docling_sha256: str
    annotations_sha256: str | None
    docling: dict[str, Any]
    annotations: PackAnnotations


@dataclass(frozen=True)
class LoadedPack:
    """A fully loaded, parsed and fingerprinted pack (not yet anchor-validated)."""

    manifest: PackManifest
    manifest_sha256: str
    fingerprint: str
    documents: list[LoadedPackDocument]


def _parse_json_object(raw: bytes, label: str) -> dict[str, Any]:
    try:
        payload: Any = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackLoadError(f"cannot parse {label}: {exc}") from exc
    if not isinstance(payload, dict):
        raise PackLoadError(f"{label} must contain a JSON object")
    return payload


def _manifest_errors(exc: ValidationError) -> str:
    messages: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()))
        messages.append(f"{location}: {error.get('msg', 'invalid value')}")
    return "; ".join(messages)


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


def _pack_doc_id(pack_id: str, document_id: str, docling_sha256: str) -> str:
    seed = f"pack\0{pack_id}\0{document_id}\0{docling_sha256}".encode()
    return hashlib.sha256(seed).hexdigest()[:16]


def load_pack(path: Path | str) -> LoadedPack:
    """Safely load ``pack.json``, referenced Docling JSON and annotations.

    Raises:
        PackLoadError: for missing/unsafe files, invalid JSON or manifest schema
            errors. Semantic anchor/quote/fact validation happens in the builder.
    """
    pack_path = Path(path)
    try:
        with _PackSource(pack_path) as source:
            manifest_raw = source.read_bytes("pack.json")
            manifest_payload = _parse_json_object(manifest_raw, "pack.json")
            try:
                manifest = PackManifest.model_validate(manifest_payload)
            except ValidationError as exc:
                raise PackLoadError(f"invalid pack.json: {_manifest_errors(exc)}") from exc

            manifest_sha256 = hashlib.sha256(_canonical_json(manifest_payload)).hexdigest()
            hasher = hashlib.sha256()
            hasher.update(_FINGERPRINT_DOMAIN)
            hasher.update(manifest_sha256.encode("ascii"))
            documents: list[LoadedPackDocument] = []
            for ref in manifest.documents:
                docling_raw = source.read_bytes(ref.docling)
                docling_payload = _parse_json_object(docling_raw, ref.docling)
                unwrapped = unwrap_docling(docling_payload)
                if unwrapped.document is None:
                    raise PackLoadError(
                        f"{ref.docling}: expected a DoclingDocument (raw or wrapped)"
                    )
                docling_sha256 = hashlib.sha256(docling_raw).hexdigest()
                annotations = PackAnnotations()
                annotations_sha256: str | None = None
                if ref.annotations is not None:
                    annotations_raw = source.read_bytes(ref.annotations)
                    annotations_payload = _parse_json_object(annotations_raw, ref.annotations)
                    try:
                        annotations = PackAnnotations.model_validate(annotations_payload)
                    except ValidationError as exc:
                        raise PackLoadError(
                            f"invalid {ref.annotations}: {_manifest_errors(exc)}"
                        ) from exc
                    annotations_sha256 = hashlib.sha256(annotations_raw).hexdigest()
                doc_id = _pack_doc_id(manifest.pack_id, ref.document_id, docling_sha256)
                hasher.update(b"\0doc\0")
                hasher.update(ref.document_id.encode("utf-8"))
                hasher.update(b"\0")
                hasher.update(doc_id.encode("ascii"))
                hasher.update(b"\0")
                hasher.update(docling_sha256.encode("ascii"))
                hasher.update(b"\0")
                hasher.update((annotations_sha256 or "").encode("ascii"))
                documents.append(
                    LoadedPackDocument(
                        ref=ref,
                        doc_id=doc_id,
                        docling_sha256=docling_sha256,
                        annotations_sha256=annotations_sha256,
                        docling=unwrapped.document,
                        annotations=annotations,
                    )
                )
            return LoadedPack(
                manifest=manifest,
                manifest_sha256=manifest_sha256,
                fingerprint=hasher.hexdigest(),
                documents=documents,
            )
    except OSError as exc:
        raise PackLoadError(f"cannot access pack {pack_path}: {exc}") from exc


__all__ = [
    "LoadedPack",
    "LoadedPackDocument",
    "_canonical_json",
    "_pack_doc_id",
    "load_pack",
]
