# Architecture overview

FIXwire is layered so that protocol logic never knows a socket exists, and I/O
never knows FIX semantics. Read top to bottom: bytes come in at the transport,
become messages in the session, and state changes are persisted on the way out.

```mermaid
flowchart TD
    Peer[Counterparty] -->|bytes| T[Transport]
    T -->|bytes| R[FIXSessionRunner]
    R -->|inbound| S[FIXSession]
    S -->|outbound| R
    R -->|bytes| T
    Srv[FIXServer] -->|adopts a connected Transport| R
    S --> P[FIXParser]
    S --> F[FIXMessage / FIXMessageFactory]
    S --> Q[SequenceStore]
    S --> O[Outbox]
```

## The layers

| Layer | Module | Responsibility |
|---|---|---|
| Message | `fixwire.core.message` | A tag-value container with ordered tags and repeating groups |
| Parser | `fixwire.core.parser` | Split a byte stream into complete messages, honouring `BodyLength` |
| Factory | `fixwire.core.factory` | Build admin messages (Logon, Logout, Heartbeat, …) |
| Session | `fixwire.core.session` | The pure protocol state machine: sequence, resend, heartbeats, reject |
| Runner | `fixwire.runner` | One session over one transport: reader/writer tasks, timers, teardown |
| Server | `fixwire.server` | The set of runners: admission, registration, guaranteed cleanup |
| Transport | `fixwire.transport` | Move opaque bytes: TCP, WebSocket, TLS, in-memory |
| Durability | `fixwire.core.sequence`, `fixwire.core.outbox` | Persist sequence state and the resend journal |

## The division that matters

- **`FIXSession` is a pure state machine.** It never spawns a task, never reads a
  clock directly, and never touches a socket. It changes state and enqueues
  outbound messages; its `connect`/`disconnect` return as soon as Logon/Logout
  are queued. All waiting lives in the runner.
- **`FIXSessionRunner` owns I/O and time.** It drives the session over a
  `Transport`, runs the reader, writer, and heartbeat loops, and tears down on
  error or logout.
- **`FIXServer` owns the set.** It adopts each accepted `Transport`, enforces
  admission (one live session per identity, `max_sessions`, TLS policy), and
  guarantees teardown when a connection ends.

That separation is why the engine is testable: swap the transport for
`InMemoryTransport`, and the whole handshake runs in-process.

## Reading order

1. [Messages and groups](messages.md) — the data model.
2. [Parser and framing](parser.md) — how bytes become messages.
3. [Session state machine](session.md) — the protocol logic.
4. [The runner](runner.md) — I/O, tasks, and timers.
5. [The server](server.md) — many sessions at once.
6. [Transports](transports.md) — TCP, WebSocket, TLS.
7. [Durability](durability.md) — surviving a restart.
8. [Configuration and CLI](configuration.md) — the operator surface.
