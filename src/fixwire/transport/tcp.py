"""FIX over TCP: the counterparty transport.

Three pieces, one per side of the wire:

- ``TcpTransport`` dials a counterparty, optionally over TLS.
- ``TcpTransportAdapter`` wraps a connection the listener accepted.
- ``TcpServer`` listens and hands each accepted connection to a handler.

Framing is deliberately absent. ``FIXSession``'s parser splits messages on
SOH, honours BodyLength, and buffers partial reads, so these classes move
opaque bytes: one read here is not one message.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import structlog

from fixwire.transport.security import TransportSecurity
from fixwire.transport.tls import TLSConfig, TLSError, build_ssl_context

if TYPE_CHECKING:
    from fixwire.transport import Transport

logger = structlog.get_logger()

# Bytes per read. Larger than any single FIX message, so a busy peer does not
# cost one syscall per message; the parser reassembles either way.
_READ_SIZE = 65_536

ConnectionHandler = Callable[["TcpTransportAdapter"], Awaitable[None]]


class _StreamTransport:
    """Stream plumbing shared by the dialler and the acceptor adapter."""

    _reader: asyncio.StreamReader | None
    _writer: asyncio.StreamWriter | None
    _connected: bool
    _negotiated_tls: bool

    def __init__(self) -> None:
        self._reader = None
        self._writer = None
        self._connected = False
        self._negotiated_tls = False
        self._read_size = _READ_SIZE

    def _adopt(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Take ownership of an established stream pair."""
        self._reader = reader
        self._writer = writer
        self._negotiated_tls = writer.get_extra_info("ssl_object") is not None
        self._connected = True

    @property
    def is_connected(self) -> bool:
        """True while the stream is open."""
        return (
            self._connected
            and self._writer is not None
            and not self._writer.is_closing()
        )

    @property
    def security(self) -> TransportSecurity:
        """What the handshake negotiated, not what the caller configured."""
        if self._negotiated_tls:
            return TransportSecurity.TLS
        return TransportSecurity.PLAINTEXT

    def _streams(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if not self._connected or self._reader is None or self._writer is None:
            raise ConnectionError("Transport not connected")
        return self._reader, self._writer

    async def send(self, data: bytes) -> None:
        """Write raw bytes and wait for the buffer to drain.

        Args:
            data: Raw FIX message bytes.

        Raises:
            ConnectionError: Not connected, or the write failed.
        """
        try:
            _, writer = self._streams()
            writer.write(data)
            await writer.drain()
        except ConnectionError:
            raise
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"Failed to send: {e}") from e
        logger.debug("transport.tcp.sent", size=len(data))

    async def receive(self) -> bytes:
        """Return the next bytes the wire delivered.

        Returns:
            Raw bytes, which may hold part of a message or several.

        Raises:
            ConnectionError: Not connected, the read failed, or the peer
                closed the connection. EOF must be an error: returning empty
                bytes would make the runner treat it as data and spin.
        """
        try:
            reader, _ = self._streams()
            data = await reader.read(self._read_size)
        except ConnectionError:
            raise
        except Exception as e:
            self._connected = False
            raise ConnectionError(f"Failed to receive: {e}") from e
        if not data:
            await self.close()
            raise ConnectionError("Connection closed by peer")
        logger.debug("transport.tcp.received", size=len(data))
        return data

    async def close(self) -> None:
        """Close the connection. Idempotent."""
        writer = self._writer
        self._writer = None
        self._reader = None
        self._connected = False
        if writer is None:
            return
        writer.close()
        try:
            await writer.wait_closed()
        except Exception as e:
            # Already dying; closing twice is not an error worth raising.
            logger.warning("transport.tcp.close_error", error=str(e))
        logger.info("transport.tcp.closed")


class TcpTransport(_StreamTransport):
    """FIX over TCP, client side.

    Usage:
        transport = TcpTransport("127.0.0.1", 9876)
        await transport.connect()
        await transport.send(raw_bytes)
        data = await transport.receive()
        await transport.close()

    Raises:
        TLSError: At construction, when ``tls`` is a server-side config or
            points at files that do not exist.
    """

    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout: float = 30.0,
        read_size: int = _READ_SIZE,
        tls: TLSConfig | None = None,
    ) -> None:
        """Initialize a TCP client transport.

        Args:
            host: Remote host.
            port: Remote port.
            timeout: Connection timeout in seconds.
            read_size: Bytes per read.
            tls: Client-side TLS settings. ``None`` connects in clear text.
                Building the context here means a bad path fails at startup,
                not at the first handshake.
        """
        super().__init__()
        if tls is not None and tls.server_side:
            raise TLSError(
                "TcpTransport dials, so its TLSConfig must be client-side"
            )
        self.host = host
        self.port = port
        self.timeout = timeout
        self._read_size = read_size
        self.tls = tls
        self._ssl_context = build_ssl_context(tls) if tls is not None else None

    async def connect(self) -> None:
        """Open the connection.

        Raises:
            ConnectionError: The connection could not be established.
            TimeoutError: It took longer than ``timeout``.
        """
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(
                    self.host, self.port, ssl=self._ssl_context
                ),
                timeout=self.timeout,
            )
        except TimeoutError:
            raise TimeoutError(
                f"Connection timed out: {self.host}:{self.port}"
            ) from None
        except Exception as e:
            raise ConnectionError(f"Failed to connect: {e}") from e
        self._adopt(reader, writer)
        logger.info("transport.tcp.connected",
                    host=self.host,
                    port=self.port,
                    tls=self._negotiated_tls)


class TcpTransportAdapter(_StreamTransport):
    """Transport over a connection ``TcpServer`` already accepted."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        super().__init__()
        self._adopt(reader, writer)

    async def connect(self) -> None:
        """No-op: the listener already accepted this connection.

        Present so the engine has one uniform entry point; there is nothing
        to dial.
        """


class TcpServer:
    """FIX over TCP, acceptor side.

    Usage:
        server = TcpServer("0.0.0.0", 9876)
        server.on_connection(handle)  # handle(adapter)
        await server.start()
        # ...
        await server.stop()

    Raises:
        TLSError: When ``tls`` is a client-side config or points at files
            that do not exist.
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 9876,
        *,
        tls: TLSConfig | None = None,
    ) -> None:
        """Initialize the listener.

        Args:
            host: Address to bind.
            port: Port to bind. ``0`` asks the OS; ``start()`` then publishes
                the chosen port, which is what tests use.
            tls: Server-side TLS settings. ``None`` accepts clear text.
        """
        if tls is not None and not tls.server_side:
            raise TLSError(
                "TcpServer listens, so its TLSConfig must be server-side"
            )
        self.host = host
        self.port = port
        self.tls = tls
        self._ssl_context = build_ssl_context(tls) if tls is not None else None
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._handler: ConnectionHandler | None = None

    @property
    def is_running(self) -> bool:
        """True while the listener is accepting."""
        return self._server is not None

    @property
    def connection_count(self) -> int:
        """Connections currently being served."""
        return len(self._tasks)

    def on_connection(self, handler: ConnectionHandler) -> None:
        """Register the handler called with each accepted transport."""
        self._handler = handler

    async def start(self) -> None:
        """Bind and start accepting.

        Raises:
            RuntimeError: The server is already running.
        """
        if self.is_running:
            raise RuntimeError("Server already running")
        self._server = await asyncio.start_server(
            self._accept, self.host, self.port, ssl=self._ssl_context
        )
        sockets = self._server.sockets
        if sockets:
            self.port = sockets[0].getsockname()[1]
        logger.info("transport.tcp.server_started",
                    host=self.host,
                    port=self.port)

    async def stop(self) -> None:
        """Stop accepting and close every connection being served."""
        if self._server is None:
            return
        server = self._server
        self._server = None
        server.close()

        # Cancel handlers *before* waiting for the server to close. Python
        # 3.12 made ``wait_closed()`` wait for active connection handlers,
        # so a handler still parked in user code would deadlock this method
        # (and, in turn, ``fixwire serve`` shutdown).
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await server.wait_closed()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        logger.info("transport.tcp.server_stopped")

    async def _accept(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Serve one accepted connection until it ends."""
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        adapter = TcpTransportAdapter(reader, writer)
        peer = writer.get_extra_info("peername")
        logger.info("transport.tcp.client_connected",
                    peer=str(peer),
                    total=self.connection_count)
        try:
            if self._handler is not None:
                await self._handler(adapter)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            # One connection failing must not take the listener down.
            logger.warning("transport.tcp.handler_error", error=str(e))
        finally:
            await adapter.close()
            if task is not None:
                self._tasks.discard(task)
            logger.info("transport.tcp.client_disconnected",
                        total=self.connection_count)


# Type-level proof that both stream transports satisfy the Transport protocol.
if TYPE_CHECKING:
    _dialled: Transport = TcpTransport("127.0.0.1", 1)
    _accepted: Transport = TcpTransportAdapter(None, None)  # type: ignore[arg-type]
