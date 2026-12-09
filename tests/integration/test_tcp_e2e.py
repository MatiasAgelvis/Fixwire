"""End-to-end: two FIXSessionRunners over real TCP.

Same handshake as the WebSocket end-to-end test, on the wire a counterparty
actually uses. The session layer must not know which transport carries it,
and these tests are the proof.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest

from fixwire.core.factory import FIXMessageFactory
from fixwire.core.session import (
    FIXSession,
    SessionConfig,
    SessionRole,
    SessionStatus,
)
from fixwire.runner import FIXSessionRunner
from fixwire.transport.security import TransportSecurity
from fixwire.transport.tcp import TcpServer, TcpTransport
from fixwire.transport.tls import TLSConfig


@pytest.fixture
async def tcp_server():
    """A TCP listener on an OS-assigned port, stopped after the test."""
    server = TcpServer(host="127.0.0.1", port=0)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


def _server_tls(certs) -> TLSConfig:
    return TLSConfig(
        server_side=True,
        cert_file=certs.server_cert,
        key_file=certs.server_key,
    )


def _client_tls(certs) -> TLSConfig:
    return TLSConfig(ca_file=certs.ca)


async def _run_handshake(
    server: TcpServer,
    client_transport: TcpTransport,
    seen: list[TransportSecurity] | None = None,
) -> None:
    """Drive Logon → Heartbeat → Logout across an acceptor on ``server``."""
    server_logged_on = asyncio.Event()
    shutdown_server = asyncio.Event()
    holder: dict[str, FIXSessionRunner] = {}

    async def handle_connection(transport) -> None:
        if seen is not None:
            seen.append(transport.security)
        session = FIXSession(
            SessionConfig(
                sender_comp_id="SERVER",
                target_comp_id="CLIENT",
                role=SessionRole.ACCEPTOR,
            )
        )
        runner = FIXSessionRunner(session, transport)
        holder["runner"] = runner
        try:
            await runner.accept()
            server_logged_on.set()
            await shutdown_server.wait()
        finally:
            await runner.disconnect()

    server.on_connection(handle_connection)

    client_session = FIXSession(
        SessionConfig(sender_comp_id="CLIENT", target_comp_id="SERVER")
    )
    client_runner = FIXSessionRunner(client_session, client_transport)

    # Act: the client opens the session; the listener answers.
    await client_runner.connect()
    await asyncio.wait_for(server_logged_on.wait(), timeout=2.0)
    server_runner = holder["runner"]

    # Assert: both sides logged on over the same wire
    assert client_session.status == SessionStatus.LOGGED_ON
    assert server_runner.session.status == SessionStatus.LOGGED_ON

    await client_session.send(
        FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
    )
    await asyncio.sleep(0.05)

    shutdown_server.set()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(server_runner.disconnect(), timeout=2.0)
    await client_runner.disconnect()

    assert client_session.status == SessionStatus.DISCONNECTED
    assert server_runner.session.status == SessionStatus.DISCONNECTED


@pytest.mark.asyncio
async def test_two_runners_exchange_logon_heartbeat_logout_over_tcp(
    tcp_server,
):
    """The counterparty path works end to end in clear text."""
    client_transport = TcpTransport("127.0.0.1", tcp_server.port)

    await _run_handshake(tcp_server, client_transport)

    assert client_transport.security is TransportSecurity.PLAINTEXT


@pytest.mark.asyncio
async def test_a_tcp_session_can_run_over_tls(tcp_server, tls_certs):
    """The same handshake over TLS, with both sides reporting it."""
    server = TcpServer(host="127.0.0.1", port=0, tls=_server_tls(tls_certs))
    await server.start()
    seen: list[TransportSecurity] = []
    client_transport = TcpTransport(
        "127.0.0.1", server.port, tls=_client_tls(tls_certs)
    )
    try:
        await _run_handshake(server, client_transport, seen)
    finally:
        await server.stop()

    assert seen == [TransportSecurity.TLS]
    assert client_transport.security is TransportSecurity.TLS
