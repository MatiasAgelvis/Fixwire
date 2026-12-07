"""Liveness and readiness for orchestrators.

Two endpoints, on their own listener so a probe never queues behind a FIX
session:

- ``GET /health/live`` — 200 while the process runs.
- ``GET /health/ready`` — 200 when the acceptor can serve, 503 otherwise,
  with the reason and the session count in the body.

This is deliberately a very small HTTP/1.1 responder: one request per
connection, ``Connection: close``, a bounded request line and a read
timeout. It is not a web framework and should not grow into one.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from typing import Any, NamedTuple

_REASONS = {
    200: "OK",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    503: "Service Unavailable",
}

_REQUEST_LINE_LIMIT = 8_192
_READ_TIMEOUT = 5.0


class HealthReport(NamedTuple):
    """What readiness means right now, and the details behind it."""

    ready: bool
    details: dict[str, Any]


class HealthServer:
    """Serve ``/health/live`` and ``/health/ready``.

    Usage:
        server = HealthServer(port=8080, report=snapshot)
        await server.start()
        ...
        await server.stop()
    """

    def __init__(
        self,
        *,
        report: Callable[[], HealthReport],
        host: str = "127.0.0.1",
        port: int = 8080,
    ) -> None:
        """Initialize the listener.

        Args:
            report: Called on every readiness probe. Must not block.
            host: Address to bind. Loopback by default: a probe comes from
                the orchestrator, not from the network.
            port: Port to bind. ``0`` asks the OS, and ``start()`` then
                publishes the chosen port.
        """
        self.report = report
        self.host = host
        self.port = port
        self._server: asyncio.Server | None = None

    @property
    def is_running(self) -> bool:
        """True while the health listener is accepting."""
        return self._server is not None

    async def start(self) -> None:
        """Bind and start answering probes.

        Raises:
            RuntimeError: The server is already running.
        """
        if self.is_running:
            raise RuntimeError("Health server already running")
        self._server = await asyncio.start_server(
            self._handle,
            self.host,
            self.port,
            limit=_REQUEST_LINE_LIMIT,
        )
        sockets = self._server.sockets
        if sockets:
            self.port = sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop answering probes. Idempotent."""
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()
        self._server = None

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Answer one request and close the connection."""
        try:
            line = await asyncio.wait_for(
                reader.readline(), timeout=_READ_TIMEOUT
            )
            method, path = self._parse(line)
            status, payload = self._route(method, path)
            await self._respond(writer, status, payload)
        except (ValueError, asyncio.LimitOverrunError):
            await self._respond(writer, 400, {"error": "bad request"})
        except (TimeoutError, ConnectionError):
            # Probe gave up or the client vanished; nothing to answer.
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _parse(self, line: bytes) -> tuple[str, str]:
        """Split a request line into method and path without its query."""
        try:
            text = line.decode("ascii")
        except UnicodeDecodeError as error:
            raise ValueError("request line is not ASCII") from error
        parts = text.split()
        if len(parts) < 2:
            raise ValueError("malformed request line")
        return parts[0].upper(), parts[1].split("?", 1)[0]

    def _route(self, method: str, path: str) -> tuple[int, dict[str, Any]]:
        """Map a request to a status and a JSON body."""
        if method != "GET":
            return 405, {"error": "method not allowed"}
        if path == "/health/live":
            return 200, {"status": "ok"}
        if path == "/health/ready":
            report = self.report()
            body: dict[str, Any] = {
                "status": "ready" if report.ready else "not_ready",
                **report.details,
            }
            return (200 if report.ready else 503), body
        return 404, {"error": "not found"}

    async def _respond(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        payload: dict[str, Any],
    ) -> None:
        body = json.dumps(payload).encode("ascii")
        head = (
            f"HTTP/1.1 {status} {_REASONS[status]}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).encode("ascii")
        writer.write(head + body)
        await writer.drain()
