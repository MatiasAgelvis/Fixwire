"""FIX 4.4 Tag Definitions.

Complete tag registry for FIX 4.4 protocol.
"""

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Literal


class MsgType(StrEnum):
    """FIX Message Types (Tag 35)."""

    # Session Level
    HEARTBEAT = "0"
    TEST_REQUEST = "1"
    RESEND_REQUEST = "2"
    REJECT = "3"
    SEQUENCE_RESET = "4"
    LOGOUT = "5"
    LOGON = "A"

    # Application - Orders
    NEW_ORDER_SINGLE = "D"
    ORDER_CANCEL_REQUEST = "F"
    ORDER_CANCEL_REPLACE_REQUEST = "G"
    ORDER_STATUS_REQUEST = "H"
    ORDER_MASS_CANCEL_REQUEST = "q"
    ORDER_MASS_CANCEL_REPORT = "r"

    # Application - Execution
    EXECUTION_REPORT = "8"
    ORDER_CANCEL_REJECT = "9"

    # Application - Market Data
    MARKET_DATA_REQUEST = "V"
    MARKET_DATA_SNAPSHOT_FULL_REFRESH = "W"
    MARKET_DATA_INCREMENTAL_REFRESH = "X"
    MARKET_DATA_REQUEST_REJECT = "Y"

    # Application - Trade Capture
    TRADE_CAPTURE_REPORT_REQUEST = "AD"
    TRADE_CAPTURE_REPORT_REQUEST_REJECT = "AG"
    TRADE_CAPTURE_REPORT = "AE"
    TRADE_CAPTURE_REPORT_ACK = "AF"

    # Application - Position
    REQUEST_FOR_POSITIONS = "AN"
    REQUEST_FOR_POSITIONS_ACK = "AO"
    POSITION_REPORT = "AP"
    POSITION_REQUEST = "AN"

    # Application - Allocation
    ALLOCATION_INSTRUCTION = "J"
    ALLOCATION_REPORT = "P"
    ALLOCATION_REPORT_ACK = "AS"


class SessionRejectReason(IntEnum):
    """SessionRejectReason (Tag 373) values used by a Reject (3)."""

    INVALID_TAG_NUMBER = 0
    REQUIRED_TAG_MISSING = 1
    TAG_NOT_DEFINED_FOR_THIS_MESSAGE_TYPE = 2
    UNDEFINED_TAG = 3
    TAG_SPECIFIED_WITHOUT_A_VALUE = 4
    VALUE_IS_INCORRECT = 5
    INCORRECT_DATA_FORMAT_FOR_VALUE = 6
    DECRYPTION_PROBLEM = 7
    SIGNATURE_PROBLEM = 8
    COMPID_PROBLEM = 9
    SENDINGTIME_ACCURACY_PROBLEM = 10
    INVALID_MSGTYPE = 11
    XML_VALIDATION_ERROR = 12
    TAG_APPEARS_MORE_THAN_ONCE = 13
    TAG_SPECIFIED_OUT_OF_REQUIRED_ORDER = 14
    REPEATING_GROUP_FIELDS_OUT_OF_ORDER = 15
    INCORRECT_NUMINGROUP_COUNT_FOR_REPEATING_GROUP = 16
    NON_DATA_VALUE_INCLUDES_FIELD_DELIMITER = 17
    OTHER = 99


class Tags(IntEnum):
    """FIX 4.4 field numbers used by this engine.

    Centralising the numbers means a wrong tag can only exist in one place,
    and makes the M6 spec cross-check tractable. Prefer these over bare
    integers anywhere a tag number is written or read.
    """

    # Session / header
    BEGIN_STRING = 8
    BODY_LENGTH = 9
    CHECKSUM = 10
    MSG_SEQ_NUM = 34
    MSG_TYPE = 35
    POSS_DUP_FLAG = 43
    SENDER_COMP_ID = 49
    SENDING_TIME = 52
    TARGET_COMP_ID = 56
    POSS_RESEND = 97
    ORIG_SENDING_TIME = 122

    # Session management
    BEGIN_SEQ_NO = 7
    END_SEQ_NO = 16
    NEW_SEQ_NO = 36
    REF_SEQ_NUM = 45
    ENCRYPT_METHOD = 98
    HEART_BT_INT = 108
    TEST_REQ_ID = 112
    GAP_FILL_FLAG = 123
    RESET_SEQ_NUM_FLAG = 141
    REF_TAG_ID = 371
    USERNAME = 553
    PASSWORD = 554
    NEW_PASSWORD = 925
    REF_MSG_TYPE = 372
    SESSION_REJECT_REASON = 373

    # Order / execution
    ACCOUNT = 1
    AVG_PX = 6
    CL_ORD_ID = 11
    CUM_QTY = 14
    EXEC_ID = 17
    LAST_PX = 31
    LAST_QTY = 32
    ORDER_ID = 37
    ORDER_QTY = 38
    ORD_STATUS = 39
    ORD_TYPE = 40
    ORIG_CL_ORD_ID = 41
    PRICE = 44
    SIDE = 54
    SYMBOL = 55
    TEXT = 58
    RAW_DATA = 96
    TIME_IN_FORCE = 59
    EXEC_TYPE = 150
    LEAVES_QTY = 151

    # Instrument
    CURRENCY = 15
    SECURITY_ID = 48
    SECURITY_ID_SOURCE = 22
    SECURITY_TYPE = 167

    # Market data (the group count tags are 146, 267 and 268)
    NO_RELATED_SYM = 146
    MD_REQ_ID = 262
    SUBSCRIPTION_REQUEST_TYPE = 263
    MARKET_DEPTH = 264
    MD_UPDATE_TYPE = 265
    NO_MD_ENTRY_TYPES = 267
    NO_MD_ENTRIES = 268
    MD_ENTRY_TYPE = 269
    MD_ENTRY_PX = 270
    MD_ENTRY_SIZE = 271
    MD_ENTRY_DATE = 272
    MD_ENTRY_TIME = 273
    MD_ENTRY_ID = 278
    MD_UPDATE_ACTION = 279

    # Parties (group count tag 453)
    NO_PARTY_IDS = 453
    PARTY_ID_SOURCE = 447
    PARTY_ID = 448
    PARTY_ROLE = 452

    # Logon message types (group count tag 384)
    NO_MSG_TYPES = 384
    MSG_DIRECTION = 385


class OrderStatus(StrEnum):
    """Order Status (Tag 39)."""

    NEW = "0"
    PARTIALLY_FILLED = "1"
    FILLED = "2"
    DONE_FOR_DAY = "3"
    CANCELLED = "4"
    REPLACED = "5"
    PENDING_CANCEL = "6"
    STOPPED = "7"
    REJECTED = "8"
    SUSPENDED = "9"
    PENDING_NEW = "A"
    CALCULATED = "B"
    EXPIRED = "C"
    ACCEPTED_FOR_BIDDING = "D"
    PENDING_REPLACE = "E"


class ExecutionType(StrEnum):
    """Execution Type (Tag 150)."""

    NEW = "0"
    PARTIAL_FILL = "1"
    FILL = "2"
    DONE_FOR_DAY = "4"
    CANCELLED = "4"
    REPLACE = "5"
    PENDING_CANCEL = "6"
    STOPPED = "7"
    REJECTED = "8"
    SUSPENDED = "9"
    PENDING_NEW = "A"
    CALCULATED = "B"
    EXPIRED = "C"
    RESTATED = "D"
    PENDING_REPLACE = "E"
    TRADE = "F"
    TRADE_CANCEL = "G"
    ORDER_STATUS = "H"
    TRADE_IN_CLEARING_HOLD = "I"
    TRADE_STATUS = "J"


class Side(StrEnum):
    """Order Side (Tag 54)."""

    BUY = "1"
    SELL = "2"
    BUY_MINUS = "3"
    SELL_PLUS = "4"
    SELL_SHORT = "5"
    SELL_SHORT_EXEMPT = "6"


class OrderType(StrEnum):
    """Order Type (Tag 40)."""

    MARKET = "1"
    LIMIT = "2"
    STOP = "3"
    STOP_LIMIT = "4"
    MARKET_ON_CLOSE = "5"
    WITH_OR_WITHOUT = "6"
    LIMIT_OR_BETTER = "7"
    LIMIT_WITH_OR_WITHOUT = "8"
    ON_BASIS = "9"
    ON_CLOSE = "A"
    LIMIT_ON_CLOSE = "B"
    FOREX_C = "C"
    PREVIOUSLY_QUOTED = "D"
    PREVIOUSLY_INDICATED = "E"
    PEGGED = "P"


class TimeInForce(StrEnum):
    """Time in Force (Tag 59)."""

    DAY = "0"
    GTC = "1"
    OPG = "2"
    IOC = "3"
    FOK = "4"
    GTX = "5"
    GTX_LIMIT = "6"
    FAK = "8"
    FOK_LIMIT = "9"
    GTX_GTC = "A"
    GOOD_TIL_CANCELLED = "GTC"


class SecurityType(StrEnum):
    """Security Type (Tag 167)."""

    COMMON = "CS"
    PREFERRED = "PS"
    DEBT = "DB"
    CONVERTIBLE = "CB"
    MUTUAL_FUND = "MF"
    INDEX = "IDX"
    OPTION = "OPT"
    FUTURES = "FUT"
    CURRENCY = "CUR"
    CASH = "CASH"


# Tag name mappings for logging and debugging
TAG_NAMES: dict[int, str] = {
    # Session/Header
    8: "BeginString",
    9: "BodyLength",
    10: "CheckSum",
    34: "MsgSeqNum",
    35: "MsgType",
    43: "PossDupFlag",
    49: "SenderCompID",
    50: "SenderSubID",
    52: "SendingTime",
    56: "TargetCompID",
    97: "PossResend",
    122: "OrigSendingTime",
    57: "TargetSubID",
    142: "SenderLocationID",
    143: "TargetLocationID",
    115: "OnBehalfOfCompID",
    116: "OnBehalfOfSubID",
    117: "OnBehalfOfLocationID",
    128: "DeliverToCompID",
    129: "DeliverToSubID",
    130: "DeliverToLocationID",

    # Session Management
    7: "BeginSeqNo",
    16: "EndSeqNo",
    36: "NewSeqNo",
    45: "RefSeqNum",
    78: "NoAllocs",
    79: "AllocShares",
    80: "AllocAccount",
    98: "EncryptMethod",
    108: "HeartBtInt",
    96: "RawData",
    112: "TestReqID",
    553: "Username",
    554: "Password",
    925: "NewPassword",
    123: "GapFillFlag",
    140: "RawDataLength",
    141: "ResetSeqNumFlag",
    189: "MaxMessageSize",
    212: "EncodedHeaderLen",
    213: "EncodedHeader",
    354: "EncodedTextLen",
    355: "EncodedText",
    369: "LastMsgSeqNumProcessed",
    370: "OnBehalfOfSendingTime",
    371: "RefTagID",
    372: "RefMsgType",
    373: "SessionRejectReason",
    375: "RefSeqNum",
    383: "MaxMsgSize",
    384: "NoMsgTypes",
    385: "MsgDirection",

    # Order
    1: "Account",
    6: "AvgPx",
    11: "ClOrdID",
    14: "CumQty",
    15: "Currency",
    17: "ExecID",
    21: "HandlInst",
    22: "SecurityIDSource",
    31: "LastPx",
    32: "LastQty",
    37: "OrderID",
    38: "OrderQty",
    39: "OrdStatus",
    40: "OrdType",
    41: "OrigClOrdID",
    44: "Price",
    48: "SecurityID",
    54: "Side",
    55: "Symbol",
    58: "Text",
    59: "TimeInForce",
    60: "TransactTime",
    99: "StopPx",
    102: "CxlRejResponseTo",
    150: "ExecType",
    151: "LeavesQty",
    152: "MaxShow",
    167: "SecurityType",
    207: "SecurityExchange",
    423: "PriceDelta",
    454: "NoSecurityAltID",
    455: "SecurityAltID",
    456: "SecurityAltIDSource",
    460: "Product",
    461: "CFICode",
    470: "RateSource",
    471: "Rate",
    548: "CrossID",
    549: "CrossType",
    550: "CrossPrioritization",
    581: "AccountType",
    660: "SecurityID",
    847: "TargetStrategy",
    848: "TargetStrategyParameters",
    849: "SwapType",
    1003: "TradeVolatility",
    1014: "SpreadToBenchmark",
    1015: "BenchmarkPrice",
    1016: "BenchmarkPriceType",
    1017: "BenchmarkSecurityID",
    1018: "BenchmarkSecurityIDSource",
    1028: "ManualOrderIndicator",
    1227: "CustOrderCapacity",

    # Market Data
    146: "NoRelatedSym",
    262: "MDReqID",
    263: "SubscriptionRequestType",
    264: "MarketDepth",
    265: "MDUpdateType",
    267: "NoMDEntryTypes",
    268: "NoMDEntries",
    269: "MDEntryType",
    270: "MDEntryPx",
    271: "MDEntrySize",
    272: "MDEntryDate",
    273: "MDEntryTime",
    278: "MDEntryID",
    279: "MDUpdateAction",

    # Parties
    447: "PartyIDSource",
    448: "PartyID",
    452: "PartyRole",
    453: "NoPartyIDs",

    # Application
    582: "ApplQueueMax",
    583: "ApplQueueDepth",
    584: "ApplQueueResolution",
    585: "ApplQueueAction",
}


def get_tag_name(tag: int) -> str:
    """Get human-readable name for a tag."""
    return TAG_NAMES.get(tag, f"Unknown({tag})")


# Standard header fields in the order FIX 4.4 requires, after BeginString (8)
# and BodyLength (9), which ``serialize()`` writes, and before the CheckSum
# (10) trailer. A header field is emitted in this order regardless of when it
# was assigned; body fields keep their insertion order.
STANDARD_HEADER_ORDER: list[int] = [
    35, 49, 56, 115, 128, 90, 91, 34, 50, 142, 57, 143, 116, 144, 129, 145,
    43, 97, 52, 122, 212, 213, 347, 369, 370,
]

# Common header tags present in every FIX message:
# MsgType, SenderCompID, TargetCompID, MsgSeqNum, SendingTime.
HEADER_TAGS: list[int] = [35, 49, 56, 34, 52]

# Required tags for message types (header + message-specific).
#
# Only the session-level rows are enforced, by
# ``FIXSession._missing_required_tag``. The application rows below are
# reference data for a future API layer: their requirements are conditional
# (OrderQty depends on OrdType), and the session deliberately never reads
# them. Moving one into enforcement would break a legal message.
REQUIRED_TAGS: dict[str, list[int]] = {
    "0": [*HEADER_TAGS],  # Heartbeat
    "1": [*HEADER_TAGS, 112],  # TestRequest
    "2": [*HEADER_TAGS, 7, 16],  # ResendRequest
    "3": [*HEADER_TAGS, 45],  # Reject (371/372 are optional per spec)
    "4": [*HEADER_TAGS, 36],  # SequenceReset (123 is optional)
    "5": [*HEADER_TAGS],  # Logout
    "A": [*HEADER_TAGS, 98, 108],  # Logon
    "D": [*HEADER_TAGS, 11, 21, 55, 54, 38, 40],  # NewOrderSingle
    "F": [*HEADER_TAGS, 11, 37, 41, 54],  # OrderCancelRequest
    "G": [*HEADER_TAGS, 11, 41, 38, 40],  # OrderCancelReplaceRequest
    "8": [*HEADER_TAGS, 11, 17, 150, 39, 55, 54],  # ExecutionReport
    "9": [*HEADER_TAGS, 11, 37, 41, 39, 102],  # OrderCancelReject
    "V": [*HEADER_TAGS, 262, 263, 264, 265, 267],  # MarketDataRequest
    "W": [*HEADER_TAGS, 262, 55, 268],  # MarketDataSnapshotFullRefresh
    "X": [*HEADER_TAGS, 262, 268],  # MarketDataIncrementalRefresh
}


@dataclass(frozen=True)
class FieldFormat:
    """The shape an inbound field's value must have.

    ``session_only`` marks a body field that only session-level messages
    carry. Header flags keep their fixed domain on every message, so they
    are checked everywhere.
    """

    kind: Literal["int", "flag"]
    minimum: int | None = None
    session_only: bool = True


# Fields the engine itself reads. A malformed value here is not merely
# ignored, it is silently misread: a non-numeric HeartBtInt becomes 0 (timers
# switch off) and a misspelled PossDupFlag becomes False (duplicate detection
# switches off). A Reject turns that silent misreading into an answer the
# peer can act on.
#
# The application schema is deliberately absent: order fields are conditional
# (OrderQty depends on OrdType) and belong to the API layer.
FIELD_FORMATS: dict[int, FieldFormat] = {
    Tags.POSS_DUP_FLAG: FieldFormat("flag", session_only=False),
    Tags.POSS_RESEND: FieldFormat("flag", session_only=False),
    Tags.GAP_FILL_FLAG: FieldFormat("flag"),
    Tags.RESET_SEQ_NUM_FLAG: FieldFormat("flag"),
    Tags.HEART_BT_INT: FieldFormat("int", minimum=0),
    Tags.BEGIN_SEQ_NO: FieldFormat("int", minimum=1),
    Tags.END_SEQ_NO: FieldFormat("int", minimum=0),  # 0 means "to the end"
    Tags.NEW_SEQ_NO: FieldFormat("int", minimum=1),
    Tags.REF_SEQ_NUM: FieldFormat("int", minimum=0),
    Tags.REF_TAG_ID: FieldFormat("int", minimum=0),
    Tags.SESSION_REJECT_REASON: FieldFormat("int", minimum=0),
}

# Optional tags for common message types
OPTIONAL_TAGS: dict[str, list[int]] = {
    "D": [1, 6, 58, 59, 100, 109, 110, 111, 117, 118, 126, 152, 207],  # NewOrderSingle
    "8": [1, 6, 14, 151, 31, 32, 58, 151, 152, 207, 44],  # ExecutionReport
}
