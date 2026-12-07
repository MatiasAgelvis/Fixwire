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

`require_tls = true` with no `[transport.tls]` is a configuration error, not
a runtime refusal: every connection would be rejected, and the operator
should be told at startup.

## Example

```toml
[log]
level = "INFO"
json_output = true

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

[transport.tls]
ca_file = "/etc/fixwire/ca.pem"
cert_file = "/etc/fixwire/bank01.pem"
key_file = "/etc/fixwire/bank01.key"
require_client_cert = true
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

## Not configurable yet

- **Sequence and outbox persistence.** Both live in memory today, so a
  restarted process begins at sequence 1. `fixwire.persistence` has
  file-backed stores; wiring them to `[session]` is the next configuration
  step and belongs with `OPERATIONS.md`.
- **Credentials.** FIX 4.4 `Username`/`Password` (553/554) are not read from
  the file yet.
