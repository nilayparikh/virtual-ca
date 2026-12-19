"""Local web UI package (optional ``[web]`` extra, served by ``virtual-ca ui``).

This package's ``__init__`` deliberately imports only the standard library so
CLI help and option validation work even when FastAPI/uvicorn are not
installed; :mod:`virtual_ca.web.server` and :mod:`virtual_ca.web.runner` are
imported lazily by the CLI.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass


@dataclass(frozen=True)
class UiOptions:
    """Resolved options for one ``virtual-ca ui`` server run."""

    host: str
    port: int
    open_browser: bool = False
    allow_remote: bool = False
    allow_thinking: bool = False


def is_loopback_host(host: str) -> bool:
    """Return True for loopback hosts (``localhost``, ``127.0.0.0/8``, ``::1``)."""
    normalized = host.strip().strip("[]").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


__all__ = ["UiOptions", "is_loopback_host"]
