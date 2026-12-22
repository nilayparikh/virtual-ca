"""Tests for the ``mcp`` CLI subcommand: parser, gates, lazy import, forwarding."""

from __future__ import annotations

import io
import sys
from typing import Any

import pytest

import virtual_ca.mcp.runner as mcp_runner_module
from tests.unit.serving.helpers import make_settings
from virtual_ca import cli
from virtual_ca.cli import build_parser, main, run_mcp_command
from virtual_ca.mcp import McpOptions


def test_mcp_parser_defaults_and_flags() -> None:
    parser = build_parser()
    defaults = parser.parse_args(["mcp"])
    assert defaults.command == "mcp"
    assert defaults.host is None
    assert defaults.port is None
    assert defaults.allow_remote is False

    flagged = parser.parse_args(["mcp", "--host", "0.0.0.0", "--port", "8765", "--allow-remote"])
    assert flagged.host == "0.0.0.0"
    assert flagged.port == 8765
    assert flagged.allow_remote is True

    for unsupported in ("--open", "--allow-thinking"):
        with pytest.raises(SystemExit):
            parser.parse_args(["mcp", unsupported])


@pytest.mark.parametrize("raw", ["0", "65536", "-1", "abc", "8000.5"])
def test_mcp_parser_rejects_invalid_ports(raw: str) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["mcp", "--port", raw])


@pytest.mark.parametrize("raw", ["1", "65535"])
def test_mcp_parser_accepts_port_bounds(raw: str) -> None:
    assert build_parser().parse_args(["mcp", "--port", raw]).port == int(raw)


def test_run_mcp_command_defaults_from_settings() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp"])
    received: list[tuple[Any, McpOptions]] = []

    def runner(effective: Any, options: McpOptions) -> int:
        received.append((effective, options))
        return 7

    assert run_mcp_command(args, settings, server_runner=runner) == 7
    assert received == [(settings, McpOptions(host="127.0.0.1", port=8001, allow_remote=False))]


def test_run_mcp_command_flags_override_settings() -> None:
    settings = make_settings(mcp_host="0.0.0.0", mcp_port=8001)
    args = build_parser().parse_args(["mcp", "--host", " 127.0.0.1 ", "--port", "9001"])
    received: list[McpOptions] = []
    assert (
        run_mcp_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received == [McpOptions(host="127.0.0.1", port=9001, allow_remote=False)]


def test_run_mcp_command_settings_host_and_allow_remote() -> None:
    settings = make_settings(mcp_host="0.0.0.0", mcp_port=9002)
    args = build_parser().parse_args(["mcp", "--allow-remote"])
    received: list[McpOptions] = []
    assert (
        run_mcp_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received == [McpOptions(host="0.0.0.0", port=9002, allow_remote=True)]


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.50", "example.local"])
def test_run_mcp_command_refuses_remote_without_flag(host: str) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp", "--host", host])
    called = False

    def runner(_settings: Any, _options: McpOptions) -> int:
        nonlocal called
        called = True
        return 0

    err = io.StringIO()
    assert run_mcp_command(args, settings, server_runner=runner, err=err) == 2
    assert called is False
    message = err.getvalue()
    assert message == (
        f"virtual-ca mcp: error: refusing to bind non-loopback host {host!r} "
        "without --allow-remote (the MCP server has no authentication)\n"
    )


def test_run_mcp_command_refuses_remote_settings_host_without_flag() -> None:
    settings = make_settings(mcp_host="192.168.1.50")
    args = build_parser().parse_args(["mcp"])
    err = io.StringIO()
    assert run_mcp_command(args, settings, server_runner=lambda _s, _o: 0, err=err) == 2
    assert "refusing to bind non-loopback host '192.168.1.50'" in err.getvalue()
    assert "no authentication" in err.getvalue()


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.0.2", "::1", "[::1]"])
def test_run_mcp_command_allows_loopback_hosts(host: str) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp", "--host", host])
    received: list[McpOptions] = []
    assert (
        run_mcp_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received[0].host == host
    assert received[0].allow_remote is False


def test_run_mcp_command_rejects_blank_host() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp", "--host", "   "])
    err = io.StringIO()
    called = False

    def runner(_settings: Any, _options: McpOptions) -> int:
        nonlocal called
        called = True
        return 0

    assert run_mcp_command(args, settings, server_runner=runner, err=err) == 2
    assert called is False
    assert err.getvalue() == "virtual-ca mcp: error: host must not be empty\n"


def test_run_mcp_command_lazy_import_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp", "--port", "8765"])
    monkeypatch.setitem(sys.modules, "virtual_ca.mcp.runner", None)
    err = io.StringIO()
    assert run_mcp_command(args, settings, err=err) == 2
    message = err.getvalue()
    assert message.startswith("virtual-ca mcp: error: MCP dependencies are not installed (")
    assert 'Install them with: pip install -e ".[mcp]"' in message


def test_run_mcp_command_lazy_default_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp", "--port", "8765"])
    received: list[tuple[Any, McpOptions]] = []

    def fake_server(effective: Any, options: McpOptions) -> int:
        received.append((effective, options))
        return 3

    monkeypatch.setattr(mcp_runner_module, "run_mcp_server", fake_server)
    assert run_mcp_command(args, settings) == 3
    assert received == [(settings, McpOptions(host="127.0.0.1", port=8765, allow_remote=False))]


def test_run_mcp_command_propagates_exit_code() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp"])
    assert run_mcp_command(args, settings, server_runner=lambda _s, _o: 1) == 1


def test_run_mcp_command_handles_keyboard_interrupt() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["mcp"])

    def interrupted(_settings: Any, _options: McpOptions) -> int:
        raise KeyboardInterrupt

    assert run_mcp_command(args, settings, server_runner=interrupted) == 0


def test_main_dispatches_mcp_subcommand(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    received: list[tuple[Any, Any]] = []

    monkeypatch.setattr(cli, "get_settings", lambda: settings)

    def fake_run(args: Any, effective: Any) -> int:
        received.append((args, effective))
        return 0

    monkeypatch.setattr(cli, "run_mcp_command", fake_run)
    assert main(["mcp", "--port", "8765", "--allow-remote"]) == 0
    assert len(received) == 1
    args, effective = received[0]
    assert effective is settings
    assert args.command == "mcp"
    assert args.port == 8765
    assert args.host is None
    assert args.allow_remote is True
