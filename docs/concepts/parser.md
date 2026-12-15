# Parser and framing

`FIXParser` turns a byte stream into `FIXMessage` objects. It is deliberately
transport-agnostic: **one read is not one message.** TCP and WebSocket deliver
arbitrary chunks, so the parser buffers partial reads and emits only complete
frames.

## The contract

```python
from fixwire.core.parser import FIXParser

parser = FIXParser()
messages = parser.parse(chunk)   # -> list[FIXMessage]
```

`parse(data)` appends the bytes to an internal buffer and returns every complete
message it can frame. A trailing partial message stays buffered until the rest
arrives. Call `reset()` to discard the buffer, and `buffer_size` to inspect it.

## How a frame is found

1. Everything before `8=` (BeginString) is skipped — a resynchronising peer
   cannot wedge the parser on leading garbage.
2. `BodyLength` (`9`) says where the message body ends, so the parser knows how
   many bytes to consume rather than scanning for a checksum that may appear in a
   value.
3. The `CheckSum` (`10`) frame is located and verified.

Validation helpers are public and also used elsewhere: `validate_checksum(raw)`,
`validate_body_length(raw, declared)`, and `validate_message(msg)`, which returns
a list of problems (missing required header tags, bad `MsgType`, …).

## Strict versus lenient

`ParserConfig` controls the behaviour:

| Field | Default | Meaning |
|---|---|---|
| `strict` | `True` | Reject malformed frames instead of isolating/dropping them |
| `max_message_size` | `1_048_576` | Bound a hostile or desynchronised peer (1 MB) |
| `max_tags_per_message` | `500` | Bound tag count |

`strict` is also a writable property (`parser.strict = False`). In lenient mode a
single bad message is isolated rather than failing the read, which is useful when
a counterparty is known to emit occasional non-conformance; strict is the default
because a session carries orders.

When a frame cannot be parsed, `FIXParseError` is raised carrying the `raw` bytes
and the offending `tag` (when known), so the session can decide whether to
`Reject` or drop.

## Groups

Group structure is consumed here: `_consume_groups` reads each count tag against
its `GroupDef` and attaches instances to the message. This is why a stored
message can be replayed byte-for-byte — the message still knows its groups.

## What the parser does not do

- It does not decide sequence validity, send `Reject`, or manage state. That is
  the [session's](session.md) job.
- It does not rewrite field values. Known lexical edge cases (non-ASCII bytes,
  duplicate tags, empty values, whitespace around a tag number) are documented in
  [Known issues](../KNOWN_ISSUES.md).

See the [Core API reference](../api/core.md) for the full signatures.
