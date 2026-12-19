# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- MkDocs documentation site at <https://matiasagelvis.github.io/Fixwire/>:
  per-subsystem Concepts pages and an API reference generated from the
  docstrings, deployed from `develop` on every merge.

## [1.0.0] - 2026-12-10

First stable release. It is `1.0.0rc2` plus the release-hardening fixes:

- `fixwire --version` reports the package version.
- The README and install guide describe installation from PyPI.
- The package is classified as `Production/Stable`.
- Signature bundles use the modern Sigstore bundle format.
- Distribution and image SBOMs list packages, not build file paths.
- Operations documentation matches the shutdown probe behavior.

See [1.0.0rc1] and [1.0.0rc2] for the full change list.

## [1.0.0rc2] - 2026-12-10

### Fixed

- The release job now passes `--repo` to `gh release create`, so the GitHub
  release is created without a git checkout in the publishing job.

## [1.0.0rc1] - 2026-12-10

### Added

- FIX 4.4 session engine: Logon, Logout, Heartbeat/TestRequest, ResendRequest,
  SequenceReset, Reject; inbound sequence verification and gap handling.
- Real resend replay from a write-ahead outbox, with GapFill for
  administrative, pruned, and unreadable records.
- Transports: TCP, TCP/TLS, WebSocket, WSS, and an in-memory transport. TLS and
  mTLS with verification on by default.
- Repeating groups: market data entries, related symbols, party IDs, logon
  message types, and nested groups.
- Pluggable `SequenceStore` and `Outbox`; file-backed implementations.
- `FIXServer` with admission control, duplicate-logon rejection, a session
  registry, and an `on_message` application hook.
- Operator CLI: `fixwire check`, `fixwire serve`, `fixwire healthcheck`.
- TOML configuration with environment overrides, validated at startup,
  including `[storage]`, `[health]`, and a file logging sink with rotation.
- Health endpoints `/health/live` and `/health/ready`.
- Structured audit logging with an enforced taxonomy; structlog and stdlib
  records share one destination.
- Distroless container image with a built-in healthcheck.
- Tag-driven release pipeline: PyPI Trusted Publishing, a multi-arch GHCR
  image, cosign keyless signatures, CycloneDX SBOMs, and a GitHub release.
- CI supply-chain checks: `uv audit`, Trivy image scanning, the compressed
  image size budget, and multi-arch build validation.
- QuickFIX/J interop harness (`interop/run.sh`) for manual TCP and mTLS
  checks against a third-party FIX engine.
- Examples: acceptor, initiator, toy market-data venue, and a driver.
- CI on Python 3.11, 3.12, and 3.13: lint, types, tests, wheel install smoke
  test, and container build.

### Changed

- Runtime dependencies reduced to `pydantic`, `structlog`, and `websockets`.
- License changed to Apache-2.0, adding an express patent grant and a patent
  retaliation clause. See `LICENSE` and `NOTICE`.
- `TcpServer.stop()` cancels connection handlers before `wait_closed()`,
  fixing a Python 3.12 shutdown deadlock.
- The container runtime moved to distroless Debian 13 (Python 3.13), which
  clears the HIGH/CRITICAL base-image findings that Debian 12 carried.
- A transport that dies during an explicit `disconnect()` now ends
  `DISCONNECTED` instead of `ERROR`.

### Fixed

- Peer-initiated Logout teardown no longer races the heartbeat task.
