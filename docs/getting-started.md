# Getting started

FIXwire installs as a Python package with a CLI, or as a container image. This
page is the short path to a running acceptor. The full reference lives in
[Install](INSTALL.md) and [Configuration](CONFIGURATION.md).

## Requirements

| Requirement | Notes |
|---|---|
| Python | 3.11, 3.12, or 3.13 |
| A counterparty | An initiator to log on to, or an acceptor to log on to you |
| Certificates | Only for TLS; plaintext is refused by default |

FIXwire needs no database, cache, or message bus. The only optional state is
the two `[storage]` directories, used to persist sequence numbers and the resend
outbox across restarts.

## Install

=== "PyPI"

    ```sh
    pip install fixwire
    ```

    Pre-releases (if you are tracking a release candidate):

    ```sh
    pip install --pre fixwire
    ```

=== "Container"

    ```sh
    docker run --rm -p 9876:9876 -v "$PWD/fixwire.toml:/etc/fixwire/fixwire.toml" \
      ghcr.io/matiasagelvis/fixwire:1.0.0 \
      serve --config /etc/fixwire/fixwire.toml
    ```

Verify the entry point:

```sh
fixwire --version
fixwire --help
```

`fixwire` and `python -m fixwire` are equivalent.

## Configure

A server that does not know its identity cannot log on, so `[session]` is the
only required table. This minimal file is plaintext and for a local demo only:

```toml
[transport]
kind = "tcp"          # or "ws"
host = "0.0.0.0"
port = 9876

[session]
sender_comp_id = "VENUE"
target_comp_id = "CLIENT"

[server]
require_tls = false   # demo only; see TLS below
```

Environment overrides mirror the file with `__` between levels, for example
`FIXWIRE_SESSION__SENDER_COMP_ID=VENUE`. Precedence is:

```
defaults  <  file  <  environment  <  command-line flags
```

## Validate, then run

```sh
fixwire check --config fixwire.toml   # validate; builds the TLS context too
fixwire serve --config fixwire.toml   # bind and accept sessions
```

`check` prints the resolved configuration as JSON and exits `2` if it is
unusable, naming the offending key. `serve` runs until `SIGINT` or `SIGTERM`,
then logs out every session and closes the listener.

## TLS

Present a `[transport.tls]` table to enable TLS; the listener requires a
certificate and key. Verification is not configurable — an unverified peer is
an unauthenticated peer.

```toml
[transport.tls]
cert_file = "/etc/fixwire/server.crt"
key_file = "/etc/fixwire/server.key"
ca_file = "/etc/fixwire/ca.crt"
require_client_cert = true   # mTLS
```

## Health probes

With `[health]` enabled (the default), the process serves two endpoints for an
orchestrator:

| Endpoint | Meaning |
|---|---|
| `GET /health/live` | The process is running (never consults session state) |
| `GET /health/ready` | The acceptor listener is running |

`fixwire healthcheck` probes `/health/ready` and exits `0` or `1`; it exists for
images without `curl`.

## Next

- **[Concepts](concepts/index.md)** — how the pieces fit together.
- **[Configuration reference](CONFIGURATION.md)** — every key and default.
- **[Operations](OPERATIONS.md)** — running it for real.
