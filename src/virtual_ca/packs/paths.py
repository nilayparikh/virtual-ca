"""Path-safety helpers for information pack manifests and archives."""

from __future__ import annotations

from pathlib import PurePosixPath


def validate_relative_path(value: str) -> str:
    """Return a normalized POSIX relative path, rejecting traversal/absolute forms."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("path must be a non-empty relative path")
    if "\\" in value:
        raise ValueError("path must use '/' separators (backslashes are not allowed)")
    path = PurePosixPath(value)
    if path.is_absolute():
        raise ValueError("absolute paths are not allowed")
    parts = path.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError("path must not contain '.' or '..' segments")
    if ":" in parts[0]:
        raise ValueError("drive-qualified paths are not allowed")
    return path.as_posix()


def validate_zip_member_name(name: str) -> None:
    """Reject unsafe archive member names (absolute/traversal/backslash)."""
    raw = name[:-1] if name.endswith("/") else name
    if not raw:
        raise ValueError("empty archive entry name")
    validate_relative_path(raw)
