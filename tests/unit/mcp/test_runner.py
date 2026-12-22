"""Runner tests for ``virtual-ca mcp``: URL, banner, warnings, uvicorn wiring."""

from __future__ import annotations

import dataclasses
import io
from typing import Any

import pytest

from tests.unit.serving.helpers import make_settings
from virtual_ca.mcp import McpOptions
from virtual_ca.mcp.runner import mcp_url, run_mcp_server


def test_mcp_options_defaults_and_frozen() -> None:
    options = McpOptions(host="127.0.0.1", port=8001)
    assert options.allow_remote is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        options.port = 9000  # type: ignore[misc]


def test_mcp_url_variants() -> None:
    assert mcp_url("127.0.0.1", 8001) == "http://127.0.0.1:8001/mcp"
    assert mcp_url("localhost", 8765) == "http://localhost:8765/mcp"
    assert mcp_url("0.0.0.0", 8001) == "http://127.0.0.1:8001/mcp"
    assert mcp_url("::", 8001) == "http://127.0.0.1:8001/mcp"
    assert mcp_url("[::]", 8001) == "http://127.0.0.1:8001/mcp"
    assert mcp_url("::1", 8001) == "http://[::1]:8001/mcp"
    assert mcp_url("[::1]", 8001) == "http://[::1]:8001/mcp"
    assert mcp_url(" 127.0.0.1 ", 8001) == "http://127.0.0.1:8001/mcp"
    assert mcp_url("192.168.1.20", 9000) == "http://192.168.1.20:9000/mcp"


class _FakeVirtualCA:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _factory(created: list[_FakeVirtualCA]) -> Any:
    def factory(effective_settings: Any) -> _FakeVirtualCA:
        instance = _FakeVirtualCA(effective_settings)
        created.append(instance)
        return instance

    return factory


def test_run_mcp_server_loopback_banner_and_injected_factory() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []
    calls: list[tuple[Any, str, int, Any]] = []

    def server_factory(app: Any, host: str, port: int, passed_settings: Any) -> int:
        calls.append((app, host, port, passed_settings))
        return 7

    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8001),
        virtual_ca_factory=_factory(created),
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
    assert port == 8001
    assert passed_settings is settings
    assert app.state.virtual_ca is created[0]
    assert app.state.mcp_server is not None
    assert isinstance(app.state.session_locks, dict)
    assert out.getvalue() == (
        "Virtual CA MCP: http://127.0.0.1:8001/mcp\n"
        "transport: Streamable HTTP (stateless, JSON responses)\n"
        f"LLM: enabled ({settings.llm_model})\n"
    )
    assert err.getvalue() == ""


def test_run_mcp_server_llm_disabled_banner() -> None:
    settings = make_settings(llm_enabled=False)
    created: list[_FakeVirtualCA] = []
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8001),
        virtual_ca_factory=_factory(created),
        server_factory=lambda _app, _host, _port, _settings: 0,
        out=out,
        err=err,
    )
    assert code == 0
    assert created[0].closed is True
    assert "LLM: disabled (ask unavailable; retrieval tools only)\n" in out.getvalue()
    assert "LLM: enabled" not in out.getvalue()
    assert err.getvalue() == ""


def test_run_mcp_server_remote_warning_and_wildcard_warning() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="192.168.1.10", port=8001, allow_remote=True),
        virtual_ca_factory=_factory(created),
        server_factory=lambda _app, _host, _port, _settings: 0,
        out=out,
        err=err,
    )
    assert code == 0
    assert "Virtual CA MCP: http://192.168.1.10:8001/mcp\n" in out.getvalue()
    warning = err.getvalue()
    assert "warning: binding to non-loopback host '192.168.1.10'" in warning
    assert "no authentication" in warning
    assert "wildcard bind" not in warning

    created.clear()
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="0.0.0.0", port=8001, allow_remote=True),
        virtual_ca_factory=_factory(created),
        server_factory=lambda _app, _host, _port, _settings: 0,
        out=out,
        err=err,
    )
    assert code == 0
    assert "Virtual CA MCP: http://127.0.0.1:8001/mcp\n" in out.getvalue()
    wildcard_warning = err.getvalue()
    assert "warning: binding to non-loopback host '0.0.0.0'" in wildcard_warning
    assert "warning: wildcard bind without MCP_ALLOWED_HOSTS disables the MCP SDK" in (
        wildcard_warning
    )
    assert "trusted networks only" in wildcard_warning

    # Explicit MCP_ALLOWED_HOSTS keeps the SDK Host/Origin check enabled, so the
    # wildcard-specific warning is not printed.
    allowed = make_settings(mcp_allowed_hosts="kb.internal")
    created.clear()
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        allowed,
        McpOptions(host="0.0.0.0", port=8001, allow_remote=True),
        virtual_ca_factory=_factory(created),
        server_factory=lambda _app, _host, _port, _settings: 0,
        out=out,
        err=err,
    )
    assert code == 0
    assert "warning: binding to non-loopback host '0.0.0.0'" in err.getvalue()
    assert "wildcard bind" not in err.getvalue()


def test_run_mcp_server_injected_factory_errors() -> None:
    settings = make_settings()
    created: list[_FakeVirtualCA] = []

    def failing(_app: Any, _host: str, _port: int, _settings: Any) -> int:
        raise OSError("port busy")

    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8001),
        virtual_ca_factory=_factory(created),
        server_factory=failing,
        out=out,
        err=err,
    )
    assert code == 1
    assert "virtual-ca mcp: error: server failed to start: port busy\n" in err.getvalue()
    assert created[-1].closed is True

    def interrupted(_app: Any, _host: str, _port: int, _settings: Any) -> int:
        raise KeyboardInterrupt

    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8001),
        virtual_ca_factory=_factory(created),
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
            record["server"] = self

        def run(self) -> None:
            record["ran"] = True
            behavior()

    monkeypatch.setattr(uvicorn, "Config", FakeConfig)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    return record


def test_run_mcp_server_real_runner_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings(log_level="DEBUG")
    record = _patch_uvicorn(monkeypatch, lambda: None)
    created: list[_FakeVirtualCA] = []
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8765),
        virtual_ca_factory=_factory(created),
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
    assert created[0].closed is True
    assert "Virtual CA MCP: http://127.0.0.1:8765/mcp" in out.getvalue()
    assert err.getvalue() == ""


@pytest.mark.parametrize(
    ("behavior", "expected_code", "err_fragment"),
    [
        (
            lambda: (_ for _ in ()).throw(SystemExit(1)),
            1,
            "could not start server on 127.0.0.1:8001 (is the port already in use?)",
        ),
        (
            lambda: (_ for _ in ()).throw(SystemExit("boom")),
            1,
            "could not start server on 127.0.0.1:8001",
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
def test_run_mcp_server_bind_failures_and_interrupts(
    monkeypatch: pytest.MonkeyPatch,
    behavior: Any,
    expected_code: int,
    err_fragment: str,
) -> None:
    settings = make_settings()
    _patch_uvicorn(monkeypatch, behavior)
    created: list[_FakeVirtualCA] = []
    out, err = io.StringIO(), io.StringIO()
    code = run_mcp_server(
        settings,
        McpOptions(host="127.0.0.1", port=8001),
        virtual_ca_factory=_factory(created),
        out=out,
        err=err,
    )
    assert code == expected_code
    if err_fragment:
        assert err_fragment in err.getvalue()
    else:
        assert err.getvalue() == ""
    assert created[0].closed is True
