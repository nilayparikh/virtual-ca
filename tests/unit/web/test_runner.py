"""Runner tests: URL helpers, loopback gate, browser open, server startup wiring."""

from __future__ import annotations

import dataclasses
import io
import threading
import time
from typing import Any

import pytest

from tests.unit.serving.helpers import make_settings
from virtual_ca.web import UiOptions, is_loopback_host
from virtual_ca.web import runner as runner_module
from virtual_ca.web.runner import (
    open_browser_when_ready,
    run_ui_server,
    ui_url,
)


def test_is_loopback_host() -> None:
    for host in ("127.0.0.1", "127.5.5.5", "::1", "[::1]", "localhost", "LOCALHOST", " 127.0.0.1 "):
        assert is_loopback_host(host) is True, host
    for host in ("0.0.0.0", "::", "192.168.1.10", "example.com", "", "  ", "localhost.local"):
        assert is_loopback_host(host) is False, host


def test_ui_options_defaults_and_frozen() -> None:
    options = UiOptions(host="127.0.0.1", port=8000)
    assert options.open_browser is False
    assert options.allow_remote is False
    assert options.allow_thinking is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        options.port = 9000  # type: ignore[misc]


def test_ui_url_variants() -> None:
    assert ui_url("127.0.0.1", 8000) == "http://127.0.0.1:8000/"
    assert ui_url("localhost", 8765) == "http://localhost:8765/"
    assert ui_url("0.0.0.0", 8000) == "http://127.0.0.1:8000/"
    assert ui_url("::", 8000) == "http://127.0.0.1:8000/"
    assert ui_url("::1", 8000) == "http://[::1]:8000/"
    assert ui_url("[::1]", 8000) == "http://[::1]:8000/"
    assert ui_url(" 127.0.0.1 ", 80) == "http://127.0.0.1:80/"


class _ServerState:
    def __init__(self, *, started: bool = False, should_exit: bool = False) -> None:
        self.started = started
        self.should_exit = should_exit


def test_open_browser_when_ready_opens_immediately_and_waits() -> None:
    opened: list[str] = []
    err = io.StringIO()
    state = _ServerState(started=True)
    thread = open_browser_when_ready(
        state, "http://127.0.0.1:8000/", opened.append, err=err, timeout=1.0, poll_interval=0.01
    )
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert opened == ["http://127.0.0.1:8000/"]
    assert err.getvalue() == ""

    # Delayed startup: the daemon thread polls until ``server.started`` is true.
    opened.clear()
    delayed = _ServerState(started=False)
    thread = open_browser_when_ready(
        delayed, "http://127.0.0.1:8000/", opened.append, err=err, timeout=2.0, poll_interval=0.005
    )
    time.sleep(0.03)
    assert opened == []
    delayed.started = True
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert opened == ["http://127.0.0.1:8000/"]
    assert thread.daemon is True


def test_open_browser_when_ready_uses_webbrowser_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(runner_module.webbrowser, "open", fake_open)
    err = io.StringIO()
    thread = open_browser_when_ready(
        _ServerState(started=True), "http://localhost:9000/", err=err, poll_interval=0.01
    )
    thread.join(timeout=2.0)
    assert opened == ["http://localhost:9000/"]
    assert err.getvalue() == ""


def test_open_browser_when_ready_open_failure_and_exit() -> None:
    err = io.StringIO()

    def explode(_url: str) -> None:
        raise RuntimeError("no browser")

    thread = open_browser_when_ready(
        _ServerState(started=True), "http://127.0.0.1:8000/", explode, err=err, poll_interval=0.01
    )
    thread.join(timeout=2.0)
    assert "could not open browser: no browser" in err.getvalue()

    opened: list[str] = []
    err = io.StringIO()
    thread = open_browser_when_ready(
        _ServerState(started=False, should_exit=True),
        "http://127.0.0.1:8000/",
        opened.append,
        err=err,
        timeout=1.0,
        poll_interval=0.005,
    )
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert opened == []
    assert err.getvalue() == ""


def test_open_browser_when_ready_timeout_warns() -> None:
    opened: list[str] = []
    err = io.StringIO()
    thread = open_browser_when_ready(
        _ServerState(started=False),
        "http://127.0.0.1:8000/",
        opened.append,
        err=err,
        timeout=0.03,
        poll_interval=0.005,
    )
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert opened == []
    message = err.getvalue()
    assert "timed out waiting for the server to start" in message
    assert "http://127.0.0.1:8000/" in message


class _FakeVirtualCA:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def test_run_ui_server_with_injected_factories() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []
    calls: list[tuple[Any, str, int, Any]] = []

    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        created.append(instance)
        return instance

    def server_factory(app: Any, host: str, port: int, passed_settings: Any) -> int:
        calls.append((app, host, port, passed_settings))
        return 7

    out, err = io.StringIO(), io.StringIO()
    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8765),
        virtual_ca_factory=factory,
        server_factory=server_factory,
        out=out,
        err=err,
    )
    assert code == 7
    assert len(created) == 1
    assert created[0].closed is True
    assert len(calls) == 1
    app, host, port, passed_settings = calls[0]
    assert host == "127.0.0.1"
    assert port == 8765
    assert passed_settings is settings
    assert app.state.virtual_ca is created[0]
    assert app.state.allow_thinking is False
    assert "Virtual CA UI: http://127.0.0.1:8765/\n" in out.getvalue()
    assert "thinking diagnostics: disabled" in out.getvalue()
    assert "--allow-thinking" in out.getvalue()
    assert err.getvalue() == ""


def test_run_ui_server_thinking_and_remote_warning() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []
    captured: dict[str, Any] = {}

    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        created.append(instance)
        return instance

    def server_factory(app: Any, host: str, port: int, _settings: Any) -> int:
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port
        return 0

    out, err = io.StringIO(), io.StringIO()
    code = run_ui_server(
        settings,
        UiOptions(
            host="0.0.0.0", port=8000, allow_remote=True, allow_thinking=True, open_browser=True
        ),
        virtual_ca_factory=factory,
        server_factory=server_factory,
        out=out,
        err=err,
    )
    assert code == 0
    assert captured["app"].state.allow_thinking is True
    assert created[0].closed is True
    assert "Virtual CA UI: http://127.0.0.1:8000/" in out.getvalue()
    assert "thinking diagnostics: enabled" in out.getvalue()
    assert "ephemeral" in out.getvalue()
    warning = err.getvalue()
    assert "warning: binding to non-loopback host '0.0.0.0'" in warning
    assert "no authentication" in warning


def test_run_ui_server_injected_factory_errors() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []

    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        created.append(instance)
        return instance

    def failing(_app: Any, _host: str, _port: int, _settings: Any) -> int:
        raise OSError("port busy")

    out, err = io.StringIO(), io.StringIO()
    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8000),
        virtual_ca_factory=factory,
        server_factory=failing,
        out=out,
        err=err,
    )
    assert code == 1
    assert "server failed to start: port busy" in err.getvalue()
    assert created[-1].closed is True

    def interrupted(_app: Any, _host: str, _port: int, _settings: Any) -> int:
        raise KeyboardInterrupt

    out, err = io.StringIO(), io.StringIO()
    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8000),
        virtual_ca_factory=factory,
        server_factory=interrupted,
        out=out,
        err=err,
    )
    assert code == 0
    assert err.getvalue() == ""
    assert created[-1].closed is True


def _patch_uvicorn(monkeypatch: pytest.MonkeyPatch, behavior: Any) -> dict[str, Any]:
    uvicorn = pytest.importorskip("uvicorn")
    record: dict[str, Any] = {}

    class FakeConfig:
        def __init__(self, app: Any, **kwargs: Any) -> None:
            record["app"] = app
            record["config_kwargs"] = kwargs

    class FakeServer:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.started = True
            self.should_exit = False
            record["server"] = self

        def run(self) -> None:
            record["ran"] = True
            behavior()

    monkeypatch.setattr(uvicorn, "Config", FakeConfig)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    return record


def test_run_ui_server_real_runner_success_and_browser_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(log_level="DEBUG")
    record = _patch_uvicorn(monkeypatch, lambda: None)
    opened: list[str] = []
    browser_calls: list[tuple[Any, ...]] = []

    def fake_open_when_ready(
        server: Any, url: str, opener: Any = None, *, err: Any = None
    ) -> threading.Thread:
        browser_calls.append((server, url, opener, err))
        if opener is not None:
            opener(url)
        return threading.Thread()

    monkeypatch.setattr(runner_module, "open_browser_when_ready", fake_open_when_ready)
    opened_opener = opened.append
    out, err = io.StringIO(), io.StringIO()
    created: list[_FakeVirtualCA] = []

    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        created.append(instance)
        return instance

    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8765, open_browser=True),
        virtual_ca_factory=factory,
        browser_open=opened_opener,
        out=out,
        err=err,
    )
    assert code == 0
    assert record["ran"] is True
    assert record["config_kwargs"] == {
        "host": "127.0.0.1",
        "port": 8765,
        "log_level": "debug",
        "access_log": False,
        "timeout_graceful_shutdown": 3,
    }
    assert record["app"].state.virtual_ca is created[0]
    assert browser_calls == [(record["server"], "http://127.0.0.1:8765/", opened_opener, err)]
    assert opened == ["http://127.0.0.1:8765/"]
    assert created[0].closed is True
    assert "Virtual CA UI: http://127.0.0.1:8765/" in out.getvalue()

    # Without --open the browser helper is not invoked.
    browser_calls.clear()
    record.clear()
    _patch_uvicorn(monkeypatch, lambda: None)
    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8765),
        virtual_ca_factory=factory,
        browser_open=opened_opener,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert code == 0
    assert browser_calls == []


@pytest.mark.parametrize(
    ("behavior", "expected_code", "err_fragment"),
    [
        (
            lambda: (_ for _ in ()).throw(SystemExit(1)),
            1,
            "could not start server on 127.0.0.1:8000 (is the port already in use?)",
        ),
        (
            lambda: (_ for _ in ()).throw(SystemExit("boom")),
            1,
            "could not start server on 127.0.0.1:8000",
        ),
        (lambda: (_ for _ in ()).throw(SystemExit(0)), 0, ""),
        (
            lambda: (_ for _ in ()).throw(OSError("address in use")),
            1,
            "server failed to start: address in use",
        ),
        (lambda: (_ for _ in ()).throw(KeyboardInterrupt()), 0, ""),
    ],
)
def test_run_ui_server_bind_failures_and_interrupts(
    monkeypatch: pytest.MonkeyPatch,
    behavior: Any,
    expected_code: int,
    err_fragment: str,
) -> None:
    settings = make_settings()
    _patch_uvicorn(monkeypatch, behavior)
    closed: list[_FakeVirtualCA] = []

    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        closed.append(instance)
        return instance

    out, err = io.StringIO(), io.StringIO()
    code = run_ui_server(
        settings,
        UiOptions(host="127.0.0.1", port=8000),
        virtual_ca_factory=factory,
        out=out,
        err=err,
    )
    assert code == expected_code
    if err_fragment:
        assert err_fragment in err.getvalue()
    else:
        assert err.getvalue() == ""
    assert closed[0].closed is True
