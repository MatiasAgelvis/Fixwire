# Live examples

Two scripts that put a real FIX session on a real socket, so you can watch
the engine work without writing code.

## Run it

Two terminals, from the repository root:

```sh
# terminal 1 — the acceptor
python examples/acceptor.py --transport tcp --port 9876

# terminal 2 — the initiator
python examples/initiator.py --transport tcp --port 9876
```

Pass `--transport ws` to **both** sides to run the same session over
WebSocket. `--heartbeat 1` makes the keepalive visible instead of waiting
five seconds per beat.

## What you should see

- **Acceptor:** `session.logon_received`, then `session.state_change` to
  `logged_on`.
- **Initiator:** `session.logon_success`, then `example.inbound` on every
  heartbeat.
- **Ctrl-C on either side:** a Logout handshake, then `logged_out`.

Kill the acceptor while the initiator is running: the initiator logs
`example.initiator.disconnected` and retries with jittered backoff (10
attempts by default, `--retries` to change). Start the acceptor again and
the session comes back.

Note what "comes back" means here: the example uses the default in-memory
sequence store, so a restarted acceptor begins again at sequence 1 and the
initiator adopts that baseline from the Logon. To keep counters across a
restart, configure a `SequenceStore` (`fixwire.persistence`) — that is the
M3 path, and it is deliberately not wired into a demo.

## What this is not

- **Not secure.** `ServerConfig.require_tls` is `True` by default; the
  example turns it off because a local demo has no certificates. Anything
  another machine can reach should leave it on.
- **Not an application.** Only session messages travel (Logon, Heartbeat,
  Logout). Orders belong to the API layer, which does not exist yet.
- **Not the entrypoint.** M7 ships `fixwire serve` with a config file and a
  health endpoint; these scripts are the preview.

## How it is wired

`common.py` picks the transport and nothing else changes:

```
acceptor: TcpServer / WebSocketServer  ──►  FIXServer.serve_connection(transport)
initiator: TcpTransport / WebSocketTransport  ──►  FIXSessionRunner.connect()
```

`FIXSession`, `FIXSessionRunner`, and `FIXServer` are identical in both
cases, which is the whole reason the transport layer exists.
