"""Shared wiring for the live examples.

The transport is chosen here and nowhere else. That is the point of the
exercise: the session, the runner, and the server never learn which wire
they are on.
"""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable

from fixwire.transport import (
    TcpServer,
    TcpTransport,
    Transport,
    WebSocketServer,
    WebSocketTransport,
    WebSocketTransportAdapter,
)

DEFAULT_PORT = 9876

TransportHandler = Callable[[Transport], Awaitable[None]]


def add_connection_args(parser: argparse.ArgumentParser) -> None:
    """Add --transport/--host/--port to a parser."""
    parser.add_argument(
        "--transport",
        choices=("tcp", "ws"),
        default="tcp",
        help="Wire to use (default: tcp)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)


def initiator_transport(args: argparse.Namespace) -> Transport:
    """Build the client side of the chosen wire."""
    if args.transport == "tcp":
        return TcpTransport(args.host, args.port)
    return WebSocketTransport(f"ws://{args.host}:{args.port}")


async def start_acceptor(
    args: argparse.Namespace,
    on_transport: TransportHandler,
) -> TcpServer | WebSocketServer:
    """Start a listener of the chosen kind and return it for shutdown."""
    if args.transport == "tcp":
        listener = TcpServer(host=args.host, port=args.port)
        listener.on_connection(on_transport)
    else:
        listener = WebSocketServer(host=args.host, port=args.port)
        listener.on_connection(
            lambda ws: on_transport(WebSocketTransportAdapter(ws))
        )
    await listener.start()
    return listener
