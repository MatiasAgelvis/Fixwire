# Known Issues

> **Scope.** This file records confirmed defects and documented limitations.
> Planned or deferred work belongs in [TODO.md](https://github.com/MatiasAgelvis/Fixwire/blob/develop/TODO.md); out-of-scope
> domains are listed under [Non-goals](#non-goals). A FIXwire release must
> have no open entries under [Bugs](#bugs).

## Bugs

**None open.**

The V1.0 sign-off criterion is that this section stays empty: anything that
produces incorrect wire behavior, corrupts persisted state, or loses traffic
belongs here until it is fixed.

## Known limitations

These are deliberate behavior or confirmed boundaries, not regressions. Each
one is documented where it matters.

### Parser lexical edge cases

The parser is strict about framing (BeginString, BodyLength, CheckSum,
required tags, group counts) and lenient mode isolates a bad message. It does
not rewrite lexical details inside a field:

- **Non-ASCII bytes** are decoded with replacement, so a value may contain
  `U+FFFD` instead of the original byte.
- **Duplicate tags** collapse to the last value; FIX has no per-tag
  repetition outside groups, so this is not rejected.
- **Empty values** (`tag=\x01`) are accepted as empty strings.
- **Whitespace around a tag number** is accepted because `int()` tolerates
  it; whitespace inside a value is preserved.
- **A malformed checksum frame** (`10=` not followed by exactly three digits
  and SOH) cannot be located, so the message never completes. Strict mode
  eventually rejects it as oversized; lenient mode drops the buffered bytes.
  A stream whose boundaries are unreadable cannot be resynchronised.

Groups are understood only for the five registered definitions
(`NoRelatedSym`, `NoMDEntryTypes`, `NoMDEntries`, `NoMsgTypes`,
`NoPartyIDs`). An unknown count tag stays flat rather than guessing instance
boundaries.

### Session authentication

Logon `Username`/`Password` (553/554) are not read from the configuration or
validated. Admission is identity-based (CompIDs) plus TLS/mTLS. Put
credential checks in an `on_message` handler or a Logon validator if a
counterparty requires them.

### Server-side reconnect

An accepted session ends when its transport ends; the server does not
automatically re-establish it. `FIXSessionRunner.reconnect()` implements
retries with backoff and is used by client/driver code. A server that wants
automatic recovery should drive it from its connection handler.

### Outbox retention

Retention is bounded by message count (`[storage] outbox_max_messages`), not
by age. A busy session can retain a full day of traffic. Pruning is defined
in [TODO.md](https://github.com/MatiasAgelvis/Fixwire/blob/develop/TODO.md) and needs a storage-format decision.

### TLS and configuration reload

Certificates and configuration are read at startup. Rotating a certificate
or changing a key requires a restart; there is no hot reload.

### In-memory defaults

Without `[storage]`, sequence numbers and the outbox live in memory. A
restart begins at sequence 1, which the peer sees as a gap or a reset. This
is a deliberate default for demos and tests, not a production mode.

### Backpressure is refusal, not waiting

`session.send()` raises `SessionQueueFullError` rather than blocking, so a
slow transport cannot starve protocol traffic. The callback queue is fatal
when full (`runner.callback_queue_full`): a handler that blocks is an
application bug, and the session ends rather than silently falling behind.

### Horizontal scaling

One process per storage directory; the stores assume a single writer. There
is no shared sequence store or distributed session registry, so two
processes must not serve the same session identity or share a directory.

### Load and soak testing

There is no sustained load/soak harness in CI. Unit-level chaos cases cover
dropped connections and mid-message bytes, but throughput and long-run memory
behavior are not certified.

## Resolved during V1.0

Kept here so the old backlog is auditable. Each item names the proof.

| Was | Now | Proof |
|---|---|---|
| Inbound sequence numbers were not verified | Verified before dispatch; gap → ResendRequest, too-low → Logout + ERROR | `tests/unit/core/test_session.py::TestFIXSessionIncomingSequence` |
| A ResendRequest was answered with GapFill only | Real replay from a write-ahead outbox; admin/pruned/unreadable ranges are gap-filled | `tests/unit/core/test_resend.py` |
| No reconnect | `FIXSessionRunner.reconnect()` with full-jitter exponential backoff, refusal rules, and give-up | `tests/unit/test_runner.py::TestFIXSessionRunnerReconnect` |
| Reconnect silently skipped messages missed while down | Persisted baseline tracks the last delivered number; the Logon gap produces a ResendRequest | `tests/unit/core/test_reconnect_gap.py` |
| A failed `transport.send` lost the message | `send()` persists the sequence and outbox copy before queueing; failure ends in ERROR, not a silent drop | `tests/unit/core/test_sequence_persistence.py` |
| Sequence numbers restarted on restart | File-backed `SequenceStore`; `session.sequence_restored` | `tests/unit/core/test_sequence_persistence.py`, `tests/unit/persistence/test_file_sequence.py` |
| No heartbeat timeout handling | Peer-liveness check and outbound idle heartbeat, driven by the runner | `tests/unit/core/test_session.py::TestFIXSessionHeartbeat*`, `tests/unit/test_runner.py::TestFIXSessionRunnerHeartbeat` |
| Duplicate Logon could run two sessions for one identity | Second Logon is refused with a Logout; server registry keeps one owner | `tests/unit/test_server.py::TestFIXServerDuplicateLogon`, `tests/unit/core/test_session.py::TestFIXSessionDuplicateLogon` |
| Invalid messages were not answered | Reject for missing/invalid fields and CompID mismatches | `tests/unit/core/test_inbound_validation.py` |
| TLS/mTLS was not proven | Verification on by default; mTLS integration test | `tests/integration/test_tls.py`, `tests/unit/transport/test_tls.py` |
| WebSocket text frames and failures were unhandled | Binary-only enforcement, connection errors, timeout, close and no-handler paths | `tests/unit/core/test_websocket.py`, `tests/unit/transport/test_websocket_paths.py` |
| `fixwire serve` had no application hook | `[server] on_message` resolves at startup and is passed to `FIXServer` | `tests/unit/test_server.py::TestApplicationHook`, `tests/unit/test_cli.py::TestMessageHandlerWiring` |
| Logging had no enforced taxonomy | Every event is catalogued and checked by test | `tests/unit/test_logging_taxonomy.py` |

## Non-goals

These are not defects and are not planned for the engine. See
[design/boundaries.md](design/boundaries.md): a module that needs a domain
noun (price, order book, instrument) is not core.

- Matching engine, order book, price-time priority, fills, settlement.
- Generating execution reports as a venue; the engine carries them, it does
  not decide them.
- Market data feeds or a quote engine.
- REST or HTTP application APIs.
- Database, cache, or message-bus integrations.
- Role-based access control, API-key management, token rotation.
- Horizontal scaling, load balancing, geo-redundancy.

`examples/toy_venue.py` is a demonstration of the application seam, not a
product.
