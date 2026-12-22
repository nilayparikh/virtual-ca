"""Network helpers shared by the optional local transports (web UI, MCP server).

Standard library only, so CLI option validation works regardless of whether the
optional ``[web]`` / ``[mcp]`` extras are installed.
"""

from __future__ import annotations

import ipaddress


def is_loopback_host(host: str) -> bool:
    """Return True for loopback hosts (``localhost``, ``127.0.0.0/8``, ``::1``)."""
    normalized = host.strip().strip("[]").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


__all__ = ["is_loopback_host"]
