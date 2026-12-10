"""Reconnect must not skip the messages missed while the session was down.

A peer's Logon carries its own MsgSeqNum. Before this fix we adopted it as
the new incoming baseline, which silently swallowed everything the peer sent
while we were disconnected: the numbers advanced but nobody ever asked for
the missing range. The persisted baseline now records the last number the
application actually saw, so a reconnect surfaces the gap as a ResendRequest.

The flip side is replay delivery: a requested resend arrives with numbers
below the adopted baseline and ``PossDupFlag=Y``. Those messages were never
delivered, so they must reach the application rather than be discarded as
duplicates. Only numbers we have already handed over are duplicates.
"""

import pytest

from fixwire.core.factory import FIXMessageFactory
from fixwire.core.message import FIXMessage
from fixwire.core.sequence import InMemorySequenceStore, SequenceState
from fixwire.core.session import (
    FIXSession,
    SessionConfig,
    SessionRole,
    SessionStatus,
)
from fixwire.core.tags import MsgType, Tags


def _drain(session: FIXSession) -> list[FIXMessage]:
    """Remove and return everything queued for the transport."""
    messages: list[FIXMessage] = []
    while not session._send_queue.empty():
        messages.append(session._send_queue.get_nowait())
    return messages


def _resend_requests(messages: list[FIXMessage]) -> list[FIXMessage]:
    return [msg for msg in messages if msg.msg_type == MsgType.RESEND_REQUEST]


def _initiator(store: InMemorySequenceStore) -> FIXSession:
    return FIXSession(
        SessionConfig(
            sender_comp_id="CLIENT",
            target_comp_id="SERVER",
            sequence_store=store,
        )
    )


def _acceptor(store: InMemorySequenceStore) -> FIXSession:
    return FIXSession(
        SessionConfig(
            sender_comp_id="SERVER",
            target_comp_id="PLACEHOLDER",
            role=SessionRole.ACCEPTOR,
            sequence_store=store,
        )
    )


async def _seed(
    store: InMemorySequenceStore,
    sender: str,
    target: str,
    incoming: int,
    outgoing: int = 5,
) -> None:
    await store.save(
        SequenceState(
            sender_comp_id=sender,
            target_comp_id=target,
            outgoing=outgoing,
            incoming=incoming,
        )
    )


def _logged_on_with_open_gap(
    store: InMemorySequenceStore,
    expected: int,
    delivered: int,
) -> FIXSession:
    """A logged-on session whose expected baseline is past the delivered one.

    This is the state left behind after a Logon adopted the peer's sequence
    and a resend was requested but not yet answered.
    """
    session = _initiator(store)
    session.status = SessionStatus.LOGGED_ON
    session._state.incoming_seq_num = expected - 1
    session._state.last_delivered_incoming = delivered
    return session


class TestReconnectGapAtLogon:
    """The peer's Logon sequence exposes the messages missed while down."""

    @pytest.mark.asyncio
    async def test_initiator_requests_missed_range_after_logon(self):
        """Persisted incoming=50, peer Logon 100 → ask for 51..99."""
        # Arrange
        store = InMemorySequenceStore()
        await _seed(store, "CLIENT", "SERVER", incoming=50)
        session = _initiator(store)
        await session.connect()
        _drain(session)  # our Logon
        reply = FIXMessageFactory.create_logon("SERVER", "CLIENT", seq=100)

        # Act
        await session.receive(reply.serialize())

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 101
        assert session._state.last_delivered_incoming == 50
        requests = _resend_requests(_drain(session))
        assert len(requests) == 1
        assert requests[0].get(Tags.BEGIN_SEQ_NO) == "51"
        assert requests[0].get(Tags.END_SEQ_NO) == "99"

    @pytest.mark.asyncio
    async def test_acceptor_requests_missed_range_after_logon(self):
        """The accept path restores the store before it measures the gap."""
        # Arrange
        store = InMemorySequenceStore()
        await _seed(store, "SERVER", "CLIENT", incoming=50)
        session = _acceptor(store)
        peer_logon = FIXMessageFactory.create_logon("CLIENT", "SERVER", seq=100)

        # Act
        await session.receive(peer_logon.serialize())

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 101
        assert session._state.last_delivered_incoming == 50
        queued = _drain(session)
        assert [msg.msg_type for msg in queued] == [
            MsgType.LOGON,
            MsgType.RESEND_REQUEST,
        ]
        request = queued[1]
        assert request.get(Tags.BEGIN_SEQ_NO) == "51"
        assert request.get(Tags.END_SEQ_NO) == "99"

    @pytest.mark.asyncio
    async def test_fresh_session_adopts_the_logon_baseline_silently(self):
        """No persisted state means the Logon is the start, not a gap."""
        # Arrange
        store = InMemorySequenceStore()
        session = _initiator(store)
        await session.connect()
        _drain(session)  # our Logon
        reply = FIXMessageFactory.create_logon("SERVER", "CLIENT", seq=100)

        # Act
        await session.receive(reply.serialize())

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 101
        assert session._state.last_delivered_incoming == 100
        assert _resend_requests(_drain(session)) == []
        state = await store.load(("CLIENT", "SERVER"))
        assert state is not None
        assert state.incoming == 100


class TestReplayDelivery:
    """A requested resend was never delivered, so it is not a duplicate."""

    @pytest.mark.asyncio
    async def test_replay_between_delivered_and_expected_reaches_the_app(self):
        """PossDup with a number we never delivered is application traffic."""
        # Arrange
        store = InMemorySequenceStore()
        session = _logged_on_with_open_gap(store, expected=101, delivered=50)
        received: list[FIXMessage] = []
        session.on_message(received.append)
        replay = FIXMessageFactory.create_heartbeat("SERVER", "CLIENT", seq=51)
        replay.set(Tags.POSS_DUP_FLAG, "Y")

        # Act
        await session.receive(replay.serialize())

        # Assert
        assert [msg.sequence for msg in received] == [51]
        assert session.status == SessionStatus.LOGGED_ON
        assert session._state.last_delivered_incoming == 51
        assert session.get_next_expected_seq_num() == 101
        state = await store.load(("CLIENT", "SERVER"))
        assert state is not None
        assert state.incoming == 51

    @pytest.mark.asyncio
    async def test_a_number_already_delivered_is_dropped_as_a_duplicate(self):
        """PossDup at or below the delivered mark was already seen."""
        # Arrange
        store = InMemorySequenceStore()
        session = _logged_on_with_open_gap(store, expected=101, delivered=50)
        received: list[FIXMessage] = []
        session.on_message(received.append)
        duplicate = FIXMessageFactory.create_heartbeat(
            "SERVER", "CLIENT", seq=50
        )
        duplicate.set(Tags.POSS_DUP_FLAG, "Y")

        # Act
        await session.receive(duplicate.serialize())

        # Assert
        assert received == []
        assert session.status == SessionStatus.LOGGED_ON
        assert session._state.last_delivered_incoming == 50

    @pytest.mark.asyncio
    async def test_a_low_number_without_poss_dup_still_terminates(self):
        """The duplicate exemption applies only to retransmissions."""
        # Arrange
        store = InMemorySequenceStore()
        session = _logged_on_with_open_gap(store, expected=101, delivered=50)
        received: list[FIXMessage] = []
        session.on_message(received.append)
        low = FIXMessageFactory.create_heartbeat("SERVER", "CLIENT", seq=50)

        # Act
        await session.receive(low.serialize())

        # Assert
        assert received == []
        assert session.status == SessionStatus.ERROR
        assert [msg.msg_type for msg in _drain(session)] == [MsgType.LOGOUT]


class TestReconnectDuringOpenGap:
    """The store keeps the gap open until the replay actually arrives."""

    @pytest.mark.asyncio
    async def test_persisted_incoming_is_the_delivered_number(self):
        """The transient baseline is not made durable, the delivered one is."""
        # Arrange
        store = InMemorySequenceStore()
        await _seed(store, "CLIENT", "SERVER", incoming=50)
        session = _initiator(store)
        await session.connect()
        _drain(session)
        reply = FIXMessageFactory.create_logon("SERVER", "CLIENT", seq=100)

        # Act
        await session.receive(reply.serialize())

        # Assert: expected is 101, but the store still says 50
        assert session.get_next_expected_seq_num() == 101
        state = await store.load(("CLIENT", "SERVER"))
        assert state is not None
        assert state.incoming == 50

    @pytest.mark.asyncio
    async def test_a_restart_before_the_replay_re_requests_the_gap(self):
        """Dying mid-resend leaves the gap open for the next session."""
        # Arrange: first session adopts 100 and asks for 51..99, then dies
        store = InMemorySequenceStore()
        await _seed(store, "CLIENT", "SERVER", incoming=50)
        first = _initiator(store)
        await first.connect()
        _drain(first)
        await first.receive(
            FIXMessageFactory.create_logon(
                "SERVER", "CLIENT", seq=100
            ).serialize()
        )
        _drain(first)

        # Act: a new session restores the store and logs on at 101
        second = _initiator(store)
        await second.connect()
        _drain(second)  # our Logon
        await second.receive(
            FIXMessageFactory.create_logon(
                "SERVER", "CLIENT", seq=101
            ).serialize()
        )

        # Assert: the same missing range is requested again
        requests = _resend_requests(_drain(second))
        assert len(requests) == 1
        assert requests[0].get(Tags.BEGIN_SEQ_NO) == "51"
        assert requests[0].get(Tags.END_SEQ_NO) == "100"


class TestGapFillConfirmsAdoptedBaseline:
    """A GapFill at the expected number closes the range, it is not stale."""

    @pytest.mark.asyncio
    async def test_gap_fill_equal_to_expected_counts_as_delivered(self):
        """new_seq == expected confirms a baseline adopted from Logon."""
        # Arrange
        store = InMemorySequenceStore()
        session = _logged_on_with_open_gap(store, expected=101, delivered=50)
        fill = FIXMessageFactory.create_sequence_reset(
            "SERVER", "CLIENT", seq=101, new_seq_no=101, gap_fill=True
        )

        # Act
        await session.receive(fill.serialize())

        # Assert
        assert session.get_next_expected_seq_num() == 101
        assert session._state.last_delivered_incoming == 100
        state = await store.load(("CLIENT", "SERVER"))
        assert state is not None
        assert state.incoming == 100

    @pytest.mark.asyncio
    async def test_a_gap_fill_below_expected_is_still_ignored(self):
        """Rewinding the baseline would make the next real message a gap."""
        # Arrange
        store = InMemorySequenceStore()
        session = _logged_on_with_open_gap(store, expected=101, delivered=50)
        stale = FIXMessageFactory.create_sequence_reset(
            "SERVER", "CLIENT", seq=100, new_seq_no=100, gap_fill=True
        )

        # Act
        await session.receive(stale.serialize())

        # Assert
        assert session.get_next_expected_seq_num() == 101
        assert session._state.last_delivered_incoming == 50
