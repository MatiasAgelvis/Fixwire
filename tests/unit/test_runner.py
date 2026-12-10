"""Tests for FIXSessionRunner."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from fixwire.core.factory import FIXMessageFactory
from fixwire.core.session import (
    FIXSession,
    SessionConfig,
    SessionRole,
    SessionRoleError,
    SessionStatus,
)
from fixwire.core.tags import MsgType
from fixwire.core.time import utc_now
from fixwire.runner import FIXSessionRunner, QueuedMessagesError, ReconnectError
from fixwire.transport import InMemoryTransport


@pytest.fixture
def session() -> FIXSession:
    """Create a test session (CLIENT sending to SERVER)."""
    config = SessionConfig(sender_comp_id="CLIENT", target_comp_id="SERVER")
    return FIXSession(config)


@pytest.fixture
def transport() -> InMemoryTransport:
    """Create a recording in-memory transport."""
    return InMemoryTransport()


@pytest.fixture
def engine(session: FIXSession, transport: InMemoryTransport) -> FIXSessionRunner:
    """Create an engine over the in-memory transport."""
    return FIXSessionRunner(session, transport)


class _ConnectSpy(InMemoryTransport):
    """Records transport.connect() calls."""

    def __init__(self) -> None:
        super().__init__()
        self.connect_count = 0

    async def connect(self) -> None:
        self.connect_count += 1
        await super().connect()


class TestFIXSessionRunnerCreation:
    """Test engine construction and wiring."""

    def test_create_engine(self, engine, session, transport):
        """Test creating an engine with a session and transport."""
        # Assert
        assert engine.session is session
        assert engine.transport is transport

    @pytest.mark.asyncio
    async def test_constructor_spawns_no_tasks(self, session, transport):
        """Test that construction creates no asyncio tasks."""
        # Arrange
        tasks_before = asyncio.all_tasks()

        # Act
        FIXSessionRunner(session, transport)

        # Assert
        assert asyncio.all_tasks() == tasks_before

    def test_status_delegates_to_session(self, engine, session):
        """Test that engine.status mirrors session.status."""
        # Assert
        assert engine.status == SessionStatus.DISCONNECTED

        # Act
        session.status = SessionStatus.LOGGED_ON

        # Assert
        assert engine.status == SessionStatus.LOGGED_ON

    def test_is_connected_delegates_to_session(self, engine, session):
        """Test that engine.is_connected mirrors session.is_connected."""
        # Assert
        assert engine.is_connected is False

        # Act
        session.status = SessionStatus.LOGGED_ON

        # Assert
        assert engine.is_connected is True


class TestFIXSessionRunnerRole:
    """Each role has one lifecycle entry point."""

    @pytest.mark.asyncio
    async def test_connect_refuses_an_acceptor_before_opening_the_wire(self):
        """A server must not open an outbound session."""
        # Arrange
        config = SessionConfig(
            sender_comp_id="SERVER",
            target_comp_id="CLIENT",
            role=SessionRole.ACCEPTOR,
        )
        transport = _ConnectSpy()
        engine = FIXSessionRunner(FIXSession(config), transport)

        # Act & Assert
        with pytest.raises(SessionRoleError):
            await engine.connect()

        assert transport.connect_count == 0
        assert engine._writer_task is None
        assert engine.session.pending_send_count() == 0

    @pytest.mark.asyncio
    async def test_accept_refuses_an_initiator_before_spawning_tasks(self):
        """A client must not wait for a Logon it is supposed to send."""
        # Arrange
        config = SessionConfig(sender_comp_id="CLIENT", target_comp_id="SERVER")
        engine = FIXSessionRunner(FIXSession(config), InMemoryTransport())

        # Act & Assert
        with pytest.raises(SessionRoleError):
            await engine.accept()

        assert engine._writer_task is None
        assert engine._reader_task is None
        assert engine.session.status == SessionStatus.DISCONNECTED


class TestFIXSessionRunnerDisconnect:
    """Test engine teardown."""

    @pytest.mark.asyncio
    async def test_disconnect_closes_transport(self, engine, transport):
        """Test that disconnect() closes the transport."""
        # Act
        await engine.disconnect()

        # Assert
        assert transport.close_count == 1
        assert transport.is_connected is False

    @pytest.mark.asyncio
    async def test_disconnect_is_idempotent(self, engine, transport):
        """Test that repeated disconnect() calls tear down only once."""
        # Act
        await engine.disconnect()
        await engine.disconnect()

        # Assert
        assert transport.close_count == 1

    @pytest.mark.asyncio
    async def test_disconnect_parks_session_disconnected(self, engine, session):
        """Test that disconnect() parks the session in DISCONNECTED."""
        # Act
        await engine.disconnect()

        # Assert
        assert session.status == SessionStatus.DISCONNECTED
        assert engine.is_connected is False

    @pytest.mark.asyncio
    async def test_disconnect_recovers_from_error(self, engine, session):
        """Test that disconnect() moves an ERROR session to DISCONNECTED."""
        # Arrange
        session.status = SessionStatus.ERROR

        # Act
        await engine.disconnect()

        # Assert
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_disconnect_sends_logout_when_logged_on(
        self, engine, session, transport
    ):
        """Test that disconnect() drives the session logout handshake."""
        # Arrange
        session.config.logout_timeout = 0
        session.status = SessionStatus.LOGGED_ON

        # Act
        await engine.disconnect()

        # Assert: logout queued on the session, session parked, transport closed
        logout = session._send_queue.get_nowait()
        assert logout[35] == MsgType.LOGOUT
        assert session.status == SessionStatus.DISCONNECTED
        assert transport.close_count == 1

    @pytest.mark.asyncio
    async def test_disconnect_parks_when_peer_replies_logout(
        self, engine, session, transport
    ):
        """Test that disconnect() resolves on the peer's Logout reply.

        The engine owns the logout wait, so this is its responsibility:
        the session must reach DISCONNECTED because the reply arrived,
        not because logout_timeout expired.
        """
        # Arrange: a generous timeout so a pass cannot come from the timeout
        session.config.logout_timeout = 5.0
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: drive disconnect in the background so we can reply mid-wait
        disconnect_task = asyncio.create_task(engine.disconnect())
        await _wait_for_status(session, SessionStatus.WAITING_LOGOUT, timeout=1.0)

        peer_logout = FIXMessageFactory.create_logout(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logout.serialize())
        await asyncio.wait_for(disconnect_task, timeout=2.0)

        # Assert: parked via the reply, not the timeout.
        # close_count is >= 1: stop() closes the transport to unblock the
        # reader, then disconnect() closes it again. Both are idempotent.
        assert session.status == SessionStatus.DISCONNECTED
        assert transport.close_count >= 1

    @pytest.mark.asyncio
    async def test_disconnect_forces_disconnected_on_logout_timeout(
        self, engine, session, transport
    ):
        """Test that a silent peer is forced to DISCONNECTED after the timeout."""
        # Arrange: peer never replies; timeout is tiny
        session.config.logout_timeout = 0.05
        session.status = SessionStatus.LOGGED_ON

        # Act
        await asyncio.wait_for(engine.disconnect(), timeout=2.0)

        # Assert: engine applied the timeout policy itself
        assert session.status == SessionStatus.DISCONNECTED
        assert transport.close_count == 1


class TestFIXSessionRunnerReconnect:
    """Reconnect after a drop: refusal rules, backoff, give-up."""

    @pytest.mark.asyncio
    async def test_refuses_after_explicit_disconnect(self, engine, session):
        """An explicitly disconnected runner does not resurrect itself."""
        # Arrange: log out without waiting for a peer that never answers
        session.config.logout_timeout = 0
        session.status = SessionStatus.LOGGED_ON
        await engine.disconnect()

        # Act & Assert
        with pytest.raises(ReconnectError, match="disconnected"):
            await engine.reconnect()

    @pytest.mark.asyncio
    async def test_refuses_when_messages_are_still_queued(
        self, engine, session
    ):
        """Queued messages would be lost, so reconnect refuses by default."""
        # Arrange
        await session.send(
            FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        )

        # Act & Assert
        with pytest.raises(QueuedMessagesError) as exc_info:
            await engine.reconnect()

        assert exc_info.value.count == 1
        assert exc_info.value.types == [MsgType.HEARTBEAT]
        assert session.pending_send_count() == 1  # nothing was dropped

    @pytest.mark.asyncio
    async def test_discards_queued_messages_when_explicitly_allowed(
        self, engine, session, transport
    ):
        """discard_queued=True drops them and rewinds the seq baseline."""
        # Arrange
        session.config.retry_delay = 0
        session.status = SessionStatus.LOGGED_ON
        await session.send(
            FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        )
        transport.feed(_peer_logon())

        # Act
        await engine.reconnect(discard_queued=True)

        # Assert: queue gone, and the Logon reuses seq 1 (no phantom gap)
        assert session.pending_send_count() == 0
        assert b"35=A\x01" in transport.sent[0]
        assert b"34=1\x01" in transport.sent[0]

    @pytest.mark.asyncio
    async def test_retries_until_an_attempt_succeeds(
        self, engine, session, transport
    ):
        """Failed attempts are retried; the first success ends the loop."""
        # Arrange: fail twice, then behave like a real transport
        session.config.retry_delay = 0
        real_connect = transport.connect

        async def flaky() -> None:
            if transport.connect.await_count < 3:
                raise ConnectionError("peer unreachable")
            await real_connect()

        transport.connect = AsyncMock(side_effect=flaky)
        transport.feed(_peer_logon())

        # Act
        await engine.reconnect()

        # Assert
        assert transport.connect.await_count == 3
        assert session.status == SessionStatus.LOGGED_ON

    @pytest.mark.asyncio
    async def test_gives_up_in_error_after_max_retries(
        self, engine, session, transport
    ):
        """Exhausting the retries parks the session in ERROR and raises."""
        # Arrange
        session.config.max_retries = 2
        session.config.retry_delay = 0
        transport.connect = AsyncMock(side_effect=ConnectionError("down"))

        # Act & Assert
        with pytest.raises(ReconnectError, match="2 attempts"):
            await engine.reconnect()

        assert transport.connect.await_count == 2
        assert session.status == SessionStatus.ERROR

    def test_backoff_delay_doubles_per_attempt(self, engine, session):
        """Full jitter, so each delay falls inside a doubling cap."""
        # Arrange
        session.config.retry_delay = 1.0

        # Act & Assert
        assert 0.0 <= engine._backoff_delay(1) <= 1.0
        assert 0.0 <= engine._backoff_delay(2) <= 2.0
        assert 0.0 <= engine._backoff_delay(3) <= 4.0

    @pytest.mark.asyncio
    async def test_preserves_sequence_numbers_across_reconnect(
        self, engine, session, transport
    ):
        """Sequence numbers continue; a reconnect must not restart them."""
        # Arrange
        session.config.retry_delay = 0
        session._state.outgoing_seq_num = 42
        transport.feed(_peer_logon())

        # Act
        await engine.reconnect()

        # Assert: the Logon carries the next number in sequence
        assert b"34=43\x01" in transport.sent[0]

    @pytest.mark.asyncio
    async def test_reconnects_after_a_dropped_session(
        self, engine, session, transport
    ):
        """A session killed by a task error can be brought back up.

        The failing writer leaves ``_writer_task`` populated, so a naive
        ``connect()`` would short-circuit as "already running" and report a
        reconnect that never happened.
        """
        # Arrange: log on, then let the wire die under the writer
        session.config.retry_delay = 0
        session.config.logon_timeout = 0.5
        transport.feed(_peer_logon())
        await engine.connect()

        real_send = transport.send
        transport.send = AsyncMock(side_effect=ConnectionError("wire died"))
        await session.send(
            FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        )
        await _wait_until(
            lambda: session.status == SessionStatus.ERROR, timeout=2.0
        )

        # Act: restore the wire, reconnect, then answer the new Logon.
        # Feeding earlier would let the dying reader consume it.
        transport.send = real_send
        reconnect = asyncio.create_task(engine.reconnect())
        await _wait_until(
            lambda: session.status == SessionStatus.WAITING_LOGON, timeout=2.0
        )
        transport.feed(_peer_logon())
        await asyncio.wait_for(reconnect, timeout=2.0)

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert engine._writer_task is not None
        assert not engine._writer_task.done()


class TestFIXSessionRunnerConnect:
    """Test FIXSessionRunner.connect(): open transport, spawn tasks, drive logon.

    Covers the happy path (transport opens, both tasks spawn, logon handshake
    reaches LOGGED_ON), idempotency, and every failure mode we expect
    connect() to surface: transport failure, logon timeout, and a malformed
    peer response. These tests are the contract for connect() — they pin the
    observable behaviour the implementation must satisfy.
    """

    # --- happy path ---

    @pytest.mark.asyncio
    async def test_connect_opens_transport(self, engine, transport):
        """After connect(), transport.is_connected is True."""
        # Arrange: pre-feed a Logon so the handshake can complete
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        # Act
        await engine.connect()

        # Assert
        assert transport.is_connected is True

    @pytest.mark.asyncio
    async def test_connect_spawns_writer_and_reader_tasks(self, engine):
        """After connect(), both _writer_task and _reader_task are not None."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        engine._transport.feed(peer_logon.serialize())  # type: ignore[attr-defined]

        # Act
        await engine.connect()

        # Assert
        assert engine._writer_task is not None
        assert engine._reader_task is not None

    @pytest.mark.asyncio
    async def test_connect_sends_logon_on_wire(
        self, engine, session, transport
    ):
        """First message on transport.sent is a Logon (tag 35='A')."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        # Act
        await engine.connect()
        await _drain_writer(engine)

        # Assert
        assert transport.sent, "Expected a Logon to be sent"
        assert b"35=A\x01" in transport.sent[0]

    @pytest.mark.asyncio
    async def test_connect_drives_session_to_logged_on(
        self, engine, session, transport
    ):
        """When peer replies Logon, session.status reaches LOGGED_ON and
        _state.logon_time is set."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        # Act
        await engine.connect()

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert session._state.logon_time is not None

    @pytest.mark.asyncio
    async def test_connect_logon_timeout_raises_and_tears_down(
        self, engine, session, transport
    ):
        """If peer never replies Logon, connect() raises TimeoutError within
        session.config.logon_timeout AND tears down cleanly: session moves
        out of WAITING_LOGON, transport is closed, both tasks are stopped."""
        # Arrange: nothing fed → the logon handshake will time out
        session.config.logon_timeout = 0.1

        # Act + Assert: bounded by 2s as a hang-safety guardrail;
        # the engine itself must raise TimeoutError within logon_timeout
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(engine.connect(), timeout=2.0)

        # Post-conditions: clean teardown
        assert session.status != SessionStatus.LOGGED_ON
        assert not transport.is_connected
        assert engine._writer_task is None
        assert engine._reader_task is None

    # --- idempotency ---

    @pytest.mark.asyncio
    async def test_connect_is_idempotent(self, engine, transport):
        """A second connect() is a no-op: no extra tasks, no second Logon."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        # Act
        await engine.connect()
        sent_after_first = len(transport.sent)
        first_writer_task = engine._writer_task
        first_reader_task = engine._reader_task

        await engine.connect()

        # Assert
        assert len(transport.sent) == sent_after_first
        assert engine._writer_task is first_writer_task
        assert engine._reader_task is first_reader_task

    # --- failure paths ---

    @pytest.mark.asyncio
    async def test_connect_propagates_transport_connect_failure(
        self, engine, transport, session
    ):
        """If transport.connect() raises, the exception surfaces, no tasks
        are spawned, no Logon is sent, session stays DISCONNECTED."""
        # Arrange: configure the transport to fail on connect()
        transport.connect = AsyncMock(
            side_effect=ConnectionError("can't reach peer")
        )

        # Act + Assert
        with pytest.raises(ConnectionError):
            await engine.connect()

        # Post-conditions
        assert engine._writer_task is None
        assert engine._reader_task is None
        assert transport.sent == []
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_connect_recovers_from_malformed_logon_response(
        self, engine, session, transport
    ):
        """If peer's Logon response is malformed, the reader's task guard
        moves session.status to ERROR and connect() surfaces the failure as
        a ConnectionError; transport is closed; tasks are stopped."""
        # Arrange: feed bytes that start with '8=' but aren't a valid FIX
        # message — this triggers the strict-mode BeginString check in
        # FIXParser, which raises FIXParseError.
        transport.feed(b"8=NOPE\x01")

        # Act: the connect() attempt fails. ConnectionError is the engine's
        # standard "the connection could not be established" exception
        # (consistent with how _safe_send wraps transport failures).
        with pytest.raises(ConnectionError):
            await asyncio.wait_for(engine.connect(), timeout=2.0)

        # Assert: post-conditions
        assert session.status == SessionStatus.ERROR
        assert not transport.is_connected
        assert engine._writer_task is None
        assert engine._reader_task is None


class TestFIXSessionRunnerWriterTask:
    """Test the writer task: drain session._send_queue, serialize, transport.send."""

    @pytest.mark.asyncio
    async def test_writer_drains_queued_message(self, engine, session, transport):
        """Test that the writer task serializes and sends a queued message."""
        # Arrange
        msg = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        await session.send(msg)
        expected = msg.serialize()

        # Act
        await engine.start()
        await _drain_writer(engine)

        # Assert
        assert transport.sent == [expected]

    @pytest.mark.asyncio
    async def test_writer_drains_multiple_messages_in_order(
        self, engine, session, transport
    ):
        """Test that queued messages are sent in FIFO order."""
        # Arrange
        msg1 = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        msg2 = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        await session.send(msg1)
        await session.send(msg2)
        expected = [msg1.serialize(), msg2.serialize()]

        # Act
        await engine.start()
        await _drain_writer(engine)

        # Assert
        assert transport.sent == expected

    @pytest.mark.asyncio
    async def test_writer_serializes_to_fix_bytes(
        self, engine, session, transport
    ):
        """Test that the writer produces valid FIX bytes (BeginString 8=FIX.4.4)."""
        # Arrange
        msg = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        await session.send(msg)

        # Act
        await engine.start()
        await _drain_writer(engine)

        # Assert
        assert transport.sent[0].startswith(b"8=FIX.4.4\x01")

    @pytest.mark.asyncio
    async def test_writer_idle_on_empty_queue(self, engine, session, transport):
        """Test that the writer stays alive with nothing queued and sends nothing."""
        # Act
        await engine.start()
        await asyncio.sleep(0)  # yield to let the writer loop once
        await engine.stop()

        # Assert
        assert transport.sent == []

    @pytest.mark.asyncio
    async def test_writer_transport_error_sets_error_status(
        self, engine, session, transport
    ):
        """Test that a transport.send() failure sets session.status to ERROR."""
        # Arrange: arrange a transport that raises on first send
        async def boom(_: bytes) -> None:
            raise ConnectionError("write failed")
        transport.send = boom  # type: ignore[method-assign]
        msg = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        await session.send(msg)

        # Act
        await engine.start()
        await _wait_for_status(session, SessionStatus.ERROR, timeout=1.0)

        # Assert
        assert session.status == SessionStatus.ERROR


class TestFIXSessionRunnerReaderTask:
    """Test the reader task: drain transport, feed session.receive().

    Mirror image of TestFIXSessionRunnerWriterTask. Covers happy path (transport
    bytes are processed by the session), failure paths (transport failure
    and parser failure both escalate to session.status = ERROR), and
    lifecycle (clean stop is not treated as an error).
    """

    @pytest.mark.asyncio
    async def test_reader_feeds_transport_bytes_into_session(
        self, engine, session, transport
    ):
        """Feeding a Heartbeat via InMemoryTransport causes session to
        process it. We use a previously-set test_request_id: a matching
        Heartbeat response from the peer should clear it.
        """
        # Arrange: set a known test_request_id on our side
        session.status = SessionStatus.LOGGED_ON
        session._state.last_received_time = utc_now()
        session._state.last_sent_time = utc_now()
        session._state.test_request_id = "TEST-123"

        # Build a Heartbeat that echoes the test request id (tag 112)
        peer_hb = FIXMessageFactory.create_heartbeat(
            sender="SERVER", target="CLIENT", seq=1, test_req_id="TEST-123"
        )
        transport.feed(peer_hb.serialize())

        # Act: start the engine so the reader runs, then drain
        await engine.start()
        await _drain_reader(engine)

        # Assert: the test request was cleared by the reader's payload
        assert session._state.test_request_id is None

        # Cleanup: stop the engine so the tasks don't outlive the test
        await engine.stop()

    @pytest.mark.asyncio
    async def test_reader_drains_multiple_messages_in_order(
        self, engine, session, transport
    ):
        """Multiple bytes fed to transport are processed in order. We verify
        ordering by feeding two heartbeats with distinct test_req_ids and
        checking the session clears the first one before the second."""
        # Arrange
        session.status = SessionStatus.LOGGED_ON
        session._state.last_received_time = utc_now()
        session._state.last_sent_time = utc_now()
        session._state.test_request_id = "FIRST"
        first = FIXMessageFactory.create_heartbeat(
            sender="SERVER", target="CLIENT", seq=1, test_req_id="FIRST"
        )
        transport.feed(first.serialize())
        # second arrives with no pending test request — just a vanilla heartbeat
        second = FIXMessageFactory.create_heartbeat(
            sender="SERVER", target="CLIENT", seq=2
        )
        transport.feed(second.serialize())

        # Act
        await engine.start()
        await _drain_reader(engine)

        # Assert: first id was cleared by the first heartbeat
        assert session._state.test_request_id is None

        # Cleanup: stop the engine so the tasks don't outlive the test
        await engine.stop()

    @pytest.mark.asyncio
    async def test_reader_transport_failure_sets_error_status(
        self, engine, session, transport
    ):
        """When transport.receive() raises ConnectionError (mid-read
        disconnect), the reader's task guard sets session.status = ERROR
        and tears the engine down."""
        # Arrange: replace receive to raise
        async def boom() -> bytes:
            raise ConnectionError("peer dropped")
        transport.receive = boom  # type: ignore[method-assign]

        # Act
        await engine.start()
        await _wait_for_status(session, SessionStatus.ERROR, timeout=1.0)

        # Assert
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_reader_session_parse_failure_sets_error_status(
        self, engine, session, transport
    ):
        """When session.receive() raises on malformed bytes, the reader's
        task guard sets session.status = ERROR."""
        # Arrange: feed bytes that start with '8=' but aren't a valid FIX
        # message — this triggers the strict-mode BeginString check.
        transport.feed(b"8=NOPE\x01")

        # Act
        await engine.start()
        await _wait_for_status(session, SessionStatus.ERROR, timeout=1.0)

        # Assert
        assert session.status == SessionStatus.ERROR

        # Cleanup: task guard already called stop(), but be explicit for symmetry
        await engine.stop()

    @pytest.mark.asyncio
    async def test_reader_does_not_set_error_on_clean_stop(
        self, engine, session
    ):
        """When stop() signals shutdown, the reader exits cleanly without
        setting ERROR. Confirms task guards only fire on real errors, not
        on lifecycle."""
        # Arrange: engine running, no errors anywhere
        await engine.start()
        await asyncio.sleep(0)  # let the reader loop once

        # Act
        await engine.stop()

        # Assert: session is untouched
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_reader_idle_on_empty_transport(
        self, engine, session, transport
    ):
        """Reader stays alive on a transport with no inbound bytes and
        changes nothing. Symmetric to the writer's idle test."""
        # Act
        await engine.start()
        await asyncio.sleep(0)
        await engine.stop()

        # Assert
        assert session.status == SessionStatus.DISCONNECTED
        assert transport.sent == []


class TestFIXSessionRunnerCoordination:
    """Test the interaction between connect(), reader, writer, and session.

    These tests verify that after connect() returns, the engine is fully
    wired: a queued send actually reaches the wire, and an inbound feed
    actually reaches the session. Proves the engine isn't a façade.
    """

    @pytest.mark.asyncio
    async def test_after_connect_writer_sends_queued_message(
        self, engine, session, transport
    ):
        """After connect(), a Heartbeat queued via session.send() reaches
        transport.sent. Proves the writer is wired up post-connect."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        msg = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)

        # Act
        await engine.connect()
        await session.send(msg)  # assigns msg.sequence (incremented past the Logon)
        msg_bytes = msg.serialize()
        await _wait_for_sent(transport, msg_bytes)

        # Assert
        assert msg_bytes in transport.sent

    @pytest.mark.asyncio
    async def test_after_connect_reader_processes_inbound_message(
        self, engine, session, transport
    ):
        """After connect(), feeding a Heartbeat via the transport is
        observed by the session. Proves the reader is wired up post-connect."""
        # Arrange
        peer_logon = FIXMessageFactory.create_logon(
            sender="SERVER", target="CLIENT", seq=1
        )
        transport.feed(peer_logon.serialize())

        # Act: connect first, then feed a follow-up heartbeat
        await engine.connect()
        session._state.test_request_id = "POST-CONNECT"
        follow_up = FIXMessageFactory.create_heartbeat(
            sender="SERVER", target="CLIENT", seq=2, test_req_id="POST-CONNECT"
        )
        transport.feed(follow_up.serialize())
        await _drain_reader(engine)

        # Assert
        assert session._state.test_request_id is None


class TestFIXSessionRunnerHeartbeat:
    """The heartbeat task: drive session checks and own ERROR teardown.

    The session exposes check_peer_liveness() as a pure decision but owns no
    timers. The engine's heartbeat task supplies the tick, and is also the
    place that notices a session entering ERROR and tears the engine down.
    """

    @pytest.mark.asyncio
    async def test_start_spawns_heartbeat_task(self, engine):
        """start() spawns the heartbeat task alongside reader and writer."""
        # Act
        await engine.start()

        # Assert
        assert engine._heartbeat_task is not None

        # Cleanup
        await engine.stop()

    @pytest.mark.asyncio
    async def test_heartbeat_probes_silent_peer(self, engine, session, transport):
        """A silent peer produces a TestRequest on the wire."""
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        session._state.last_received_time = utc_now() - timedelta(
            seconds=session.config.heartbeat_interval * 2
        )

        # Act
        await engine.start()
        await _wait_until(
            lambda: any(b"35=1" in d for d in transport.sent), timeout=1.0
        )

        # Assert
        assert any(b"35=1" in d for d in transport.sent)

        # Cleanup
        await engine.stop()

    @pytest.mark.asyncio
    async def test_heartbeat_loop_sends_idle_heartbeat(
        self, engine, session, transport
    ):
        """The engine's heartbeat task emits a Heartbeat when we are quiet."""
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        # Peer is active, so only the send-side check should fire.
        session._state.last_received_time = utc_now()
        session._state.last_sent_time = utc_now() - timedelta(
            seconds=session.config.heartbeat_interval * 2
        )

        # Act
        await engine.start()
        await _wait_until(
            lambda: any(b"35=0" in d for d in transport.sent), timeout=1.0
        )

        # Assert
        assert any(b"35=0" in d for d in transport.sent)

        # Cleanup
        await engine.stop()

    @pytest.mark.asyncio
    async def test_tears_down_when_session_enters_error(
        self, engine, session, transport
    ):
        """A session-driven ERROR triggers teardown without an external call."""
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: something else (e.g. seq too low) moves the session to ERROR
        session.status = SessionStatus.ERROR
        # Teardown now drains the writer before closing, so wait for the
        # close rather than for the stop flag.
        await _wait_until(lambda: transport.is_connected is False, timeout=1.0)

        # Assert: transport closed and no task left running
        assert engine._stop_event.is_set()
        assert transport.is_connected is False
        await _wait_until(
            lambda: all(
                t is None or t.done()
                for t in (
                    engine._writer_task,
                    engine._reader_task,
                    engine._heartbeat_task,
                )
            ),
            timeout=1.0,
        )

    @pytest.mark.asyncio
    async def test_heartbeat_does_not_set_error_on_clean_stop(
        self, engine, session
    ):
        """Stopping the engine is not treated as a heartbeat failure."""
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act
        await engine.stop()

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert engine._heartbeat_task is None


class TestFIXSessionRunnerTeardown:
    """Teardown must flush queued outbound before cutting the wire.

    The writer used to exit the moment _stop_event was set, so a Logout
    queued just before teardown could be dropped.
    """

    @pytest.mark.asyncio
    async def test_seq_too_low_logout_reaches_the_wire(
        self, engine, session, transport
    ):
        """A too-low sequence queues a Logout; the engine must send it."""
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        session._state.incoming_seq_num = 5  # expecting 6
        await engine.start()

        # Act: feed a message with seq 3 (too low, no PossDupFlag)
        low = FIXMessageFactory.create_heartbeat("SERVER", "CLIENT", seq=3)
        transport.feed(low.serialize())
        await _wait_until(
            lambda: any(b"35=5" in d for d in transport.sent), timeout=2.0
        )

        # Assert: the Logout actually went out, and the session is parked
        assert any(b"35=5" in d for d in transport.sent)
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_stop_drains_queue_before_closing(
        self, engine, session, transport
    ):
        """stop() sends what is already queued before closing the transport."""
        # Arrange
        msg = FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        await session.send(msg)
        msg_bytes = msg.serialize()

        # Act: start then stop immediately — the drain must flush the queue
        await engine.start()
        await engine.stop()

        # Assert
        assert msg_bytes in transport.sent

    @pytest.mark.asyncio
    async def test_stop_is_bounded_when_transport_is_dead(
        self, engine, session, transport
    ):
        """A failing send must not make stop() hang."""
        # Arrange
        transport.send = AsyncMock(side_effect=ConnectionError("dead"))
        await session.send(
            FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        )
        await engine.start()

        # Act
        await asyncio.wait_for(engine.stop(), timeout=2.0)

        # Assert: teardown completed and bookkeeping cleared
        assert engine._writer_task is None

    @pytest.mark.asyncio
    async def test_writer_exits_when_stopped_and_empty(self, engine):
        """The writer drains then exits; no busy loop after stop."""
        # Arrange
        await engine.start()

        # Act
        await engine.stop()

        # Assert
        assert engine._writer_task is None
        assert engine._heartbeat_task is None

    @pytest.mark.asyncio
    async def test_peer_initiated_logout_tears_down_engine(
        self, engine, session, transport
    ):
        """A Logout from the peer must close the engine, not leave it running.

        Otherwise the session is DISCONNECTED but the tasks and transport
        stay alive until someone calls disconnect() by hand.
        """
        # Arrange
        engine._heartbeat_poll = 0.01
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: the peer initiates logout
        peer_logout = FIXMessageFactory.create_logout(
            "SERVER", "CLIENT", seq=1
        )
        transport.feed(peer_logout.serialize())
        await _wait_until(lambda: transport.is_connected is False, timeout=2.0)

        # Assert: session parked, transport closed, no task left running
        assert session.status == SessionStatus.DISCONNECTED
        assert transport.is_connected is False
        await _wait_until(
            lambda: all(
                t is None or t.done()
                for t in (
                    engine._writer_task,
                    engine._reader_task,
                    engine._heartbeat_task,
                )
            ),
            timeout=1.0,
        )


async def _drain_writer(engine: FIXSessionRunner, timeout: float = 2.0) -> None:
    """Wait until the session queue is empty and the writer has had a
    chance to flush the last message.

    Polls the queue with a 10ms sleep until empty, then yields a few extra
    turns so serialize() + transport.send() can complete. The previous
    "yield 4 times" version was racy once a reader was running alongside
    the writer (event loop scheduling wasn't deterministic enough).
    """
    deadline = asyncio.get_event_loop().time() + timeout
    while not engine._session._send_queue.empty():
        if asyncio.get_event_loop().time() > deadline:
            return
        await asyncio.sleep(0.01)
    # Queue is empty; give the writer a few turns to finish serializing
    # and hitting the transport.
    for _ in range(5):
        await asyncio.sleep(0)


async def _drain_reader(engine: FIXSessionRunner, turns: int = 4) -> None:
    """Yield to the event loop a few times so the reader task can process
    anything the transport has already received.
    """
    for _ in range(turns):
        await asyncio.sleep(0)


class TestFIXSessionRunnerCallbacks:
    """Application callbacks run off the reader path.

    A slow callback must not stall protocol handling: heartbeats and
    TestRequest responses keep flowing while the application is busy.
    """

    @pytest.mark.asyncio
    async def test_slow_callback_does_not_block_protocol_handling(
        self, engine, session, transport
    ):
        """A TestRequest is answered while a callback is still running."""
        # Arrange
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow(msg) -> None:
            started.set()
            await release.wait()

        session.on_message(slow)
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: the first message occupies the callback task
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=1
            ).serialize()
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        # A TestRequest arrives while the callback is still stuck
        transport.feed(
            FIXMessageFactory.create_test_request(
                "SERVER", "CLIENT", seq=2, test_req_id="PING"
            ).serialize()
        )

        # Assert: the Heartbeat answer reaches the wire regardless
        await _wait_until(
            lambda: any(
                b"35=0" in data and b"112=PING" in data
                for data in transport.sent
            ),
            timeout=2.0,
        )

        # Cleanup
        release.set()
        await engine.stop()

    @pytest.mark.asyncio
    async def test_callback_error_does_not_kill_the_session(
        self, engine, session, transport
    ):
        """A raising callback is logged; the session keeps running."""
        # Arrange
        calls: list[str] = []

        async def boom(msg) -> None:
            calls.append(msg.msg_type)
            raise RuntimeError("app bug")

        session.on_message(boom)
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=1
            ).serialize()
        )

        # Assert
        await _wait_until(lambda: calls, timeout=2.0)
        assert session.status == SessionStatus.LOGGED_ON
        assert engine._reader_task is not None
        assert not engine._reader_task.done()

    @pytest.mark.asyncio
    async def test_callbacks_preserve_message_order(
        self, engine, session, transport
    ):
        """One callback task means messages arrive in the order received."""
        # Arrange
        seen: list[int] = []
        session.on_message(lambda msg: seen.append(msg.sequence))
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act
        for seq in (1, 2, 3):
            transport.feed(
                FIXMessageFactory.create_heartbeat(
                    "SERVER", "CLIENT", seq=seq
                ).serialize()
            )

        # Assert
        await _wait_until(lambda: len(seen) == 3, timeout=2.0)
        assert seen == [1, 2, 3]

    @pytest.mark.asyncio
    async def test_processed_messages_reach_callbacks_before_stop_returns(
        self, engine, session, transport
    ):
        """Shutdown drains queued callbacks instead of dropping them."""
        # Arrange
        seen: list[int] = []
        session.on_message(lambda msg: seen.append(msg.sequence))
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: let the reader process it, then shut down
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=1
            ).serialize()
        )
        await _wait_until(
            lambda: session._state.incoming_seq_num == 1, timeout=2.0
        )
        await engine.stop()

        # Assert
        assert seen == [1]

    @pytest.mark.asyncio
    async def test_callback_queue_overflow_errors_the_session(self, transport):
        """A wedged application fails the session instead of growing memory.

        Dropping messages silently would leave the app with a wrong view of
        its orders, so overflow is fatal and visible.
        """
        # Arrange: a queue of one, and a callback that never returns
        session = FIXSession(
            SessionConfig(
                sender_comp_id="CLIENT",
                target_comp_id="SERVER",
                callback_queue_size=1,
            )
        )
        engine = FIXSessionRunner(session, transport)
        release = asyncio.Event()
        started = asyncio.Event()

        async def stuck(msg) -> None:
            started.set()
            await release.wait()

        session.on_message(stuck)
        session.status = SessionStatus.LOGGED_ON
        await engine.start()

        # Act: one message occupies the callback task, the next fills the
        # queue, and the third has nowhere to go
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=1
            ).serialize()
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=2
            ).serialize()
        )
        await _wait_until(lambda: engine.callback_queue_depth == 1, timeout=2.0)
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=3
            ).serialize()
        )

        # Assert: the session fails loudly and the transport is closed
        await _wait_until(
            lambda: session.status == SessionStatus.ERROR, timeout=2.0
        )
        assert transport.is_connected is False

        # Cleanup
        release.set()
        await engine.stop()

    @pytest.mark.asyncio
    async def test_polling_task_does_not_swallow_cancellation(
        self, engine, session, transport
    ):
        """Cancellation must not be mistaken for a poll timeout.

        asyncio can surface a cancellation as TimeoutError when it races
        with wait_for's timeout. Swallowing it leaves the task running
        forever, which hangs event-loop teardown.
        """
        # Arrange: get the callback task polling with work just done
        transport.feed(_peer_logon())
        await engine.connect()
        session._state.test_request_id = "POST-CONNECT"
        transport.feed(
            FIXMessageFactory.create_heartbeat(
                "SERVER", "CLIENT", seq=2, test_req_id="POST-CONNECT"
            ).serialize()
        )
        for _ in range(4):
            await asyncio.sleep(0)
        task = engine._callback_task
        assert task is not None

        # Act
        task.cancel()

        # Assert: it actually stops instead of resuming the poll loop
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1.0)

    @pytest.mark.asyncio
    async def test_callback_task_lifecycle(self, engine):
        """The callback task is spawned on start and cleared on stop."""
        # Arrange
        await engine.start()
        assert engine._callback_task is not None

        # Act
        await engine.stop()

        # Assert
        assert engine._callback_task is None


def _peer_logon(seq: int = 1) -> bytes:
    """Serialized Logon from the server, for driving the handshake."""
    return FIXMessageFactory.create_logon(
        sender="SERVER", target="CLIENT", seq=seq
    ).serialize()


async def _wait_for_sent(
    transport: InMemoryTransport, data: bytes, timeout: float = 2.0
) -> None:
    """Wait until ``data`` appears in transport.sent or raise TimeoutError.

    Use this instead of ``_drain_writer`` when the test needs to assert on
    a specific message reaching the wire: polling the actual state is more
    reliable than counting yields.
    """
    deadline = asyncio.get_event_loop().time() + timeout
    while data not in transport.sent:
        if asyncio.get_event_loop().time() > deadline:
            raise TimeoutError(
                f"data not in transport.sent within {timeout}s"
            )
        await asyncio.sleep(0.01)


async def _wait_until(predicate, timeout: float) -> None:
    """Wait until ``predicate()`` is truthy, or raise TimeoutError."""
    deadline = asyncio.get_event_loop().time() + timeout
    while not predicate():
        if asyncio.get_event_loop().time() > deadline:
            raise TimeoutError(f"condition not met within {timeout}s")
        await asyncio.sleep(0.01)


async def _wait_for_status(
    session: FIXSession, target: SessionStatus, timeout: float
) -> None:
    """Wait until session.status reaches target or raise TimeoutError."""
    deadline = asyncio.get_event_loop().time() + timeout
    while session.status != target:
        if asyncio.get_event_loop().time() > deadline:
            raise TimeoutError(
                f"session.status did not reach {target} within {timeout}s"
            )
        await asyncio.sleep(0.01)
