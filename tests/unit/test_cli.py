"""The command line: exit codes, overrides, and the listener it builds."""

from __future__ import annotations

import json
import socket
from pathlib import Path

from fixwire.cli import _start_listener, main
from fixwire.config import load_config
from fixwire.transport import TcpServer, Transport
from fixwire.transport.websocket import WebSocketServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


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
