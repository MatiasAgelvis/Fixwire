# Operations

Running FIXwire in production: configuration, probes, logging, durable state,
TLS, shutdown, and the failure modes an operator should recognise.

Configuration reference: [CONFIGURATION.md](CONFIGURATION.md). Event taxonomy:
[AUDIT_LOGGING.md](AUDIT_LOGGING.md). Installation: [INSTALL.md](INSTALL.md).
Failure diagnosis: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Process model

One `fixwire serve` process is one acceptor. It owns a set of FIX sessions,
one `FIXSessionRunner` per accepted connection, and a health listener. There
is no database, cache, or message bus.

```
operator ── SIGTERM ──► fixwire serve
counterparty ── TCP/TLS or WebSocket ──► FIXServer ──► sessions
orchestrator ── /health/ready ──► health listener
```

`[server] max_sessions` caps concurrent sessions; over the cap, the transport
is closed and `server.max_sessions_reached` is logged.

## Validate before you serve

```sh
fixwire check --config /etc/fixwire/fixwire.toml
```

`check` validates the file, builds the TLS context, and prints the resolved
configuration as JSON, including the listener and security posture. Exit
codes:

| Code | Meaning |
|---|---|
| `0` | Configuration is usable |
| `2` | Configuration error; the message names the offending key |
| `1` | Runtime failure or an unhealthy probe (`healthcheck`) |

Run `check` in CI or an init container. A bad certificate or a contradictory
setting fails here, not at the first handshake.

## Health and readiness

```
GET /health/live   200  {"status": "ok"}
GET /health/ready  200  {"status": "ready", "listener": "tcp://0.0.0.0:9876",
                         "listener_running": true, "sessions": 3}
                   503  {"status": "not_ready", ...}
```

- `live` answers while the process runs and never consults session state.
- `ready` follows the acceptor listener: `503` when it is not running.
  During shutdown the health listener closes first, so a probe can get
  connection refused instead of `503`. Orchestrators treat both as not-ready.

`fixwire healthcheck` probes `/health/ready` and exits `0` or `1`; it is for
images without `curl`. The address comes from `[health]`; `--url` overrides
it and `--timeout` (default 2s) bounds the wait. A listen address of
`0.0.0.0` is translated to `127.0.0.1`, because a listen address is not a
destination. If `[health] enabled = false`, the probe exits `1`.

## Logging

`[log]` controls level, renderer, and destination:

```toml
[log]
level = "INFO"
json_output = true
file = "/var/log/fixwire/fixwire.log"
max_bytes = 104857600   # 100 MiB, then rotate
backup_count = 5
```

- Structlog events and third-party stdlib records share one handler and one
  format. There is no separate stderr stream to collect.
- Colours are emitted only when the destination is a terminal; files never
  contain ANSI escapes.
- `json_output = true` gives one JSON object per line with ISO-8601 UTC
  timestamps, which is what a collector wants.
- `max_bytes` with no `file` is a configuration error: stdout cannot rotate.

**Retention is the operator's decision.** Ship the stream to an append-only
collector. `[log] file` is an egress path for a shipping agent, not the audit
record: a full disk or a lost host loses it. See [AUDIT_LOGGING.md](AUDIT_LOGGING.md)
for the event catalogue and what must never be logged.

## Durable state

By default sequence numbers and the resend outbox are in memory, so a restart
begins at sequence 1. Configure `[storage]` to survive restarts:

```toml
[storage]
sequence_dir = "/var/lib/fixwire/sequences"
outbox_dir = "/var/lib/fixwire/outbox"
outbox_max_messages = 10000
fsync = false
```

- **One process per directory.** Both stores are keyed by session identity
  and assume a single writer. Two processes sharing a directory would drift.
- **`fsync = true`** flushes each write to disk. Without it a process crash is
  survived (atomic rename), but a power loss may lose the last advance.
- **Outbox bound.** `outbox_max_messages` caps retained messages per session;
  older records are compacted away. A resend for a pruned record is answered
  with a SequenceReset-GapFill.
- **Ownership.** The container runs as uid 65532 (`nonroot`); mount storage
  directories writable by that user.

Back up these directories with the rest of the host. Losing them means the
peer sees a sequence gap on the next logon.

## TLS

```toml
[transport.tls]
ca_file = "/etc/fixwire/ca.pem"
cert_file = "/etc/fixwire/bank01.pem"
key_file = "/etc/fixwire/bank01.key"
require_client_cert = true
```

Verification is **not** configurable. A FIX session carries orders; an
unverified peer is an unauthenticated peer. `[server] require_tls` defaults to
true and refuses plaintext connections; set it to `false` only for a local
demo, and `check` rejects `require_tls = true` with no `[transport.tls]`.

## Shutdown

`SIGINT` or `SIGTERM` starts a graceful stop:

1. the health listener stops, so orchestrators stop routing;
2. sessions log out, bounded by `[session] logout_timeout`, while the
   listener still holds their transports;
3. the acceptor stops accepting and the listener closes;
4. the process exits `0`.

The probe listener closes first, so a probe during shutdown gets connection
refused rather than `503`. Both mean not-ready.

Sessions go before the listener on purpose. Stopping the listener first
cancels the connection handlers, so a session would never get to send its
Logout. Shutdown is still best-effort: a peer that never answers the Logout
is forced to `DISCONNECTED` after the timeout. Keep `logout_timeout`
comfortably below the orchestrator's kill grace period.

## Backpressure and capacity

| Knob | Default | Behaviour on overflow |
|---|---|---|
| `[session] send_queue_size` | `10000` | `SessionQueueFullError`; no sequence number consumed |
| `[session] callback_queue_size` | `10000` | Fatal: the application is not draining callbacks |
| `[storage] outbox_max_messages` | `10000` | Oldest records compacted away |
| `[server] max_sessions` | `100` | Connection closed |

`null` means unbounded and must be written deliberately; `0` is rejected
because `asyncio.Queue(maxsize=0)` is infinite.

## Container

The image is distroless and runs as non-root. See
[docker/README.md](https://github.com/MatiasAgelvis/Fixwire/blob/develop/docker/README.md) for the build, run, and healthcheck.
Mount the configuration at `/etc/fixwire/fixwire.toml`; without it the
process exits with a configuration error.

## Software bill of materials

CI produces two CycloneDX SBOMs and keeps them as workflow artifacts:

| Artifact | Covers |
|---|---|
| `fixwire-sbom` | The wheel installed into a clean environment: its exact runtime dependency set |
| `fixwire-image-sbom` | The container image, all layers |

A release will publish both alongside the wheel and attach the image SBOM to
the pushed image digest. Until that pipeline exists, they are workflow
artifacts. A wheel archive is opaque to Syft, so scan the environment it
installs into, not `dist/`:

```sh
uv venv /tmp/fixwire-sbom
uv pip install --python /tmp/fixwire-sbom/bin/python dist/*.whl
syft scan /tmp/fixwire-sbom -o cyclonedx-json=fixwire.cdx.json
syft scan docker:fixwire -o cyclonedx-json=fixwire-image.cdx.json
```

The SBOM is the inventory an auditor asks for: package name, version, and
the dependency that pulled it in. Pair it with the Trivy report for the same
image when reviewing a release.

## Troubleshooting

Common startup, TLS, logon, sequence, backpressure, and shutdown failures —
with the log event that names each — are in
[TROUBLESHOOTING.md](TROUBLESHOOTING.md). Credentials (FIX
`Username`/`Password`, 553/554) are not read from the configuration; see
[KNOWN_ISSUES.md](KNOWN_ISSUES.md#session-authentication).
