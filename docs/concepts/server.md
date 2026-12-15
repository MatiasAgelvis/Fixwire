# The server

`FIXServer` is the overseer: it owns the *set* of sessions, not any one session's
I/O. Each accepted connection becomes one `FIXSessionRunner` that manages itself;
the server manages admission, registration, and guaranteed cleanup.

## Deliberately transport-agnostic

`FIXServer` knows nothing about sockets. It adopts any already-connected
`Transport`, so the same server works over TCP, WebSocket, or in-memory without
change. Wiring a listener is the application's job (or a thin adapter):

```python
server = FIXServer(config_factory, on_message=handler)

tcp = TcpServer(host, port)
tcp.on_connection(lambda conn: server.serve_connection(conn))
await tcp.start()

await server.stop()     # logs out and closes every session
await tcp.stop()
```

## Admission

`serve_connection(transport)` adopts a connection only if it passes three checks,
in order:

1. **TLS policy.** With `require_tls=True` (the default), a plaintext transport
   is logged and closed — a server a bank installs should not accept orders over
   a plaintext socket.
2. **Capacity.** At `max_sessions`, further connections are logged and closed.
3. **Identity uniqueness.** Admission enforces **one live session per
   `(SenderCompID, TargetCompID)`**. A second Logon for an identity already held
   is rejected: the session sends a Logout and terminates. The identity map is
   released the moment the owning session tears down.

The per-connection `SessionConfig` is stamped with `SessionRole.ACCEPTOR`
unconditionally — the server is always the acceptor — so a stray initiator
config is harmless.

`ServerConfig` carries the two knobs:

| Field | Default | Meaning |
|---|---|---|
| `max_sessions` | `100` | Connections served at once |
| `require_tls` | `True` | Refuse plaintext connections |

## Application messages

Pass `on_message=handler` to give application traffic somewhere to go. The
handler receives `(session, msg)` so it can reply on the same connection. Without
it, the server is a session endpoint only: session traffic is answered by
`FIXSession`, application traffic has nowhere to go.

`on_message` may also be named in configuration as `module:callable`
(`[server] on_message`), imported at startup so a bad path fails before the first
connection.

## Shutdown

`stop(timeout=None)` disconnects every active session **concurrently**.
Sequential disconnects would cost `logout_timeout` per session, so a busy server
could take minutes to stop. When `timeout` expires, sessions still running are
cancelled; shutdown is already best-effort at that point.

`session_count` and `sessions()` give a snapshot for probes and metrics.

See the [Runtime API reference](../api/runtime.md) for the full surface.
