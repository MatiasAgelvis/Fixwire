# Configuration and CLI

The operator surface is one TOML file, environment overrides, and three
subcommands. Configuration is validated once, before a socket is bound.

## Precedence

```
defaults  <  file  <  environment  <  command-line flags
```

Environment keys mirror the file with `__` between levels, so
`FIXWIRE_SESSION__SENDER_COMP_ID` sets `session.sender_comp_id`.

## The models

`fixwire.config` holds the operator's view as pydantic models. They are converted
to the engine's dataclasses at the edge (`session_config`, `server_config`,
`tls_config`), so the engine never depends on pydantic.

| Model | Table | Purpose |
|---|---|---|
| `LogSettings` | `[log]` | Level, JSON output, file sink, rotation |
| `TransportSettings` | `[transport]` | `kind` (`tcp`/`ws`), `host`, `port`, nested `tls` |
| `TLSSettings` | `[transport.tls]` | Certificate, key, CA, `require_client_cert` |
| `SessionSettings` | `[session]` | CompIDs and timing/queue tuning |
| `ServerSettings` | `[server]` | `max_sessions`, `require_tls`, `on_message` |
| `HealthSettings` | `[health]` | Probe `enabled`, `host`, `port` |
| `StorageSettings` | `[storage]` | `sequence_dir`, `outbox_dir`, retention, `fsync` |

`AppConfig` is the root model. `load_config(path, environ, overrides)` merges the
layers and validates. Every model uses `extra="forbid"`, so a typo'd key is an
error, not a silently ignored setting.

### Validation that runs at startup

A few combinations are refused before anything binds:

- `require_tls = true` with no `[transport.tls]` — every connection would be
  rejected, so the operator is told now.
- `max_bytes` set with no `[log] file` — stdout cannot rotate.
- A queue size of `0` or negative — `asyncio.Queue(maxsize=0)` is *infinite*, so
  unbounded must be written as `null` deliberately.
- `on_message` not shaped as `module:callable` — and it is imported at startup, so
  a bad path or non-callable stops the process rather than the first order.

## CLI

| Command | Job |
|---|---|
| `fixwire check --config FILE` | Validate, build the TLS context, resolve `on_message`, print resolved config as JSON; exit `2` if unusable |
| `fixwire serve --config FILE` | Run the acceptor until `SIGINT`/`SIGTERM`, then log out and close |
| `fixwire healthcheck [--url URL]` | Probe `/health/ready`; exit `0` or `1` (for images without `curl`) |
| `fixwire --version` | Print the version |

`fixwire` and `python -m fixwire` are equivalent. `check` is the pre-flight that
turns configuration mistakes into startup failures instead of first-connection
surprises.

## Health and shutdown

With `[health] enabled` (default), the process serves:

- `GET /health/live` — running; never consults session state.
- `GET /health/ready` — the acceptor listener is running.

On `SIGTERM`, shutdown is ordered: sessions log out, the acceptor stops accepting,
the listener closes, the process exits `0`. The health listener closes early, so a
probe during shutdown may get **connection refused** rather than `503` — both mean
not-ready.

See the [Configuration and CLI API reference](../api/config.md) and the full
[Configuration reference](../CONFIGURATION.md).
