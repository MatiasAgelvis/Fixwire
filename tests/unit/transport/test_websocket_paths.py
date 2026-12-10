"""WebSocket paths that the round-trip tests never exercise.

Connection timeouts, a connection whose ``close`` fails, the server's
no-handler loop, and the adapter's disconnected state. These are the branches
that decide what an operator sees when the wire is unhealthy.
"""

import pytest
import websockets
from structlog.testing import capture_logs

from fixwire.transport import websocket as ws_module
from fixwire.transport.security import TransportSecurity
from fixwire.transport.websocket import (
    WebSocketServer,
    WebSocketTransport,
    WebSocketTransportAdapter,
)


class _CloseFails:
    """A connection whose ``close`` raises something unexpected."""

    async def close(self) -> None:
        raise RuntimeError("close broke")


class _FakeServerConnection:
    """Just enough of ``ServerConnection`` for the no-handler loop."""

    def __init__(self, messages: list[bytes]) -> None:
        self.remote_address = ("127.0.0.1", 4321)
        self._messages = messages

    def __aiter__(self) -> "_FakeServerConnection":
        return self

    async def __anext__(self) -> bytes:
        if self._messages:
            return self._messages.pop(0)
        raise websockets.ConnectionClosed(None, None)


class TestClientConnectFailures:
    """A connect that never completes must say so, not hang."""

    @pytest.mark.asyncio
    async def test_a_timeout_is_reported_as_a_timeout(self, monkeypatch):
        # Arrange
        async def slow_connect(*args, **kwargs):
            raise TimeoutError("too slow")

        monkeypatch.setattr(ws_module, "connect", slow_connect)
        transport = WebSocketTransport("ws://127.0.0.1:1", timeout=0.01)

        # Act & Assert
        with pytest.raises(TimeoutError, match="Connection timed out"):
            await transport.connect()


class TestClientClose:
    """Close is idempotent even when the socket misbehaves."""

    @pytest.mark.asyncio
    async def test_an_unexpected_close_error_is_logged_not_raised(self):
        # Arrange
        transport = WebSocketTransport("ws://127.0.0.1:1")
        transport._ws = _CloseFails()  # type: ignore[assignment]
        transport._connected = True

        # Act
        with capture_logs() as logs:
            await transport.close()

        # Assert
        assert any(e["event"] == "transport.ws.close_error" for e in logs)
        assert transport.is_connected is False


class TestAdapterState:
    """The adapter reports what it has, without inventing a connection."""

    def test_is_connected_tracks_the_connection(self):
        # Arrange
        adapter = WebSocketTransportAdapter.__new__(WebSocketTransportAdapter)
        adapter._ws = _CloseFails()  # type: ignore[assignment]
        adapter._connected = True

        # Act & Assert
        assert adapter.is_connected is True
        adapter._connected = False
        assert adapter.is_connected is False

    def test_security_is_plaintext_without_a_connection(self):
        """No socket means no negotiated TLS, whatever was configured."""
        # Arrange
        adapter = WebSocketTransportAdapter.__new__(WebSocketTransportAdapter)
        adapter._ws = None
        adapter._connected = False

        # Act & Assert
        assert adapter.security is TransportSecurity.PLAINTEXT

    @pytest.mark.asyncio
    async def test_an_unexpected_close_error_is_logged_not_raised(self):
        # Arrange
        adapter = WebSocketTransportAdapter(_CloseFails())  # type: ignore[arg-type]

        # Act
        with capture_logs() as logs:
            await adapter.close()

        # Assert
        assert any(e["event"] == "transport.ws.close_error" for e in logs)
        assert adapter.is_connected is False


class TestServerWithoutHandler:
    """No handler means drain the frames, not crash the listener."""

    @pytest.mark.asyncio
    async def test_frames_are_logged_and_a_close_is_survived(self):
        # Arrange
        server = WebSocketServer(host="127.0.0.1", port=0)
        connection = _FakeServerConnection([b"one", b"two"])

        # Act
        with capture_logs() as logs:
            await server._handle_connection(connection)  # type: ignore[arg-type]

        # Assert: both frames were seen, and the dead connection was dropped
        received = [
            e for e in logs
            if e["event"] == "transport.ws.message_received"
        ]
        assert [e["size"] for e in received] == [3, 3]
        assert server.connection_count == 0
