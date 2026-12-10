# Live examples

A set of scripts that put a real FIX session on a real socket, so you can
watch the engine work without writing code.

## One command

```sh
python examples/demo.py
```

Starts the toy venue on a free port, runs two clients against it, prints the
quotes they receive, and tears everything down. `--clients 1`,
`--seconds 10`, `--seed 7`, and `--verbose` are available; `mise run demo`
does the same through the project tasks.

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

## Market data demo

The venue is the "brain" the bare acceptor lacks: a toy quote server that
answers MarketDataRequest and drives a random-walk price.

```sh
# terminal 1 — the venue (quotes EURUSD by default)
python examples/toy_venue.py --port 9876 --interval 1 --seed 42

# terminal 2 — subscribe and print the quotes
python examples/driver.py --port 9876 --symbol EURUSD --seconds 10
```

The driver logs on, sends one MarketDataRequest, prints each
MarketDataSnapshotFullRefresh, then logs out. Try `--symbols EURUSD,GBPUSD`
on the venue and subscribe to either. `--seed` makes the price sequence
reproducible: the same seed and the same number of ticks produce the same
quotes. The venue refuses orders politely
(`example.venue.trading_not_enabled`): it quotes, it does not trade.

To simulate several clients, run multiple drivers. Give each one its own
`--sender`: the venue rejects a duplicate logon for the same identity, by
spec.

```sh
# terminal 2 and 3 — two independent clients, same venue
python examples/driver.py --port 9876 --sender CLIENT1
python examples/driver.py --port 9876 --sender CLIENT2
```

This is the first example that sends **application** messages, so it exercises
`FIXServer.on_message`, repeating groups (`NoMDEntries`), and the same session
machinery as above. `tests/integration/test_demo_e2e.py` proves the path over
a real TCP socket.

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
- **Not an application, except the venue.** `toy_venue.py` is deliberately
  the smallest application that can answer: a quote server with no order
  book, risk, or settlement. Orders belong to a real API layer.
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
