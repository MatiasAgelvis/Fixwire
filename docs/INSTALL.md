# Install

FIXwire is a Python package with a CLI and a distroless container image. It
is a FIX 4.4 **session engine**: installation gives you an acceptor, not a
venue. Application messages are handed to a handler you supply; see
[CONFIGURATION.md](CONFIGURATION.md#server).

There are three ways to install it:

- [From PyPI](#from-pypi) — a Python environment, for embedding or a
  systemd service.
- [From a checkout](#from-a-checkout) — for development or when no release is
  available.
- [Container](#container) — the smallest path to a running acceptor.

## Requirements

| Requirement | Notes |
|---|---|
| Python | 3.11, 3.12, or 3.13. The suite and CI cover all three. |
| A FIX 4.4 counterparty | An initiator to log on, or an acceptor to log on to. |
| Certificates | Only for TLS deployments. Plaintext is refused by default; see [TLS](#tls). |
| Docker | Only for the container path. |

FIXwire has no database, cache, or message bus. The only optional runtime
state is the two directories in `[storage]`, if you want sequence numbers and
the resend outbox to survive a restart.

## From PyPI

```sh
pip install fixwire
```

Release candidates are pre-releases:

```sh
pip install --pre fixwire
```

To build a wheel yourself from a checkout:

```sh
git clone https://github.com/MatiasAgelvis/Fixwire.git
cd Fixwire
uv build
python -m venv /opt/fixwire/venv
/opt/fixwire/venv/bin/pip install dist/fixwire-*.whl
```

Verify the entry point:

```sh
/opt/fixwire/venv/bin/fixwire --help
```

The `fixwire` console script and `python -m fixwire` are equivalent.

## From a checkout

For development, or to run unreleased code:

```sh
git clone https://github.com/MatiasAgelvis/Fixwire.git
cd Fixwire
uv venv
uv pip install -e ".[dev]"
```

`.[dev]` adds the test and lint tooling; omit it for a runtime-only install.
`mise install` pins the toolchain if you use [mise](https://mise.jdx.dev/).

## Configure

A server that does not know its identity cannot log on, so `[session]` is the
only required table. This minimal file is plaintext and for a local demo
only:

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

Every field, default, and environment override is in
[CONFIGURATION.md](CONFIGURATION.md).

Validate before binding a socket:

```sh
fixwire check --config fixwire.toml
```

`check` prints the resolved configuration as JSON and exits `2` if it is
unusable. It also builds the TLS context and resolves
`[server] on_message`, so a missing certificate or a bad handler path fails
here rather than at the first connection.

## Run

```sh
fixwire serve --config fixwire.toml
```

`serve` runs until `SIGINT` or `SIGTERM`, then stops routing, logs out
every session (bounded by `[session] logout_timeout`), closes the listener,
and exits `0`.

Confirm it is alive:

```sh
curl http://127.0.0.1:8080/health/ready
fixwire healthcheck --config fixwire.toml   # exit 0/1, for containers
```

Then point a FIX 4.4 initiator at the listener. Its `SenderCompID` must
equal this server's `target_comp_id`, and its `TargetCompID` must equal
`sender_comp_id`; a mismatch is rejected with `session.comp_id_mismatch`.

If you want a runnable counterparty before writing one, the examples ship a
matched acceptor/initiator pair (both default to `SERVER`/`CLIENT`) and a
one-command demo. See [examples/README.md](https://github.com/MatiasAgelvis/Fixwire/blob/develop/examples/README.md) for the
client/venue pair and the demo.

## Application messages

Without a handler, the server is a session endpoint: `FIXSession` answers
Logon, Heartbeat, ResendRequest, and Logout, and application traffic has
nowhere to go. Name a handler in `[server]`:

```toml
[server]
on_message = "myapp.handlers:on_message"
```

```python
# myapp/handlers.py
async def on_message(session, message):
    if message.msg_type == "D":          # NewOrderSingle
        report = build_execution_report(message)
        await session.send(report)       # reply on the same connection
```

The handler may be synchronous or a coroutine. It is imported at startup; a
typo or a non-callable exits `2` before the listener binds. An exception in
the handler is logged (`session.callback_error`) and does not end the
session.

## TLS

Production defaults matter here: `[server] require_tls` is `true`, so a
plaintext peer is refused. Configure `[transport.tls]` for a real
deployment; add a certificate and key for the listener, and a CA for the
peer:

```toml
[transport.tls]
ca_file = "/etc/fixwire/ca.pem"
cert_file = "/etc/fixwire/server.pem"
key_file = "/etc/fixwire/server.key"
require_client_cert = true
```

Verification is not configurable. A FIX session carries orders; an
unverified peer is an unauthenticated peer. `require_client_cert = true`
turns on mTLS. An initiator built with the library supplies its own
`TLSConfig`; see `fixwire.transport.tls`.

`check` fails if the files are missing or the pair is contradictory, so run
it after mounting certificates:

```sh
fixwire check --config /etc/fixwire/fixwire.toml
```

## Durable state

By default sequence numbers and the resend outbox are in memory, so a
restart begins at sequence 1 and the peer sees a gap. For production, point
`[storage]` at writable directories:

```toml
[storage]
sequence_dir = "/var/lib/fixwire/sequences"
outbox_dir = "/var/lib/fixwire/outbox"
fsync = true
```

One process per directory: the stores assume a single writer. `fsync = true`
survives a machine failure at roughly 1 ms per message; without it a process
crash is survived, but power loss may lose the last advance. Details and
backup guidance: [OPERATIONS.md](OPERATIONS.md#durable-state).

## Container

The image is distroless and runs as non-root (uid 65532). It has no shell,
no package manager, and no `curl`; the health probe is the `fixwire` CLI
itself.

```sh
docker build -t fixwire .
docker run --rm \
  -p 9876:9876 \
  -v "$PWD/docker/fixwire.toml:/etc/fixwire/fixwire.toml:ro" \
  fixwire
```

The container command is `fixwire serve --config /etc/fixwire/fixwire.toml`.
Without the mount it exits `2`, which is the intended failure.

A minimal Compose file:

```yaml
services:
  fixwire:
    build: .
    ports:
      - "9876:9876"
    volumes:
      - ./fixwire.toml:/etc/fixwire/fixwire.toml:ro
      - fixwire-state:/var/lib/fixwire
    restart: unless-stopped

volumes:
  fixwire-state:
```

Mount `[storage]` directories writable by uid 65532. Healthcheck details and
how to probe from outside the container:
[docker/README.md](https://github.com/MatiasAgelvis/Fixwire/blob/develop/docker/README.md).

## Verifying a release

A release publishes the wheel, the sdist, `SHA256SUMS`, two CycloneDX SBOMs
(`fixwire.cdx.json` for the distribution and `fixwire-image.cdx.json` for the
image), Sigstore bundles for the distribution files, and the image reference
in `IMAGE`. The image SBOM is also attached to the published digest.

`<version>` below is the package version without the leading `v`, for
example `1.0.0` or `1.0.0rc1`.

```sh
sha256sum -c SHA256SUMS

cosign verify ghcr.io/matiasagelvis/fixwire:<version> \
  --certificate-identity-regexp \
    'https://github.com/MatiasAgelvis/Fixwire/.github/workflows/release.yml@refs/tags/v<version>' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com

cosign verify-attestation --type cyclonedx \
  --certificate-identity-regexp \
    'https://github.com/MatiasAgelvis/Fixwire/.github/workflows/release.yml@refs/tags/v<version>' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/matiasagelvis/fixwire:<version>

cosign verify-blob \
  --bundle fixwire-<version>-py3-none-any.whl.sigstore.json \
  --certificate-identity-regexp \
    'https://github.com/MatiasAgelvis/Fixwire/.github/workflows/release.yml@refs/tags/v<version>' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  fixwire-<version>-py3-none-any.whl
```

The identity regex must match the tag exactly; a signature produced by a
different tag fails verification by design. If the GHCR package is private,
run `docker login ghcr.io` first (cosign reads the Docker credentials); make
the package public if anonymous pull and verification are required. Until
the first signed release, a wheel built locally can be installed from
`dist/`.

## Uninstall

Remove the environment or container. If you configured `[storage]`, the two
directories are yours to keep or delete; deleting them makes the next logon
start at sequence 1.

## Next

- [Configuration](CONFIGURATION.md) — every key and its default.
- [Operations](OPERATIONS.md) — logging, probes, storage, shutdown.
- [Troubleshooting](TROUBLESHOOTING.md) — when startup or a session fails.
