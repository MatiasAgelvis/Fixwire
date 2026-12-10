# FIXwire - FIX Protocol Engine Specification

> A robust, async Python FIX protocol engine for testing and production use

## Document status

This specification began as the plan for a full trading application. What
ships today is the **FIX engine** — the session, transport, protocol, and
configuration layers in `src/fixwire`. Sections below that describe a client,
a matching venue, a REST API, PostgreSQL, or Redis are **application-level**:
design references for software built on the engine, not code in this
repository. `docs/design/boundaries.md` states the rule.

For what actually ships, read `README.md`, `MILESTONES.md`,
`docs/CONFIGURATION.md`, and `docs/OPERATIONS.md`.

## Quick Summary

| Aspect | Decision |
|--------|----------|
| **FIX Version** | 4.4 (industry standard, production-ready) |
| **Transport** | FIX over TCP/TLS for counterparties; WebSocket for internal and browser-facing tooling. Both ship in V1.0 |
| **Language** | Python 3.11+ with async/await |
| **Package Manager** | **uv** (fast, modern) |
| **Tool Manager** | **mise** (Python, Node, etc.) |
| **Framework** | None in the engine (asyncio + `websockets`); applications may add their own |
| **Configuration** | TOML + `FIXWIRE_*` environment, validated with Pydantic v2 |
| **Persistence** | Pluggable `SequenceStore` / `Outbox`; in-memory by default, file-backed implementations ship |
| **Logging** | structlog (console, or JSON when a collector reads it) |
| **Metrics** | Prometheus exporter — planned, beyond V1.0 |
| **Testing** | pytest, the FIX 4.4 conformance matrix, mutation-checked guards |
| **Deployment** | Docker (M7) |
| **Architecture** | Hexagonal: protocol core, transports, configuration; applications on top |

---

## Overview

FIXwire is a modern, async Python implementation of the FIX (Financial Information eXchange) protocol engine designed for:

- **Test/Mock System**: Simulate FIX providers and clients for development and testing
- **Production Ready**: Robust enough for production use as a FIX gateway
- **Observable**: Structured logging with an audited event taxonomy

FIXwire is the session and gateway layer. Order management, market data,
matching, and any HTTP surface belong to applications built on it; see
`docs/design/boundaries.md` for the rule that decides which is which.

## Architecture

### Production-Grade Design Principles

**Clean Architecture (Hexagonal):**
- Domain logic is independent of frameworks
- External dependencies are behind ports/adapters
- Easy to test, easy to swap implementations
- Business rules don't depend on UI, database, or external services

**Domain-Driven Design (DDD):**
- Bounded contexts: protocol core, transports, configuration — each with its
  own types and no reverse dependencies
- Order management and market data are application concerns, outside the
  engine (`docs/design/boundaries.md`)

**Resilience Patterns:**
- Circuit breakers for external dependencies
- Retry with exponential backoff
- Bulkhead isolation
- Timeout management
- Graceful degradation

### High-Level Design

```
┌──────────────────────────────────────────────────────────────┐
│                          Application                         │
│   handlers, venues, order books, REST, dashboards (not here) │
└───────────────────────────────┬──────────────────────────────┘
                                │ on_message(session, msg)
┌───────────────────────────────▼──────────────────────────────┐
│                        FIXServer                             │
│  admission · duplicate logon · registry · on_message hook    │
└───────────────────────────────┬──────────────────────────────┘
                                │ one per connection
┌───────────────────────────────▼──────────────────────────────┐
│                    FIXSessionRunner                          │
│  reader / writer / heartbeat / callback tasks · reconnect    │
└───────────────┬───────────────────────────────┬──────────────┘
                │                               │
┌───────────────▼──────────────┐  ┌─────────────▼──────────────┐
│         FIXSession           │  │        Transport           │
│  pure protocol state machine │  │ TCP · WebSocket · memory   │
│  logon, sequence, heartbeat, │  │ connect/send/receive/close │
│  resend, reject, logout      │  │ security posture           │
└───────────────┬──────────────┘  └────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────┐
│              SequenceStore · Outbox (pluggable)              │
│        in-memory by default; file-backed when configured     │
└──────────────────────────────────────────────────────────────┘
```

### System Architecture

The engine is a single process. There is no message bus, database, or cache.

```
Counterparty ◄──── TCP/TLS ────► FIXwire acceptor ──► FIXServer
Counterparty ◄─── WebSocket ───►                    └─► sessions
Operator     ◄── health probe ─►
```

### Component Responsibilities

#### 1. FIX Core Engine (`fixwire/core/`)

**Purpose**: protocol parsing, message construction, and the session state
machine. No I/O, no tasks, no waits.

**Key Classes**:
- `FIXMessage`: tag-value container with serialization and repeating groups
- `FIXParser`: deserialize a FIX byte stream into `FIXMessage` objects
- `FIXSession`: pure state machine — logon, sequence, heartbeat decisions,
  resend, reject, logout
- `FIXGroup` / `GROUP_DEFS`: repeating-group instances and their definitions
- `SequenceStore` / `Outbox`: persistence interfaces the session writes through
- `FIXMessageFactory`: session-level message constructors

**Message flow**:
```
Outbound: application → FIXSession.send → FIXMessage.serialize → Transport
Inbound:  Transport → FIXParser → FIXSession.receive → callbacks
```

#### 2. Transport Layer (`fixwire/transport/`)

**Purpose**: move opaque FIX bytes over the wire. Framing, heartbeats, and
reconnection live in `FIXSession` / `FIXSessionRunner`, not here.

**Key Classes**:
- `Transport`: the protocol every implementation honours (`connect`, `send`,
  `receive`, `close`, `is_connected`, `security`)
- `TcpTransport` / `TcpServer`: counterparty-facing FIX over TCP, with
  optional TLS via `TLSConfig`
- `WebSocketTransport` / `WebSocketTransportAdapter` / `WebSocketServer`: FIX
  over WebSocket, plain or TLS
- `InMemoryTransport`: in-process transport for tests
- `TransportSecurity`: how the bytes are protected, trusted by admission policy

**Protocol**:
- Transports move opaque bytes; the session's `FIXParser` frames on SOH and
  `BodyLength` and buffers partial reads
- Reconnection with jittered backoff is a runner concern, not a transport one

#### 3. Application layer (not in this repository)

Order management, execution tracking, and market data handling are
**applications built on the engine**. The `FIXServer.on_message` hook receives
`(session, message)` so an application can route and reply; `examples/` has a
minimal venue and driver. The engine deliberately ships no `FIXClient`,
`OrderManager`, or `MarketDataHandler`.

#### 4. Matching venue (not in this repository)

Matching engines, order books, and execution generation are application
concerns. `examples/toy_venue.py` is a quote-only demo, not a matching engine.

#### 5. Persistence (`fixwire/persistence/`)

**Purpose**: durable FIX session state, not application records.

**Key Classes**:
- `FileSequenceStore`: per-session sequence numbers as atomic JSON files
- `FileOutbox`: per-session append-only journal of sent messages for resend
- `SequenceStore` / `Outbox` protocols in `core/` define the seam; the default
  implementations are in memory, and `[storage]` selects the file-backed ones

There is no SQL schema. Orders, executions, and an audit trail are
application-level; the engine's audit trail is its structured log
(`docs/AUDIT_LOGGING.md`).

## FIX Protocol Version

### Selected: FIX 4.4

**Why FIX 4.4:**
1. **Industry Standard**: 80%+ of trading systems use 4.4
2. **Battle-Tested**: Production-ready since 2003
3. **Simpler Architecture**: Integrated session layer (no FIXT 1.1 complexity)
4. **Well-Documented**: Tons of examples, community support
5. **Immediate Value**: Works with most existing systems

**Future Path:**
- Phase 2: Add FIX 5.0 support (when needed)
- Can run both 4.4 and 5.0 side-by-side

### Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    FIX 4.4 Architecture                  │
├─────────────────────────────────────────────────────────┤
│                                                          │
│  ┌─────────────────────────────────────────────────────┐│
│  │              FIX 4.4 Protocol Layer                 ││
│  │  ┌─────────────────────────────────────────────────┐││
│  │  │           Session Management                   │││
│  │  │  Logon, Heartbeat, Sequence, Resend            │││
│  │  └─────────────────────────────────────────────────┘││
│  │  ┌─────────────────────────────────────────────────┐││
│  │  │           Application Layer                    │││
│  │  │  Orders, Executions, Market Data               │││
│  │  └─────────────────────────────────────────────────┘││
│  └─────────────────────────────────────────────────────┘│
│                          ▼                               │
│  ┌─────────────────────────────────────────────────────┐│
│  │              Transport Layer (WebSocket)            ││
│  └─────────────────────────────────────────────────────┘│
│                                                          │
└─────────────────────────────────────────────────────────┘
```

### Key Features

**FIX 4.4 Session Layer:**
- Session management (logon/logout)
- Heartbeat negotiation and monitoring
- Sequence number management
- Message resend logic
- Gap fill handling

**FIX 4.4 Application Layer:**
- Order management (new, cancel, replace, status)
- Execution reports
- Market data (snapshot + incremental)
- Trade capture
- Position management
- Allocation messages

### Supported Message Types

**Session Messages:**
- Logon (A) - Establish session
- Logout (5) - Terminate session
- Heartbeat (0) - Keep-alive
- TestRequest (1) - Verify connection
- ResendRequest (2) - Request message replay
- SequenceReset (4) - Reset sequence numbers
- Reject (3) - Message rejection

**Application Messages:**
- **Orders**: NewOrderSingle (D), OrderCancelRequest (F), OrderCancelReplaceRequest (G)
- **Execution**: ExecutionReport (8), OrderCancelReject (9)
- **Trade Capture**: TradeCaptureReportRequest (AD), TradeCaptureReport (AE)
- **Market Data**: MarketDataRequest (V), MarketDataSnapshotFullRefresh (W), MarketDataIncrementalRefresh (X)
- **Position**: RequestForPositions (AN), PositionReport (AP)
- **Allocation**: AllocationInstruction (J), AllocationReport (P)

### Implementation Strategy

1. **Phase 1**: Core engine (parser, serializer, session)
2. **Phase 2**: Transport layer (WebSocket)
3. **Phase 3**: Client & Market components
4. **Phase 4**: Persistence & API
5. **Phase 5**: Production features
6. **Future**: Add FIX 5.0 support

---

## Technology Stack

### Development Environment

**mise (formerly rtx)** for tool version management:
```bash
# Install mise
curl https://mise.run | sh

# Activate mise
eval "$(mise activate bash)"

# Install Python and other tools
mise install

# This reads .mise.toml in the project root
```

**`.mise.toml`** (project root):
```toml
[tools]
python = "3.11"

[env]
_.path = [".venv/bin"]
VIRTUAL_ENV = ".venv"

[tasks]
test = "uv run pytest tests/ -v"
lint = "uv run ruff check src/ tests/ examples/"
typecheck = "uv run mypy src/"
```

**uv** for Python package management:
```bash
# Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# Create virtual environment and install the project
uv venv
uv pip install -e ".[dev]"

# Or resolve and sync the environment
uv sync

# Add dependencies
uv add <package>
uv add --dev <package>
```

### Project Structure

```
fixwire/
├── pyproject.toml
├── Dockerfile
├── .mise.toml
├── src/fixwire/
│   ├── __init__.py · __main__.py
│   ├── cli.py            # check · serve · healthcheck
│   ├── config.py         # TOML + environment, validated
│   ├── health.py         # /health/live and /health/ready
│   ├── logging.py        # structlog + stdlib unification
│   ├── runner.py         # one session over one transport
│   ├── server.py         # FIXServer: admission, registry, hook
│   ├── shutdown.py       # graceful stop
│   ├── core/
│   │   ├── constants.py · factory.py · groups.py · message.py
│   │   ├── outbox.py · parser.py · redaction.py · sequence.py
│   │   ├── session.py · tags.py · time.py
│   ├── persistence/
│   │   ├── _paths.py · file_outbox.py · file_sequence.py
│   └── transport/
│       ├── memory.py · security.py · tcp.py · tls.py · websocket.py
├── tests/
│   ├── unit/             # core · persistence · transport · config · cli
│   ├── integration/      # TCP, WebSocket, TLS, demo venue
│   └── load/             # placeholder
├── examples/             # acceptor · initiator · toy_venue · driver
├── docker/               # fixwire.toml · README.md
├── docs/                 # configuration, operations, audit, conformance
└── .github/workflows/ci.yml
```

### Core Dependencies

Runtime dependencies are deliberately small; `pyproject.toml` is the source
of truth.

```toml
dependencies = [
    "pydantic>=2.5.0",
    "structlog>=23.2.0",
    "websockets>=13.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=7.4.0",
    "pytest-asyncio>=0.23.0",
    "pytest-cov>=4.1.0",
    "pytest-xdist>=3.5.0",
    "ruff>=0.1.0",
    "mypy>=1.7.0",
]
```

### Infrastructure

- **uv**: Python package manager and runner
- **mise**: tool version manager (pins Python 3.11)
- **Python 3.11+**: async/await
- **websockets**: FIX over WebSocket
- **pydantic**: operator configuration validation
- **structlog**: structured audit logging
- **Docker**: distroless image (see `docker/README.md`)

No database, cache, message bus, or web framework is required.

## Message Protocol

### FIX Message Format

```
8=FIX.4.2|9=176|35=D|49=CLIENT01|56=MARKET01|34=2|52=20231220-14:30:00.000|11=ORD001|21=1|55=AAPL|54=1|38=100|40=2|44=150.50|59=0|10=128|
```

### Tag Definitions

| Tag | Name | Description |
|-----|------|-------------|
| 8 | BeginString | FIX version (FIX.4.2) |
| 9 | BodyLength | Message body length |
| 35 | MsgType | Message type |
| 49 | SenderCompID | Sender identifier |
| 56 | TargetCompID | Target identifier |
| 34 | MsgSeqNum | Sequence number |
| 52 | SendingTime | Timestamp |
| 10 | CheckSum | Message checksum |

### Supported Message Types

#### Client → Market

| MsgType | Name | Description |
|---------|------|-------------|
| `A` | Logon | Establish session |
| `D` | NewOrderSingle | Submit new order |
| `F` | OrderCancelRequest | Cancel existing order |
| `G` | OrderCancelReplaceRequest | Modify existing order |
| `0` | Heartbeat | Keep-alive |
| `1` | TestRequest | Verify connection |
| `5` | Logout | Terminate session |

#### Market → Client

| MsgType | Name | Description |
|---------|------|-------------|
| `A` | Logon | Acknowledge session |
| `8` | ExecutionReport | Order status update |
| `W` | MarketDataSnapshot | Market data |
| `0` | Heartbeat | Keep-alive |
| `1` | TestRequest | Verify connection |
| `5` | Logout | Terminate session |

## Session Management

### Connection Flow

```
Client                              Market
  │                                    │
  │──── TCP connect (or WS) ──────────►│
  │                                    │
  │──── Logon (A) ────────────────────►│
  │                                    │
  │◄─── Logon Ack (A) ────────────────│
  │                                    │
  │══════ Session Established ════════│
  │                                    │
  │──── Heartbeat (0) ────────────────►│
  │                                    │
  │◄─── Heartbeat (0) ────────────────│
  │                                    │
  │──── Order (D) ────────────────────►│
  │                                    │
  │◄─── Execution Report (8) ─────────│
  │                                    │
  │──── Logout (5) ───────────────────►│
  │                                    │
  │◄─── Logout Ack (5) ───────────────│
  │                                    │
  │──── WebSocket Close ──────────────►│
  │                                    │
```

### Heartbeat Management

- **Default Interval**: 30 seconds
- **Timeout Detection**: 2x heartbeat interval (60 seconds)
- **Action on Timeout**: Disconnect and attempt reconnect

### Sequence Number Management

- **Initial Sequence**: 1
- **Increment**: +1 per message
- **Gap Detection**: Request ResendRequest (2) on gap
- **Recovery**: Replay missed messages

## Deployment

FIXwire is one process: an acceptor that owns a set of FIX sessions. It has
no database or cache dependency; durable sequence numbers and the resend
outbox are files when `[storage]` is configured.

### Container

```sh
docker build -t fixwire .
docker run --rm -p 9876:9876 \
  -v "$PWD/docker/fixwire.toml:/etc/fixwire/fixwire.toml:ro" fixwire
```

See `docker/README.md` for the healthcheck, the non-root user, and storage
ownership.

### Configuration

One TOML file, validated at startup. `fixwire check` prints exactly what
`serve` will use. Environment overrides use `FIXWIRE_` and `__` between
levels. Full reference: `docs/CONFIGURATION.md`. Operational guidance:
`docs/OPERATIONS.md`.

## HTTP surface

There is no REST management API. The only HTTP listener is the health probe:

```
GET /health/live   200 {"status": "ok"}
GET /health/ready  200/503 {"status": ..., "listener": ..., "sessions": ...}
```

Management APIs, order entry over HTTP, and dashboards are application-level.

## Observability

### Logging

Structured events via `structlog`, with a documented taxonomy in
`docs/AUDIT_LOGGING.md`. `configure_logging()` renders JSON or console and,
when configured, writes to a rotating file; third-party stdlib logs share the
same destination and format.

```python
import structlog

logger = structlog.get_logger()
logger.info("session.logon_success", sender="BANK01", target="VENUE")
```

Levels: `DEBUG` per-message traces, `INFO` lifecycle, `WARNING`
recoverable/refused, `ERROR` session-ending or server-wide. There is no
`CRITICAL`.

### Metrics

Not implemented. Prometheus and OpenTelemetry are beyond V1.0. The readiness
probe reports the listener state and active session count.

### Health checks

```
GET /health/live    - process is running
GET /health/ready   - the acceptor is listening; reports listener and sessions
```

Readiness follows the listener, not a database or cache, because the engine
has neither. Probes are loopback by default; see `docs/CONFIGURATION.md`.

---

## Delivery status

The engine is delivered in milestones, tracked with tests in `MILESTONES.md`:
M0 foundations, M1 runner/transport split, M2 protocol hardening, M3
resilience, M4 security, M5 resend, M6 FIX 4.4 conformance, M7 release
packaging. Each milestone is tagged in Git.

Phases that describe a client, matching venue, REST API, or SQL persistence
are **application-level** and are not part of the library. A minimal
application — a quote venue and a driver — lives in `examples/` to show how
`FIXServer.on_message` is used.

## Core Patterns

### 1. Retry with Backoff

```python
import asyncio
import random

async def reconnect_with_backoff(
    connect_func,
    max_retries: int = 10,
    base_delay: float = 1.0,
    max_delay: float = 60.0
):
    """Reconnect with exponential backoff and jitter."""
    for attempt in range(max_retries):
        try:
            return await connect_func()
        except ConnectionError:
            delay = min(base_delay * (2 ** attempt), max_delay)
            jitter = random.uniform(0, delay * 0.1)
            total_delay = delay + jitter
            
            logger.warning(
                "reconnect.attempt",
                attempt=attempt + 1,
                delay=total_delay
            )
            await asyncio.sleep(total_delay)
    
    raise ConnectionError("Max reconnection attempts exceeded")
```

### 2. Graceful Shutdown

```python
import signal
import asyncio

async def graceful_shutdown(signals: set[int], loop):
    """Handle graceful shutdown signals."""
    logger.info("shutdown.initiated")
    
    # 1. Stop accepting new connections
    await server.stop_accepting()
    
    # 2. Wait for in-flight requests (with timeout)
    await asyncio.wait_for(
        wait_for_inflight_requests(),
        timeout=30.0
    )
    
    # 3. Close all connections gracefully
    await connection_manager.close_all()
    
    # 4. Close database connections
    await engine.dispose()
    
    logger.info("shutdown.complete")
    loop.stop()
```

### 3. Rate Limiting (application-level, not implemented)

The engine does not rate-limit traffic; an application can in its handler.

```python
from datetime import datetime

class RateLimiter:
    """Token bucket rate limiter."""
    
    def __init__(self, rate: float, burst: int):
        self.rate = rate  # Messages per second
        self.burst = burst  # Max burst size
        self.tokens = burst
        self.last_update = datetime.utcnow()
    
    async def acquire(self) -> bool:
        """Acquire a token, returns False if rate limited."""
        now = datetime.utcnow()
        time_passed = (now - self.last_update).total_seconds()
        self.tokens = min(
            self.burst,
            self.tokens + time_passed * self.rate
        )
        self.last_update = now
        
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False
```

### 4. Health Checks

Implemented by `fixwire.health.HealthServer`: two routes, hand-written HTTP,
no framework. `live` never consults session state; `ready` follows the
listener. See `docs/CONFIGURATION.md` and `docs/OPERATIONS.md`.

### 5. Configuration Management

One TOML file plus `FIXWIRE_*` environment overrides, merged and validated
once at startup by `fixwire.config.load_config`. `fixwire check` prints the
resolved result. See `docs/CONFIGURATION.md`.

## Error Handling

### Error Categories

| Category | Examples | Action |
|----------|----------|--------|
| **Connection** | WebSocket disconnect, timeout | Reconnect with backoff |
| **Protocol** | Invalid message, sequence gap | Log error, send Reject |
| **Business** | Invalid order, insufficient funds | Send ExecutionReport (Rejected) |
| **System** | Listener cannot bind, storage write fails | Fail fast at startup; alert |

### Connection Errors

- **WebSocket Disconnect**: Auto-reconnect with exponential backoff
- **Timeout**: Send TestRequest, disconnect on failure
- **Invalid Message**: Log error, send Reject (3) message

### Session Errors

- **Sequence Gap**: Send ResendRequest (2)
- **Invalid SenderCompID**: Send Reject and disconnect
- **Heartbeat Timeout**: Send Heartbeat, disconnect on no response

### Business Errors

- **Invalid Order**: Send ExecutionReport with ExecType=8 (Rejected)
- **Insufficient Funds**: Send ExecutionReport with ExecType=8
- **Symbol Not Found**: Send ExecutionReport with ExecType=8

### System Errors

- **Listener cannot bind**: startup fails with a clear error; fix the address
- **Storage write fails**: the session refuses to send (write-ahead) and the
  store error surfaces; the peer never sees a number we cannot replay
- **Disk full**: the same write-ahead failure, plus an operator alert

### Error Response Format

```python
class ErrorResponse(BaseModel):
    """Standardized error response."""
    error_code: str
    error_type: str
    message: str
    details: dict[str, Any] | None = None
    timestamp: datetime
    correlation_id: str
    
    # Example:
    # {
    #     "error_code": "ORDER_REJECTED",
    #     "error_type": "business",
    #     "message": "Insufficient funds",
    #     "details": {"required": 1000, "available": 500},
    #     "timestamp": "2024-01-15T10:30:00Z",
    #     "correlation_id": "550e8400-e29b-41d4-a716-446655440000"
    # }
```

## Transport Layer Design

### Protocol (structural subtyping)

`Transport` is a `Protocol`; implementations do not inherit from it.

```python
class Transport(Protocol):
    async def connect(self) -> None: ...
    async def send(self, data: bytes) -> None: ...
    async def receive(self) -> bytes: ...
    async def close(self) -> None: ...
    @property
    def is_connected(self) -> bool: ...
    @property
    def security(self) -> TransportSecurity: ...
```

`receive()` raises on EOF; it never returns `b""`, so "peer closed" is not
confused with "nothing to read".

**Implementations:** `TcpTransport`/`TcpServer`, `WebSocketTransport`/
`WebSocketServer`/`WebSocketTransportAdapter`, `InMemoryTransport`.

**Usage:** the runner owns the transport; the session never sees it.

```python
session = FIXSession(SessionConfig(sender_comp_id="CLIENT",
                                   target_comp_id="VENUE"))
runner = FIXSessionRunner(session, TcpTransport("127.0.0.1", 9876))
await runner.connect()
```

---

## Testing Methodology

### Philosophy: TDD First

We follow **Test-Driven Development (TDD)** to fail early and design better APIs:

1. **Red** — Write a failing test that defines desired behavior
2. **Green** — Write minimal code to pass the test
3. **Refactor** — Improve code while keeping tests green

**Why TDD?**
- **Fail early** — Catch design issues before implementation grows
- **Better APIs** — Tests drive clean, testable interfaces
- **Regression safety** — Every bug gets a test before the fix
- **Documentation** — Tests show how code should be used

**When to write tests:**
- **Before code** — For new features (TDD cycle)
- **During bugs** — Write failing test first, then fix
- **After code** — Only for existing untested code (legacy)

**Test organization:**
- Unit tests: Test components in isolation
- Integration tests: Test component interactions
- Load tests: Test performance under stress
- Chaos tests: Test resilience to failures

**Test structure (AAA Pattern):**
```python
def test_example(self):
    """Description of what is being tested."""
    # Arrange - Set up test fixtures
    msg = FIXMessage()
    
    # Act - Perform the action
    msg[35] = "D"
    
    # Assert - Verify the result
    assert msg[35] == "D"
```

Each test follows:
1. **Arrange** — Set up fixtures, mocks, and test data
2. **Act** — Execute the code being tested
3. **Assert** — Verify the expected outcome

---

## Testing Strategy

> The real suite lives in `tests/`; run it with `uv run pytest tests -q`.

### Structure

```
tests/
├── unit/
│   ├── core/            # message, parser, session, groups, sequence, resend
│   ├── persistence/     # file sequence store, file outbox
│   ├── transport/       # memory, websocket config, TLS config
│   ├── test_config.py   # TOML, environment, validation
│   ├── test_cli.py      # check/serve/healthcheck wiring
│   ├── test_runner.py   # tasks, teardown, reconnect, backpressure
│   ├── test_server.py   # admission, registry, on_message
│   ├── test_health.py   # probes
│   ├── test_logging_config.py
│   └── test_logging_taxonomy.py
├── integration/         # TCP, WebSocket, TLS round-trips, demo venue
└── load/                # placeholder
```

### Conventions

- TDD: a failing test first for new behavior and bug fixes.
- AAA comments (`# Arrange`, `# Act`, `# Assert`) where the setup is not
  self-evident.
- Guards are mutation-tested: remove the check and the test must fail.
- `tests/unit/test_logging_taxonomy.py` parses the source and fails on an
  unknown event namespace, level, or a dynamically built event name.
- `tests/unit/test_conformance_matrix.py` keeps `docs/FIX44_CONFORMANCE.md`
  in step with the implementation.

### Running

```sh
uv run pytest tests -q                 # all
uv run pytest tests/unit -q            # unit only
uv run pytest tests/integration -q     # sockets, TLS
uv run pytest tests --cov=fixwire      # coverage
```

Load tests are a placeholder; there is no benchmark suite yet.

## Security

### Input Validation

```python
from pydantic import BaseModel, validator

class NewOrderRequest(BaseModel):
    symbol: str
    side: str
    quantity: float
    price: float
    
    @validator('side')
    def validate_side(cls, v):
        if v not in ('1', '2'):
            raise ValueError('Side must be 1 (Buy) or 2 (Sell)')
        return v
    
    @validator('quantity')
    def validate_quantity(cls, v):
        if v <= 0:
            raise ValueError('Quantity must be positive')
        return v
    
    @validator('price')
    def validate_price(cls, v):
        if v <= 0:
            raise ValueError('Price must be positive')
        return v
```

### Rate Limiting

```python
from datetime import datetime

class RateLimiter:
    """Token bucket rate limiter."""
    
    def __init__(self, rate: float, burst: int):
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.last_update = datetime.utcnow()
    
    async def acquire(self) -> bool:
        now = datetime.utcnow()
        time_passed = (now - self.last_update).total_seconds()
        self.tokens = min(
            self.burst,
            self.tokens + time_passed * self.rate
        )
        self.last_update = now
        
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False
```

### Audit Logging

```python
import structlog

logger = structlog.get_logger()

def log_order_event(
    user_id: str,
    order_id: str,
    event_type: str,
    details: dict
):
    """Log order events for audit trail."""
    logger.info(
        "audit.order",
        user_id=user_id,
        order_id=order_id,
        event_type=event_type,
        details=details,
        timestamp=datetime.utcnow()
    )
```

### Security Best Practices

1. **Never log sensitive data**: Passwords, API keys, tokens
2. **Use parameterized queries**: Prevent SQL injection (SQLAlchemy handles this)
3. **Validate all inputs**: Pydantic validation on all endpoints
4. **Rate limiting**: Prevent brute force attacks
5. **HTTPS/WSS in production**: Always use TLS
6. **Secret management**: Use environment variables, never hardcode
7. **Dependency scanning**: Regular security audits

## Production-Grade Checklist

### ✅ Architecture

- [x] Protocol core independent of frameworks
- [x] Transport behind a structural protocol
- [x] Configuration validated at startup

### ✅ Resilience

- [x] Reconnect with jittered backoff
- [x] Timeout management for logon and logout
- [x] Graceful shutdown (sessions log out, listener closes)
- [x] Sequence persistence and resend replay
- [x] Bounded send and callback queues

### ✅ Performance

- [x] Async I/O (asyncio)
- [ ] Rate limiting (application-level, not in the engine)

### ✅ Observability

- [x] Structured logging with an enforced taxonomy
- [x] Liveness and readiness probes
- [ ] Request correlation IDs (not implemented)

### ✅ Security

- [x] TLS and mTLS with verification on by default
- [x] Plaintext admission control
- [x] Credential redaction in diagnostics
- [x] Audit event taxonomy

### ✅ Testing

- [x] Unit and integration tests
- [x] FIX 4.4 conformance matrix
- [x] Mutation-checked guards
- [x] CI on Python 3.11, 3.12, and 3.13
- [ ] Load tests (placeholder directory only)

### ✅ Deployment

- [x] Distroless container with a CLI healthcheck
- [x] Configuration management (TOML + environment)
- [ ] Signed releases (keys and process, not code)

## Performance Targets

| Metric | Target | Notes |
|--------|--------|-------|
| **Concurrent Connections** | 100+ | Per service instance |
| **Message Throughput** | 1,000+ msg/sec | Order processing |
| **Latency (P99)** | < 100ms | Order submission |
| **Startup Time** | < 5 seconds | Cold start |
| **Memory Usage** | < 512MB | Per instance |

## Monitoring

### Health check endpoints

```
GET /health/live    - Is the process alive?
GET /health/ready   - Is the acceptor listening? (listener, sessions)
```

### Not implemented

Metrics, latency histograms, and alerting are not part of the engine. Ship
the JSON log stream to a collector and alert on the documented events in
`docs/AUDIT_LOGGING.md`.

## Quick Start

### Install

```sh
git clone https://github.com/MatiasAgelvis/Fixwire.git
cd Fixwire
uv venv
uv pip install -e ".[dev]"
```

### Configure

```toml
# fixwire.toml
[transport]
kind = "tcp"
host = "0.0.0.0"
port = 9876

[session]
sender_comp_id = "VENUE"
target_comp_id = "CLIENT"

[server]
require_tls = false  # demo only
```

### Run

```sh
uv run fixwire check --config fixwire.toml
uv run fixwire serve --config fixwire.toml
```

### Try the examples

```sh
python examples/toy_venue.py --port 9876
python examples/driver.py --port 9876 --symbol EURUSD --seconds 10
```

### Container

```sh
docker build -t fixwire .
docker run --rm -p 9876:9876 \
  -v "$PWD/docker/fixwire.toml:/etc/fixwire/fixwire.toml:ro" fixwire
```

## License

Apache License 2.0 - See LICENSE file for details
