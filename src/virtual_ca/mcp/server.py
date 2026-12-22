"""Streamable HTTP app for the local MCP server.

The outer Starlette app mounts the SDK's stateless JSON Streamable HTTP app at
``/mcp``, runs the SDK session manager in its lifespan, and closes the shared
:class:`VirtualCA` on shutdown. A tiny ``GET /`` index is available for human
discoverability; all other paths are handled by the MCP app or return 404.

Security is transport-level only: no authentication, loopback by default, SDK
DNS-rebinding Host/Origin allowlists, a 256 KiB body limit, strict response
headers and a generic JSON-RPC-shaped 500 for unexpected ASGI errors.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from virtual_ca import __version__
from virtual_ca.app import VirtualCA
from virtual_ca.config import Settings
from virtual_ca.mcp import MAX_REQUEST_BODY_BYTES, MCP_PATH, is_loopback_host
from virtual_ca.mcp.prompts import SERVER_INSTRUCTIONS, prompt_functions
from virtual_ca.mcp.resources import register_resources
from virtual_ca.mcp.tools import register_tools

logger = logging.getLogger(__name__)

_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
)

_GENERIC_ERROR = {
    "jsonrpc": "2.0",
    "id": None,
    "error": {"code": -32603, "message": "internal server error"},
}

_LOOPBACK_HOSTS = (
    "127.0.0.1",
    "127.0.0.1:*",
    "localhost",
    "localhost:*",
    "[::1]",
    "[::1]:*",
)
_LOOPBACK_ORIGINS = (
    "http://127.0.0.1",
    "http://127.0.0.1:*",
    "http://localhost",
    "http://localhost:*",
    "http://[::1]",
    "http://[::1]:*",
)


class McpGuardMiddleware:
    """Add security headers and turn unexpected ASGI errors into a generic 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                raw_headers = list(message.get("headers", []))
                existing = {key.decode("latin-1").lower() for key, _ in raw_headers}
                for name, value in _SECURITY_HEADERS:
                    if name.lower() not in existing:
                        raw_headers.append((name.encode("latin-1"), value.encode("latin-1")))
                if "cache-control" not in existing:
                    raw_headers.append((b"cache-control", b"no-store"))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            logger.exception("unhandled MCP server error")
            # A response that already started (e.g. a broken stream) cannot be
            # replaced by the generic 500; log and stop instead of re-raising.
            if response_started:
                return
            response = JSONResponse(_GENERIC_ERROR, status_code=500)
            await response(scope, receive, send_with_headers)


def _host_patterns(host: str) -> tuple[str, ...]:
    """Host-header patterns for one concrete bind host (IPv6 gets brackets)."""
    display = host.strip().strip("[]")
    if not display:
        return ()
    if ":" in display:
        display = f"[{display}]"
    return (display, f"{display}:*")


def build_transport_security(
    settings: Settings,
    host: str,
) -> TransportSecuritySettings:
    """Build the SDK DNS-rebinding allowlist for one bind host.

    Loopback binds always allow the loopback hosts/origins. Non-loopback binds
    add the concrete bind host and any comma-separated ``MCP_ALLOWED_HOSTS`` /
    ``MCP_ALLOWED_ORIGINS`` entries. A wildcard bind without extra hosts turns
    the SDK Host/Origin check off (the CLI/runner print a prominent warning).
    """
    allowed_hosts = list(_LOOPBACK_HOSTS)
    allowed_origins = list(_LOOPBACK_ORIGINS)
    if is_loopback_host(host):
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        )

    wildcard = host.strip() in ("0.0.0.0", "::", "[::]")
    extra_hosts = [item.strip() for item in settings.mcp_allowed_hosts.split(",") if item.strip()]
    extra_origins = [
        item.strip() for item in settings.mcp_allowed_origins.split(",") if item.strip()
    ]
    if wildcard and not extra_hosts:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    if not wildcard:
        allowed_hosts.extend(_host_patterns(host))
        display = host.strip().strip("[]")
        if ":" in display:
            display = f"[{display}]"
        allowed_origins.extend((f"http://{display}", f"http://{display}:*"))
    allowed_hosts.extend(extra_hosts)
    allowed_origins.extend(extra_origins)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


def register_prompts(server: MCPServer) -> None:
    """Register the 3 static MCP prompt templates."""
    for name, title, description, fn in prompt_functions():
        server.prompt(name=name, title=title, description=description)(fn)


def create_mcp_server(
    virtual_ca: VirtualCA,
    *,
    settings: Settings | None = None,
) -> MCPServer:
    """Build the MCP server with all tools/resources/prompts registered."""
    effective_settings = settings if settings is not None else virtual_ca.settings
    server = MCPServer(
        name="virtual-ca",
        title="Virtual CA",
        description=(
            "Local GraphRAG knowledge base for Indian Income Tax statutes "
            "(Income-tax Act 2025 / Rules 2026 plus prior-law stubs) and supplemental "
            "Information Packs."
        ),
        instructions=SERVER_INSTRUCTIONS,
        version=__version__,
    )
    session_locks = register_tools(server, virtual_ca, settings=effective_settings)
    server.__dict__["session_locks"] = session_locks
    register_resources(server, virtual_ca, settings=effective_settings)
    register_prompts(server)
    return server


def create_mcp_app(
    virtual_ca: VirtualCA,
    *,
    settings: Settings | None = None,
    host: str | None = None,
    transport_security: TransportSecuritySettings | None = None,
) -> Starlette:
    """Build the outer Starlette app for ``virtual-ca mcp``.

    ``host`` is the bind host used for the DNS-rebinding allowlist (defaults to
    ``MCP_HOST``); tests may inject explicit ``transport_security`` settings.
    """
    effective_settings = settings if settings is not None else virtual_ca.settings
    bind_host = (host or effective_settings.mcp_host or "127.0.0.1").strip()
    security = (
        transport_security
        if transport_security is not None
        else build_transport_security(effective_settings, bind_host)
    )
    server = create_mcp_server(virtual_ca, settings=effective_settings)
    mcp_http_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        max_request_body_size=MAX_REQUEST_BODY_BYTES,
        transport_security=security,
        host=bind_host,
    )
    session_manager = server.session_manager

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        try:
            async with session_manager.run():
                yield
        finally:
            await virtual_ca.close()

    async def index(_request: Request) -> JSONResponse:
        return JSONResponse({"name": "virtual-ca", "version": __version__, "endpoint": MCP_PATH})

    app = Starlette(
        routes=[
            Route("/", index, methods=["GET"]),
            Mount("/", app=mcp_http_app),
        ],
        lifespan=lifespan,
    )
    app.state.virtual_ca = virtual_ca
    app.state.mcp_server = server
    app.state.session_locks = getattr(server, "session_locks", {})
    app.add_middleware(McpGuardMiddleware)
    return app


__all__ = [
    "McpGuardMiddleware",
    "build_transport_security",
    "create_mcp_app",
    "create_mcp_server",
    "register_prompts",
]
