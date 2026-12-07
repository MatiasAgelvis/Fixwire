"""Liveness and readiness: the two answers an orchestrator needs.

Liveness is about the process; readiness is about the service. They must be
able to disagree, which is why ``/health/live`` never consults the report.
"""

import asyncio
import contextlib

import pytest

from fixwire.health import HealthReport, HealthServer


def _server(ready: bool, **details) -> HealthServer:
    return HealthServer(
        port=0,
        report=lambda: HealthReport(ready, dict(details)),
    )


class TestProbes:
    async def test_live_is_ok_even_when_not_ready(self, http_get):
        """A draining process is still alive; restarting it would help nobody."""
        server = _server(False, sessions=0)
        await server.start()
        try:
            status, body = await http_get(server.port, "/health/live")

            assert status == 200
            assert body == {"status": "ok"}
        finally:
            await server.stop()

    async def test_ready_carries_the_details(self, http_get):
        server = _server(True, sessions=2, listener_running=True)
        await server.start()
        try:
            status, body = await http_get(server.port, "/health/ready")

            assert status == 200
            assert body == {
                "status": "ready",
                "sessions": 2,
                "listener_running": True,
            }
        finally:
            await server.stop()

    async def test_not_ready_is_503_with_the_reason(self, http_get):
        server = _server(False, listener_running=False, sessions=0)
        await server.start()
        try:
            status, body = await http_get(server.port, "/health/ready")

            assert status == 503
            assert body["status"] == "not_ready"
            assert body["listener_running"] is False
        finally:
            await server.stop()

    async def test_an_unknown_path_is_404(self, http_get):
        server = _server(True)
        await server.start()
        try:
            status, body = await http_get(server.port, "/nope")

            assert status == 404
            assert body == {"error": "not found"}
        finally:
            await server.stop()

    async def test_a_non_get_method_is_405(self, http_get):
        """Probes are reads; a write here is a mistake worth naming."""
        server = _server(True)
        await server.start()
        try:
            status, _ = await http_get(server.port, "/health/live", method="POST")

            assert status == 405
        finally:
            await server.stop()

    async def test_a_malformed_request_line_is_400(self):
        server = _server(True)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", server.port
            )
            try:
                writer.write(b"garbage\r\n\r\n")
                await writer.drain()
                status_line = await reader.readline()
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

            assert b" 400 " in status_line
        finally:
            await server.stop()


class TestLifecycle:
    async def test_port_zero_publishes_the_bound_port(self):
        server = _server(True)

        await server.start()
        try:
            assert server.port != 0
            assert server.is_running
        finally:
            await server.stop()

    async def test_start_twice_is_an_error(self):
        server = _server(True)
        await server.start()
        try:
            with pytest.raises(RuntimeError):
                await server.start()
        finally:
            await server.stop()

    async def test_stop_is_idempotent(self):
        server = _server(True)
        await server.start()

        await server.stop()
        await server.stop()

        assert not server.is_running
