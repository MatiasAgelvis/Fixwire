"""End-to-end proof for the demo venue over a real TCP socket.

The venue is application code, so it lives in ``examples/``; this test proves
the wiring it relies on — ``FIXServer.on_message``, repeating groups, and the
TCP transport — works together without a hand-written handler.
"""

from __future__ import annotations

import asyncio

import pytest

from fixwire.core.message import FIXMessage
from fixwire.core.session import FIXSession, SessionConfig, SessionStatus
from fixwire.core.tags import MsgType, Tags
from fixwire.runner import FIXSessionRunner
from fixwire.server import FIXServer, ServerConfig
from fixwire.transport.tcp import TcpServer, TcpTransport
from random_walk import PriceWalk
from toy_venue import Venue, market_data_request


@pytest.mark.asyncio
async def test_a_client_subscribes_and_receives_a_snapshot():
    """Logon, MarketDataRequest, MarketDataSnapshotFullRefresh over TCP."""
    # Arrange: a venue quoting EURUSD, served by a real listener
    venue = Venue({"EURUSD": PriceWalk(price=1.1, step=0.0010)})
    fix_server = FIXServer(
        lambda: SessionConfig(
            sender_comp_id="VENUE", target_comp_id="CLIENT"
        ),
        ServerConfig(require_tls=False),
        on_message=venue.handle,
    )
    listener = TcpServer(host="127.0.0.1", port=0)
    listener.on_connection(fix_server.serve_connection)
    await listener.start()

    snapshots: list[FIXMessage] = []
    received = asyncio.Event()

    def collect(msg: FIXMessage) -> None:
        if msg.msg_type == MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH:
            snapshots.append(msg)
            received.set()

    client = FIXSession(
        SessionConfig(sender_comp_id="CLIENT", target_comp_id="VENUE")
    )
    client.on_message(collect)
    runner = FIXSessionRunner(
        client, TcpTransport("127.0.0.1", listener.port)
    )

    try:
        # Act: log on, then subscribe to one symbol
        await runner.connect()
        await client.send(market_data_request("EURUSD"))
        await asyncio.wait_for(received.wait(), timeout=2.0)
    finally:
        await runner.disconnect()
        await listener.stop()
        await fix_server.stop(timeout=2.0)

    # Assert: a full refresh with a bid and an ask came back
    assert client.status == SessionStatus.DISCONNECTED
    assert len(snapshots) == 1
    snapshot = snapshots[0]
    assert snapshot.get(Tags.SYMBOL) == "EURUSD"
    assert snapshot.get(Tags.MD_REQ_ID) == "DEMO"
    entries = {
        entry[Tags.MD_ENTRY_TYPE]: entry[Tags.MD_ENTRY_PX]
        for entry in snapshot.group(Tags.NO_MD_ENTRIES)
    }
    assert entries.keys() == {"0", "1"}
    assert float(entries["0"]) < float(entries["1"])


@pytest.mark.asyncio
async def test_publishing_updates_live_subscribers_only():
    """One tick sends to logged-on sessions and drops the stale ones."""
    # Arrange: one live and one disconnected session, both subscribed
    venue = Venue({"EURUSD": PriceWalk(price=1.1, step=0.0010)})
    live = _RecordingSession(status=SessionStatus.LOGGED_ON)
    gone = _RecordingSession(status=SessionStatus.DISCONNECTED)
    await venue.handle(live, market_data_request("EURUSD"))
    await venue.handle(gone, market_data_request("EURUSD"))
    live.sent.clear()
    gone.sent.clear()

    # Act
    sent = await venue.publish()

    # Assert: one update for the live session, nothing for the stale one
    assert sent == 1
    assert len(live.sent) == 1
    assert live.sent[0].msg_type == MsgType.MARKET_DATA_SNAPSHOT_FULL_REFRESH
    assert gone.sent == []


class _RecordingSession:
    """Stand-in for ``FIXSession``: records what the venue sends."""

    def __init__(self, status: SessionStatus) -> None:
        self.status = status
        self.sent: list[FIXMessage] = []

    async def send(self, msg: FIXMessage) -> None:
        self.sent.append(msg)
