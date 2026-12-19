# FIXwire

FIX 4.4 protocol engine for Python: sessions, transports, and the wire — not
a venue.

FIXwire is the session and gateway layer. It speaks FIX 4.4 over TCP or
WebSocket, runs logon/heartbeat/sequence/resend, persists sequence state, and
hands application messages to your code. Order books, matching, and market
data belong to the application; `examples/` shows the seam.

## What it does

- FIX 4.4 session layer: Logon, Logout, Heartbeat/TestRequest, ResendRequest,
  SequenceReset, Reject
- Inbound sequence verification, gap detection, and real resend replay from an
  outbox
- Transports: TCP, TCP/TLS, WebSocket, WSS, and an in-memory transport for
  tests; the session never knows which
- TLS and mTLS with verification on by default; plaintext admission is explicit
- Repeating groups (market data, parties, logon message types, …)
- Pluggable `SequenceStore` and `Outbox`: in-memory by default, file-backed
  when `[storage]` is configured
- Operator CLI: `fixwire check`, `fixwire serve`, `fixwire healthcheck`
- TOML + `FIXWIRE_*` configuration, validated at startup
- Structured logging with an enforced audit taxonomy, JSON or console, with an
  optional rotating file
- Distroless container with a built-in healthcheck

## Install

From PyPI:

```sh
pip install fixwire
```

Release candidates are pre-releases:

```sh
pip install --pre fixwire
```

From a checkout:

```sh
git clone https://github.com/MatiasAgelvis/Fixwire.git
cd Fixwire
uv venv
uv pip install -e ".[dev]"
```

Requires Python 3.11+. For the container, TLS, and durable state, see
[docs/INSTALL.md](docs/INSTALL.md).

## Quick start

`fixwire.toml`:

```toml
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

```sh
uv run fixwire check --config fixwire.toml   # validate and print the resolved config
uv run fixwire serve --config fixwire.toml   # run the acceptor
```

Probes:

```sh
curl http://127.0.0.1:8080/health/ready
uv run fixwire healthcheck --config fixwire.toml   # exit 0/1, for containers
```

## Using the engine

The engine gives you a `FIXServer`; your application gives it a handler.

```python
from fixwire.core.session import SessionConfig
from fixwire.server import FIXServer, ServerConfig
from fixwire.transport import TcpServer

async def handle(session, message):
    if message.msg_type == "V":       # MarketDataRequest
        ...                           # build a reply, await session.send(reply)

server = FIXServer(
    lambda: SessionConfig(sender_comp_id="VENUE", target_comp_id="CLIENT"),
    ServerConfig(require_tls=False),
    on_message=handle,
)
listener = TcpServer(host="0.0.0.0", port=9876)
listener.on_connection(server.serve_connection)
await listener.start()
```

A complete, runnable example — a toy quote venue and a driver — is in
`examples/`:

```sh
python examples/toy_venue.py --port 9876
python examples/driver.py --port 9876 --symbol EURUSD --seconds 10
```

## Architecture

```
FIXServer          owns sessions, admission, on_message
FIXSessionRunner   one session over one transport: tasks, time, teardown
FIXSession         pure protocol state machine (no I/O, no tasks)
Transport          connect/send/receive/close/is_connected/security
SequenceStore      sequence numbers across restarts
Outbox             sent messages for real resend
```

The boundary rule is in `docs/design/boundaries.md`: a module that needs a
domain noun (price, order book, instrument) is not core.

## Configuration

One TOML file, environment overrides, validated once at startup. See
[docs/CONFIGURATION.md](docs/CONFIGURATION.md). For deployment, logging,
storage, and probes, see [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Container

A distroless image with a `HEALTHCHECK`:

```sh
docker build -t fixwire .
docker run --rm -p 9876:9876 \
  -v "$PWD/docker/fixwire.toml:/etc/fixwire/fixwire.toml:ro" fixwire
```

See [docker/README.md](docker/README.md).

## Development

```sh
mise install
uv venv
uv pip install -e ".[dev]"
mise run test
mise run lint
mise run typecheck
```

To check interoperability against a third-party engine, run
`./interop/run.sh` (plaintext) or `./interop/run.sh tls`; it builds a small
QuickFIX/J initiator and asserts Logon → Heartbeat → Logout on both sides.
See [interop/README.md](interop/README.md).

The suite runs on Python 3.11, 3.12, and 3.13; CI also builds the wheel and
the container. See [MILESTONES.md](MILESTONES.md) for delivery status and
[docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) for known limitations.

## Documentation

Full documentation — the architecture Concepts and the generated API
reference, alongside the guides below — is published at
<https://matiasagelvis.github.io/Fixwire/>.

- [Install](docs/INSTALL.md)
- [Configuration](docs/CONFIGURATION.md)
- [Operations](docs/OPERATIONS.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Audit logging](docs/AUDIT_LOGGING.md)
- [Versioning](docs/VERSIONING.md)
- [FIX 4.4 conformance](docs/FIX44_CONFORMANCE.md)
- [Known issues](docs/KNOWN_ISSUES.md)
- [Release checklist](docs/RELEASE_CHECKLIST.md)
- [Interop harness](interop/README.md)
- [Boundaries](docs/design/boundaries.md)

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
