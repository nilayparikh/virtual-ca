"""uvicorn runner for ``virtual-ca mcp``: app wiring, banner, shutdown.

Imported lazily by the CLI so the base install (without the ``[mcp]`` extra)
still works; importing this module requires the MCP SDK and Starlette to be
available (importing it without the extra raises ``ImportError``, which the CLI
turns into an install hint).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from typing import Any, TextIO

from virtual_ca.app import VirtualCA
from virtual_ca.config import Settings
from virtual_ca.mcp import McpOptions, is_loopback_host
from virtual_ca.mcp.server import build_transport_security, create_mcp_app

logger = logging.getLogger(__name__)


def mcp_url(host: str, port: int) -> str:
    """Endpoint URL for a bind host and port (wildcard hosts → loopback)."""
    display = host.strip()
    if display in ("0.0.0.0", "::", "[::]"):
        display = "127.0.0.1"
    display = display.strip("[]")
    if ":" in display:
        display = f"[{display}]"
    return f"http://{display}:{port}/mcp"


def run_mcp_server(
    settings: Settings,
    options: McpOptions,
    *,
    virtual_ca_factory: Callable[[Settings], VirtualCA] = VirtualCA,
    server_factory: Callable[[Any, str, int, Settings], int] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Build the MCP app and run it with uvicorn until interrupted.

    Returns the process exit code. ``server_factory`` is injectable for tests
    (it receives the ASGI app, host, port, settings). Bind failures return a
    non-zero code with a friendly message; ``VirtualCA`` is always closed.
    """
    out_stream = out if out is not None else sys.stdout
    err_stream = err if err is not None else sys.stderr
    url = mcp_url(options.host, options.port)
    virtual_ca = virtual_ca_factory(settings)
    app = create_mcp_app(virtual_ca, settings=settings, host=options.host)

    out_stream.write(f"Virtual CA MCP: {url}\n")
    out_stream.write("transport: Streamable HTTP (stateless, JSON responses)\n")
    if settings.llm_enabled:
        out_stream.write(f"LLM: enabled ({settings.llm_model})\n")
    else:
        out_stream.write("LLM: disabled (ask unavailable; retrieval tools only)\n")
    if not is_loopback_host(options.host):
        err_stream.write(
            f"warning: binding to non-loopback host {options.host!r}; the MCP server has no "
            "authentication — use --allow-remote only on trusted networks\n"
        )
        security = build_transport_security(settings, options.host)
        if not security.enable_dns_rebinding_protection:
            err_stream.write(
                "warning: wildcard bind without MCP_ALLOWED_HOSTS disables the MCP SDK "
                "Host/Origin check; trusted networks only\n"
            )
    out_stream.flush()
    err_stream.flush()

    try:
        if server_factory is not None:
            try:
                return int(server_factory(app, options.host, options.port, settings))
            except OSError as exc:
                err_stream.write(f"virtual-ca mcp: error: server failed to start: {exc}\n")
                return 1

        import uvicorn

        config = uvicorn.Config(
            app,
            host=options.host,
            port=options.port,
            log_level=settings.log_level.lower(),
            access_log=False,
            timeout_graceful_shutdown=3,
        )
        server = uvicorn.Server(config)
        try:
            server.run()
        except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
            return 0
        except SystemExit as exc:  # uvicorn exits non-zero on bind failure
            raw_code = exc.code
            code = raw_code if isinstance(raw_code, int) else 1
            if code != 0:
                err_stream.write(
                    f"virtual-ca mcp: error: could not start server on "
                    f"{options.host}:{options.port} (is the port already in use?)\n"
                )
            return code
        except OSError as exc:
            err_stream.write(f"virtual-ca mcp: error: server failed to start: {exc}\n")
            return 1
        return 0
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        return 0
    finally:
        try:
            asyncio.run(virtual_ca.close())
        except RuntimeError:  # pragma: no cover - already inside a running loop
            logger.debug("could not close VirtualCA in finally (loop already running)")
