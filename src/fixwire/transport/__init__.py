"""FIX Transport Layer - Protocol and implementations.

``Transport`` is the seam between the engine and the wire. Implementations
ship for TCP (the counterparty transport, with optional TLS), WebSocket
(client and acceptor, for internal and browser-facing tooling), and for tests
(in memory).

Framing is not this layer's job: transports move opaque bytes, and
``FIXSession``'s parser frames them on SOH and BodyLength.
"""

from __future__ import annotations

from typing import Protocol

from fixwire.transport.memory import InMemoryTransport
from fixwire.transport.security import TransportSecurity
from fixwire.transport.tcp import (
    TcpServer,
    TcpTransport,
    TcpTransportAdapter,
)
from fixwire.transport.websocket import (
    WebSocketServer,
    WebSocketTransport,
    WebSocketTransportAdapter,
)

__all__ = [
    "InMemoryTransport",
    "TcpServer",
    "TcpTransport",
    "TcpTransportAdapter",
    "Transport",
    "TransportSecurity",
    "WebSocketServer",
    "WebSocketTransport",
    "WebSocketTransportAdapter",
]


class Transport(Protocol):
    """Transport protocol for FIX messages.

    Any class implementing these methods can be used as a transport.
    No inheritance required — just implement the methods.

    Usage:
        class MyTransport:
            async def connect(self) -> None: ...
            async def send(self, data: bytes) -> None: ...
            async def receive(self) -> bytes: ...

        runner = FIXSessionRunner(FIXSession(config), MyTransport())
    """

    async def connect(self) -> None:
        """Open the transport connection to the remote endpoint.

        Raises:
            ConnectionError: If the connection cannot be established.
            TimeoutError: If the connection attempt times out.
        """
        ...

    async def send(self, data: bytes) -> None:
        """Send raw bytes to the remote endpoint.

        Args:
            data: Raw FIX message bytes.
        """
        ...

    async def receive(self) -> bytes:
        """Receive raw bytes from the remote endpoint.

        Returns:
            Raw FIX message bytes.
        """
        ...

    async def close(self) -> None:
        """Close the transport connection."""
        ...

    @property
    def is_connected(self) -> bool:
        """Check if transport is connected."""
        ...

    @property
    def security(self) -> TransportSecurity:
        """How this transport protects bytes, as built — not as configured.

        Reported rather than accepted so admission policy and audit can
        trust it. An implementation must never claim TLS it did not
        negotiate.
        """
        ...
