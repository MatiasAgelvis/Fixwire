# TODO

Backlog for work that came up but is out of scope for the current task.
Do these soon — before they grow too large.

## Protocol

### [x] Repeating groups

**Shipped:** `core/groups.py` defines the instance model and the field
dictionary; `FIXMessage` stores instances beside the flat fields and
serializes them after their count tag; `FIXParser` consumes them, and in
lenient mode degrades a malformed group to a flat parse rather than dropping
bytes. Five definitions are registered (146, 267, 268, 384, 453) and nesting
works. Extending coverage for another message type means adding a `GROUP_DEFS`
entry, not changing the engine.

**Problem it solved:** `FIXMessage` used to store tags in a flat
`OrderedDict[int, str]`, so a message carrying several `NoMDEntries` (268)
entries collapsed to the last value of each tag. Everything group-shaped was
misread: market data, allocations (78), multi-leg orders (555), and Logon's
384.

**Remaining:** only the five registered groups are understood. Unknown count
tags stay flat, deliberately.

### [x] `FIXServer` application hook

**Shipped:** `FIXServer(config_factory, config=..., on_message=handler)`. The
handler receives `(session, message)` — the session is passed so it can reply
on the same connection — and may be sync or async. It sees every accepted
message, session-level ones included, so a dispatcher filters by `MsgType`.
Without a handler the server stays a session endpoint: `FIXSession` answers
session traffic, application traffic has nowhere to go.

**Not done:** `fixwire serve` still passes no handler. Routing application
messages needs a domain layer to route to, which is application work
(`docs/design/boundaries.md`).

## Packaging (M7)

### [ ] Trim unused runtime dependencies

`pyproject.toml` declares fastapi, uvicorn, sqlalchemy, asyncpg, alembic,
redis, pydantic-settings, python-dotenv and tenacity; `src/` imports none of
them. They inflate the wheel, the SBOM and the CVE surface. Belongs with the
packaging slice, once the runtime dependency set is settled.

## CI

### [ ] Python 3.12 compatibility

`ruff`, `mypy`, and the test suite pass on 3.11. CI runs 3.11 as the
blocking gate and 3.12 as non-blocking (`continue-on-error`).

A 3.12-only deadlock in `TcpServer.stop()` was fixed: 3.12's
`asyncio.Server.wait_closed()` waits for active connection handlers, so
`stop()` now cancels them before waiting. Four teardown races remain on
3.12:

- `tests/integration/test_runner_e2e.py::test_two_runners_exchange_logon_heartbeat_logout_over_websocket`
- `tests/integration/test_tcp_e2e.py::test_two_runners_exchange_logon_heartbeat_logout_over_tcp`
- `tests/integration/test_tcp_e2e.py::test_a_tcp_session_can_run_over_tls`
- `tests/unit/test_runner.py::TestFIXSessionRunnerTeardown::test_peer_initiated_logout_tears_down_engine`

They expect a final `DISCONNECTED` but observe `ERROR` (or a transport that
never closes), with `runner.task_error: Transport not connected` in the
writer during shutdown. Decide whether this is a 3.12 scheduling change or
a latent teardown race that 3.11 happens to miss. Once green, promote 3.12
to the blocking matrix and tighten `requires-python` accordingly.

## Documentation

### [ ] Finish the SPEC reconciliation

The Quick Summary and Overview now describe the engine. The architecture
sections below them (project structure tree, REST API and CLI boxes,
PostgreSQL/Redis components) still describe an application that is not being
built. Rewrite or mark them as application-level, per
`docs/design/boundaries.md`.

## Server Side

### [x] `FIXServer` — overseer for concurrent client sessions

**Shipped:** transport-agnostic `serve_connection(transport)` with an
identity registry and duplicate-logon rejection; listener wiring belongs
to the application. The sketch below is the original plan.

**Problem:** nothing manages server-side sessions. `WebSocketServer` only
tracks raw sockets, keyed by `"ip:port"`. Each connection handler must
build its own adapter + `FIXSession` + `FIXSessionRunner` and remember to
`disconnect()` — the only working example is inline in
`tests/integration/test_runner_e2e.py`. That means: no FIX session
registry, no duplicate-logon detection, no connection cap, no
centralized cleanup, no way to list active sessions.

**Why the socket key is not enough:** FIX sessions are identified by
`(SenderCompID, TargetCompID)`. On the server the client's
`SenderCompID` is our `TargetCompID`. Two connections from the same
counterparty are the *same* FIX session, and running both corrupts the
sequence numbers of both. Duplicate logon must log out the old session
(or refuse the new one) per spec.

**Shape:**

```python
class FIXServer:
    def __init__(self, config_factory, config: ServerConfig | None = None): ...
    async def start(self): ...
    async def stop(self): ...            # stop every runner
    async def _on_connection(self, ws):
        adapter = WebSocketTransportAdapter(ws)
        session = FIXSession(config_factory())
        runner  = FIXSessionRunner(session, adapter)
        # register by (sender, target) -> duplicate policy -> try/finally disconnect
    def sessions(self) -> list[FIXSessionRunner]: ...   # introspection
```

**Test sketch:**

```
test_two_clients_get_independent_sessions      each has own seq + state
test_duplicate_logon_replaces_or_rejects        same comp IDs -> policy
test_disconnect_deregisters_and_stops_runner    no task leak
test_max_sessions_rejects_extra_connection      cap enforced
test_stop_tears_down_all_sessions               server.stop() drains
test_sessions_exposes_active_runners            introspection
```

**Placement:** not in any milestone today. `MILESTONES.md` puts the
*accept role* in M6 (`SessionRole`), but the concurrency manager is
needed to run a server at all. Recommended order: after M2 heartbeat,
before M3 reconnect — per-session reconnect is much easier once a
manager owns the sessions. It is also the natural attach point for the
per-session dispatcher discussed for M6.

## Protocol Correctness (M2 follow-ups)

### [x] Bounded drain on teardown

**Shipped:** the writer exits only when `_stop_event` is set *and* the
queue is empty, so anything queued before teardown still reaches the
peer. `stop()` sets the flag, awaits reader and heartbeat (they exit on
their own poll), awaits the writer bounded, then closes the transport.
`_drain_and_close()` does the same for the session-driven ERROR and
Logout paths. Covered by `TestFIXSessionRunnerTeardown` in
`tests/unit/test_runner.py`.

### [x] Outbound heartbeat generation

**Shipped:** `FIXSession.send_heartbeat_if_idle()` emits a Heartbeat once
`heartbeat_interval` has passed with nothing sent, driven by the runner's
heartbeat task alongside `check_peer_liveness()`. Covered by
`TestFIXSessionHeartbeatSend` and `test_heartbeat_loop_sends_idle_heartbeat`.

## M5 follow-ups

### [ ] Time-bounded outbox pruning (deliberately deferred)

Retention is bounded by message count (`Outbox.max_messages`) but not by
age. A journal can hold a full trading day's traffic even after every peer
has acknowledged it.

Two storage options, needing a decision:

- Derive the timestamp from tag 52 inside the stored bytes. No format
  change, but it couples pruning to the payload.
- Add a timestamp field to each journal record. Cleaner, but it is a
  format change and needs a migration for existing journals.

Prune either on append or on a timer, and expose the retention window in
`SessionConfig` next to the outbox bound.

## Session Correctness

### [x] Dispatch Logon by role, not by status

**Shipped:** `_handle_logon` dispatches on `config.role`: an initiator only
consumes Logons, an acceptor only answers the first one. `connect()` and
`_accept_logon()` no longer overwrite a status that an inbound Logon set
while they were awaiting `send()`, so a fast peer cannot trigger a second
Logon or a silent re-logon. Covered by `TestFIXSessionLogonByRole` in
`tests/unit/core/test_session.py`.

## Session API Guards

### [x] Refuse application messages when not logged on

**Shipped:** `FIXSession.send()` raises `SessionNotLoggedOnError` for any
message outside the session-level set (Logon, Logout, Heartbeat,
TestRequest, ResendRequest, SequenceReset, Reject) unless the session is
`LOGGED_ON`. The check runs before the sequence number is assigned, so a
refused message leaves no hole. Covered by `TestFIXSessionSendGuard` in
`tests/unit/core/test_session.py`.

## Backpressure

### [x] Bound the outbound send queue

**Shipped:** `SessionConfig.send_queue_size` (default 10,000; `None` means
unbounded, and `0`/negative are rejected at construction because
`asyncio.Queue(maxsize=0)` is infinite). `FIXSession.send()` raises
`SessionQueueFullError` when the queue is full, and checks capacity *before*
assigning a sequence number, so a refused message leaves no hole. Blocking
was rejected: `send()` also runs from the reader and heartbeat tasks, and an
application backlog must not starve protocol traffic. Depth is already
observable via `pending_send_count()`. Covered by
`TestFIXSessionSendQueue` and `TestFIXSessionConfigValidation`.

### [ ] Bounded inbound queue (M3 item, deliberately deferred)

M3 calls for a depth-bounded queue between transport and session, with a
"block with timeout → ERROR" policy.

Deferred until something slow actually sits behind it. Application
callbacks now run off the receive path, and protocol handling is
microsecond work, so the reader returns to `receive()` immediately and
transport backpressure is already bounding memory for free. Revisit when
the outbox persists messages before the wire, or with audit logging — that
is when a queue between transport and session earns its keep.

## Test Infrastructure

### [ ] Centralize test fixtures/builders

Fixture construction is duplicated across test files and will rot as the
test suite grows. Consolidate soon to promote reuse.

Current state:

- `tests/conftest.py` — `fix_parser`, `sample_logon`, `sample_new_order`
- `tests/unit/core/test_parser.py` — module-level `build_raw_message()` helper;
  `FIXParser()` re-created in every `setup_method` (6 classes)
- `tests/unit/core/test_session.py` — `session` fixture (also builds a
  `FIXMessageFactory` inline)
- `tests/unit/core/test_factory.py` — `FIXMessageFactory()` per `setup_method`
- `tests/unit/core/test_websocket.py` — `ws_server` fixture

Also duplicated data: the sample field sets (CLIENT01/MARKET01 headers,
AAPL order fields, logon tags 98/108) appear inline in several files
alongside the conftest versions.

Decide the layout before moving anything:

- Option A: one `tests/builders.py` (or shared `tests/conftest.py`) with
  message builders + shared fixtures
- Option B: one fixtures module per area, e.g. `tests/unit/core/fixtures.py`,
  re-exported through conftest

Recommendation: start with Option A while the suite is small; split per
module/type only when a file gets unwieldy.

## Notes

- Empty test packages already exist as placeholders: `tests/unit/client`,
  `tests/unit/market`, `tests/unit/persistence`, `tests/integration`,
  `tests/load` — move related fixtures there as those areas get tests.
- Related: `docs/KNOWN_ISSUES.md` for confirmed bugs; this file is for
  planned/deferred work only.
