# V1.0 Release Checklist

Automated gates live in CI. This file covers the checks a person must run
and sign. Keep it current on the release branch.

## Automated (must be green)

- [ ] `ruff`, `mypy`, and the test suite on Python 3.11, 3.12, and 3.13
- [ ] Coverage gate: `src/fixwire/core/` and `src/fixwire/transport/` ≥ 95%
- [ ] `uv audit`: no known vulnerabilities
- [ ] Trivy: no `HIGH`/`CRITICAL` findings in the image
- [ ] SBOMs generated for the distribution and the image
- [ ] Multi-arch build: `linux/amd64` and `linux/arm64`

## Manual

- [ ] External FIX 4.4 client (QuickFIX/J) logs on, heartbeats, and logs out
      over TCP: `./interop/run.sh`
- [ ] The same over mTLS: `./interop/run.sh tls`
- [ ] Fresh machine: follow [INSTALL.md](INSTALL.md) end to end
- [ ] Fresh machine: follow [OPERATIONS.md](OPERATIONS.md) — logging, storage,
      probes, shutdown
- [ ] Install the published wheel from PyPI in a clean virtualenv
- [ ] Pull the published image by digest and verify its signature and SBOM
- [ ] Repeat the interop runs against the **published** wheel and image

## Recorded development runs

These prove the harness works on the development image. They are not the
sign-off; repeat them against `1.0.0rc1`.

| Date | Check | Result | Notes |
|---|---|---|---|
| 2026-12-10 | QuickFIX/J 3.0.2, plaintext TCP | pass | Logon, Heartbeat, Logout; both sides logged the session |
| 2026-12-10 | QuickFIX/J 3.0.2, mTLS | pass | Client certificate required; hostname verification on |

## Sign-off

| Role | Name | Date |
|---|---|---|
| Release owner | | |
| Reviewer (fresh-machine run-through) | | |
