"""Answering a peer's ResendRequest with real replays.

A ResendRequest asks us to re-emit messages we already sent. The replay keeps
its original MsgSeqNum and carries ``PossDupFlag=Y`` and ``OrigSendingTime``,
so the peer's sequence view does not move. Administrative messages and
anything no longer stored are gap-filled instead. A resend must never consume
an outgoing sequence number: the numbers in the burst are already assigned.
"""

import asyncio

import pytest

from fixwire.core.factory import FIXMessageFactory
from fixwire.core.message import FIXMessage
from fixwire.core.outbox import InMemoryOutbox
from fixwire.core.parser import FIXParser
from fixwire.core.sequence import InMemorySequenceStore
from fixwire.core.session import (
    FIXSession,
    SessionConfig,
    SessionQueueFullError,
    SessionStatus,
)
from fixwire.core.tags import MsgType, Tags

KEY = ("CLIENT", "SERVER")


def _session(**overrides) -> FIXSession:
    """A logged-on session; handshakes are covered by test_session.py."""
    config = SessionConfig(
        sender_comp_id="CLIENT", target_comp_id="SERVER", **overrides
    )
    session = FIXSession(config)
    session.status = SessionStatus.LOGGED_ON
    return session


def _order(cl_ord_id: str) -> FIXMessage:
    """A minimal application message (NewOrderSingle)."""
    msg = FIXMessage()
    msg.msg_type = MsgType.NEW_ORDER_SINGLE
    msg.set(Tags.CL_ORD_ID, cl_ord_id)
    msg.set(Tags.SYMBOL, "AAPL")
    msg.set(Tags.SIDE, "1")
    msg.set(Tags.ORDER_QTY, "100")
    msg.set(Tags.ORD_TYPE, "2")
    msg.set(21, "1")  # HandlInst
    return msg


async def _send_orders(session: FIXSession, count: int) -> None:
    for index in range(count):
        await session.send(_order(f"ORDER-{index}"))


async def _request_resend(
    session: FIXSession, begin: int, end: int, seq: int | None = None
) -> None:
    """Feed a ResendRequest as if the peer had just sent it."""
    request = FIXMessageFactory.create_resend_request(
        "SERVER",
        "CLIENT",
        seq=seq if seq is not None else session.get_next_expected_seq_num(),
        begin_seq_no=begin,
        end_seq_no=end,
    )
    await session.receive(request.serialize())


def _drain(session: FIXSession) -> list[FIXMessage]:
    messages: list[FIXMessage] = []
    while not session._send_queue.empty():
        messages.append(session._send_queue.get_nowait())
    return messages


def _reparse(msg: FIXMessage) -> FIXMessage:
    return FIXParser().parse(msg.serialize())[0]


class _SlowSequenceStore(InMemorySequenceStore):
    """Yields on save, so a competing task can resume mid-send."""

    async def save(self, state) -> None:
        await asyncio.sleep(0)
        await super().save(state)


class _SlowOutbox(InMemoryOutbox):
    """Yields while reading and appending, exposing interleaving bugs."""

    async def append(self, key, seq: int, data: bytes) -> None:
        await asyncio.sleep(0)
        await super().append(key, seq, data)

    async def get_records(self, key, begin: int, end: int = 0):
        await asyncio.sleep(0)
        return await super().get_records(key, begin, end)


class TestResendReplay:
    """Application messages are re-emitted, not gap-filled away."""

    @pytest.mark.asyncio
    async def test_single_message_is_replayed_as_a_duplicate(self):
        """The replay is the original message, flagged as a retransmission."""
        # Arrange
        session = _session()
        await session.send(_order("ORDER-0"))
        original = _drain(session)[0]

        # Act
        await _request_resend(session, begin=1, end=1)

        # Assert
        replay = _drain(session)[0]
        assert replay.msg_type == MsgType.NEW_ORDER_SINGLE
        assert replay.sequence == 1
        assert replay.get(Tags.CL_ORD_ID) == "ORDER-0"
        assert replay.get(Tags.POSS_DUP_FLAG) == "Y"
        assert _reparse(replay).client_order_id == "ORDER-0"
        assert original.sequence == replay.sequence

    @pytest.mark.asyncio
    async def test_orig_sending_time_holds_the_original_timestamp(self):
        """Tag 52 is refreshed; tag 122 keeps when it was first sent."""
        # Arrange
        outbox = InMemoryOutbox()
        session = _session(outbox=outbox)
        stored = _order("ORDER-0")
        stored.sender = "CLIENT"
        stored.target = "SERVER"
        stored.sequence = 1
        stored.set(Tags.SENDING_TIME, "20240101-12:00:00.000")
        await outbox.append(KEY, 1, stored.serialize())
        session._state.outgoing_seq_num = 1

        # Act
        await _request_resend(session, begin=1, end=1)

        # Assert
        replay = _drain(session)[0]
        assert replay.get(Tags.ORIG_SENDING_TIME) == "20240101-12:00:00.000"
        assert replay.get(Tags.SENDING_TIME) != "20240101-12:00:00.000"

    @pytest.mark.asyncio
    async def test_a_range_keeps_the_original_sequence_numbers(self):
        """Every replayed message carries the number it was first sent with."""
        # Arrange
        session = _session()
        await _send_orders(session, 3)
        _drain(session)

        # Act
        await _request_resend(session, begin=1, end=3)

        # Assert
        assert [msg.sequence for msg in _drain(session)] == [1, 2, 3]

    @pytest.mark.asyncio
    async def test_end_seq_zero_means_up_to_the_last_message_sent(self):
        """EndSeqNo=0 is FIX's 'through the end'."""
        # Arrange
        session = _session()
        await _send_orders(session, 3)
        _drain(session)

        # Act
        await _request_resend(session, begin=2, end=0)

        # Assert
        replays = _drain(session)
        assert [msg.sequence for msg in replays] == [2, 3]

    @pytest.mark.asyncio
    async def test_resend_advances_neither_the_counter_nor_the_store(self):
        """A burst reuses assigned numbers, so nothing may move."""
        # Arrange
        outbox = InMemoryOutbox()
        session = _session(outbox=outbox)
        await _send_orders(session, 3)
        _drain(session)
        outgoing_before = session._state.outgoing_seq_num
        stored_before = await outbox.count(KEY)

        # Act
        await _request_resend(session, begin=1, end=3)

        # Assert
        assert session._state.outgoing_seq_num == outgoing_before
        assert session.get_next_send_seq_num() == outgoing_before + 1
        assert await outbox.count(KEY) == stored_before


class TestResendGapFill:
    """What cannot be replayed is gap-filled, never silently skipped."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "msg_type",
        [
            MsgType.LOGON,
            MsgType.LOGOUT,
            MsgType.HEARTBEAT,
            MsgType.TEST_REQUEST,
            MsgType.RESEND_REQUEST,
            MsgType.SEQUENCE_RESET,
            MsgType.REJECT,
        ],
    )
    async def test_every_administrative_message_is_gap_filled(self, msg_type):
        """Replaying admin traffic would repeat an action already taken."""
        # Arrange
        session = _session()
        msg = FIXMessage()
        msg.msg_type = msg_type
        await session.send(msg)
        _drain(session)

        # Act
        await _request_resend(session, begin=1, end=1)

        # Assert
        burst = _drain(session)
        assert len(burst) == 1
        assert burst[0].msg_type == MsgType.SEQUENCE_RESET
        assert burst[0].sequence == 1
        assert burst[0].get(Tags.GAP_FILL_FLAG) == "Y"
        assert burst[0].get(Tags.NEW_SEQ_NO) == "2"

    @pytest.mark.asyncio
    async def test_administrative_messages_between_app_messages(self):
        """Heartbeats are never replayed; the peer is moved past them."""
        # Arrange
        session = _session()
        await session.send(_order("ORDER-0"))  # 1
        await session.send(
            FIXMessageFactory.create_heartbeat("CLIENT", "SERVER", 0)
        )  # 2
        await session.send(_order("ORDER-1"))  # 3
        _drain(session)

        # Act
        await _request_resend(session, begin=1, end=3)

        # Assert
        burst = _drain(session)
        assert [msg.msg_type for msg in burst] == [
            MsgType.NEW_ORDER_SINGLE,
            MsgType.SEQUENCE_RESET,
            MsgType.NEW_ORDER_SINGLE,
        ]
        gap_fill = burst[1]
        assert gap_fill.sequence == 2
        assert gap_fill.get(Tags.GAP_FILL_FLAG) == "Y"
        assert gap_fill.get(Tags.NEW_SEQ_NO) == "3"

    @pytest.mark.asyncio
    async def test_a_pruned_head_is_gap_filled(self):
        """Missing entries become one gap fill covering the hole."""
        # Arrange
        outbox = InMemoryOutbox()
        session = _session(outbox=outbox)
        await _send_orders(session, 3)
        _drain(session)
        await outbox.prune(KEY, 1)

        # Act
        await _request_resend(session, begin=1, end=3)

        # Assert
        burst = _drain(session)
        assert burst[0].msg_type == MsgType.SEQUENCE_RESET
        assert burst[0].sequence == 1
        assert burst[0].get(Tags.NEW_SEQ_NO) == "2"
        assert [msg.sequence for msg in burst[1:]] == [2, 3]

    @pytest.mark.asyncio
    async def test_nothing_stored_at_all_is_a_single_gap_fill(self):
        """An empty store still moves the peer to the end of the range."""
        # Arrange
        session = _session()
        session._state.outgoing_seq_num = 3

        # Act
        await _request_resend(session, begin=1, end=3)

        # Assert
        burst = _drain(session)
        assert len(burst) == 1
        assert burst[0].msg_type == MsgType.SEQUENCE_RESET
        assert burst[0].sequence == 1
        assert burst[0].get(Tags.NEW_SEQ_NO) == "4"

    @pytest.mark.asyncio
    async def test_an_unreadable_record_is_gap_filled(self):
        """A corrupt journal entry is treated as missing, never replayed."""
        # Arrange
        outbox = InMemoryOutbox()
        session = _session(outbox=outbox)
        await _send_orders(session, 2)
        _drain(session)
        await outbox.append(KEY, 2, b"not a fix message")

        # Act
        await _request_resend(session, begin=1, end=2)

        # Assert
        burst = _drain(session)
        assert burst[0].msg_type == MsgType.NEW_ORDER_SINGLE
        assert burst[0].sequence == 1
        assert burst[1].msg_type == MsgType.SEQUENCE_RESET
        assert burst[1].sequence == 2
        assert burst[1].get(Tags.NEW_SEQ_NO) == "3"

    @pytest.mark.asyncio
    async def test_a_range_beyond_what_we_sent_is_ignored(self):
        """A request starting past our last message has no answer."""
        # Arrange
        session = _session()
        await _send_orders(session, 1)
        _drain(session)

        # Act
        await _request_resend(session, begin=5, end=10)

        # Assert
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_a_request_ending_past_our_last_message_is_clamped(self):
        """Replay what exists; do not pretend to have sent more."""
        # Arrange
        session = _session()
        await _send_orders(session, 2)
        _drain(session)

        # Act
        await _request_resend(session, begin=1, end=9)

        # Assert
        assert [msg.sequence for msg in _drain(session)] == [1, 2]


class TestResendQueueDiscipline:
    """A burst is one atomic slice of work, bounded like any send."""

    @pytest.mark.asyncio
    async def test_a_concurrent_send_cannot_split_the_burst(self):
        """The range is read once, then enqueued without yielding.

        A flood of application traffic stays runnable throughout the resend.
        If the burst loop yielded, one of those messages would land between
        two replays and the peer would see a sequence gap.
        """
        # Arrange
        session = _session(
            outbox=_SlowOutbox(), sequence_store=_SlowSequenceStore()
        )
        await _send_orders(session, 3)
        _drain(session)

        async def flood() -> None:
            for index in range(10):
                await session.send(_order(f"LATE-{index}"))

        flood_task = asyncio.create_task(flood())

        # Act
        await _request_resend(session, begin=1, end=3)
        await flood_task

        # Assert: the three replays sit together
        burst = _drain(session)
        replayed = [
            msg.sequence
            for msg in burst
            if msg.get(Tags.POSS_DUP_FLAG) == "Y"
        ]
        assert replayed == [1, 2, 3]
        positions = [
            index
            for index, msg in enumerate(burst)
            if msg.get(Tags.POSS_DUP_FLAG) == "Y"
        ]
        assert positions == [positions[0], positions[0] + 1, positions[0] + 2]

    @pytest.mark.asyncio
    async def test_the_burst_honours_the_queue_bound(self):
        """A burst that cannot fit is refused like any other send."""
        # Arrange
        outbox = InMemoryOutbox()
        session = _session(outbox=outbox, send_queue_size=2)
        for seq in (1, 2, 3):
            stored = _order(f"ORDER-{seq}")
            stored.sender = "CLIENT"
            stored.target = "SERVER"
            stored.sequence = seq
            await outbox.append(KEY, seq, stored.serialize())
        session._state.outgoing_seq_num = 3

        # Act & Assert
        with pytest.raises(SessionQueueFullError):
            await _request_resend(session, begin=1, end=3)

        assert session.pending_send_count() == 2
