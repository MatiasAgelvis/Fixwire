---
hide:
  - navigation
  - toc
---

# FIXwire

<p class="fixwire-tagline">A banking-grade FIX 4.4 session engine in Python asyncio.</p>

[![PyPI](https://img.shields.io/pypi/v/fixwire.svg)](https://pypi.org/project/fixwire/)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://pypi.org/project/fixwire/)
[![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](https://github.com/MatiasAgelvis/Fixwire/blob/develop/LICENSE)

<div class="fixwire-cta" markdown>

[Get started :material-arrow-right:](getting-started.md){ .md-button .md-button--primary }
[Concepts](concepts/index.md){ .md-button }
[API reference](api/index.md){ .md-button }
[GitHub :fontawesome/brands/github:](https://github.com/MatiasAgelvis/Fixwire){ .md-button }

</div>

## Why it exists

Most FIX tooling assumes you have access to a broker's or market maker's test
environment. Those environments open late, close early, price slowly, and
document their behavior poorly. When you are the only engineer integrating
against one, you spend your days reverse-engineering it by brute force and your
evenings unable to test anything at all.

FIXwire is built so the engine **and** the test harness are yours. Sessions,
sequence integrity, resends, and transport behavior all run in-process, so the
hard cases — gaps, duplicates, divergence, duplicate Logons — are reproducible at
any hour.

## What it is

<div class="grid cards" markdown>

-   :material-account-key:{ .lg .middle } **Session engine, not a venue**

    ---

    It owns the FIX session layer; application messages are handed to a handler
    you supply.

-   :material-swap-horizontal:{ .lg .middle } **Both roles**

    ---

    `FIXServer` accepts connections; `FIXSessionRunner` also initiates and
    reconnects with jittered backoff.

-   :material-lan-connect:{ .lg .middle } **Transport-agnostic**

    ---

    FIX over TCP and WebSocket, with TLS and mutual TLS. Swap in an in-memory
    transport for deterministic tests.

-   :material-database-lock:{ .lg .middle } **Durable**

    ---

    Pluggable `SequenceStore` and `Outbox`, with file-backed defaults that
    survive a restart.

-   :material-console:{ .lg .middle } **Operable**

    ---

    One TOML file plus `FIXWIRE_*` overrides, a `check` command, health probes,
    and graceful shutdown on `SIGINT`/`SIGTERM`.

-   :material-shield-check:{ .lg .middle } **Verified**

    ---

    1040 tests on 3.11–3.13, interop against an external FIX client, signed
    releases and SBOMs.

</div>

## What is verified

| Area | Evidence |
|---|---|
| Test suite | 1040 tests, green on Python 3.11, 3.12, and 3.13 |
| FIX 4.4 conformance | Requirement-by-requirement matrix, every row mapped to a test |
| Integration | Logon → Heartbeat → Logout over TCP, WSS, and mTLS |
| Interoperability | An external FIX 4.4 client (QuickFIX/J 3.0.2) against the published image, plaintext and mTLS |
| Supply chain | Signed wheel on PyPI, signed multi-arch image, CycloneDX SBOMs, Apache-2.0 |

## Quickstart

```sh
pip install fixwire
```

```toml
# fixwire.toml
[transport]
kind = "tcp"
host = "0.0.0.0"
port = 9876

[session]
sender_comp_id = "VENUE"
target_comp_id = "CLIENT"

[server]
require_tls = false   # demo only
```

```sh
fixwire check --config fixwire.toml   # validate before binding
fixwire serve --config fixwire.toml   # accept sessions
```

Start with **[Getting started](getting-started.md)**, read the
**[Concepts](concepts/index.md)** to see how each part fits together, or jump
straight to the **[API reference](api/index.md)**.
