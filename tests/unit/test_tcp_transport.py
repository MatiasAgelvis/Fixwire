"""FIX over TCP: bytes in, bytes out.

The transport's contract is deliberately narrow: written bytes arrive
intact, and a closed peer is an error rather than silence. Framing belongs
to the session's parser, not here.
"""

import asyncio
import socket

import pytest

from fixwire.transport.security import TransportSecurity
from fixwire.transport.tcp import TcpServer, TcpTransport
from fixwire.transport.tls import TLSConfig, TLSError


async def _serve(handler) -> tuple[asyncio.Server, int]:
    """Run a bare asyncio server on a free port."""
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


async def _echo_once(reader, writer) -> None:
    """Read one chunk, write it back, close."""
    data = await reader.read(65536)
    writer.write(data)
    await writer.drain()
    writer.close()


def _unused_port() -> int:
    """A port the OS just handed out, with nobody listening on it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _wait_for(predicate, timeout: float = 2.0) -> None:
    """Poll ``predicate`` until true, so tests never sleep for luck."""
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


class TestTcpTransportClient:
    @pytest.mark.asyncio
    async def test_round_trip_delivers_bytes(self):
        """Bytes written come back unchanged."""
        # Arrange
        server, port = await _serve(_echo_once)
        transport = TcpTransport("127.0.0.1", port)
        payload = b"8=FIX.4.4\x019=12\x0135=0\x01"

        try:
            # Act
            await transport.connect()
            await transport.send(payload)

            # Assert
            assert await transport.receive() == payload
            assert transport.is_connected
        finally:
            await transport.close()
            server.close()
            await server.wait_closed()

    @pytest.mark.asyncio
    async def test_one_read_may_hold_several_messages(self):
        """The transport must not split on SOH or coalesce by message."""
        # Arrange
        async def two_messages(reader, writer):
            await reader.read(65536)
            writer.write(b"first\x01second\x01")
            await writer.drain()
            writer.close()

        server, port = await _serve(two_messages)
        transport = TcpTransport("127.0.0.1", port)

        try:
            # Act
            await transport.connect()
            await transport.send(b"go")

            # Assert
            assert await transport.receive() == b"first\x01second\x01"
        finally:
            await transport.close()
            server.close()
            await server.wait_closed()

    @pytest.mark.asyncio
    async def test_peer_close_is_an_error_not_silence(self):
        """A runner given b\"\" would spin, so EOF has to raise."""
        # Arrange
        async def close_immediately(reader, writer):
            writer.close()

        server, port = await _serve(close_immediately)
        transport = TcpTransport("127.0.0.1", port)

        try:
            await transport.connect()

            # Act & Assert
            with pytest.raises(ConnectionError):
                await transport.receive()
            assert not transport.is_connected
        finally:
            await transport.close()
            server.close()
            await server.wait_closed()

    @pytest.mark.asyncio
    async def test_connect_to_a_dead_port_raises_connection_error(self):
        """A refused connection surfaces as ConnectionError, not OSError."""
        # Arrange
        transport = TcpTransport("127.0.0.1", _unused_port(), timeout=2.0)

        # Act & Assert
        with pytest.raises(ConnectionError):
            await transport.connect()
        assert not transport.is_connected

    @pytest.mark.asyncio
    async def test_send_after_close_raises(self):
        """Using a closed transport is an error, not a silent drop."""
        # Arrange
        transport = TcpTransport("127.0.0.1", 1)
        await transport.close()

        # Act & Assert
        with pytest.raises(ConnectionError):
            await transport.send(b"x")

    @pytest.mark.asyncio
    async def test_receive_after_close_raises(self):
        """A closed transport reports the closure instead of blocking."""
        # Arrange
        transport = TcpTransport("127.0.0.1", 1)
        await transport.close()

        # Act & Assert
        with pytest.raises(ConnectionError):
            await transport.receive()

    @pytest.mark.asyncio
    async def test_close_is_idempotent(self):
        """Closing twice is a no-op, including before ever connecting."""
        # Arrange
        transport = TcpTransport("127.0.0.1", 1)

        # Act
        await transport.close()
        await transport.close()

        # Assert
        assert not transport.is_connected

    @pytest.mark.asyncio
    async def test_security_is_plaintext_without_tls(self):
        """No TLS config, no claim of encryption."""
        transport = TcpTransport("127.0.0.1", 1)

        assert transport.security is TransportSecurity.PLAINTEXT

    def test_client_refuses_a_server_tls_config(self):
        """A dialler cannot present a server context.

        The match is deliberate: an empty server config also fails inside
        ``build_ssl_context``, so only the message proves this guard ran.
        """
        with pytest.raises(TLSError, match="client-side"):
            TcpTransport("127.0.0.1", 1, tls=TLSConfig(server_side=True))


class TestTcpServer:
    @pytest.mark.asyncio
    async def test_each_connection_gets_a_transport(self):
        """The handler can read from and write to the accepted connection."""
        # Arrange
        server = TcpServer(host="127.0.0.1", port=0)
        served = asyncio.Event()
        release = asyncio.Event()
        seen: list[TransportSecurity] = []

        async def handler(adapter) -> None:
            # The engine calls connect() uniformly; for an accepted
            # connection it is a no-op.
            await adapter.connect()
            seen.append(adapter.security)
            data = await adapter.receive()
            await adapter.send(b"ack:" + data)
            served.set()
            await release.wait()

        server.on_connection(handler)
        await server.start()
        client = TcpTransport("127.0.0.1", server.port)

        try:
            # Act
            await client.connect()
            await client.send(b"hi")

            # Assert: a live connection is counted, and readable both ways
            assert await client.receive() == b"ack:hi"
            await asyncio.wait_for(served.wait(), timeout=2.0)
            assert seen == [TransportSecurity.PLAINTEXT]
            assert server.connection_count == 1

            # Act: let the handler finish
            release.set()

            # Assert: the count follows the connection, not the listener
            await _wait_for(lambda: server.connection_count == 0)
            assert server.is_running
        finally:
            release.set()
            await client.close()
            await server.stop()

    @pytest.mark.asyncio
    async def test_port_zero_publishes_the_bound_port(self):
        """Port 0 is how tests avoid collisions; start() reports the choice."""
        # Arrange
        server = TcpServer(host="127.0.0.1", port=0)

        # Act
        await server.start()
        try:
            # Assert
            assert server.port != 0
            assert server.is_running
        finally:
            await server.stop()

    @pytest.mark.asyncio
    async def test_stop_closes_connections_and_clears_count(self):
        """stop() drains what it accepted, not just the listener."""
        # Arrange
        server = TcpServer(host="127.0.0.1", port=0)
        serving = asyncio.Event()
        release = asyncio.Event()

        async def handler(adapter) -> None:
            serving.set()
            await release.wait()

        server.on_connection(handler)
        await server.start()
        client = TcpTransport("127.0.0.1", server.port)
        await client.connect()

        try:
            await asyncio.wait_for(serving.wait(), timeout=2.0)

            # Act
            await server.stop()

            # Assert
            assert not server.is_running
            assert server.connection_count == 0
            with pytest.raises(ConnectionError):
                await client.receive()
        finally:
            release.set()
            await client.close()
            await server.stop()

    @pytest.mark.asyncio
    async def test_start_twice_is_an_error(self):
        """A second bind would silently leak the first listener."""
        # Arrange
        server = TcpServer(host="127.0.0.1", port=0)
        await server.start()

        try:
            # Act & Assert
            with pytest.raises(RuntimeError):
                await server.start()
        finally:
            await server.stop()

    @pytest.mark.asyncio
    async def test_a_failing_handler_does_not_kill_the_listener(self):
        """One bad connection must not take the acceptor down."""
        # Arrange
        server = TcpServer(host="127.0.0.1", port=0)
        calls: list[int] = []

        async def handler(adapter) -> None:
            calls.append(1)
            raise RuntimeError("boom")

        server.on_connection(handler)
        await server.start()
        first = TcpTransport("127.0.0.1", server.port)
        second = TcpTransport("127.0.0.1", server.port)

        try:
            # Act
            await first.connect()
            await first.send(b"x")
            await _wait_for(lambda: len(calls) == 1)
            await second.connect()
            await second.send(b"x")
            await _wait_for(lambda: len(calls) == 2)

            # Assert
            assert server.is_running
        finally:
            await first.close()
            await second.close()
            await server.stop()

    def test_server_refuses_a_client_tls_config(self):
        """A listener cannot present a client context."""
        with pytest.raises(TLSError, match="server-side"):
            TcpServer(host="127.0.0.1", tls=TLSConfig(server_side=False))
