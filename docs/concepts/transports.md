# Transports

A transport moves **opaque bytes**. Framing, parsing, and semantics all live
above it, so any transport that faithfully moves bytes works. This is what makes
the engine testable in-process and portable across wires.

## The `Transport` protocol

```python
class Transport(Protocol):
    async def connect(self) -> None: ...
    async def send(self, data: bytes) -> None: ...
    async def receive(self) -> bytes: ...
    async def close(self) -> None: ...
    def is_connected(self) -> bool: ...
    @property
    def security(self) -> TransportSecurity: ...
```

Write your own by implementing these seven members; the engine only ever uses
them. `security` reports what was **negotiated**, never what was configured.

## Implementations

### FIX over TCP — `fixwire.transport.tcp`

Three pieces, one per side of the wire:

| Class | Role |
|---|---|
| `TcpTransport` | Dial a counterparty, optionally over TLS |
| `TcpTransportAdapter` | Wrap a connection the listener accepted |
| `TcpServer` | Listen and hand each accepted connection to a handler |

Framing is deliberately absent: `FIXSession`'s parser splits on SOH and honours
`BodyLength`, so these classes move bytes — one read is not one message. The
dialler and adapter share `_StreamTransport`, which owns the reader/writer pair
and reports `ssl_object` presence as the negotiated security posture.

### FIX over WebSocket — `fixwire.transport.websocket`

| Class | Role |
|---|---|
| `WebSocketTransport` | Dial a `ws://` / `wss://` endpoint |
| `WebSocketTransportAdapter` | Wrap an already-accepted server connection |
| `WebSocketServer` | Listen and hand each connection to a handler |

FIX framing over WebSocket is the same byte stream; the WebSocket layer adds
message boundaries the parser ignores. WSS is TLS by another name and reports the
same `TransportSecurity`.

### TLS — `fixwire.transport.tls`

`TLSConfig` and `build_ssl_context()` produce an `ssl.SSLContext`.
**Verification is not configurable** — a FIX session carries orders, and an
unverified peer is an unauthenticated peer. `TLSError` is raised when the
material is unusable (missing file, empty trust store), and `fixwire check`
builds the context at startup so this fails before the first handshake.

### Security posture — `fixwire.transport.security`

`TransportSecurity` is an enum (`PLAINTEXT`, `TLS`, …) with `is_encrypted`. The
server uses it for `require_tls`: a plaintext transport is refused by default.

### In-memory — `fixwire.transport.memory`

`InMemoryTransport` is a pair-able in-process transport for tests and the
deterministic driver. It is how the whole handshake runs without a socket.

## Adding a transport

Implement the protocol, report `security` honestly, and hand the connected
transport to `FIXSessionRunner` (client) or `FIXServer.serve_connection()`
(server). Nothing else changes.

See the [Transport API reference](../api/transport.md) for every signature.
