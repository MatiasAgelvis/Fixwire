"""Inbound messages must carry the fields their type requires.

A message that parses but lacks a required field is a message error, not a
session error: its MsgSeqNum is still valid, so the engine answers with a
Reject (3) and keeps the session open.

Validation here covers **session-level** messages. Application schemas are
the API layer's job: their requirements are conditional (OrderQty depends on
OrdType, for example) and a static list cannot express them.
"""

import pytest

from fixwire.core.constants import BEGIN_STRING, SOH
from fixwire.core.factory import FIXMessageFactory
from fixwire.core.message import FIXMessage
from fixwire.core.session import (
    FIXSession,
    SessionConfig,
    SessionRole,
    SessionStatus,
)
from fixwire.core.tags import MsgType, SessionRejectReason, Tags


def _logged_on(**overrides) -> FIXSession:
    config = SessionConfig(
        sender_comp_id="CLIENT", target_comp_id="SERVER", **overrides
    )
    session = FIXSession(config)
    session.status = SessionStatus.LOGGED_ON
    return session


def _message(
    msg_type: str,
    seq: int = 1,
    tags: dict[int, str] | None = None,
    sender: str = "SERVER",
    target: str = "CLIENT",
) -> FIXMessage:
    """A message with valid header tags and only the body tags given."""
    msg = FIXMessage()
    msg.msg_type = msg_type
    msg.sender = sender
    msg.target = target
    msg.sequence = seq
    for tag, value in (tags or {}).items():
        msg.set(tag, value)
    return msg


def _drain(session: FIXSession) -> list[FIXMessage]:
    messages: list[FIXMessage] = []
    while not session._send_queue.empty():
        messages.append(session._send_queue.get_nowait())
    return messages


def _as_version(raw: bytes, version: str) -> bytes:
    """Rewrite a serialized message to claim another BeginString (8).

    Both values are seven characters, so BodyLength (9) still holds and
    only the CheckSum (10) has to be recomputed over the new bytes.
    """
    body = raw.replace(
        f"8={BEGIN_STRING}".encode(), f"8={version}".encode(), 1
    )
    body = body[: body.rfind(b"10=")]
    return body + f"10={sum(body) % 256:03d}{SOH}".encode()


class TestRequiredTags:
    """A missing required field is answered with a Reject, not a Logout."""

    @pytest.mark.asyncio
    async def test_missing_required_tag_is_rejected(self):
        """TestRequest without TestReqID (112) is rejected and not dispatched."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(_message(MsgType.TEST_REQUEST).serialize())

        # Assert
        assert received == []
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.sender == "CLIENT"
        assert reject.target == "SERVER"
        assert reject.get(Tags.REF_SEQ_NUM) == "1"
        assert reject.get(Tags.REF_TAG_ID) == "112"
        assert reject.get(Tags.REF_MSG_TYPE) == MsgType.TEST_REQUEST
        assert reject.get(Tags.SESSION_REJECT_REASON) == "1"
        assert session.status == SessionStatus.LOGGED_ON

    @pytest.mark.asyncio
    async def test_an_incomplete_application_message_passes_through(self):
        """Application schemas are conditional, so the session stays out.

        ``REQUIRED_TAGS`` lists fields for application types too, but the
        session never reads them: without OrderType (40) there is no way to
        know whether OrderQty (38) is required.
        """
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        order = _message(
            MsgType.NEW_ORDER_SINGLE,
            tags={11: "ORD-1"},  # no 21, 55, 54, 38, 40
        )

        # Act
        await session.receive(order.serialize())

        # Assert
        assert [msg.msg_type for msg in received] == [
            MsgType.NEW_ORDER_SINGLE
        ]
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_logon_missing_a_required_tag_is_rejected(self):
        """An acceptor answers a malformed Logon addressed to the sender."""
        # Arrange: the peer identity is not known yet
        session = FIXSession(
            SessionConfig(sender_comp_id="SERVER", target_comp_id="UNKNOWN")
        )
        logon = FIXMessage()
        logon.msg_type = MsgType.LOGON
        logon.sender = "CLIENT"
        logon.target = "SERVER"
        logon.sequence = 1

        # Act
        await session.receive(logon.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.target == "CLIENT"
        assert reject.get(Tags.REF_TAG_ID) == "98"
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_sequence_reset_without_new_seq_no_is_rejected(self):
        """SequenceReset without NewSeqNo (36) is rejected."""
        # Arrange
        session = _logged_on()

        # Act
        await session.receive(_message(MsgType.SEQUENCE_RESET).serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.get(Tags.REF_TAG_ID) == "36"

    @pytest.mark.asyncio
    async def test_reject_without_optional_fields_is_still_valid(self):
        """RefTagID and RefMsgType are optional on an inbound Reject (3)."""
        # Arrange
        session = _logged_on()
        reject = FIXMessageFactory.create_reject(
            "SERVER", "CLIENT", seq=1, ref_seq_num=1, session_reject_reason=5
        )

        # Act
        await session.receive(reject.serialize())

        # Assert: nothing is bounced back
        assert _drain(session) == []
        assert session.status == SessionStatus.LOGGED_ON

    @pytest.mark.asyncio
    async def test_a_reject_is_never_itself_rejected(self):
        """Two engines bouncing Rejects at each other would never stop."""
        # Arrange: a Reject missing even its required RefSeqNum (45)
        session = _logged_on()
        reject = _message(MsgType.REJECT)

        # Act
        await session.receive(reject.serialize())

        # Assert
        assert _drain(session) == []
        assert session.status == SessionStatus.LOGGED_ON

    @pytest.mark.asyncio
    async def test_sequence_reset_without_gap_fill_flag_is_valid(self):
        """GapFillFlag (123) is optional; its absence means a true reset."""
        # Arrange
        session = _logged_on()
        reset = _message(
            MsgType.SEQUENCE_RESET, tags={int(Tags.NEW_SEQ_NO): "5"}
        )

        # Act
        await session.receive(reset.serialize())

        # Assert
        assert _drain(session) == []
        assert session.get_next_expected_seq_num() == 5

    @pytest.mark.asyncio
    async def test_application_messages_are_left_to_the_api_layer(self):
        """An application message is dispatched even with no body fields.

        NewOrderSingle has entries in REQUIRED_TAGS, but the session layer
        does not enforce them: that schema belongs to the API layer.
        """
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(_message(MsgType.NEW_ORDER_SINGLE).serialize())

        # Assert
        assert len(received) == 1
        assert _drain(session) == []


def _waiting_logon(**overrides) -> FIXSession:
    """A client that has sent its Logon and awaits the answer."""
    config = SessionConfig(
        sender_comp_id="CLIENT", target_comp_id="SERVER", **overrides
    )
    session = FIXSession(config)
    session.status = SessionStatus.WAITING_LOGON
    return session


class TestPreLogonTraffic:
    """Before Logon, only messages that can finish the handshake matter."""

    @pytest.mark.asyncio
    async def test_application_message_before_logon_is_dropped(self):
        """An acceptor does not deliver traffic for a session it has not opened."""
        # Arrange
        session = FIXSession(
            SessionConfig(sender_comp_id="SERVER", target_comp_id="CLIENT")
        )
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = _message(
            MsgType.NEW_ORDER_SINGLE, sender="CLIENT", target="SERVER"
        )

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert received == []
        assert _drain(session) == []
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_heartbeat_before_logon_is_dropped(self):
        """Keepalives belong to a session that does not exist yet."""
        # Arrange
        session = _waiting_logon()
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(_message(MsgType.HEARTBEAT).serialize())

        # Assert
        assert received == []
        assert _drain(session) == []
        assert session.status == SessionStatus.WAITING_LOGON

    @pytest.mark.asyncio
    async def test_test_request_before_logon_is_not_answered(self):
        """A pre-logon TestRequest must not produce a Heartbeat."""
        # Arrange
        session = _waiting_logon()
        request = _message(
            MsgType.TEST_REQUEST, tags={int(Tags.TEST_REQ_ID): "REQ-1"}
        )

        # Act
        await session.receive(request.serialize())

        # Assert
        assert _drain(session) == []
        assert session.status == SessionStatus.WAITING_LOGON

    @pytest.mark.asyncio
    async def test_logout_before_logon_is_processed(self):
        """A Logout can abort the handshake and must be answered."""
        # Arrange
        session = FIXSession(
            SessionConfig(sender_comp_id="SERVER", target_comp_id="CLIENT")
        )
        msg = _message(MsgType.LOGOUT, sender="CLIENT", target="SERVER")

        # Act
        await session.receive(msg.serialize())

        # Assert
        [response] = _drain(session)
        assert response.msg_type == MsgType.LOGOUT
        assert session.status == SessionStatus.DISCONNECTED

    @pytest.mark.asyncio
    async def test_reject_before_logon_is_allowed(self):
        """An acceptor may answer a bad Logon with a Reject."""
        # Arrange
        session = _waiting_logon()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        reject = FIXMessageFactory.create_reject(
            "SERVER", "CLIENT", seq=1, ref_seq_num=1
        )

        # Act
        await session.receive(reject.serialize())

        # Assert
        assert len(received) == 1
        assert _drain(session) == []
        assert session.status == SessionStatus.WAITING_LOGON


class TestOrigSendingTime:
    """OrigSendingTime (122) cannot be later than SendingTime (52)."""

    @staticmethod
    def _heartbeat(sent: str, orig: str) -> FIXMessage:
        msg = _message(MsgType.HEARTBEAT)
        msg.set(Tags.SENDING_TIME, sent)
        msg.set(Tags.ORIG_SENDING_TIME, orig)
        msg.set(Tags.POSS_DUP_FLAG, "Y")
        return msg

    @pytest.mark.asyncio
    async def test_orig_sending_time_after_sending_time_is_rejected(self):
        """A retransmission cannot originate in the future."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = self._heartbeat(
            "20240101-12:00:01.000", "20240101-12:00:02.000"
        )

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert received == []
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.get(Tags.REF_TAG_ID) == str(Tags.ORIG_SENDING_TIME)
        assert reject.get(Tags.SESSION_REJECT_REASON) == "10"
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 2

    @pytest.mark.asyncio
    async def test_orig_sending_time_before_sending_time_is_accepted(self):
        """The normal retransmission is delivered."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = self._heartbeat(
            "20240101-12:00:02.000", "20240101-12:00:01.000"
        )

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert len(received) == 1
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_orig_sending_time_equal_is_accepted(self):
        """The boundary is inclusive."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = self._heartbeat(
            "20240101-12:00:01.000", "20240101-12:00:01.000"
        )

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert len(received) == 1
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_malformed_orig_sending_time_is_rejected(self):
        """An unparseable timestamp is a format error, not a comparison."""
        # Arrange
        session = _logged_on()
        msg = self._heartbeat("20240101-12:00:01.000", "not-a-time")

        # Act
        await session.receive(msg.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(Tags.ORIG_SENDING_TIME)
        assert reject.get(Tags.SESSION_REJECT_REASON) == "6"


class TestPossResend:
    """PossResend (97) is a hint for the application, not the session."""

    @pytest.mark.asyncio
    async def test_poss_resend_is_exposed_to_the_application(self):
        """The message is delivered with a new sequence number and the flag."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = _message(
            MsgType.NEW_ORDER_SINGLE, tags={int(Tags.POSS_RESEND): "Y"}
        )

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert len(received) == 1
        assert received[0].poss_resend is True
        assert _drain(session) == []


class TestCompIDs:
    """The CompID pair is the session identity; a mismatch is not ours."""

    @pytest.mark.asyncio
    async def test_message_for_another_target_is_rejected(self):
        """A message addressed to another firm is not processed."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        msg = _message(MsgType.HEARTBEAT, target="OTHER_FIRM")

        # Act
        await session.receive(msg.serialize())

        # Assert
        assert received == []
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.get(Tags.REF_TAG_ID) == str(Tags.TARGET_COMP_ID)
        assert reject.get(Tags.SESSION_REJECT_REASON) == "9"
        assert session.get_next_expected_seq_num() == 1

    @pytest.mark.asyncio
    async def test_message_from_an_unexpected_sender_is_rejected(self):
        """A message claiming another sender on our connection is refused."""
        # Arrange
        session = _logged_on()
        msg = _message(MsgType.HEARTBEAT, sender="IMPOSTOR")

        # Act
        await session.receive(msg.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(Tags.SENDER_COMP_ID)
        assert reject.get(Tags.SESSION_REJECT_REASON) == "9"
        assert session.get_next_expected_seq_num() == 1

    @pytest.mark.asyncio
    async def test_misaddressed_logon_before_logon_is_dropped(self):
        """An acceptor does not answer a stranger before it knows the peer."""
        # Arrange
        session = FIXSession(
            SessionConfig(sender_comp_id="SERVER", target_comp_id="UNKNOWN")
        )
        logon = FIXMessageFactory.create_logon("CLIENT", "OTHER_FIRM", seq=1)

        # Act
        await session.receive(logon.serialize())

        # Assert
        assert _drain(session) == []
        assert session.status == SessionStatus.DISCONNECTED
        assert session.get_next_expected_seq_num() == 1

    @pytest.mark.asyncio
    async def test_logon_response_from_an_unexpected_sender_is_rejected(self):
        """An initiator only accepts the Logon from the peer it dialled."""
        # Arrange
        session = _waiting_logon()
        logon = FIXMessageFactory.create_logon("IMPOSTOR", "CLIENT", seq=1)

        # Act
        await session.receive(logon.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(Tags.SENDER_COMP_ID)
        assert reject.get(Tags.SESSION_REJECT_REASON) == "9"
        assert session.status == SessionStatus.WAITING_LOGON

    @pytest.mark.asyncio
    async def test_misaddressed_reject_is_not_bounced(self):
        """A Reject is never answered with another Reject."""
        # Arrange
        session = _logged_on()
        reject = FIXMessageFactory.create_reject(
            "SERVER", "OTHER_FIRM", seq=1, ref_seq_num=1
        )

        # Act
        await session.receive(reject.serialize())

        # Assert
        assert _drain(session) == []
        assert session.status == SessionStatus.LOGGED_ON

    @pytest.mark.asyncio
    async def test_matching_comp_ids_are_processed(self):
        """The normal case is not disturbed."""
        # Arrange
        session = _logged_on()

        # Act
        await session.receive(_message(MsgType.HEARTBEAT).serialize())

        # Assert
        assert _drain(session) == []
        assert session.get_next_expected_seq_num() == 2


class TestSessionContinues:
    """Rejecting one message must not damage the session."""

    @pytest.mark.asyncio
    async def test_rejected_message_still_advances_the_incoming_sequence(self):
        """The peer's number was valid; only the message was defective."""
        # Arrange
        session = _logged_on()

        # Act: the invalid message, then the next one in order
        await session.receive(
            _message(MsgType.TEST_REQUEST, seq=1).serialize()
        )
        await session.receive(_message(MsgType.HEARTBEAT, seq=2).serialize())

        # Assert
        assert session.get_next_expected_seq_num() == 3
        assert [msg.msg_type for msg in _drain(session)] == [MsgType.REJECT]

    @pytest.mark.asyncio
    async def test_valid_message_is_not_rejected(self):
        """A fully populated TestRequest still gets its Heartbeat."""
        # Arrange
        session = _logged_on()
        request = _message(
            MsgType.TEST_REQUEST, tags={int(Tags.TEST_REQ_ID): "REQ-1"}
        )

        # Act
        await session.receive(request.serialize())

        # Assert
        [response] = _drain(session)
        assert response.msg_type == MsgType.HEARTBEAT
        assert response.get(Tags.TEST_REQ_ID) == "REQ-1"

    @pytest.mark.asyncio
    async def test_session_survives_an_inbound_reject(self):
        """A Reject is informational; the session keeps processing in order."""
        # Arrange
        session = _logged_on()
        reject = FIXMessageFactory.create_reject(
            "SERVER", "CLIENT", seq=1, ref_seq_num=1
        )

        # Act: the peer's Reject, then the next message in order
        await session.receive(reject.serialize())

        # Assert: still live, baseline advanced, and the next message flows
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 2

        received: list[FIXMessage] = []
        session.on_message(received.append)
        await session.receive(_message(MsgType.HEARTBEAT, seq=2).serialize())

        assert len(received) == 1
        assert session.get_next_expected_seq_num() == 3


class TestFieldValues:
    """A field that is present but unusable earns a Reject, not silence.

    Today a non-numeric BeginSeqNo reads as 0 and the ResendRequest is
    dropped, and a misspelled PossDupFlag reads as ``False``. The peer gets
    no answer in either case, so the mistake goes unnoticed on its side.
    """

    @pytest.mark.asyncio
    async def test_unparseable_number_produces_a_reject(self):
        """BeginSeqNo that is not an integer is answered with reason 6."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        request = _message(
            MsgType.RESEND_REQUEST,
            tags={
                int(Tags.BEGIN_SEQ_NO): "abc",
                int(Tags.END_SEQ_NO): "10",
            },
        )

        # Act
        await session.receive(request.serialize())

        # Assert: the peer is told which field and why
        assert received == []
        [reject] = _drain(session)
        assert reject.msg_type == MsgType.REJECT
        assert reject.sender == "CLIENT"
        assert reject.target == "SERVER"
        assert reject.get(Tags.REF_SEQ_NUM) == "1"
        assert reject.get(Tags.REF_TAG_ID) == str(int(Tags.BEGIN_SEQ_NO))
        assert reject.get(Tags.REF_MSG_TYPE) == MsgType.RESEND_REQUEST
        assert reject.get(Tags.SESSION_REJECT_REASON) == str(
            int(SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE)
        )

    @pytest.mark.asyncio
    async def test_a_value_reject_does_not_end_the_session(self):
        """The number was valid; only the field was defective."""
        # Arrange
        session = _logged_on()
        request = _message(
            MsgType.RESEND_REQUEST,
            tags={
                int(Tags.BEGIN_SEQ_NO): "abc",
                int(Tags.END_SEQ_NO): "10",
            },
        )
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act: the malformed request, then the next message in order
        await session.receive(request.serialize())
        await session.receive(_message(MsgType.HEARTBEAT, seq=2).serialize())

        # Assert
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 3
        assert [msg.msg_type for msg in received] == [MsgType.HEARTBEAT]

    @pytest.mark.asyncio
    async def test_bad_enum_value_produces_a_reject(self):
        """PossDupFlag is an enum of Y and N; anything else is rejected."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        heartbeat = _message(
            MsgType.HEARTBEAT, tags={int(Tags.POSS_DUP_FLAG): "X"}
        )

        # Act
        await session.receive(heartbeat.serialize())

        # Assert
        assert received == []
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(int(Tags.POSS_DUP_FLAG))
        assert reject.get(Tags.SESSION_REJECT_REASON) == str(
            int(SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE)
        )

    @pytest.mark.asyncio
    async def test_out_of_range_number_produces_a_reject(self):
        """A well-formed number outside the field's domain is reason 5."""
        # Arrange
        session = _logged_on()
        request = _message(
            MsgType.RESEND_REQUEST,
            tags={
                int(Tags.BEGIN_SEQ_NO): "1",
                int(Tags.END_SEQ_NO): "-1",
            },
        )

        # Act
        await session.receive(request.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(int(Tags.END_SEQ_NO))
        assert reject.get(Tags.SESSION_REJECT_REASON) == str(
            int(SessionRejectReason.VALUE_IS_INCORRECT)
        )

    @pytest.mark.asyncio
    async def test_zero_end_sequence_number_is_accepted(self):
        """EndSeqNo=0 means 'to the end', so zero is in range here."""
        # Arrange
        session = _logged_on()
        request = _message(
            MsgType.RESEND_REQUEST,
            tags={
                int(Tags.BEGIN_SEQ_NO): "1",
                int(Tags.END_SEQ_NO): "0",
            },
        )

        # Act
        await session.receive(request.serialize())

        # Assert: accepted, so there is nothing to answer
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_valid_flag_values_are_not_rejected(self):
        """The two legal flag values pass validation untouched."""
        # Arrange
        session = _logged_on()
        heartbeat = _message(
            MsgType.HEARTBEAT,
            tags={
                int(Tags.POSS_DUP_FLAG): "Y",
                int(Tags.POSS_RESEND): "N",
            },
        )
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(heartbeat.serialize())

        # Assert
        assert [msg.msg_type for msg in received] == [MsgType.HEARTBEAT]
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_application_body_fields_are_not_validated(self):
        """Order fields are the API layer's schema, not the session's."""
        # Arrange
        session = _logged_on()
        order = _message(
            MsgType.NEW_ORDER_SINGLE,
            tags={
                11: "ORD-1",
                21: "1",
                55: "AAPL",
                54: "Z",  # not a Side value
                38: "many",  # not a quantity
                40: "1",
            },
        )
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(order.serialize())

        # Assert
        assert [msg.msg_type for msg in received] == [
            MsgType.NEW_ORDER_SINGLE
        ]
        assert _drain(session) == []

    @pytest.mark.asyncio
    async def test_header_flags_are_validated_on_application_messages(self):
        """The session reads PossDupFlag on every message, so it checks it."""
        # Arrange
        session = _logged_on()
        order = _message(
            MsgType.NEW_ORDER_SINGLE,
            tags={
                11: "ORD-1",
                21: "1",
                55: "AAPL",
                54: "1",
                38: "100",
                40: "1",
                int(Tags.POSS_DUP_FLAG): "X",
            },
        )

        # Act
        await session.receive(order.serialize())

        # Assert
        [reject] = _drain(session)
        assert reject.get(Tags.REF_TAG_ID) == str(int(Tags.POSS_DUP_FLAG))
        assert reject.get(Tags.REF_MSG_TYPE) == MsgType.NEW_ORDER_SINGLE
        assert reject.get(Tags.SESSION_REJECT_REASON) == str(
            int(SessionRejectReason.INCORRECT_DATA_FORMAT_FOR_VALUE)
        )

    @pytest.mark.asyncio
    async def test_a_reject_is_never_answered_with_a_reject(self):
        """Two engines must not bounce Rejects at each other."""
        # Arrange
        session = _logged_on()
        reject = FIXMessageFactory.create_reject(
            "SERVER", "CLIENT", seq=1, ref_seq_num=1
        )
        reject.set(Tags.POSS_DUP_FLAG, "X")

        # Act
        await session.receive(reject.serialize())

        # Assert: consumed, no reply, baseline advanced
        assert _drain(session) == []
        assert session.status == SessionStatus.LOGGED_ON
        assert session.get_next_expected_seq_num() == 2


class TestBeginStringPolicy:
    """A session speaks one version; another one ends it.

    The parser stays tolerant on purpose: the offending message still has
    to be readable far enough to address a Logout to its sender.
    """

    @pytest.mark.asyncio
    async def test_a_foreign_version_ends_the_session(self):
        """A FIX.4.2 message is refused with a Logout, not a Reject."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)
        heartbeat = _as_version(
            _message(MsgType.HEARTBEAT, seq=1).serialize(), "FIX.4.2"
        )

        # Act
        await session.receive(heartbeat)

        # Assert
        assert received == []
        [logout] = _drain(session)
        assert logout.msg_type == MsgType.LOGOUT
        assert "FIX.4.2" in logout.text
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_a_foreign_version_consumes_no_sequence_number(self):
        """The gate runs before the sequence is adopted or compared."""
        # Arrange
        session = _logged_on()
        session._state.incoming_seq_num = 4  # expecting 5
        heartbeat = _as_version(
            _message(MsgType.HEARTBEAT, seq=5).serialize(), "FIX.4.2"
        )

        # Act
        await session.receive(heartbeat)

        # Assert
        assert session.get_next_expected_seq_num() == 5
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_the_logout_is_addressed_to_the_peer_that_sent_it(self):
        """An acceptor has not learned the peer yet; answer the sender."""
        # Arrange
        session = FIXSession(
            SessionConfig(
                sender_comp_id="SERVER",
                target_comp_id="UNKNOWN",
                role=SessionRole.ACCEPTOR,
            )
        )
        logon = _as_version(
            FIXMessageFactory.create_logon(
                "CLIENT", "SERVER", seq=1
            ).serialize(),
            "FIX.4.2",
        )

        # Act
        await session.receive(logon)

        # Assert
        [logout] = _drain(session)
        assert logout.msg_type == MsgType.LOGOUT
        assert logout.sender == "SERVER"
        assert logout.target == "CLIENT"
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_repeated_mismatches_get_one_answer(self):
        """One read can hold many foreign messages; answer the stream once."""
        # Arrange
        session = _logged_on()
        first = _as_version(
            _message(MsgType.HEARTBEAT, seq=1).serialize(), "FIX.4.2"
        )
        second = _as_version(
            _message(MsgType.HEARTBEAT, seq=2).serialize(), "FIX.4.2"
        )

        # Act
        await session.receive(first + second)

        # Assert
        assert [msg.msg_type for msg in _drain(session)] == [MsgType.LOGOUT]
        assert session.status == SessionStatus.ERROR

    @pytest.mark.asyncio
    async def test_the_sessions_own_version_is_accepted(self):
        """FIX.4.4 traffic is untouched by the version gate."""
        # Arrange
        session = _logged_on()
        received: list[FIXMessage] = []
        session.on_message(received.append)

        # Act
        await session.receive(_message(MsgType.HEARTBEAT).serialize())

        # Assert
        assert [msg.msg_type for msg in received] == [MsgType.HEARTBEAT]
        assert session.status == SessionStatus.LOGGED_ON
        assert _drain(session) == []
