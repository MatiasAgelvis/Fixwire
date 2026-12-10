"""The command line: exit codes, overrides, and the listener it builds."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from pathlib import Path

import pytest

from fixwire import __version__, cli
from fixwire.cli import _shutdown, _start_health, _start_listener, main
from fixwire.config import load_config
from fixwire.core.outbox import DEFAULT_MAX_MESSAGES
from fixwire.core.session import SessionRole
from fixwire.health import HealthReport, HealthServer
from fixwire.server import FIXServer
from fixwire.transport import TcpServer, Transport
from fixwire.transport.websocket import WebSocketServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _write_handler(tmp_path: Path, monkeypatch, name: str = "cli_handlers") -> str:
    """Write an importable module and return its ``module:callable`` spec."""
    (tmp_path / f"{name}.py").write_text(
        "async def on_message(session, msg):\n    return None\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, name, raising=False)
    return f"{name}:on_message"


def _config(
    tmp_path: Path,
    *,
    port: int = 9876,
    transport: str = "tcp",
    tls: str = "",
) -> Path:
    path = tmp_path / "fixwire.toml"
    path.write_text(
        f"""
[transport]
kind = "{transport}"
host = "127.0.0.1"
port = {port}
{tls}
[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
"""
    )
    return path


async def _noop(transport: Transport) -> None:
    return None


def _config_with_handler(tmp_path: Path, spec: str) -> Path:
    """The standard plaintext config, plus one ``on_message`` reference."""
    path = _config(tmp_path)
    path.write_text(
        path.read_text().replace(
            "require_tls = false",
            f'require_tls = false\non_message = "{spec}"',
        )
    )
    return path


class TestVersion:
    """The first thing anyone types."""

    def test_version_flag_prints_the_version(self, capsys):
        # Act
        with pytest.raises(SystemExit) as exit_info:
            main(["--version"])

        # Assert
        assert exit_info.value.code == 0
        assert f"fixwire {__version__}" in capsys.readouterr().out


class TestMessageHandlerWiring:
    """``[server] on_message`` reaches ``FIXServer`` or stops startup."""

    def test_check_validates_and_reports_the_handler(
        self, tmp_path, monkeypatch, capsys
    ):
        """``check`` is the preflight: a bad handler must fail here too."""
        # Arrange
        spec = _write_handler(tmp_path, monkeypatch)
        path = _config_with_handler(tmp_path, spec)

        # Act
        code = main(["check", "--config", str(path)])

        # Assert
        assert code == 0
        output = json.loads(capsys.readouterr().out)
        assert output["server"]["on_message"] == spec

    def test_check_refuses_an_unimportable_handler(
        self, tmp_path, capsys
    ):
        # Arrange
        path = _config_with_handler(
            tmp_path, "no_such_module_for_fixwire:on_message"
        )

        # Act
        code = main(["check", "--config", str(path)])

        # Assert
        assert code == 2
        assert "cannot import" in capsys.readouterr().err

    def test_serve_passes_the_resolved_handler(
        self, tmp_path, monkeypatch
    ):
        """The CLI hands the server the function, not the string."""
        # Arrange
        spec = _write_handler(tmp_path, monkeypatch)
        path = _config_with_handler(tmp_path, spec)
        captured: dict[str, object] = {}

        async def fake_serve(config, handler=None):
            captured["handler"] = handler

        monkeypatch.setattr(cli, "configure_logging", lambda **kwargs: None)
        monkeypatch.setattr(cli, "_serve", fake_serve)

        # Act
        code = main(["serve", "--config", str(path)])

        # Assert
        assert code == 0
        handler = captured["handler"]
        assert callable(handler)
        assert handler.__name__ == "on_message"

    def test_serve_without_a_handler_stays_a_session_endpoint(
        self, tmp_path, monkeypatch
    ):
        """Unset means no hook, not a startup failure."""
        # Arrange
        captured: dict[str, object] = {}

        async def fake_serve(config, handler=None):
            captured["handler"] = handler

        monkeypatch.setattr(cli, "configure_logging", lambda **kwargs: None)
        monkeypatch.setattr(cli, "_serve", fake_serve)

        # Act
        code = main(["serve", "--config", str(_config(tmp_path))])

        # Assert
        assert code == 0
        assert captured["handler"] is None

    def test_serve_refuses_an_unimportable_handler_before_listening(
        self, tmp_path, monkeypatch, capsys
    ):
        # Arrange
        path = _config_with_handler(
            tmp_path, "no_such_module_for_fixwire:on_message"
        )

        async def must_not_run(config, handler=None):
            raise AssertionError("serve started despite a bad handler")

        monkeypatch.setattr(cli, "configure_logging", lambda **kwargs: None)
        monkeypatch.setattr(cli, "_serve", must_not_run)

        # Act
        code = main(["serve", "--config", str(path)])

        # Assert
        assert code == 2
        assert "cannot import" in capsys.readouterr().err


class TestShutdownOrder:
    """A session must be able to log out before its listener goes away."""

    async def test_sessions_drain_before_the_listener_stops(self):
        # Arrange
        events: list[object] = []

        class _Health:
            async def stop(self) -> None:
                events.append("health")

        class _Server:
            async def stop(self, timeout: float | None = None) -> None:
                events.append(("sessions", timeout))

        class _Listener:
            async def stop(self) -> None:
                events.append("listener")

        # Act
        await _shutdown(
            _Health(),  # type: ignore[arg-type]
            _Server(),  # type: ignore[arg-type]
            _Listener(),  # type: ignore[arg-type]
            timeout=7.0,
        )

        # Assert
        assert events == ["health", ("sessions", 7.0), "listener"]

    async def test_a_disabled_health_endpoint_is_skipped(self):
        # Arrange
        events: list[str] = []

        class _Server:
            async def stop(self, timeout: float | None = None) -> None:
                events.append("sessions")

        class _Listener:
            async def stop(self) -> None:
                events.append("listener")

        # Act
        await _shutdown(
            None,
            _Server(),  # type: ignore[arg-type]
            _Listener(),  # type: ignore[arg-type]
            timeout=1.0,
        )

        # Assert
        assert events == ["sessions", "listener"]


class TestCheck:
    def test_reports_what_serve_would_use(self, tmp_path, capsys):
        """Operators need the derived values, not just a file echo."""
        code = main(["check", "--config", str(_config(tmp_path))])

        assert code == 0
        output = json.loads(capsys.readouterr().out)
        assert output["transport"]["listener"] == "tcp://127.0.0.1:9876"
        assert output["effective"] == {
            "role": "acceptor",
            "security": "plaintext",
        }
        assert output["session"]["sender_comp_id"] == "SERVER"

    def test_flags_beat_the_file(self, tmp_path, capsys):
        code = main([
            "check",
            "--config", str(_config(tmp_path)),
            "--transport", "ws",
            "--port", "9999",
        ])

        assert code == 0
        output = json.loads(capsys.readouterr().out)
        assert output["transport"]["listener"] == "ws://127.0.0.1:9999"

    def test_a_bad_flag_is_validated_like_a_bad_file(self, tmp_path, capsys):
        code = main([
            "check", "--config", str(_config(tmp_path)), "--port", "70000",
        ])

        assert code == 2
        assert "port" in capsys.readouterr().err

    def test_reports_the_health_endpoint(self, tmp_path, capsys):
        """An operator needs to know where the probe will answer."""
        code = main(["check", "--config", str(_config(tmp_path))])

        assert code == 0
        output = json.loads(capsys.readouterr().out)
        assert output["health"] == {
            "enabled": True,
            "endpoint": "http://127.0.0.1:8080",
        }

    def test_health_can_be_disabled(self, tmp_path, capsys):
        path = tmp_path / "fixwire.toml"
        path.write_text(
            _config(tmp_path).read_text() + "\n[health]\nenabled = false\n"
        )

        assert main(["check", "--config", str(path)]) == 0
        output = json.loads(capsys.readouterr().out)

        assert output["health"] == {"enabled": False}

    def test_reports_where_durable_state_lives(self, tmp_path, capsys):
        """An operator needs to see whether a restart will resume."""
        path = tmp_path / "fixwire.toml"
        path.write_text(
            _config(tmp_path).read_text()
            + f"""
[storage]
sequence_dir = "{tmp_path / 'seq'}"
outbox_dir = "{tmp_path / 'outbox'}"
outbox_max_messages = 500
fsync = true
"""
        )

        assert main(["check", "--config", str(path)]) == 0
        output = json.loads(capsys.readouterr().out)

        assert output["storage"] == {
            "sequence_dir": str(tmp_path / "seq"),
            "outbox_dir": str(tmp_path / "outbox"),
            "outbox_max_messages": 500,
            "fsync": True,
        }

    def test_reports_in_memory_state_when_storage_is_unset(
        self, tmp_path, capsys
    ):
        """`null` directories tell the operator a restart starts over."""
        assert main(["check", "--config", str(_config(tmp_path))]) == 0
        output = json.loads(capsys.readouterr().out)

        assert output["storage"] == {
            "sequence_dir": None,
            "outbox_dir": None,
            "outbox_max_messages": DEFAULT_MAX_MESSAGES,
            "fsync": False,
        }

    def test_reports_the_log_destination(self, tmp_path, capsys):
        """An operator needs to see where logs will land, and whether they rotate."""
        path = tmp_path / "fixwire.toml"
        path.write_text(
            _config(tmp_path).read_text()
            + f"""
[log]
file = "{tmp_path / 'fixwire.log'}"
max_bytes = 1024
backup_count = 3
"""
        )

        assert main(["check", "--config", str(path)]) == 0
        output = json.loads(capsys.readouterr().out)

        assert output["log"]["file"] == str(tmp_path / "fixwire.log")
        assert output["log"]["max_bytes"] == 1024
        assert output["log"]["backup_count"] == 3

    def test_the_log_file_flag_overrides_the_file(self, tmp_path, capsys):
        target = tmp_path / "from-flag.log"

        code = main([
            "check",
            "--config", str(_config(tmp_path)),
            "--log-file", str(target),
        ])

        assert code == 0
        output = json.loads(capsys.readouterr().out)
        assert output["log"]["file"] == str(target)

    def test_a_missing_file_is_an_error_with_a_readable_message(
        self, tmp_path, capsys
    ):
        code = main(["check", "--config", str(tmp_path / "nope.toml")])

        assert code == 2
        assert "fixwire: config file not found" in capsys.readouterr().err

    def test_check_catches_an_unusable_certificate_before_startup(
        self, tmp_path, capsys
    ):
        """A preflight that ignored the TLS files would be worthless."""
        missing = """
[transport.tls]
cert_file = "missing.pem"
key_file = "missing.key"
"""
        code = main(["check", "--config", str(_config(tmp_path, tls=missing))])

        assert code == 2
        assert "transport.tls" in capsys.readouterr().err


class TestListener:
    async def test_tcp_listener_uses_the_configured_endpoint(self, tmp_path):
        port = _free_port()
        config = load_config(_config(tmp_path, port=port), environ={})

        listener = await _start_listener(config, _noop)

        try:
            assert isinstance(listener, TcpServer)
            assert listener.is_running
            assert listener.host == "127.0.0.1"
            assert listener.port == port
        finally:
            await listener.stop()

    async def test_ws_listener_is_chosen_by_config(self, tmp_path):
        config = load_config(
            _config(tmp_path, port=_free_port(), transport="ws"), environ={}
        )

        listener = await _start_listener(config, _noop)

        try:
            assert isinstance(listener, WebSocketServer)
            assert listener.is_running
        finally:
            await listener.stop()


class TestHealthWiring:
    async def test_health_follows_the_acceptor(self, tmp_path, http_get):
        """Readiness is the listener's state, not a constant."""
        transport_port = _free_port()
        health_port = _free_port()
        while health_port == transport_port:
            health_port = _free_port()

        path = tmp_path / "fixwire.toml"
        path.write_text(f"""
[transport]
host = "127.0.0.1"
port = {transport_port}

[health]
port = {health_port}

[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
""")
        config = load_config(path, environ={})
        fix_server = FIXServer(
            lambda: config.session_config(SessionRole.ACCEPTOR),
            config.server_config(),
        )
        listener = await _start_listener(config, fix_server.serve_connection)
        health = await _start_health(config, listener, fix_server)
        assert health is not None

        try:
            status, body = await http_get(health.port, "/health/ready")
            assert status == 200
            assert body["listener_running"] is True
            assert body["sessions"] == 0

            await listener.stop()

            status, body = await http_get(health.port, "/health/ready")
            assert status == 503
            assert body["status"] == "not_ready"
        finally:
            await health.stop()
            await listener.stop()


class TestHealthcheck:
    async def test_ready_exits_zero(self, capsys):
        """The happy path prints the body, for `docker inspect` to show."""
        server = HealthServer(
            port=0,
            report=lambda: HealthReport(True, {"sessions": 0}),
        )
        await server.start()
        try:
            code = await asyncio.to_thread(
                main,
                ["healthcheck",
                 "--url", f"http://127.0.0.1:{server.port}/health/ready"],
            )

            assert code == 0
            assert json.loads(capsys.readouterr().out)["status"] == "ready"
        finally:
            await server.stop()

    async def test_not_ready_exits_one_with_the_reason(self, capsys):
        server = HealthServer(
            port=0,
            report=lambda: HealthReport(False, {"listener_running": False}),
        )
        await server.start()
        try:
            code = await asyncio.to_thread(
                main,
                ["healthcheck",
                 "--url", f"http://127.0.0.1:{server.port}/health/ready"],
            )

            assert code == 1
            assert "not_ready" in capsys.readouterr().err
        finally:
            await server.stop()

    def test_an_unreachable_probe_exits_one(self, capsys):
        url = f"http://127.0.0.1:{_free_port()}/health/ready"

        assert main(["healthcheck", "--url", url]) == 1
        assert "health check failed" in capsys.readouterr().err

    async def test_the_address_comes_from_the_config(self, tmp_path):
        """A listen address of 0.0.0.0 is not a destination to dial."""
        server = HealthServer(
            port=0,
            report=lambda: HealthReport(True, {}),
        )
        await server.start()
        path = tmp_path / "fixwire.toml"
        path.write_text(f"""
[health]
host = "0.0.0.0"
port = {server.port}

[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
""")
        try:
            code = await asyncio.to_thread(
                main, ["healthcheck", "--config", str(path)]
            )
            assert code == 0
        finally:
            await server.stop()

    def test_disabled_health_is_unhealthy_not_silent(self, tmp_path, capsys):
        """If probes are off, a probe cannot succeed."""
        path = tmp_path / "fixwire.toml"
        path.write_text("""
[health]
enabled = false

[session]
sender_comp_id = "SERVER"
target_comp_id = "CLIENT"

[server]
require_tls = false
""")

        assert main(["healthcheck", "--config", str(path)]) == 1
        assert "disabled" in capsys.readouterr().err
