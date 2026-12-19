"""Tests for the ``ui`` CLI subcommand: parser, gates, lazy import, forwarding."""

from __future__ import annotations

import io
import sys
from typing import Any

import pytest

import virtual_ca.web.runner as runner_module
from tests.unit.serving.helpers import make_settings
from virtual_ca import cli
from virtual_ca.cli import build_parser, main, run_ui_command
from virtual_ca.web import UiOptions


def test_ui_parser_defaults_and_flags() -> None:
    parser = build_parser()
    defaults = parser.parse_args(["ui"])
    assert defaults.command == "ui"
    assert defaults.host is None
    assert defaults.port is None
    assert defaults.open is False
    assert defaults.allow_thinking is False
    assert defaults.allow_remote is False

    flagged = parser.parse_args(
        [
            "ui",
            "--host",
            "0.0.0.0",
            "--port",
            "8765",
            "--open",
            "--allow-thinking",
            "--allow-remote",
        ]
    )
    assert flagged.host == "0.0.0.0"
    assert flagged.port == 8765
    assert flagged.open is True
    assert flagged.allow_thinking is True
    assert flagged.allow_remote is True


@pytest.mark.parametrize("raw", ["0", "65536", "-1", "abc", "8000.5"])
def test_ui_parser_rejects_invalid_ports(raw: str) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["ui", "--port", raw])


@pytest.mark.parametrize("raw", ["1", "65535"])
def test_ui_parser_accepts_port_bounds(raw: str) -> None:
    assert build_parser().parse_args(["ui", "--port", raw]).port == int(raw)


def test_run_ui_command_defaults_from_settings() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui"])
    received: list[tuple[Any, UiOptions]] = []

    def runner(effective: Any, options: UiOptions) -> int:
        received.append((effective, options))
        return 7

    assert run_ui_command(args, settings, server_runner=runner) == 7
    assert received == [
        (
            settings,
            UiOptions(
                host="127.0.0.1",
                port=8000,
                open_browser=False,
                allow_remote=False,
                allow_thinking=False,
            ),
        )
    ]


def test_run_ui_command_flags_override_settings() -> None:
    settings = make_settings(web_host="0.0.0.0", web_port=8000, web_allow_thinking=False)
    args = build_parser().parse_args(
        ["ui", "--host", " 127.0.0.1 ", "--port", "9001", "--open", "--allow-thinking"]
    )
    received: list[UiOptions] = []
    assert (
        run_ui_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received == [
        UiOptions(
            host="127.0.0.1",
            port=9001,
            open_browser=True,
            allow_remote=False,
            allow_thinking=True,
        )
    ]


def test_run_ui_command_thinking_from_settings_and_allow_remote() -> None:
    settings = make_settings(web_allow_thinking=True)
    args = build_parser().parse_args(["ui", "--host", "0.0.0.0", "--allow-remote"])
    received: list[UiOptions] = []
    assert (
        run_ui_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received == [
        UiOptions(
            host="0.0.0.0",
            port=8000,
            open_browser=False,
            allow_remote=True,
            allow_thinking=True,
        )
    ]


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.50", "example.local"])
def test_run_ui_command_refuses_remote_without_flag(host: str) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui", "--host", host])
    called = False

    def runner(_settings: Any, _options: UiOptions) -> int:
        nonlocal called
        called = True
        return 0

    err = io.StringIO()
    assert run_ui_command(args, settings, server_runner=runner, err=err) == 2
    assert called is False
    message = err.getvalue()
    assert f"refusing to bind non-loopback host {host!r} without --allow-remote" in message
    assert "no authentication" in message


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.0.2", "::1", "[::1]"])
def test_run_ui_command_allows_loopback_hosts(host: str) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui", "--host", host])
    received: list[UiOptions] = []
    assert (
        run_ui_command(
            args, settings, server_runner=lambda _s, options: received.append(options) or 0
        )
        == 0
    )
    assert received[0].host == host
    assert received[0].allow_remote is False


def test_run_ui_command_rejects_blank_host() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui", "--host", "   "])
    err = io.StringIO()
    called = False

    def runner(_settings: Any, _options: UiOptions) -> int:
        nonlocal called
        called = True
        return 0

    assert run_ui_command(args, settings, server_runner=runner, err=err) == 2
    assert called is False
    assert "error: host must not be empty" in err.getvalue()


def test_run_ui_command_lazy_import_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui", "--port", "8765"])
    monkeypatch.setitem(sys.modules, "virtual_ca.web.runner", None)
    err = io.StringIO()
    assert run_ui_command(args, settings, err=err) == 2
    message = err.getvalue()
    assert "web UI dependencies are not installed" in message
    assert 'pip install -e ".[web]"' in message


def test_run_ui_command_lazy_default_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui", "--port", "8765"])
    received: list[tuple[Any, UiOptions]] = []

    def fake_server(effective: Any, options: UiOptions) -> int:
        received.append((effective, options))
        return 3

    monkeypatch.setattr(runner_module, "run_ui_server", fake_server)
    assert run_ui_command(args, settings) == 3
    assert received == [
        (
            settings,
            UiOptions(
                host="127.0.0.1",
                port=8765,
                open_browser=False,
                allow_remote=False,
                allow_thinking=False,
            ),
        )
    ]


def test_run_ui_command_handles_keyboard_interrupt() -> None:
    settings = make_settings()
    args = build_parser().parse_args(["ui"])

    def interrupted(_settings: Any, _options: UiOptions) -> int:
        raise KeyboardInterrupt

    assert run_ui_command(args, settings, server_runner=interrupted) == 0


def test_main_dispatches_ui_subcommand(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings()
    received: list[tuple[Any, Any]] = []

    monkeypatch.setattr(cli, "get_settings", lambda: settings)

    def fake_run(args: Any, effective: Any) -> int:
        received.append((args, effective))
        return 0

    monkeypatch.setattr(cli, "run_ui_command", fake_run)
    assert main(["ui", "--port", "8765", "--allow-thinking"]) == 0
    assert len(received) == 1
    args, effective = received[0]
    assert effective is settings
    assert args.command == "ui"
    assert args.port == 8765
    assert args.allow_thinking is True
    assert args.allow_remote is False
    assert args.open is False
