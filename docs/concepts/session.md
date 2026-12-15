# Session state machine

`FIXSession` is the protocol engine: a pure state machine that validates,
sequences, resends, and rejects. It never spawns a task and never touches a
socket — it exposes async `send()`/`receive()` and lets the
[runner](runner.md) drive it.

```mermaid
stateDiagram-v2
    [*] --> DISCONNECTED
    DISCONNECTED --> CONNECTING: initiator connect()
    CONNECTING --> WAITING_LOGON: Logon queued
    WAITING_LOGON --> LOGGED_ON: Logon accepted
    LOGGED_ON --> WAITING_LOGOUT: disconnect() or peer Logout
    WAITING_LOGOUT --> DISCONNECTED
    CONNECTING --> ERROR
    WAITING_LOGON --> ERROR
    LOGGED_ON --> ERROR
    ERROR --> DISCONNECTED
```

## Two roles, one machine

`SessionRole.INITIATOR` opens the session by sending a Logon;
`SessionRole.ACCEPTOR` waits for the peer's Logon and answers it. Both share the
same state machine — only the handshake entry differs. The status values are:

| Status | Meaning |
|---|---|
| `DISCONNECTED` | No session |
| `CONNECTING` | Initiator is opening the transport |
| `WAITING_LOGON` | Handshake in progress |
| `LOGGED_ON` | Live; application traffic allowed |
| `WAITING_LOGOUT` | Logout exchanged, draining |
| `ERROR` | Unrecoverable; the runner tears down |

## Outbound: the send guard

`send(msg)` never blocks. It enqueues and returns.

- **Only while logged on.** An application message queued on a dead session would
  either be flushed onto the next connection (invalid — it would precede the
  Logon) or dropped silently. `SessionNotLoggedOnError` is raised instead.
- **Never blocks.** The queue is bounded by `send_queue_size`; overflow raises
  `SessionQueueFullError`. Blocking here would let an application backlog starve
  the reader and heartbeat tasks, which call `send()` too.
- **Session-level messages are the exception.** Logon, Logout, Heartbeat,
  TestRequest, ResendRequest, SequenceReset, and Reject may be queued in any
  state, because the handshake has to work before the session is logged on.

Persistence happens **before** the wire: sequence advances and the outbox append
land on disk, then the bytes are queued for the writer.

## Inbound: validation order

Every accepted inbound message passes the same gauntlet in `_handle_message`:

1. **Required tags** — missing header/trailer tags → `Reject` (reason 1).
2. **Value/format** — a field that is not the right shape for its type →
   `Reject` (reasons 5 and 6).
3. **CompIDs** — `SenderCompID`/`TargetCompID` that do not match the session →
   `Reject`.
4. **`OrigSendingTime`** — a resend whose original time is implausible →
   `Reject` (reason 2).
5. **Sequence** — see below.

The parser handles framing and lexical checks; the session handles semantics. A
`FIXParseError` in strict mode is turned into a `Reject` rather than killing the
session.

## Sequence integrity

| Condition | Response |
|---|---|
| `MsgSeqNum` equals expected | Process, advance expected |
| **Higher** than expected | Buffer/gap → `ResendRequest` for the missing range |
| **Lower** — `PossDupFlag=Y` | A retransmission already seen: drop quietly |
| **Lower** — no `PossDupFlag` | Fatal: terminate (sequence too low) |
| Logon / `SequenceReset` | Exempt from the expected-sequence check |

`SequenceReset` handles both reset modes (gap-fill and reset). `get_next_expected_seq_num`,
`get_next_send_seq_num`, and `reset_sequence_numbers` expose the counters.

## Resend

On an inbound `ResendRequest`, the session replays from the [outbox](durability.md):

- Replayable stored messages are re-sent with **`PossDupFlag=Y`** and their
  **`OrigSendingTime`**, keeping their original `MsgSeqNum`.
- Administrative messages are never replayed (re-emitting a Logon or Heartbeat
  would repeat an action); they are **gap-filled** with a `SequenceReset` instead.
- Missing or corrupt entries are gap-filled, so a resend burst is
  sequence-safe even when the journal has holes.

## Heartbeats

The session does not run timers; the runner calls two methods on a schedule:

- `check_peer_liveness()` — if the peer has been silent past the heartbeat
  interval, send a `TestRequest`; if it stays silent past the timeout, the
  session enters `ERROR`.
- `send_heartbeat_if_idle()` — emit a `Heartbeat` when nothing has been sent for
  an interval.

## Logon admission

Registered validators (`on_logon_request`) run before a Logon is accepted — the
[server](server.md) uses this to enforce one live session per identity. A rejected
Logon is answered with a `Logout` and the session enters `ERROR`. A duplicate
Logon on a live session is terminated; an unsupported `BeginString` is rejected
with the appropriate text.

## Application callbacks

`on_message(handler)` receives every accepted inbound message (session-level
ones included). Handlers can be sync or async; the runner dispatches them off the
receive path and isolates exceptions so one bad handler cannot end the session.

See the [Core API reference](../api/core.md) for the full `FIXSession` surface.
