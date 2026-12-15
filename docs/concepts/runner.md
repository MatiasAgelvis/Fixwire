# The runner

`FIXSessionRunner` connects one [session](session.md) to one
[transport](transports.md) and owns everything the session refuses to: tasks,
time, and teardown. If `FIXSession` is the brain, the runner is the body.

## Responsibilities

- **Lifecycle.** `connect()` (initiator) dials the transport, starts the session,
  and waits for `LOGGED_ON` within `logon_timeout`. `accept()` (acceptor) waits
  for the peer's Logon to bring the session up. `disconnect()` sends a Logout and
  waits for the peer's answer within `logout_timeout`.
- **I/O tasks.** `start()` spawns four tasks:

  | Task | Job |
  |---|---|
  | `_writer_loop` | Drain the session's outbound queue onto the transport |
  | `_reader_loop` | Read bytes, hand them to the session, feed inbound to callbacks |
  | `_heartbeat_loop` | Drive `check_peer_liveness()` and heartbeat sends |
  | `_callback_loop` | Dispatch application callbacks off the receive path |

- **Time.** The heartbeat loop is the only clock. The session stays a pure state
  machine because the runner drives the schedule.

## Graceful stop

`stop()` is idempotent. It sets a stop event, then waits for the reader,
heartbeat, writer, and callback tasks in that order — **the writer and callback
tasks drain their queues first**, so a Logout queued just before teardown still
reaches the peer. Only then does it close the transport.

`wait_closed()` blocks until the engine stops (peer logout, error, or an explicit
`stop()`/`disconnect()`). `FIXServer` uses it to know when to clean up a
connection.

## Teardown paths

- **Peer logout** → `_teardown_on_logout()`: log, drain, close.
- **Error** (session `ERROR`, transport failure, task exception) →
  `_teardown_on_error()`: log at error level, drain, close.
- **Explicit** → `disconnect()`.

## Reconnect with backoff

`reconnect(discard_queued=False)` re-establishes a dropped **initiator** session:

- Up to `max_retries` attempts (minimum one).
- Full-jitter exponential backoff: `retry_delay * 2**(attempt-1)`, then a uniform
  random delay in `[0, cap]`.
- On exhaustion, the session is parked in `ERROR` and `ReconnectError` is raised.

It refuses two cases that would silently lose data:

| Situation | Result |
|---|---|
| Runner was explicitly disconnected | `ReconnectError` — nothing to reconnect to |
| Outbound queue still holds messages | `QueuedMessagesError` unless `discard_queued=True` |

Queued messages cannot be flushed onto a new connection (they would precede the
Logon), and dropping them silently would make the peer gap-fill away orders that
were never sent. With `discard_queued=True` they are logged and their sequence
numbers reused, so no gap is created.

## Introspection

`status`, `is_connected`, `session`, `transport`, and `callback_queue_depth`
expose live state without reaching inside the objects.

See the [Runtime API reference](../api/runtime.md) for the full surface.
