# Configuration

One TOML file, environment overrides, validated once at startup. The
precedence is fixed and boring on purpose:

```
defaults  <  file  <  environment  <  command-line flags
```

## Check before you serve

```sh
fixwire check --config /etc/fixwire/fixwire.toml
```

`check` validates the file, builds the TLS context (so a missing
certificate fails now, not at the first handshake), and prints the resolved
configuration as JSON — including the listener and the security posture it
implies. Exit code `2` means the configuration is unusable; the message
names the offending key.

```sh
fixwire serve --config /etc/fixwire/fixwire.toml
```

`serve` runs an acceptor until `SIGINT` or `SIGTERM`, then logs out every
session and closes the listener.

## Reference

### `[log]`

| Key | Default | Meaning |
|---|---|---|
| `level` | `"INFO"` | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG` (case-insensitive) |
| `json_output` | `false` | JSON lines instead of the console renderer |
| `file` | — | Write to this file instead of stdout. Parent directories are created. |
| `max_bytes` | `0` | Rotate once the file reaches this size; `0` keeps one file |
| `backup_count` | `5` | Rotated files to keep when rotating |

`max_bytes` with no `file` is a configuration error: stdout cannot rotate.
When `file` is set, colour is disabled regardless of `json_output`, because
nothing is watching a terminal.

### `[transport]`

| Key | Default | Meaning |
|---|---|---|
| `kind` | `"tcp"` | `tcp` or `ws` |
| `host` | `"0.0.0.0"` | Listen address. Bind `127.0.0.1` behind a proxy. |
| `port` | `9876` | Listen port |

### `[transport.tls]`

Present means TLS; absent means plaintext.

| Key | Default | Meaning |
|---|---|---|
| `ca_file` | — | Trust anchors. Required when `require_client_cert` is set. |
| `cert_file` | — | Certificate to present. Required for a listener. |
| `key_file` | — | Private key matching `cert_file`. |
| `require_client_cert` | `false` | Demand and verify the peer's certificate (mTLS) |

Verification is **not** configurable. A FIX session carries orders, and an
unverified peer is an unauthenticated peer.

### `[session]`

`sender_comp_id` and `target_comp_id` have no defaults: a server that does
not know who it is cannot log on.

| Key | Default | Meaning |
|---|---|---|
| `sender_comp_id` | *required* | Our CompID |
| `target_comp_id` | *required* | The peer's CompID |
| `heartbeat_interval` | `30` | Seconds between Heartbeats; `0` disables them |
| `logon_timeout` | `10` | Seconds to wait for the Logon response |
| `logout_timeout` | `10` | Seconds to wait for the Logout response |
| `max_retries` | `3` | Reconnect attempts before the session gives up |
| `retry_delay` | `1.0` | Base backoff; doubles per attempt, with jitter |
| `send_queue_size` | `10000` | Outbound queue bound; `null` means unbounded |
| `callback_queue_size` | `10000` | Application callback queue bound; `null` means unbounded |
| `reset_seq_num` | `false` | Ask the peer to reset sequence numbers on Logon |

### `[server]`

| Key | Default | Meaning |
|---|---|---|
| `max_sessions` | `100` | Connections served at once |
| `require_tls` | `true` | Refuse plaintext connections |
| `on_message` | — | `module:callable` handler for application messages. Unset means the server is a session endpoint only. |

`require_tls = true` with no `[transport.tls]` is a configuration error, not
a runtime refusal: every connection would be rejected, and the operator
should be told at startup.

`on_message` names the function that receives inbound application messages.
It is imported when the process starts, so a bad path or a non-callable stops
startup with exit code 2 instead of failing later.

```python
# myapp/handlers.py
async def on_message(session, msg):
    if msg.msg_type == "D":  # NewOrderSingle
        await session.send(...)
```

```toml
[server]
on_message = "myapp.handlers:on_message"
```

The handler is called with the live session and the message, so it can reply
on the same connection. A synchronous handler is fine; a coroutine is awaited
off the receive path. An exception in the handler is logged and does not end
the session.

### `[health]`

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Serve the probes |
| `host` | `"127.0.0.1"` | Bind address. The probe comes from the orchestrator, not the network. |
| `port` | `8080` | Probe port |

### `[storage]`

Where sequence numbers and outbound messages live between runs. The two
directories are independent: unset means that state stays in memory, so a
restart begins at sequence 1.

| Key | Default | Meaning |
|---|---|---|
| `sequence_dir` | — | Directory for per-session sequence files. Unset keeps them in memory. |
| `outbox_dir` | — | Directory for per-session outbound journals. Unset keeps them in memory. |
| `outbox_max_messages` | `10000` | Outbound messages retained per session; must be at least `2` |
| `fsync` | `false` | Flush each write to disk. Survives power loss at ~1 ms per message. |

Both stores are keyed by session identity, so one process uses one instance
of each no matter how many connections it serves. Set `fsync = true` when a
power loss must not lose a sequence advance; without it a process crash is
still survived (atomic rename), but a machine failure is not.

## Example

```toml
[log]
level = "INFO"
json_output = true
file = "/var/log/fixwire/fixwire.log"
max_bytes = 104857600
backup_count = 5

[transport]
kind = "tcp"
host = "0.0.0.0"
port = 9876

[session]
sender_comp_id = "BANK01"
target_comp_id = "VENUE"
heartbeat_interval = 30

[server]
max_sessions = 200
require_tls = true
on_message = "myapp.handlers:on_message"

[transport.tls]
ca_file = "/etc/fixwire/ca.pem"
cert_file = "/etc/fixwire/bank01.pem"
key_file = "/etc/fixwire/bank01.key"
require_client_cert = true

[storage]
sequence_dir = "/var/lib/fixwire/sequences"
outbox_dir = "/var/lib/fixwire/outbox"
fsync = true
```

## Environment overrides

Every key is reachable with `FIXWIRE_` and `__` between levels:

```sh
FIXWIRE_TRANSPORT__PORT=9877 \
FIXWIRE_LOG__LEVEL=debug \
FIXWIRE_SESSION__HEARTBEAT_INTERVAL=10 \
fixwire serve --config fixwire.toml
```

Values are parsed as TOML types, not strings: `9877` becomes an integer and
`true` becomes a boolean.

## Health endpoints

```
GET /health/live   200  {"status": "ok"}
GET /health/ready  200  {"status": "ready", "listener": "tcp://0.0.0.0:9876",
                         "listener_running": true, "sessions": 3}
                   503  {"status": "not_ready", ...same fields...}
```

`live` answers while the process runs and never consults the session state.
`ready` follows the acceptor listener, so a shutting-down process reports
`503` while it finishes logging out — probes are stopped before the
listener drains, so an orchestrator stops routing first.

Any other path is `404`, any method other than `GET` is `405`, and a
malformed request line is `400`. One request per connection, closed after
the response: it is a probe endpoint, not an API.

**Why not a framework.** These two routes are served by
`asyncio.start_server` and a hand-written parser, with no HTTP library in
the runtime path. That is a boundary, not a preference: if this endpoint
ever needs metrics, authentication, TLS, or an input it has to parse,
replace it with a real server instead of extending this one. Keeping the
dependences out is deliberate — the wheel should not carry a web framework
for two read-only probes.

> The container `HEALTHCHECK` ships in the image; see `docker/README.md`.
> Distroless has no `curl`, so it uses `fixwire healthcheck` rather than
> shelling out.

### Checking it

`fixwire healthcheck` probes `/health/ready` and exits `0` when ready, `1`
when not — including when nothing is listening or `[health]` is disabled.

```sh
fixwire healthcheck --config /etc/fixwire/fixwire.toml
```

The address comes from `[health]`, so the check follows the configuration;
`--url` overrides it and `--timeout` (default 2s) bounds the wait. A listen
address of `0.0.0.0` is translated to `127.0.0.1`, because a listen address
is not a destination.

The command exists so the image needs no shell tools. The Dockerfile uses the
exec form:

```dockerfile
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s \
  CMD ["fixwire", "healthcheck", "--config", "/etc/fixwire/fixwire.toml"]
```

## Not configurable yet

- **Credentials.** FIX 4.4 `Username`/`Password` (553/554) are not read from
  the file yet.
