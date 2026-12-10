"""FIX Session - Manages FIX session state and protocol.

Handles logon, logout, heartbeat, and sequence number management.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

import structlog

from fixwire.core.constants import BEGIN_STRING
from fixwire.core.factory import FIXMessageFactory
from fixwire.core.message import FIXMessage
from fixwire.core.outbox import InMemoryOutbox, Outbox
from fixwire.core.parser import FIXParseError, FIXParser, ParserConfig
from fixwire.core.sequence import InMemorySequenceStore, SequenceState, SequenceStore
from fixwire.core.tags import (
    FIELD_FORMATS,
    REQUIRED_TAGS,
    MsgType,
    SessionRejectReason,
    Tags,
)
from fixwire.core.time import utc_now

logger = structlog.get_logger()


class SessionStatus(StrEnum):
    """FIX Session Statuses."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    WAITING_LOGON = "waiting_logon"
    LOGGED_ON = "logged_on"
    WAITING_LOGOUT = "waiting_logout"
    ERROR = "error"


class SessionRole(StrEnum):
    """Which side of the FIX handshake a session plays.

    Both roles use the same state machine. The difference is who opens the
    session: the initiator sends a Logon, the acceptor waits for one and
    answers it.
    """
    INITIATOR = "initiator"
    ACCEPTOR = "acceptor"


class SessionNotLoggedOnError(RuntimeError):
    """An application message was queued while the session is not logged on.

    Application traffic is only accepted on a live session. A message
    parked on a dead session would either have to be flushed onto the next
    connection — invalid, because it would precede the Logon — or dropped,
    which loses it silently.
    """


class SessionQueueFullError(RuntimeError):
    """The outbound queue is full, so the message was not accepted.

    Raised instead of blocking: ``send()`` is also called from the reader
    and heartbeat tasks, so waiting would let an application backlog starve
    protocol traffic. The transport is not draining, which means the
    session cannot keep its half of the wire.
    """


class SessionRoleError(RuntimeError):
    """A lifecycle method was called by the wrong side of the session.

    The two roles share one state machine, but only the initiator may open
    a session. An acceptor that sent its own Logon would race the peer's.
    """


# A FIX integer is an optional minus and ASCII digits. ``int()`` alone is
# too permissive: it accepts surrounding spaces and digit separators.
_INTEGER = re.compile(r"-?\d+", re.ASCII)

# Session-level messages belong to session management and may be queued in
# any state: the handshake has to work before the session is logged on.
_SESSION_LEVEL_MSG_TYPES: frozenset[MsgType] = frozenset({
    MsgType.LOGON,
    MsgType.LOGOUT,
    MsgType.HEARTBEAT,
    MsgType.TEST_REQUEST,
    MsgType.RESEND_REQUEST,
    MsgType.SEQUENCE_RESET,
    MsgType.REJECT,
})

# Before the session is established only these can complete or abort the
# handshake. Everything else belongs to a session that does not exist yet.
_PRE_LOGON_MSG_TYPES: frozenset[MsgType] = frozenset({
    MsgType.LOGON,
    MsgType.LOGOUT,
    MsgType.REJECT,
})

_PRE_LOGON_STATUSES: frozenset[SessionStatus] = frozenset({
    SessionStatus.DISCONNECTED,
    SessionStatus.CONNECTING,
    SessionStatus.WAITING_LOGON,
})

# Administrative traffic is never replayed: re-emitting a Logon, Heartbeat or
# Reject would repeat an action the peer has already taken. It is gap-filled
# instead, which is the same distinction the send guard draws.
_NON_REPLAYABLE_MSG_TYPES: frozenset[MsgType] = _SESSION_LEVEL_MSG_TYPES


@dataclass
class SessionConfig:
    """FIX Session Configuration."""
    sender_comp_id: str
    target_comp_id: str
    # Which side of the handshake this session plays. The default keeps the
    # initiating behaviour for existing callers; a server is an acceptor.
    role: SessionRole = SessionRole.INITIATOR
    heartbeat_interval: int = 30
    logon_timeout: int = 10
    logout_timeout: int = 10
    reset_seq_num: bool = False
    max_retries: int = 3
    retry_delay: float = 1.0
    parser: ParserConfig = field(default_factory=ParserConfig)
    # Bounds the queue feeding application callbacks. None means unbounded;
    # 0 and negative are rejected in __post_init__.
    callback_queue_size: int | None = 10_000
    # Bounds the outbound queue. Overflow raises SessionQueueFullError rather
    # than blocking. None means unbounded; 0 and negative are rejected.
    send_queue_size: int | None = 10_000
    # Where sequence numbers live between runs. The default keeps them in
    # memory, so a fresh process legitimately starts at zero.
    sequence_store: SequenceStore = field(
        default_factory=InMemorySequenceStore
    )
    # Where sent messages are kept so a ResendRequest can be answered with
    # real replays. The default keeps them in memory for the session's life.
    outbox: Outbox = field(default_factory=InMemoryOutbox)

    def __post_init__(self) -> None:
        """Reject bounds and timings that would silently misbehave.

        ``asyncio.Queue(maxsize=0)`` is infinite, so a zero bound would
        disable the limit instead of enforcing it. Unbounded must be written
        as ``None`` so it is a deliberate choice. A zero heartbeat interval
        is meaningful (heartbeats off); a negative one is not.
        """
        for name in ("callback_queue_size", "send_queue_size"):
            value = getattr(self, name)
            if value is not None and value < 1:
                raise ValueError(
                    f"{name} must be a positive int or None (unbounded); "
                    f"got {value!r}"
                )
        if self.heartbeat_interval < 0:
            raise ValueError(
                "heartbeat_interval must be zero or positive; "
                f"got {self.heartbeat_interval!r}"
            )


@dataclass
class _SessionState:
    """FIX Session Internal State."""
    status: SessionStatus = SessionStatus.DISCONNECTED
    incoming_seq_num: int = 0
    # Highest inbound number actually delivered to the application. It can
    # lag incoming_seq_num while a requested resend is replayed, so a
    # restart re-requests the open gap instead of skipping it.
    last_delivered_incoming: int = 0
    outgoing_seq_num: int = 0
    # True when _restore_sequence() adopted a stored baseline. A fresh
    # session adopts the peer's first Logon sequence instead of treating
    # it as a gap starting at 1.
    had_persisted_state: bool = False
    last_received_time: datetime | None = None
    last_sent_time: datetime | None = None
    test_request_id: str | None = None
    test_request_time: datetime | None = None
    logon_time: datetime | None = None


class FIXSession:
    """FIX Session Manager.

    Manages the FIX session lifecycle including logon, logout, heartbeat,
    and sequence number tracking.

    Usage:
        session = FIXSession(config)
        await session.connect()
        await session.send(message)
        await session.disconnect()
    """

    def __init__(self, config: SessionConfig) -> None:
        self.config = config
        self.parser = FIXParser(config.parser)
        self.factory = FIXMessageFactory()
        self._store = config.sequence_store
        self._outbox = config.outbox
        self._state = _SessionState()
        self._send_queue: asyncio.Queue[FIXMessage] = asyncio.Queue(
            maxsize=config.send_queue_size or 0
        )
        self._receive_callbacks: list[Callable[[FIXMessage], Any]] = []
        self._callback_dispatcher: Callable[[FIXMessage], None] | None = None
        self._logon_validators: list[Callable[[FIXMessage], bool]] = []

    @property
    def is_connected(self) -> bool:
        """Check if session is logged on."""
        return self._state.status == SessionStatus.LOGGED_ON

    @property
    def status(self) -> SessionStatus:
        """Get current session status."""
        return self._state.status

    @status.setter
    def status(self, value: SessionStatus) -> None:
        """Set session status."""
        old_status = self._state.status
        self._state.status = value
        if old_status != value:
            logger.info("session.state_change",
                       old=old_status,
                       new=value,
                       sender=self.config.sender_comp_id,
                       target=self.config.target_comp_id)

    def on_message(self, callback: Callable[[FIXMessage], Any]) -> None:
        """Register callback for received messages."""
        self._receive_callbacks.append(callback)

    def set_callback_dispatcher(
        self, dispatcher: Callable[[FIXMessage], None] | None
    ) -> None:
        """Route message notifications through ``dispatcher``.

        The dispatcher must not block: it runs on the receive path, so
        blocking there would stall protocol handling. ``FIXSessionRunner``
        installs one that enqueues onto a dedicated task, so a slow
        application callback degrades itself rather than the session.

        With no dispatcher (standalone use), callbacks are awaited inline.

        A dispatcher may raise to signal that the session cannot continue;
        the exception travels out of ``receive()`` so the caller can tear
        the session down.
        """
        self._callback_dispatcher = dispatcher

    async def notify_callbacks(self, msg: FIXMessage) -> None:
        """Invoke every registered ``on_message`` callback.

        Called inline when no dispatcher is installed; a dispatcher calls
        it from whatever task it owns.
        """
        for callback in self._receive_callbacks:
            try:
                result = callback(msg)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.warning("session.callback_error",
                           error=str(e),
                           msg_type=msg.msg_type)

    def on_logon_request(self, validator: Callable[[FIXMessage], bool]) -> None:
        """Register a validator consulted before accepting an inbound Logon.

        Returning False rejects the session: a Logout is queued and the
        session moves to ERROR. Use this for admission policy such as
        duplicate-session detection.
        """
        self._logon_validators.append(validator)

    def _next_seq_num(self) -> int:
        """Get next outgoing sequence number."""
        self._state.outgoing_seq_num += 1
        return self._state.outgoing_seq_num

    @property
    def _session_key(self) -> tuple[str, str]:
        """Store key: our SenderCompID and the peer we are talking to."""
        return (self.config.sender_comp_id, self.config.target_comp_id)

    async def _restore_sequence(self) -> None:
        """Adopt persisted numbers, if this session has any."""
        state = await self._store.load(self._session_key)
        if state is None:
            self._state.had_persisted_state = False
            return
        self._state.had_persisted_state = True
        self._state.outgoing_seq_num = state.outgoing
        self._state.incoming_seq_num = state.incoming
        self._state.last_delivered_incoming = state.incoming
        logger.info("session.sequence_restored",
                    outgoing=state.outgoing,
                    incoming=state.incoming,
                    sender=self.config.sender_comp_id,
                    target=self.config.target_comp_id)

    async def _persist_sequence(self) -> None:
        """Write the current numbers through to the store.

        ``incoming`` is the last *delivered* number, not the transient
        expected baseline. During a resend the two differ, and persisting the
        delivered value means a restart re-requests the gap instead of
        believing it was filled.
        """
        await self._store.save(
            SequenceState(
                sender_comp_id=self.config.sender_comp_id,
                target_comp_id=self.config.target_comp_id,
                outgoing=self._state.outgoing_seq_num,
                incoming=self._state.last_delivered_incoming,
            )
        )

    async def send(self, msg: FIXMessage) -> None:
        """Send a FIX message.

        Args:
            msg: Message to send (seq num and timestamps will be set automatically).

        Raises:
            SessionNotLoggedOnError: An application message was queued while
                the session is not logged on. Session-level messages are
                exempt so the handshake can run.
            SessionQueueFullError: The outbound queue is full. The sequence
                number has not been consumed.
        """
        if (
            self.status != SessionStatus.LOGGED_ON
            and msg.msg_type not in _SESSION_LEVEL_MSG_TYPES
        ):
            raise SessionNotLoggedOnError(
                f"Cannot send {msg.msg_type!r} while session is "
                f"{self.status.value}: only session-level messages are "
                "allowed before logon"
            )

        if self._send_queue.full():
            raise SessionQueueFullError(
                f"Outbound queue is full ({self._send_queue.maxsize}); "
                "the transport is not draining"
            )

        # Set session fields
        msg.sender = self.config.sender_comp_id
        msg.target = self.config.target_comp_id
        msg.sequence = self._next_seq_num()
        msg.sending_time = utc_now()

        # Serialize and queue for sending. Safe without awaiting: nothing
        # can interleave between the capacity check and this call.
        #
        # Write-ahead: the number must be durable before the message can
        # leave, and so must a copy of the message itself — otherwise a drop
        # leaves the peer asking for something we cannot replay. If either
        # write fails, the message is not queued.
        payload = msg.serialize()
        await self._persist_sequence()
        await self._outbox.append(self._session_key, msg.sequence, payload)
        self._send_queue.put_nowait(msg)

        self._state.last_sent_time = utc_now()
        logger.debug("session.message_queued",
                    msg_type=msg.msg_type,
                    seq=msg.sequence)

    def pending_send_count(self) -> int:
        """Number of outbound messages queued but not yet written."""
        return self._send_queue.qsize()

    def peek_pending_send(self) -> list[FIXMessage]:
        """Snapshot of the outbound queue, without consuming it.

        ``asyncio.Queue`` has no non-destructive accessor, so this reads its
        internal deque. The session owns the queue and callers run on the
        same event loop, so the snapshot cannot change underneath them.
        """
        return list(getattr(self._send_queue, "_queue"))  # noqa: B009

    async def discard_pending_send(self) -> list[FIXMessage]:
        """Drop queued outbound messages and rewind the sequence baseline.

        The messages were never handed to the transport, so their sequence
        numbers are free to reuse: rewinding stops the peer from seeing a
        gap that would otherwise have to be gap-filled away. The rewound
        value is persisted, otherwise a restart would hand those numbers
        out again.

        Returns:
            The discarded messages, so the caller can report or resubmit
            them.
        """
        discarded: list[FIXMessage] = []
        while True:
            try:
                discarded.append(self._send_queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if discarded:
            rewind_to = min(msg.sequence for msg in discarded) - 1
            self._state.outgoing_seq_num = rewind_to
            # Drop the stored copies first: their numbers are about to be
            # reused, and two records for one number would replay twice.
            await self._outbox.truncate(self._session_key, rewind_to)
            await self._persist_sequence()
        return discarded

    async def receive(self, data: bytes) -> list[FIXMessage]:
        """Process received raw data.

        Args:
            data: Raw bytes received from wire.

        Returns:
            List of parsed messages.
        """
        messages = self.parser.parse(data)

        for msg in messages:
            await self._handle_message(msg)

        return messages

    async def _handle_message(self, msg: FIXMessage) -> None:
        """Handle a received message.

        Args:
            msg: Parsed FIX message.
        """
        self._state.last_received_time = utc_now()
        msg_type = msg.msg_type

        logger.debug("session.message_received",
                    msg_type=msg_type,
                    seq=msg.sequence)

        # Version first. A message from another dialect may reuse these tag
        # numbers for other meanings, so nothing else it says is trusted.
        received_version = msg.get(Tags.BEGIN_STRING)
        if received_version != BEGIN_STRING:
            await self._terminate_incorrect_begin_string(
                msg, received_version
            )
            return

        # The CompID pair is the session identity. Check it before the
        # sequence, because a misaddressed message must not consume a
        # number from this session.
        comp_problem = self._comp_id_problem(msg)
        if comp_problem is not None:
            await self._reject_comp_id(msg, comp_problem)
            return

        # Until the session is established, only messages that can complete
        # or abort the handshake are meaningful. Anything else belongs to a
        # session that does not exist yet.
        if (
            self.status in _PRE_LOGON_STATUSES
            and msg_type not in _PRE_LOGON_MSG_TYPES
        ):
            logger.warning("session.pre_logon_message_dropped",
                           msg_type=msg_type,
                           seq=msg.sequence,
                           sender=self.config.sender_comp_id,
                           target=self.config.target_comp_id)
            return

        # Verify the incoming sequence before anything else sees the message.
        if not await self._check_incoming_sequence(msg):
            return

        # A parsed message can still lack a field its type requires. That is
        # a message error, not a session error: the peer's MsgSeqNum was
        # valid, so reject the content and carry on.
        missing_tag = self._missing_required_tag(msg)
        if missing_tag is not None:
            await self._reject_missing_tag(msg, missing_tag)
            return

        # A present field can still carry a value this engine would misread.
        # Same policy as a missing one: answer, do not fail the session.
        value_problem = self._value_problem(msg)
        if value_problem is not None:
            tag, reason, text = value_problem
            await self._send_reject(msg, tag, reason, text)
            return

        orig_problem = self._orig_sending_time_problem(msg)
        if orig_problem is not None:
            tag, reason, text = orig_problem
            await self._send_reject(msg, tag, reason, text)
            return

        # Session level messages
        if msg_type == MsgType.LOGON:
            await self._handle_logon(msg)
        elif msg_type == MsgType.LOGOUT:
            await self._handle_logout(msg)
        elif msg_type == MsgType.HEARTBEAT:
            await self._handle_heartbeat(msg)
        elif msg_type == MsgType.TEST_REQUEST:
            await self._handle_test_request(msg)
        elif msg_type == MsgType.RESEND_REQUEST:
            await self._handle_resend_request(msg)
        elif msg_type == MsgType.REJECT:
            await self._handle_reject(msg)
        elif msg_type == MsgType.SEQUENCE_RESET:
            await self._handle_sequence_reset(msg)

        # A handler that failed the session must not hand the message on.
        if self.status == SessionStatus.ERROR:
            return

        # Hand the message to the application. A dispatcher (installed by
        # the runner) keeps slow callbacks off the receive path.
        if self._callback_dispatcher is not None:
            self._callback_dispatcher(msg)
        else:
            await self.notify_callbacks(msg)

    def _missing_required_tag(self, msg: FIXMessage) -> int | None:
        """Return the first required tag missing from a session message.

        Only session-level messages are checked. Application schemas belong
        to the API layer: their requirements are conditional (OrderQty
        depends on OrdType, for example) and a static list cannot express
        them.

        A Reject is never validated, because a second Reject in response
        could bounce between two engines forever.
        """
        if msg.msg_type not in _SESSION_LEVEL_MSG_TYPES:
            return None
        if msg.msg_type == MsgType.REJECT:
            return None
        for tag in REQUIRED_TAGS.get(msg.msg_type, ()):
            if not msg.has(tag):
                return tag
        return None

    def _value_problem(
        self, msg: FIXMessage
    ) -> tuple[int, SessionRejectReason, str] | None:
        """Return the first inbound field whose value cannot be used.

        Only fields in ``FIELD_FORMATS`` are checked: the ones whose value
        the session itself reads. An unparseable number is a format error
        (6); a well-formed number outside the field's domain is a value
        error (5).

        Three fields are deliberately absent from that table:

        - MsgType (35): an application type this engine does not model is
          still a legal message, so an unknown value must pass through.
        - MsgSeqNum (34): the sequence check owns it, with its own
          duplicate and gap semantics.
        - EncryptMethod (98): an unsupported method terminates the session
          with a Logout, because it cannot be renegotiated mid-stream.

        A Reject is never validated, for the same reason a missing required
        tag is not: two engines must not bounce Rejects at each other.
        """
        if msg.msg_type == MsgType.REJECT:
            return None

        session_level = msg.msg_type in _SESSION_LEVEL_MSG_TYPES
        for tag, raw in msg.items():
            fmt = FIELD_FORMATS.get(tag)
            if fmt is None or (fmt.session_only and not session_level):
                continue

            if fmt.kind == "flag":
                if raw not in ("Y", "N"):
                    return (
                        tag,
                        SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE,
                        f"Tag {tag} must be Y or N",
                    )
                continue

            if _INTEGER.fullmatch(raw) is None:
                return (
                    tag,
                    SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE,
                    f"Tag {tag} is not an integer",
                )
            if fmt.minimum is not None and int(raw) < fmt.minimum:
                return (
                    tag,
                    SessionRejectReason.VALUE_IS_INCORRECT,
                    f"Tag {tag} is below {fmt.minimum}",
                )
        return None

    def _comp_id_problem(self, msg: FIXMessage) -> int | None:
        """Return the CompID tag that does not match this session, if any.

        TargetCompID must always be us. SenderCompID is checked once the
        peer identity is known; an acceptor learns it from the first Logon,
        so before that any sender is normal.
        """
        if msg.target != self.config.sender_comp_id:
            return Tags.TARGET_COMP_ID
        if (
            self.status != SessionStatus.DISCONNECTED
            and msg.sender != self.config.target_comp_id
        ):
            return Tags.SENDER_COMP_ID
        return None

    async def _reject_comp_id(self, msg: FIXMessage, tag: int) -> None:
        """Answer a message whose CompIDs do not belong to this session.

        Before logon the peer's identity is unknown, so a misaddressed
        message is dropped rather than answered. A Reject is never answered
        with another Reject.
        """
        logger.warning("session.comp_id_mismatch",
                       ref_seq=msg.sequence,
                       ref_tag=tag,
                       msg_type=msg.msg_type,
                       msg_sender=msg.sender,
                       msg_target=msg.target)
        if self.status == SessionStatus.DISCONNECTED:
            return
        if msg.msg_type == MsgType.REJECT:
            return
        await self._send_reject(
            msg,
            tag,
            SessionRejectReason.COMPID_PROBLEM,
            f"CompID problem: tag {tag}",
        )

    def _orig_sending_time_problem(
        self, msg: FIXMessage
    ) -> tuple[int, SessionRejectReason, str] | None:
        """Check OrigSendingTime (122) against SendingTime (52).

        A retransmission must not claim to have been sent after the message
        that carries it. Only checked when 122 is present.
        """
        if not msg.has(Tags.ORIG_SENDING_TIME):
            return None
        original = msg.orig_sending_time
        if original is None:
            return (
                Tags.ORIG_SENDING_TIME,
                SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE,
                "Invalid OrigSendingTime",
            )
        sent = msg.sending_time
        if sent is None:
            return (
                Tags.SENDING_TIME,
                SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE,
                "Invalid SendingTime",
            )
        if original > sent:
            return (
                Tags.ORIG_SENDING_TIME,
                SessionRejectReason.SENDINGTIME_ACCURACY_PROBLEM,
                "OrigSendingTime is later than SendingTime",
            )
        return None

    async def _reject_missing_tag(self, msg: FIXMessage, tag: int) -> None:
        """Tell the peer which required tag its message lacked.

        The message is not dispatched and the incoming sequence is not
        rewound: the peer sent the right number with the wrong content.
        """
        await self._send_reject(
            msg,
            tag,
            SessionRejectReason.REQUIRED_TAG_MISSING,
            f"Required tag missing: {tag}",
        )

    async def _send_reject(
        self,
        msg: FIXMessage,
        tag: int,
        reason: SessionRejectReason,
        text: str,
    ) -> None:
        """Queue a Reject naming the offending tag and reason."""
        if self.status in (
            SessionStatus.DISCONNECTED, SessionStatus.CONNECTING
        ) and msg.sender:
            # The handshake has not taught us the peer yet; answer the
            # sender we just saw rather than the configured placeholder.
            self.config.target_comp_id = msg.sender

        logger.warning("session.reject_sent",
                       ref_seq=msg.sequence,
                       ref_tag=tag,
                       msg_type=msg.msg_type,
                       reason=int(reason),
                       sender=self.config.sender_comp_id,
                       target=self.config.target_comp_id)

        reject = FIXMessageFactory.create_reject(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            ref_seq_num=msg.sequence,
            ref_tag_id=tag,
            ref_msg_type=msg.msg_type,
            session_reject_reason=reason,
            text=text,
        )
        await self.send(reject)

    async def _check_incoming_sequence(self, msg: FIXMessage) -> bool:
        """Verify MsgSeqNum (34) against the expected next incoming number.

        Returns True when the message should be dispatched, False when this
        method already handled the condition (gap request, duplicate, or
        session termination).

        Logon and SequenceReset are exempt: they establish or adjust the
        baseline rather than being checked against it. The check only runs
        once the session is logged on, so handshake messages cannot trigger
        a ResendRequest.
        """
        if self.status != SessionStatus.LOGGED_ON:
            return True
        if msg.msg_type in (MsgType.LOGON, MsgType.SEQUENCE_RESET):
            return True

        expected = self.get_next_expected_seq_num()
        received = msg.sequence

        if received == expected:
            self._state.incoming_seq_num = received
            self._state.last_delivered_incoming = received
            await self._persist_sequence()
            return True

        if received > expected:
            # Gap: ask for the missing range and do not process this message.
            logger.warning("session.sequence_gap",
                           expected=expected,
                           received=received)
            await self._request_resend(expected, received - 1)
            return False

        if msg.get(Tags.POSS_DUP_FLAG) == "Y":  # a retransmission
            if received > self._state.last_delivered_incoming:
                # A replay of a message we never delivered: the resend we
                # requested has arrived. Hand it to the application; the
                # expected baseline is already past it, so leave it alone.
                self._state.last_delivered_incoming = received
                await self._persist_sequence()
                logger.debug("session.replay_delivered",
                             expected=expected,
                             received=received)
                return True
            logger.debug("session.duplicate_ignored",
                         expected=expected,
                         received=received)
            return False

        logger.error("session.sequence_too_low",
                     expected=expected,
                     received=received)
        await self._terminate_sequence_too_low(expected, received)
        return False

    async def _request_resend(self, begin: int, end: int) -> None:
        """Queue a ResendRequest for the missing sequence range."""
        request = FIXMessageFactory.create_resend_request(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            begin_seq_no=begin,
            end_seq_no=end,
        )
        await self.send(request)

    async def _terminate_sequence_too_low(
        self, expected: int, received: int
    ) -> None:
        """Terminate the session per FIX 4.4: queue Logout, move to ERROR."""
        logout = FIXMessageFactory.create_logout(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            text=f"MsgSeqNum too low, expecting {expected} but received {received}",
        )
        await self.send(logout)
        self.status = SessionStatus.ERROR

    async def _admit_logon(self, msg: FIXMessage) -> bool:
        """Consult the registered validators before accepting a Logon.

        On rejection, queue a Logout addressed to the peer and move to
        ERROR so the engine tears the connection down.
        """
        for validator in self._logon_validators:
            if not validator(msg):
                logger.warning("session.logon_rejected",
                               sender=msg.sender,
                               target=msg.target)
                logout = FIXMessageFactory.create_logout(
                    sender=self.config.sender_comp_id,
                    target=msg.sender,  # reply to the actual peer
                    seq=0,  # Will be set by send()
                    text="Session already logged on",
                )
                await self.send(logout)
                self.status = SessionStatus.ERROR
                return False
        return True

    async def _handle_logon(self, msg: FIXMessage) -> None:
        """Handle Logon message.

        Dispatch on role, not on the transient handshake status: an initiator
        only ever consumes a Logon as the peer's response, so it can never
        answer one with another Logon.
        """
        encrypt_method = msg.get(Tags.ENCRYPT_METHOD)
        if encrypt_method != "0":
            await self._terminate_unsupported_logon(msg, encrypt_method)
            return

        if self.config.role is SessionRole.INITIATOR:
            await self._consume_logon_response(msg)
            return

        if self.status in (
            SessionStatus.DISCONNECTED, SessionStatus.CONNECTING
        ):
            await self._accept_logon(msg)
            return

        if self.status in (
            SessionStatus.ERROR, SessionStatus.WAITING_LOGOUT
        ):
            return

        # WAITING_LOGON (our response is in flight) or LOGGED_ON.
        await self._terminate_duplicate_logon(msg)

    async def _consume_logon_response(self, msg: FIXMessage) -> None:
        """Take a Logon as the answer to the one this initiator sent."""
        if self.status == SessionStatus.LOGGED_ON:
            await self._terminate_duplicate_logon(msg)
            return
        if self.status in (
            SessionStatus.ERROR, SessionStatus.WAITING_LOGOUT
        ):
            return

        expected = self.get_next_expected_seq_num()
        gap = self._state.had_persisted_state and msg.sequence > expected
        if gap:
            logger.warning("session.sequence_gap",
                           expected=expected,
                           received=msg.sequence,
                           phase="logon")
        self._state.incoming_seq_num = msg.sequence
        if not gap:
            self._state.last_delivered_incoming = msg.sequence

        self.status = SessionStatus.LOGGED_ON
        self._state.logon_time = utc_now()
        await self._persist_sequence()
        if gap:
            await self._request_resend(expected, msg.sequence - 1)
        logger.info("session.logon_success",
                    sender=self.config.sender_comp_id,
                    target=self.config.target_comp_id)

    async def _accept_logon(self, msg: FIXMessage) -> None:
        """Answer a peer's Logon and establish the session."""
        # The peer's SenderCompID is our TargetCompID: learn it so responses
        # (including a rejection Logout) are addressed correctly instead of
        # to the configured placeholder.
        self.config.target_comp_id = msg.sender
        if not await self._admit_logon(msg):
            return
        self.status = SessionStatus.WAITING_LOGON
        if msg.reset_sequence_numbers:
            # The peer asked both sides to start over, so the store is not
            # authoritative for this handshake. Old outbox records would
            # replay under the reused numbers.
            self.reset_sequence_numbers()
            await self._outbox.clear(self._session_key)
        else:
            # The peer identity is known now, so persisted numbers can be
            # adopted before the Logon response consumes one.
            await self._restore_sequence()

        expected = self.get_next_expected_seq_num()
        gap = self._state.had_persisted_state and msg.sequence > expected
        if gap:
            logger.warning("session.sequence_gap",
                           expected=expected,
                           received=msg.sequence,
                           phase="logon")
        self._state.incoming_seq_num = msg.sequence
        if not gap:
            self._state.last_delivered_incoming = msg.sequence

        # Echo the flag so the initiator knows the reset was honoured.
        response = FIXMessageFactory.create_logon(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            heartbeat_interval=self.config.heartbeat_interval,
            reset_seq_num=msg.reset_sequence_numbers,
        )
        await self.send(response)

        # A duplicate Logon can arrive while the response is being sent and
        # fail the session; do not overwrite that outcome.
        if self.status == SessionStatus.WAITING_LOGON:
            self.status = SessionStatus.LOGGED_ON
            self._state.logon_time = utc_now()
            logger.info("session.logon_received",
                        sender=msg.sender,
                        target=msg.target)
        if gap and self.status == SessionStatus.LOGGED_ON:
            await self._request_resend(expected, msg.sequence - 1)

    async def _terminate_duplicate_logon(self, msg: FIXMessage) -> None:
        """Refuse a Logon on an established session.

        Accepting it would let the peer run a second handshake over the same
        stream and reset the baseline underneath live traffic. Sending a
        Logout and moving to ERROR mirrors the duplicate-identity policy in
        the server.
        """
        logger.warning("session.duplicate_logon",
                       received_seq=msg.sequence,
                       sender=self.config.sender_comp_id,
                       target=self.config.target_comp_id)
        logout = FIXMessageFactory.create_logout(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            text="Session already logged on",
        )
        await self.send(logout)
        self.status = SessionStatus.ERROR

    async def _terminate_unsupported_logon(
        self, msg: FIXMessage, encrypt_method: str
    ) -> None:
        """Refuse a Logon whose EncryptMethod this engine cannot honour.

        FIX-layer encryption is not supported, so only 0 (none) can be
        negotiated. A session that cannot agree on encryption cannot log on.
        """
        if self.status in (
            SessionStatus.DISCONNECTED, SessionStatus.CONNECTING
        ) and msg.sender:
            # The handshake has not taught us the peer yet; answer the
            # sender we just saw rather than the configured placeholder.
            self.config.target_comp_id = msg.sender

        shown = encrypt_method[:32]
        logger.warning("session.logon_value_rejected",
                       tag=int(Tags.ENCRYPT_METHOD),
                       value=shown,
                       sender=self.config.sender_comp_id,
                       target=self.config.target_comp_id)
        logout = FIXMessageFactory.create_logout(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            text=f"Unsupported EncryptMethod: {shown}",
        )
        await self.send(logout)
        self.status = SessionStatus.ERROR

    async def _terminate_incorrect_begin_string(
        self, msg: FIXMessage, received: str
    ) -> None:
        """End the session when the peer speaks another version.

        A Reject presumes a shared vocabulary, and a version mismatch means
        there is none: the answer is a Logout and a closed connection. The
        parser is tolerant on purpose, so the message is readable far
        enough to address that Logout to its sender.
        """
        if self.status in (SessionStatus.ERROR, SessionStatus.WAITING_LOGOUT):
            # One answer per stream: the connection is already closing, and
            # a single read can carry many messages from the same dialect.
            return

        if self.status in (
            SessionStatus.DISCONNECTED, SessionStatus.CONNECTING
        ) and msg.sender:
            # The handshake has not taught us the peer yet; answer the
            # sender we just saw rather than the configured placeholder.
            self.config.target_comp_id = msg.sender

        shown = received[:32]
        logger.warning("session.begin_string_mismatch",
                       received=shown,
                       expected=BEGIN_STRING,
                       sender=self.config.sender_comp_id,
                       target=self.config.target_comp_id)
        logout = FIXMessageFactory.create_logout(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            text=f"Incorrect BeginString: {shown}",
        )
        await self.send(logout)
        self.status = SessionStatus.ERROR

    async def _handle_logout(self, msg: FIXMessage) -> None:
        """Handle Logout message."""
        if self.status == SessionStatus.WAITING_LOGOUT:
            # We initiated logout, received response
            self.status = SessionStatus.DISCONNECTED
            logger.info("session.logout_complete")
        else:
            # We received logout request, send response
            response = FIXMessage()
            response.msg_type = MsgType.LOGOUT
            await self.send(response)
            self.status = SessionStatus.DISCONNECTED
            logger.info("session.logout_received")

    async def _handle_heartbeat(self, msg: FIXMessage) -> None:
        """Handle Heartbeat message."""
        # Check if this is response to our TestRequest
        if (self._state.test_request_id and
            msg.get(Tags.TEST_REQ_ID) == self._state.test_request_id):
            self._state.test_request_id = None
            self._state.test_request_time = None
            logger.debug("session.heartbeat_test_response_received")

    async def _handle_test_request(self, msg: FIXMessage) -> None:
        """Handle TestRequest message."""
        test_req_id = msg.get(Tags.TEST_REQ_ID)
        if test_req_id:
            # Respond with Heartbeat containing TestReqID
            heartbeat = FIXMessageFactory.create_heartbeat(
                sender=self.config.sender_comp_id,
                target=self.config.target_comp_id,
                seq=0,  # Will be set by send()
                test_req_id=test_req_id
            )
            await self.send(heartbeat)

    async def _handle_resend_request(self, msg: FIXMessage) -> None:
        """Answer a peer's ResendRequest from the outbox.

        Application messages are re-emitted with their original MsgSeqNum,
        ``PossDupFlag=Y`` and ``OrigSendingTime``. Administrative messages,
        pruned records, and entries that no longer parse are covered by a
        SequenceReset-GapFill so the peer's expected number still advances.

        The burst reuses numbers assigned when each message was first sent,
        so it must not touch the outgoing counter, persist it, or append to
        the outbox.
        """
        begin_seq = msg.begin_sequence_number
        requested_end = msg.end_sequence_number

        logger.info("session.resend_request",
                    begin=begin_seq,
                    end=requested_end)

        last_sent = self._state.outgoing_seq_num
        end_seq = last_sent if requested_end == 0 else min(requested_end, last_sent)
        if begin_seq < 1 or begin_seq > end_seq:
            logger.warning("session.resend_request_empty",
                           begin=begin_seq,
                           end=requested_end,
                           last_sent=last_sent,
                           sender=self.config.sender_comp_id,
                           target=self.config.target_comp_id)
            return

        # One await, then a synchronous enqueue: a concurrent send can run
        # while the range is read, but never inside the burst itself.
        records = await self._outbox.get_records(
            self._session_key, begin_seq, end_seq
        )
        burst = self._build_resend_burst(begin_seq, end_seq, records)
        for resent in burst:
            self._enqueue_resent(resent)

        gap_fills = sum(
            1 for resent in burst if resent.msg_type == MsgType.SEQUENCE_RESET
        )
        logger.info("session.resend_replayed",
                    begin=begin_seq,
                    end=end_seq,
                    replayed=len(burst) - gap_fills,
                    gap_filled=gap_fills,
                    sender=self.config.sender_comp_id,
                    target=self.config.target_comp_id)

    def _build_resend_burst(
        self,
        begin: int,
        end: int,
        records: list[tuple[int, bytes]],
    ) -> list[FIXMessage]:
        """Turn stored records into replays, with gap fills over the holes.

        A missing record, a gap in the stored range, an administrative
        message, or an entry that fails to parse all extend the pending gap;
        an application message closes it.
        """
        burst: list[FIXMessage] = []
        gap_start: int | None = None
        cursor = begin

        for seq, data in records:
            if seq > cursor and gap_start is None:
                gap_start = cursor

            stored = self._parse_stored(data)
            if stored is None:
                logger.warning("session.resend_record_unreadable",
                               seq=seq,
                               sender=self.config.sender_comp_id,
                               target=self.config.target_comp_id)
            if stored is None or stored.msg_type in _NON_REPLAYABLE_MSG_TYPES:
                if gap_start is None:
                    gap_start = seq
            else:
                if gap_start is not None:
                    burst.append(self._gap_fill(gap_start, seq))
                    gap_start = None
                burst.append(self._as_replay(stored))
            cursor = seq + 1

        if gap_start is None and cursor <= end:
            gap_start = cursor
        if gap_start is not None:
            burst.append(self._gap_fill(gap_start, end + 1))
        return burst

    def _parse_stored(self, data: bytes) -> FIXMessage | None:
        """Rebuild one stored message; None if the bytes are unusable."""
        try:
            parsed = FIXParser(self.config.parser).parse(data)
        except FIXParseError:
            return None
        return parsed[0] if parsed else None

    @staticmethod
    def _as_replay(stored: FIXMessage) -> FIXMessage:
        """Mark a stored message as a retransmission, keeping its number."""
        original_sending_time = stored.get(Tags.SENDING_TIME)
        stored.set(Tags.POSS_DUP_FLAG, "Y")
        if original_sending_time:
            stored.set(Tags.ORIG_SENDING_TIME, original_sending_time)
        return stored

    def _gap_fill(self, start: int, new_seq_no: int) -> FIXMessage:
        """A SequenceReset-GapFill covering ``[start, new_seq_no)``."""
        return FIXMessageFactory.create_sequence_reset(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=start,
            new_seq_no=new_seq_no,
            gap_fill=True,
        )

    def _enqueue_resent(self, msg: FIXMessage) -> None:
        """Queue a message whose sequence number is already assigned.

        Only the resend path calls this: a burst re-emits numbers handed out
        when the messages were first sent, so it must not take a new number,
        persist the counter, or append to the outbox.

        Raises:
            SessionQueueFullError: The outbound queue is full. The counter
                has not moved either way.
        """
        if self._send_queue.full():
            raise SessionQueueFullError(
                f"Outbound queue is full ({self._send_queue.maxsize}); "
                "the transport is not draining"
            )
        msg.sender = self.config.sender_comp_id
        msg.target = self.config.target_comp_id
        msg.sending_time = utc_now()
        self._send_queue.put_nowait(msg)

    async def _handle_reject(self, msg: FIXMessage) -> None:
        """Handle Reject message."""
        ref_seq = msg.reference_sequence_number
        reason = msg.reject_reason

        # The peer's Text (58) is attacker-controlled free text; log its
        # size, not its contents. See docs/AUDIT_LOGGING.md.
        logger.warning("session.rejected",
                      ref_seq=ref_seq,
                      reason=reason,
                      text_length=len(msg.text))

    async def _handle_sequence_reset(self, msg: FIXMessage) -> None:
        """Handle SequenceReset.

        The two forms differ per FIX 4.4:

        - GapFill (123=Y) may only advance. A stale GapFill is ignored:
          applying it would rewind the incoming sequence and make the next
          real message look like a gap.
        - Reset (123=N) is unconditional and may move backwards, which is
          what makes it usable for administrative recovery.
        """
        new_seq = msg.new_sequence_number

        if msg.gap_fill_flag:
            expected = self.get_next_expected_seq_num()
            if new_seq < expected:
                logger.warning("session.gap_fill_stale",
                               expected=expected,
                               new_seq_no=new_seq)
                return
            if new_seq > expected:
                self._state.incoming_seq_num = new_seq - 1
            # ``new_seq == expected`` confirms a gap already implicit in an
            # adopted Logon baseline; the range still counts as delivered.
            self._state.last_delivered_incoming = new_seq - 1
            await self._persist_sequence()
            logger.info("session.gap_fill",
                       new_seq=new_seq)
            return

        self._state.incoming_seq_num = new_seq - 1
        self._state.last_delivered_incoming = new_seq - 1
        await self._persist_sequence()
        logger.info("session.sequence_reset",
                   new_seq=new_seq)

    async def connect(self) -> None:
        """Initiate session connection and logon.

        Sequence numbers are preserved across a reconnect unless
        ``config.reset_seq_num`` is set. FIX requires continuity: wiping
        the counters would make the peer see a false gap.

        Raises:
            SessionRoleError: This session is an acceptor. Only the
                initiator opens a session; the acceptor answers the peer.
        """
        if self.config.role is not SessionRole.INITIATOR:
            raise SessionRoleError(
                "an acceptor cannot initiate a Logon; wait for the peer's "
                "(FIXSessionRunner.accept)"
            )

        self.status = SessionStatus.CONNECTING
        # A new connection is a new byte stream: discard anything left in
        # the parser by a stream that died mid-message.
        self.parser.reset()

        if self.config.reset_seq_num:
            # Starting a new sequence overwrites the stored one as soon as
            # the Logon is queued, so the persisted numbers are ignored
            # rather than explicitly cleared. The outbox is different: old
            # messages would replay under the numbers about to be reused.
            self._state.outgoing_seq_num = 0
            self._state.incoming_seq_num = 0
            await self._outbox.clear(self._session_key)
        else:
            await self._restore_sequence()

        # Send logon using factory
        logon = FIXMessageFactory.create_logon(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
            heartbeat_interval=self.config.heartbeat_interval,
            reset_seq_num=self.config.reset_seq_num
        )
        await self.send(logon)
        # A fast peer can answer while send() awaits; keep LOGGED_ON.
        if self.status == SessionStatus.CONNECTING:
            self.status = SessionStatus.WAITING_LOGON

    async def disconnect(self) -> None:
        """Initiate session logout and park the session in WAITING_LOGOUT.

        Pure state transition — this queues the Logout and returns. It
        does not wait for the peer's Logout response and applies no
        timeout: owning time is the caller's job. `FIXSessionRunner.disconnect()`
        drives the wait using `config.logout_timeout` and forces the
        session to DISCONNECTED if the peer never replies.

        Note the asymmetry with `connect()`, which likewise returns as soon
        as the Logon is queued. Both waits live in the engine so the session
        stays a pure state machine with no asyncio coordination.
        """
        if self.status != SessionStatus.LOGGED_ON:
            self.status = SessionStatus.DISCONNECTED
            return

        self.status = SessionStatus.WAITING_LOGOUT

        # Send logout using factory
        logout = FIXMessageFactory.create_logout(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0  # Will be set by send()
        )
        await self.send(logout)

    def _elapsed_seconds(self, since: datetime | None, now: datetime) -> float:
        """Seconds since ``since``; two intervals when never recorded.

        A missing timestamp means "nothing seen/sent yet", which should
        read as long overdue rather than as "just now".
        """
        if since is None:
            return self.config.heartbeat_interval * 2
        return (now - since).total_seconds()

    async def check_peer_liveness(self) -> None:
        """Detect a silent peer and escalate if it stays silent.

        Within the grace window this is a no-op. Beyond it, an unanswered
        TestRequest terminates the session (Logout + ERROR); otherwise a
        TestRequest is sent to probe the peer.

        Pure protocol decision — no timers. FIXSessionRunner calls this on its
        heartbeat task on a fixed interval.
        """
        if self.status != SessionStatus.LOGGED_ON:
            return

        if self.config.heartbeat_interval <= 0:
            # HeartBtInt=0 means no heartbeats; nothing to monitor.
            return

        now = utc_now()
        time_since_last = self._elapsed_seconds(self._state.last_received_time, now)

        # FIX 4.4 allows ~120% of the interval before probing a silent peer.
        grace = self.config.heartbeat_interval * 1.2
        if time_since_last < grace:
            return

        if self._state.test_request_id:
            # Previous test request not answered: terminate, but tell the
            # peer why before parking the session.
            logger.error("session.heartbeat_timeout")
            logout = FIXMessageFactory.create_logout(
                sender=self.config.sender_comp_id,
                target=self.config.target_comp_id,
                seq=0,  # Will be set by send()
                text="Heartbeat timeout: TestRequest unanswered",
            )
            await self.send(logout)
            self.status = SessionStatus.ERROR
            return

        # Send test request
        test_req_id = f"{self.config.sender_comp_id}-{int(now.timestamp())}"
        self._state.test_request_id = test_req_id
        self._state.test_request_time = now

        test_req = FIXMessage()
        test_req.msg_type = MsgType.TEST_REQUEST
        test_req.set(Tags.TEST_REQ_ID, test_req_id)
        await self.send(test_req)

    async def send_heartbeat_if_idle(self) -> None:
        """Emit a Heartbeat when we have been quiet for a full interval.

        This is the outbound keepalive half: it stops a strict peer from
        timing us out. ``last_sent_time`` is maintained by ``send()``, so
        no extra state is needed.
        """
        if self.status != SessionStatus.LOGGED_ON:
            return

        if self.config.heartbeat_interval <= 0:
            # HeartBtInt=0 means no heartbeats; nothing to send.
            return

        idle = self._elapsed_seconds(self._state.last_sent_time, utc_now())

        if idle < self.config.heartbeat_interval:
            return

        heartbeat = FIXMessageFactory.create_heartbeat(
            sender=self.config.sender_comp_id,
            target=self.config.target_comp_id,
            seq=0,  # Will be set by send()
        )
        await self.send(heartbeat)

    def get_next_expected_seq_num(self) -> int:
        """Get next expected incoming sequence number."""
        return self._state.incoming_seq_num + 1

    def get_next_send_seq_num(self) -> int:
        """Get next outgoing sequence number."""
        return self._state.outgoing_seq_num + 1

    def reset_sequence_numbers(self) -> None:
        """Reset both incoming and outgoing sequence numbers."""
        self._state.incoming_seq_num = 0
        self._state.outgoing_seq_num = 0
        self._state.last_delivered_incoming = 0
        self._state.had_persisted_state = False
        logger.info("session.sequences_reset")
