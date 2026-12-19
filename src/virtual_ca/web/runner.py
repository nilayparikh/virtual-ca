"""uvicorn runner for ``virtual-ca ui``: app wiring, banner, browser open.

Imported lazily by the CLI so the base install (without the ``[web]`` extra)
still works; importing this module requires FastAPI/uvicorn to be available.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from typing import Any, TextIO

from virtual_ca.app import VirtualCA
from virtual_ca.config import Settings
from virtual_ca.web import UiOptions, is_loopback_host

logger = logging.getLogger(__name__)


def ui_url(host: str, port: int) -> str:
    """Human/browser URL for a bind host and port (wildcard hosts → loopback)."""
    display = host.strip()
    if display in ("0.0.0.0", "::"):
        display = "127.0.0.1"
    display = display.strip("[]")
    if ":" in display:
        display = f"[{display}]"
    return f"http://{display}:{port}/"


def open_browser_when_ready(
    server: Any,
    url: str,
    opener: Callable[[str], Any] | None = None,
    *,
    err: TextIO | None = None,
    timeout: float = 10.0,
    poll_interval: float = 0.05,
) -> threading.Thread:
    """Start a daemon thread that opens ``url`` once ``server.started`` is true."""
    open_fn = opener if opener is not None else webbrowser.open
    err_stream = err if err is not None else sys.stderr

    def worker() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if getattr(server, "started", False):
                try:
                    open_fn(url)
                except Exception as exc:  # pragma: no cover - platform opener
                    err_stream.write(f"virtual-ca ui: warning: could not open browser: {exc}\n")
                return
            if getattr(server, "should_exit", False):
                return
            time.sleep(poll_interval)
        err_stream.write(
            "virtual-ca ui: warning: timed out waiting for the server to start; "
            f"open {url} manually\n"
        )

    thread = threading.Thread(target=worker, name="virtual-ca-open-browser", daemon=True)
    thread.start()
    return thread


def run_ui_server(
    settings: Settings,
    options: UiOptions,
    *,
    virtual_ca_factory: Callable[[Settings], VirtualCA] = VirtualCA,
    server_factory: Callable[[Any, str, int, Settings], int] | None = None,
    browser_open: Callable[[str], Any] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Build the app and run it with uvicorn until interrupted.

    Returns the process exit code. ``server_factory`` is injectable for tests
    (it receives the ASGI app, host, port, settings). Bind failures return a
    non-zero code with a friendly message.
    """
    from virtual_ca.web.server import create_app

    out_stream = out if out is not None else sys.stdout
    err_stream = err if err is not None else sys.stderr
    url = ui_url(options.host, options.port)
    virtual_ca = virtual_ca_factory(settings)
    app = create_app(virtual_ca, allow_thinking=options.allow_thinking)

    out_stream.write(f"Virtual CA UI: {url}\n")
    if options.allow_thinking:
        out_stream.write("thinking diagnostics: enabled (ephemeral; unverified; not stored)\n")
    else:
        out_stream.write(
            "thinking diagnostics: disabled (restart with --allow-thinking or "
            "WEB_ALLOW_THINKING=true to enable)\n"
        )
    if not is_loopback_host(options.host):
        err_stream.write(
            f"warning: binding to non-loopback host {options.host!r}; the UI has no "
            "authentication — use --allow-remote only on trusted networks\n"
        )
    out_stream.flush()
    err_stream.flush()

    try:
        if server_factory is not None:
            try:
                return int(server_factory(app, options.host, options.port, settings))
            except OSError as exc:
                err_stream.write(f"virtual-ca ui: error: server failed to start: {exc}\n")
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
        if options.open_browser:
            open_browser_when_ready(server, url, browser_open, err=err_stream)
        try:
            server.run()
        except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
            return 0
        except SystemExit as exc:  # uvicorn exits non-zero on bind failure
            raw_code = exc.code
            code = raw_code if isinstance(raw_code, int) else 1
            if code != 0:
                err_stream.write(
                    f"virtual-ca ui: error: could not start server on "
                    f"{options.host}:{options.port} (is the port already in use?)\n"
                )
            return code
        except OSError as exc:
            err_stream.write(f"virtual-ca ui: error: server failed to start: {exc}\n")
            return 1
        return 0
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        return 0
    finally:
        try:
            asyncio.run(virtual_ca.close())
        except RuntimeError:  # pragma: no cover - already inside a running loop
            logger.debug("could not close VirtualCA in finally (loop already running)")
