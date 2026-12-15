# Messages and groups

A FIX message is a sequence of `tag=value` pairs separated by SOH (`\x01`),
wrapped in a `BeginString` (`8`), `BodyLength` (`9`), and `CheckSum` (`10`).
`FIXMessage` is the container; it does not validate on its own — the parser and
the session do that.

## `FIXMessage`

`FIXMessage` keeps tags in insertion order and repeating groups beside the flat
fields, so duplicate members of a group are not collapsed into a single value.
The concrete accessors:

| Operation | Meaning |
|---|---|
| `msg[tag]` / `msg[tag] = value` | Get or set a field by integer tag |
| `msg.get(tag, default="")` | Get with a default |
| `msg.get_int(tag, default=0)` / `msg.get_float(tag, default=0.0)` | Typed getters |
| `tag in msg` | Membership |
| `len(msg)` | Tag count (excluding `BodyLength` and `CheckSum`) |
| `msg.msg_type` / `msg.sender` / `msg.target` | Header convenience properties |
| `msg.serialize()` | Render to FIX bytes with `BodyLength` and `CheckSum` computed |
| `msg.copy()` | Shallow clone |
| `FIXMessage.from_dict({...})` | Build from a plain dict |

```python
from fixwire.core.message import FIXMessage

msg = FIXMessage()
msg.msg_type = "D"           # NewOrderSingle
msg.sender = "CLIENT01"
msg.target = "VENUE"
msg[55] = "AAPL"

raw = msg.serialize()        # b"8=FIX.4.4\x019=...\x01...10=123\x01"
```

## Tags as an enum

Integer tag literals are error-prone — the project shipped a bug from a wrong
sequence tag number. `fixwire.core.tags.Tags` names the tags used by the engine,
so code reads `Tags.MSG_SEQ_NUM` rather than `34`. `get_tag_name()` maps a number
back to a name for logs and rejects. Prefer the enum in new code; reach for an
int only for tags the engine does not model.

## Repeating groups

A repeating group is a count tag (for example `NoMDEntries`, `268`) followed by
that many instances, each a fixed ordered set of fields. `FIXMessage` stores
groups in `_groups`, keyed by count tag, and exposes `attach_group(count_tag,
instances)`.

The engine understands five group definitions in `GROUP_DEFS`:

| Count tag | Group |
|---|---|
| `NoRelatedSym` (`146`) | Instrument leg / symbol list |
| `NoMDEntryTypes` (`267`) | Market data request entry types |
| `NoMDEntries` (`268`) | Market data snapshot / incremental entries |
| `NoMsgTypes` (`384`) | Logon message-type subscription |
| `NoPartyIDs` (`453`) | Party identification |

An **unknown** count tag stays flat rather than guessing instance boundaries.
If a counterparty sends a proprietary repeating group, either add a `GroupDef`
to `GROUP_DEFS` or read it as flat fields — the parser will not invent structure.

## Admin message factory

`FIXMessageFactory` builds the session-level messages so the session does not
assemble tag values by hand:

`create_logon`, `create_logout`, `create_heartbeat`, `create_test_request`,
`create_reject`, `create_resend_request`, `create_sequence_reset`.

Each takes `sender`, `target`, `seq`, and the message-specific arguments. The
session owns sequence assignment and persistence; the factory only shapes the
message.

See the [Core API reference](../api/core.md) for the full signatures.
