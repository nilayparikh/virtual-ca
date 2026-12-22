"""Local MCP server package (optional ``[mcp]`` extra, served by ``virtual-ca mcp``).

This package's ``__init__`` deliberately imports only the standard library so
CLI help and option validation work even when the MCP SDK is not installed;
:mod:`virtual_ca.mcp.server` and :mod:`virtual_ca.mcp.runner` are imported
lazily by the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass

from virtual_ca.net import is_loopback_host

MCP_PATH = "/mcp"
MAX_REQUEST_BODY_BYTES = 262144
BLOCK_CONTENT_CHARS = 1600
MAX_UID_CHARS = 128


@dataclass(frozen=True)
class McpOptions:
    """Resolved options for one ``virtual-ca mcp`` server run."""

    host: str
    port: int
    allow_remote: bool = False


__all__ = [
    "BLOCK_CONTENT_CHARS",
    "MAX_REQUEST_BODY_BYTES",
    "MAX_UID_CHARS",
    "MCP_PATH",
    "McpOptions",
    "is_loopback_host",
]
