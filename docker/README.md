# Container image

The image is distroless: no shell, no package manager, and no `curl`. The
health probe is the `fixwire` CLI itself, wired as a Docker `HEALTHCHECK`.

## Build

```sh
docker build -t fixwire .
```

## Run

```sh
docker run --rm \
  -p 9876:9876 \
  -v "$PWD/docker/fixwire.toml:/etc/fixwire/fixwire.toml:ro" \
  fixwire
```

The container starts `fixwire serve --config /etc/fixwire/fixwire.toml`.
Without the mount it exits with a configuration error, which is the intended
failure: a server that does not know its identity cannot log on.

## Health

```sh
docker inspect --format '{{.State.Health.Status}}' <container>
```

The probe is `fixwire healthcheck`, reading `[health]` from the same config.
It runs inside the container, so the example binds it to `127.0.0.1` and the
port is not published. To probe from outside, set `[health] host = "0.0.0.0"`
and publish `8080`; restrict it with a network policy.

## Notes

- The example config is plaintext (`require_tls = false`) because the image
  ships no certificates. Mount a TLS config for anything reachable.
- Distroless runs as uid 65532 (`nonroot`). Mount writable `[storage]`
  directories with matching ownership.
