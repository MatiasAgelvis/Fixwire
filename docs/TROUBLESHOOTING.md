# Troubleshooting

Symptom → likely cause → what to check. The goal is to name the log event or
command that tells you which of these it is, so you are not guessing.

Configuration reference: [CONFIGURATION.md](CONFIGURATION.md). Event
catalogue: [AUDIT_LOGGING.md](AUDIT_LOGGING.md). Known limitations:
[KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## First, get the diagnostics

- Run `fixwire check --config <path>`. It validates, builds the TLS context,
  and resolves `[server] on_message` before any socket is bound. Exit `2`
  names the offending key.
- Raise detail for one run: `FIXWIRE_LOG__LEVEL=DEBUG fixwire serve ...`.
- For a machine-readable stream: `--log-json` (or `[log] json_output = true`).
- A healthy start logs `cli.serving` with the listener and security posture,
  and every accepted connection logs `transport.tcp.client_connected` or
  `transport.ws.client_connected`.

## Startup and configuration

| Symptom | Cause | What to do |
|---|---|---|
| Exit code `2`, `fixwire: config file not found` | Wrong path, or a container mount is missing | Check the argument and the mount at `/etc/fixwire/fixwire.toml` |
| Exit code `2`, `invalid configuration:` | A key is missing, out of range, or misspelled (`extra = "forbid"`) | The message names the dotted path; fix that key |
| `require_tls is true but transport.tls is not configured` | The default demands TLS, but no certificate was given | Add `[transport.tls]`, or set `require_tls = false` for a local demo |
| `log.max_bytes requires log.file` | Rotation was configured for stdout | Set `[log] file` or leave `max_bytes = 0` |
| `server.on_message must be 'module:callable'` | The reference has no colon or an empty half | Use `myapp.handlers:on_message` |
| `server.on_message: cannot import 'myapp.handlers'` | The module is not importable in this process | Install it in the same environment, or set `PYTHONPATH`; `python -m fixwire` puts the current directory on the path |
| `server.on_message: ... has no attribute ...` | The function name is wrong | Fix the attribute; imports happen at startup, not per message |
| `server.on_message: ... is not callable` | The name points at a constant or module | Point it at the function |
| Process exits with `OSError` (address in use) | Another process holds the port | Check `[transport] host/port` and `ss -ltnp` |

`fixwire check` performs the same handler and certificate preflight as
`serve`, so most of these are caught before the listener binds.

## TLS

| Symptom | Cause | What to do |
|---|---|---|
| `server.plaintext_rejected` | A plaintext peer connected while `require_tls = true` | Configure TLS, or opt out explicitly for a local demo |
| Handshake fails before any FIX event | Certificate chain, key mismatch, or client certificate not trusted | Run `openssl s_client -connect host:port -CAfile ca.pem`; compare `cert_file`/`key_file`, and the CA used by the peer |
| Peer presents no certificate under mTLS | `require_client_cert = true` but the client has none | Give the client a certificate signed by `ca_file` |
| `fixwire check` fails on `transport.tls` | A file is missing or unreadable | Fix the path or permissions; the process runs as uid 65532 in the container |

Verification is not configurable. If a certificate cannot be verified, the
connection is refused by design.

## Logon and identity

| Symptom | Cause | What to do |
|---|---|---|
| `server.duplicate_logon` or `session.duplicate_logon` | A second connection claims the same `(SenderCompID, TargetCompID)` | Close the old connection; one live session per identity, by spec |
| `session.logon_rejected` | A registered validator refused the Logon | Inspect the admission policy on the server; this is not a transport failure |
| `session.logon_value_rejected` | `EncryptMethod` (98) is not `0` | FIXwire supports unencrypted sessions over TLS; send `98=0` |
| `server.session_failed` (no Logon within `logon_timeout`) | The peer connected but never completed the handshake | Check the peer's Logon, the configured identities, and `[session] logon_timeout` |
| `session.comp_id_mismatch` / `session.reject_sent` | The message was addressed to another session | Compare `49`/`56` with the configured identities |
| `session.pre_logon_message_dropped` | Application traffic arrived before Logon | The client must log on first; no application message is accepted pre-logon |

## Sequence numbers and resend

| Symptom | Cause | What to do |
|---|---|---|
| `session.sequence_gap` + `session.resend_request` | The peer skipped ahead; FIXwire asked for the missing range | Expected recovery. If it repeats, check the peer's outbox and whether it restarted without persistence |
| `session.resend_replayed` | We answered a peer's ResendRequest | Normal; replay is served from the outbox |
| `session.sequence_too_low` | The peer sent a number below the expected baseline without `PossDupFlag=Y` | The session terminates by spec. Usually the peer restarted at 1, or two processes share one storage directory |
| `session.gap_fill_stale` | A GapFill would have moved the baseline backwards | Ignored by design; the peer is confused about the range |
| `session.duplicate_ignored` | A `PossDupFlag=Y` message at or below what was delivered | Benign; it was already handled |
| `session.replay_delivered` (debug) | A requested replay was handed to the application | Expected during gap recovery |
| Restart begins at sequence 1 | `[storage]` is unset, so state is in memory | Configure `sequence_dir`; `session.sequence_restored` confirms adoption |
| Reconnect skips the missed range | A pre-1.0 bug: the peer's Logon sequence overwrote the baseline | Upgrade; 1.0 persists the delivered baseline and requests the gap on Logon |
| Peer asks for a message we cannot produce | It was pruned from the outbox | Increase `[storage] outbox_max_messages`; the range is answered with a GapFill |

Never delete a `sequence_dir` to "fix" a low sequence while the peer still
holds the old numbers; that reuses numbers the peer has already seen. One
process per directory.

## Delivery and backpressure

| Symptom | Cause | What to do |
|---|---|---|
| `SessionQueueFullError` from `session.send()` | The transport is not draining; the outbound queue hit `send_queue_size` | Treat it as a stall. Inspect the transport; raise the bound only after understanding why it is full |
| `runner.callback_queue_full` | Application callbacks are slower than inbound traffic | Fatal by design. Make the handler non-blocking, or raise `[session] callback_queue_size` |
| `session.callback_error` | A handler raised | The exception is logged and the session survives; fix the handler |
| Application messages never reach your code | No `[server] on_message`, or the handler filters everything | Set the key; the handler sees session-level messages too, so filter by `MsgType` |
| Messages parse but fields are wrong | Duplicate tags (last wins) or non-ASCII bytes replaced | See the parser limitations in [KNOWN_ISSUES.md](KNOWN_ISSUES.md) |

A message and its sequence number are persisted before it is queued for
the writer. If a send fails, the session ends in `ERROR` rather than
silently dropping the message; the peer can request it on the next session.

## Shutdown

| Symptom | Cause | What to do |
|---|---|---|
| `runner.logout_timeout` | The peer never answered our Logout | The session is forced to `DISCONNECTED` after `[session] logout_timeout`; keep it below the orchestrator's kill grace period |
| `server.stop_timeout` | Sessions did not finish within the bound | The remainder are cancelled; find the session that is not draining |
| Process exits on `SIGTERM` without Logout | Sessions were cancelled before they could log out | Fixed in V1.0: shutdown stops sessions before the listener, so each can log out |
| Exit code `0` but sessions were cut | Best-effort shutdown at the timeout | Increase `logout_timeout`, or investigate the peer |

## Health and probes

| Symptom | Cause | What to do |
|---|---|---|
| `/health/ready` returns `503` or connection refused | The listener is not running, or shutdown closed the probe socket | `503` carries `listener_running`; during shutdown connection refused is expected and also means not-ready |
| `fixwire healthcheck` exits `1` with "disabled" | `[health] enabled = false` | Enable health, or probe with `--url` |
| Probe cannot connect from the orchestrator | `[health] host = "127.0.0.1"` only listens in the container | Set `host = "0.0.0.0"` and restrict the port with a network policy |
| `healthcheck` probes the wrong address | `--config` not passed, or `0.0.0.0` used as a destination | The CLI translates a listen address to `127.0.0.1`; pass `--url` to override |

## When to escalate

Collect these before opening an issue or paging:

- the output of `fixwire check --config <path>`;
- the startup line (`cli.serving`) and the last 100 log events around the
  failure, at `DEBUG`;
- the FIX `MsgType`, `MsgSeqNum`, and `SenderCompID`/`TargetCompID` involved;
- whether `[storage]` is configured, and whether one or more processes share
  the directories.

Do not include Logon `Password` (554) or full message bodies in an issue.
See [AUDIT_LOGGING.md](AUDIT_LOGGING.md) for what the engine itself refuses
to log.
