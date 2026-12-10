"""FIX Message - Container for FIX protocol messages.

Provides FIXMessage class for building, parsing, and manipulating FIX messages.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from fixwire.core.constants import BEGIN_STRING, SOH
from fixwire.core.groups import FIXGroup, definition_for
from fixwire.core.tags import STANDARD_HEADER_ORDER, Tags, get_tag_name
from fixwire.core.time import utc_now


class FIXMessage:
    """FIX Message container.

    Stores FIX tag-value pairs and provides methods to access them.
    Maintains tag ordering as per FIX protocol.

    Usage:
        msg = FIXMessage()
        msg[35] = "D"  # MsgType = NewOrderSingle
        msg[49] = "CLIENT01"  # SenderCompID
        msg[55] = "AAPL"  # Symbol

        # Access
        msg.msg_type  # "D"
        msg[55]      # "AAPL"

        # Serialize
        raw = msg.serialize()
    """

    def __init__(self) -> None:
        self._tags: OrderedDict[int, str] = OrderedDict()
        # Repeating groups live beside the flat fields, keyed by count tag.
        # Their members are deliberately not in ``_tags``: a flat dict would
        # collapse duplicates, which is exactly what a group is made of.
        self._groups: dict[int, list[FIXGroup]] = {}
        self._raw: bytes | None = None

    def __getitem__(self, tag: int) -> str:
        """Get tag value by tag number."""
        return self._tags[tag]

    def __setitem__(self, tag: int, value: str) -> None:
        """Set tag value by tag number."""
        self._tags[tag] = value

    def __delitem__(self, tag: int) -> None:
        """Remove a tag."""
        del self._tags[tag]

    def __contains__(self, tag: int) -> bool:
        """Check if tag exists."""
        return tag in self._tags

    def __len__(self) -> int:
        """Number of tags (excluding BodyLength and CheckSum)."""
        return len(self._tags)

    def __iter__(self) -> Iterator[int]:
        """Iterate over tag numbers in order."""
        return iter(self._tags.keys())

    def __repr__(self) -> str:
        """String representation showing key tags."""
        msg_type = self._tags.get(Tags.MSG_TYPE, "?")
        sender = self._tags.get(Tags.SENDER_COMP_ID, "?")
        target = self._tags.get(Tags.TARGET_COMP_ID, "?")
        seq = self._tags.get(Tags.MSG_SEQ_NUM, "?")
        return (
            f"FIXMessage(type={msg_type}, sender={sender}, "
            f"target={target}, seq={seq})"
        )

    def __str__(self) -> str:
        """Human-readable representation."""
        lines = []
        for tag, value in self._tags.items():
            name = get_tag_name(tag)
            lines.append(f"  {tag}={name}: {value}")
        return "\n".join(lines)

    @property
    def msg_type(self) -> str:
        """Get message type (Tag 35)."""
        return self._tags.get(Tags.MSG_TYPE, "")

    @msg_type.setter
    def msg_type(self, value: str) -> None:
        """Set message type (Tag 35)."""
        self._tags[Tags.MSG_TYPE] = value

    @property
    def sender(self) -> str:
        """Get sender (Tag 49)."""
        return self._tags.get(Tags.SENDER_COMP_ID, "")

    @sender.setter
    def sender(self, value: str) -> None:
        """Set sender (Tag 49)."""
        self._tags[Tags.SENDER_COMP_ID] = value

    @property
    def target(self) -> str:
        """Get target (Tag 56)."""
        return self._tags.get(Tags.TARGET_COMP_ID, "")

    @target.setter
    def target(self, value: str) -> None:
        """Set target (Tag 56)."""
        self._tags[Tags.TARGET_COMP_ID] = value

    @property
    def sequence(self) -> int:
        """Get sequence number (Tag 34)."""
        return int(self._tags.get(Tags.MSG_SEQ_NUM, 0))

    @sequence.setter
    def sequence(self, value: int) -> None:
        """Set sequence number (Tag 34)."""
        self._tags[Tags.MSG_SEQ_NUM] = str(value)

    @staticmethod
    def _parse_time(raw: str) -> datetime | None:
        """Parse a FIX UTC timestamp, with or without milliseconds."""
        if not raw:
            return None
        for fmt in ("%Y%m%d-%H:%M:%S.%f", "%Y%m%d-%H:%M:%S"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                continue
        return None

    @property
    def sending_time(self) -> datetime | None:
        """Get sending time (Tag 52)."""
        return self._parse_time(self._tags.get(Tags.SENDING_TIME, ""))

    @sending_time.setter
    def sending_time(self, value: datetime) -> None:
        """Set sending time (Tag 52)."""
        self._tags[Tags.SENDING_TIME] = value.strftime("%Y%m%d-%H:%M:%S.%f")[:-3]

    @property
    def orig_sending_time(self) -> datetime | None:
        """Get original sending time (Tag 122)."""
        return self._parse_time(self._tags.get(Tags.ORIG_SENDING_TIME, ""))

    def get(self, tag: int, default: str = "") -> str:
        """Get tag value with default."""
        return self._tags.get(tag, default)

    def get_int(self, tag: int, default: int = 0) -> int:
        """Get tag value as integer."""
        try:
            return int(self._tags[tag])
        except (KeyError, ValueError):
            return default

    def get_float(self, tag: int, default: float = 0.0) -> float:
        """Get tag value as float."""
        try:
            return float(self._tags[tag])
        except (KeyError, ValueError):
            return default

    def set(self, tag: int, value: Any) -> None:
        """Set tag value (converts to string)."""
        self._tags[tag] = str(value)

    def has(self, tag: int) -> bool:
        """Check if tag exists."""
        return tag in self._tags

    def items(self) -> list[tuple[int, str]]:
        """Get all tag-value pairs.

        Repeating groups are not flattened here; use ``group()`` for their
        instances. The count tag itself is included.
        """
        return list(self._tags.items())

    def group(self, count_tag: int) -> list[FIXGroup]:
        """Instances of a repeating group; empty when there are none."""
        return list(self._groups.get(int(count_tag), ()))

    def add_group(self, count_tag: int) -> FIXGroup:
        """Append a group instance and keep its count tag in step."""
        field = int(count_tag)
        instance = FIXGroup(definition_for(field))
        instances = self._groups.setdefault(field, [])
        instances.append(instance)
        self._tags[field] = str(len(instances))
        return instance

    def attach_group(
        self, count_tag: int, instances: list[FIXGroup]
    ) -> None:
        """Attach parsed instances; the count tag follows the list length."""
        field = int(count_tag)
        self._groups[field] = list(instances)
        self._tags[field] = str(len(instances))

    def tags(self) -> list[int]:
        """Get all tag numbers."""
        return list(self._tags.keys())

    def values(self) -> list[str]:
        """Get all tag values."""
        return list(self._tags.values())

    def _body_items(self) -> list[tuple[int, str]]:
        """Header fields in spec order, then body fields in insertion order.

        Serialization must not depend on the order a caller happened to set
        fields in: a Logon assigns SendingTime after EncryptMethod and
        HeartBtInt, but ``52`` belongs in the header.
        """
        header_tags = set(STANDARD_HEADER_ORDER)
        items = [
            (tag, self._tags[tag])
            for tag in STANDARD_HEADER_ORDER
            if tag in self._tags
        ]
        items.extend(
            (tag, value)
            for tag, value in self._tags.items()
            if tag not in header_tags
            and tag not in (Tags.BEGIN_STRING, Tags.BODY_LENGTH, Tags.CHECKSUM)
        )
        return items

    def _body_parts(self) -> list[bytes]:
        """Body fields as bytes, with repeating groups expanded in place.

        A count tag keeps its position in insertion order; its instances
        follow immediately, which is what the wire format requires.
        """
        parts: list[bytes] = []
        for tag, value in self._body_items():
            parts.append(f"{tag}={value}{SOH}".encode("ascii"))
            parts.extend(
                instance.encode() for instance in self._groups.get(tag, ())
            )
        return parts

    def _build_body_bytes(self) -> bytearray:
        """Build message bytes without checksum field.

        Returns:
            Bytearray containing header + body (8=, 9=, and body tags)
        """
        # Set sending time if not set
        if Tags.SENDING_TIME not in self._tags:
            self.sending_time = utc_now()

        # Build the body: header fields first, then the rest in order.
        body_bytes = b"".join(self._body_parts())
        body_length = len(body_bytes)

        # Build result with header
        result = bytearray()
        result.extend(f"8={BEGIN_STRING}{SOH}".encode("ascii"))
        result.extend(f"9={body_length}{SOH}".encode("ascii"))
        result.extend(body_bytes)

        return result

    @staticmethod
    def _calculate_checksum(data: bytes | bytearray) -> int:
        """FIX checksum: sum of bytes mod 256."""
        return sum(data) % 256

    def serialize(self) -> bytes:
        """Serialize message to FIX wire format.

        Returns:
            Complete FIX message bytes with BodyLength and CheckSum.
        """
        result = self._build_body_bytes()
        checksum_value = self._calculate_checksum(result)
        result.extend(f"10={checksum_value:03d}{SOH}".encode("ascii"))
        self._raw = bytes(result)
        return self._raw

    def body_length(self) -> int:
        """Calculate body length for current message state."""
        return len(b"".join(self._body_parts()))

    def checksum(self) -> int:
        """Calculate checksum for current message state."""
        return self._calculate_checksum(self._build_body_bytes())

    def copy(self) -> FIXMessage:
        """Create a copy of this message, including repeating groups."""
        new_msg = FIXMessage()
        new_msg._tags = self._tags.copy()
        new_msg._groups = {
            tag: [instance.copy() for instance in instances]
            for tag, instances in self._groups.items()
        }
        return new_msg

    def clear(self) -> None:
        """Clear all tags and repeating groups."""
        self._tags.clear()
        self._groups.clear()
        self._raw = None

    def to_dict(self) -> dict[int, str]:
        """Convert the flat fields to a dictionary.

        Repeating groups are not included; use ``group()`` for those.
        """
        return dict(self._tags)

    def to_debug_string(self) -> str:
        """Debug-friendly string representation."""
        parts = []
        for tag, value in self._tags.items():
            name = get_tag_name(tag)
            parts.append(f"{tag} ({name}) = {value}")
        return "\n".join(parts)

    @classmethod
    def from_dict(cls, data: dict[int, str]) -> FIXMessage:
        """Create message from dictionary.

        Note: Accepts string keys at runtime (cast to int), but not type-safe.
        """
        msg = cls()
        for tag, value in data.items():
            msg[int(tag)] = str(value)
        return msg

    # Convenience properties for common tags
    # --- Order Identifiers ---

    @property
    def client_order_id(self) -> str:
        """Client-assigned unique order identifier (Tag 11)."""
        return self.get(Tags.CL_ORD_ID)

    @property
    def order_id(self) -> str:
        """Exchange-assigned order identifier (Tag 37)."""
        return self.get(Tags.ORDER_ID)

    @property
    def execution_id(self) -> str:
        """Unique execution event identifier (Tag 17)."""
        return self.get(Tags.EXEC_ID)

    @property
    def original_client_order_id(self) -> str:
        """Original ClOrdID before a cancel/replace (Tag 41)."""
        return self.get(Tags.ORIG_CL_ORD_ID)

    # --- Order Details ---

    @property
    def symbol(self) -> str:
        """Instrument ticker symbol, e.g. AAPL (Tag 55)."""
        return self.get(Tags.SYMBOL)

    @property
    def side(self) -> str:
        """Order side: 1=Buy, 2=Sell (Tag 54)."""
        return self.get(Tags.SIDE)

    @property
    def order_quantity(self) -> float:
        """Requested order quantity (Tag 38)."""
        return self.get_float(Tags.ORDER_QTY)

    @property
    def price(self) -> float:
        """Price set by the client for the order (Tag 44)."""
        return self.get_float(Tags.PRICE)

    @property
    def order_type(self) -> str:
        """Order type: 1=Market, 2=Limit, 3=Stop, etc. (Tag 40)."""
        return self.get(Tags.ORD_TYPE)

    @property
    def time_in_force(self) -> str:
        """How long the order stays active: 0=Day, 1=GTC, 3=IOC, 4=FOK (Tag 59)."""
        return self.get(Tags.TIME_IN_FORCE)

    @property
    def account(self) -> str:
        """Trading account identifier (Tag 1)."""
        return self.get(Tags.ACCOUNT)

    # --- Execution / Fill Info ---

    @property
    def order_status(self) -> str:
        """Order status: 0=New, 1=Partial, 2=Filled, 4=Cancelled, etc. (Tag 39)."""
        return self.get(Tags.ORD_STATUS)

    @property
    def execution_type(self) -> str:
        """Type of execution event: 0=New, 1=Partial Fill, 2=Fill, etc. (Tag 150)."""
        return self.get(Tags.EXEC_TYPE)

    @property
    def last_fill_quantity(self) -> float:
        """Quantity filled on this specific fill (Tag 32)."""
        return self.get_float(Tags.LAST_QTY)

    @property
    def last_fill_price(self) -> float:
        """Price of this specific fill (Tag 31)."""
        return self.get_float(Tags.LAST_PX)

    @property
    def filled_quantity(self) -> float:
        """Cumulative quantity filled across all fills (Tag 14)."""
        return self.get_float(Tags.CUM_QTY)

    @property
    def average_price(self) -> float:
        """Volume-weighted average price of all fills (Tag 6)."""
        return self.get_float(Tags.AVG_PX)

    @property
    def remaining_quantity(self) -> float:
        """Quantity still working / not yet filled (Tag 151)."""
        return self.get_float(Tags.LEAVES_QTY)

    # --- Session / Protocol ---

    @property
    def message_type(self) -> str:
        """FIX message type code, e.g. D=NewOrderSingle (Tag 35)."""
        return self.get(Tags.MSG_TYPE)

    @property
    def heartbeat_interval(self) -> int:
        """Heartbeat interval in seconds (Tag 108)."""
        return self.get_int(Tags.HEART_BT_INT)

    @property
    def test_request_id(self) -> str:
        """Identifier echoed back in Heartbeat responses (Tag 112)."""
        return self.get(Tags.TEST_REQ_ID)

    @property
    def reset_sequence_numbers(self) -> bool:
        """Whether to reset sequence numbers on logon (Tag 141)."""
        return self.get(Tags.RESET_SEQ_NUM_FLAG) == "Y"

    @property
    def poss_resend(self) -> bool:
        """Whether the sender marks this as an application resend (Tag 97).

        PossResend is a hint, not a session-level retransmission: the message
        carries a new MsgSeqNum and is delivered normally. The application
        decides whether it has already processed the business content.
        """
        return self.get(Tags.POSS_RESEND) == "Y"

    # --- Sequence / Resend ---

    @property
    def begin_sequence_number(self) -> int:
        """First sequence number in range request (Tag 7)."""
        return self.get_int(Tags.BEGIN_SEQ_NO)

    @property
    def end_sequence_number(self) -> int:
        """Last sequence number in range request (Tag 16)."""
        return self.get_int(Tags.END_SEQ_NO)

    @property
    def new_sequence_number(self) -> int:
        """New sequence number after reset (Tag 36)."""
        return self.get_int(Tags.NEW_SEQ_NO)

    @property
    def gap_fill_flag(self) -> bool:
        """Whether SequenceReset is a gap fill vs true reset (Tag 123)."""
        return self.get(Tags.GAP_FILL_FLAG) == "Y"

    # --- Reject Info ---

    @property
    def reference_sequence_number(self) -> int:
        """Sequence number of the message being rejected (Tag 45)."""
        return self.get_int(Tags.REF_SEQ_NUM)

    @property
    def reference_tag_id(self) -> int:
        """Tag number that caused the rejection (Tag 371)."""
        return self.get_int(Tags.REF_TAG_ID)

    @property
    def reference_message_type(self) -> str:
        """Message type of the rejected message (Tag 372)."""
        return self.get(Tags.REF_MSG_TYPE)

    @property
    def reject_reason(self) -> int:
        """Session-level reject reason code (Tag 373)."""
        return self.get_int(Tags.SESSION_REJECT_REASON)

    # --- Misc ---

    @property
    def text(self) -> str:
        """Free-form text message, e.g. reject reason description (Tag 58)."""
        return self.get(Tags.TEXT)
