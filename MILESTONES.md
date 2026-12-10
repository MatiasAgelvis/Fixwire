# Milestones — FIXwire V1.0

> **Project framing:** Banking-grade, single-developer FIX 4.4 engine.
> "Sea-worthy" — installable and runnable by a financial institution at V1.0.
> No shortcuts that compromise correctness, even if they would let us ship faster.
>
> This file is the **long-term roadmap**. For short-term backlog, see `TODO.md`.
> For confirmed bugs and known debt, see `docs/KNOWN_ISSUES.md`.

---

## Principles

These are non-negotiable. Every milestone, every PR, every test reference flows from them.

1. **Strict by default.** Fail closed on bad input. Strict mode is the production mode.
2. **Sequence numbers are sacred.** Every outgoing message carries the right seq; every incoming seq is verified; persistence survives restart.
3. **Heartbeats follow the FIX 4.4 spec.** Timing, TestRequest enforcement, and disconnect-on-timeout are exact, not approximate.
4. **Errors are recoverable.** Retries with backoff are first-class, not an afterthought.
5. **Logs are auditable, secrets are not.** Every state transition logged; no PII or credentials in messages.
6. **Tests are the proof of sea-worthiness.** Exhaustive coverage at the unit and integration level; conformance tested against the FIX 4.4 specification.
7. **Backward compatibility is a feature.** Anything deferred to V1.x ships behind a clean extension point — never as silent debt.

---

## Testing Bar Scale

Every milestone declares which level it aims at. Level must be **proven via the test suite**, not asserted in prose.

| Level | What it means | How it's measured |
|---|---|---|
| **A** | Exhaustive unit tests (nominal + every failure path) **+** happy-path integration | Per-function failure matrix; one E2E test proving the path works end to end |
| **B** | A + chaos integration suite. Inject: gaps, duplicate seq, out-of-order, heartbeat timeout, malformed checksum, mid-stream disconnect, slow consumer, replay attack | Each chaos scenario is its own named test that passes deterministically |
| **C** (target) | B + conformance to FIX 4.4 spec. Cross-check message semantics against the official spec | Spec cross-check matrix: every spec requirement maps to a test name; no requirement without a test |

**V1.0 target: Level C ideally, Level B minimum.** M1–M5 must reach Level B as a floor; M6 raises to Level C.

---

## Status Legend

| Symbol | Meaning |
|---|---|
| ✅ | Done — meets its test bar, merged to `develop` |
| 🚧 | In progress — active branch, not yet merged |
| ⏸️ | Blocked — waiting on a dependency or decision |
| [ ] | Todo — not started |

---

## Milestone Roadmap to V1.0

| # | Milestone | Test bar | Status | Notes |
|---|---|---|---|---|
| M0 | Foundations (core protocol + transport) | A | ✅ Done | message, parser, factory, session — protocol logic |
| M1 | Engine architecture (extract `FIXSessionRunner`, wire transport) | A | ✅ Done | `FIXSessionRunner` + reader/writer tasks + lifecycle; design doc in `docs/design/session-transport.md` |
| M2 | Protocol hardening (seq verify, heartbeat, reject, gap-fill) | B | ✅ Done | Sequence integrity and incoming verification, heartbeat/TestRequest timing, teardown drain, strict parser default. Tagged `M2`. |
| M3 | Resilience (reconnect, persistence, audit logging) | B | ✅ Done | Reconnect with jittered backoff, pluggable `SequenceStore`, write-ahead outbox, callback isolation, bounded queues, audit-log spec with enforcement, graceful shutdown. Bar B covered by `tests/unit/test_chaos.py`. Inbound queue deferred (`TODO.md`). |
| M4 | Security (WSS, TLS, no-secret-in-logs) | B | ✅ Done | `TLSConfig` with verification on by default, mTLS both directions, `require_tls` admission, transports report security posture, credential redaction, review checklists in `docs/M4_REVIEW_CHECKLISTS.md`. WSS and mTLS round-trips pass in `tests/integration/test_tls.py`. Merged. |
| M5 | Full resend (real replay, not just GapFill) | B | ✅ Done | Outbox replay: original MsgSeqNum with `PossDupFlag=Y`/`OrigSendingTime`, gap-fill over admin, pruned, and corrupt entries, atomic sequence-safe burst. Time-bounded pruning deferred (`TODO.md`). |
| M6 | FIX 4.4 conformance & roles (accept + initiate) | **C** | ✅ Done | `SessionRole` + role-gated lifecycle, role-dispatched Logon (no duplicate-Logon race); session-layer validation complete through `OrigSendingTime`, `PossResend`, inbound value/format errors (reason 5 and 6), BeginString version policy, and the application-schema boundary. `docs/FIX44_CONFORMANCE.md`: **56 covered, 0 partial, 0 missing**. Tagged `M6` at the closing merge `ea99e35`. |
| M7 | V1.0 release (TCP transport, packaging, docs, CI, signing) | C | ✅ Done | FIX-over-TCP, `fixwire serve`/`check`/`healthcheck`/`--version`, validated TOML + environment config, `[storage]` and `[log]` sinks, `/health/live` + `/health/ready`, distroless Debian 13 image with `HEALTHCHECK`, CI on 3.11/3.12/3.13 (lint, types, tests, wheel, container), dependency audit + Trivy, distribution and image SBOMs, README/OPERATIONS/CHANGELOG, INSTALL/TROUBLESHOOTING/VERSIONING, demo harness. Signed release workflow publishes to PyPI + GHCR, multi-arch (amd64/arm64), modern sigstore bundles; interop against the published image passes (QuickFIX/J, plaintext + mTLS). |

---

## M0 — Foundations ✅ Done

**Goal:** Provide the building blocks the rest of the project depends on.

**Deliverables:**
- ✅ `FIXMessage` — protocol-typed message with serialization + convenience properties
- ✅ `FIXParser` — strict-mode default; binary safe; validates checksum
- ✅ `FIXMessageFactory` — session-message creators (Logon, Logout, Heartbeat, TestRequest, Resend, Reject, SequenceReset)
- ✅ `Transport` Protocol and `WebSocketTransport` (client) / `WebSocketTransportAdapter` (server-side) / `WebSocketServer`
- ✅ `SessionStatus` state machine and `SessionConfig`
- ✅ Tests at level A for each module
- ✅ Methodology documented (TDD, AAA, fixtures strategy in `TODO.md`)

**Test bar reached:** A.

**Known carryover:** see `docs/KNOWN_ISSUES.md`. The Transport layer still had typing/idempotency cleanup which was resolved in commit history; no open debt there.

---

## M1 — Engine Architecture (refactor + integration)

**Goal:** Wire the FIX protocol state machine to the transport via a dedicated middle layer. After M1, a session can send and receive real FIX messages over a real WebSocket.

**Scope:**
- Refactor `FIXSession` into a **pure protocol state machine**: no asyncio tasks, no transport references, no I/O concerns. Its data plane is `send(msg)` and `receive(raw_bytes)`; `connect()` / `disconnect()` remain as lifecycle hooks driven by the runner.
- Add **`FIXSessionRunner`** as the middle-layer coordinator that owns the transport and the I/O machinery.
- Inbound model: **push with task guards** (design doc, Decision 3). The runner's reader task feeds `transport.receive()` bytes straight into `session.receive()`; task guards catch exceptions, log, and move the session to `ERROR`. Backpressure rides on protocol flow control: while handlers run, the reader does not drain the socket, so TCP slows the peer. Messages are never buffered out of order or dropped.
- Outbound: writer task drains `FIXSession._send_queue` and pushes bytes through the transport.
- Lifecycle: `FIXSessionRunner.connect()`, `FIXSessionRunner.disconnect()`, with `FIXSessionRunner.reconnect()` prepared but unused until M3.
- Strict error handling: any unhandled exception in a reader/writer task → `session.status = ERROR`, transport closed, exception logged.
- WSS usable immediately (no client-cert auth yet — M4).

**Out of scope (deferred to later milestones, with explicit reason):**
- Sequence persistence (M3)
- Auto-reconnect (M3)
- Incoming sequence verification (M2)
- Spec timing for heartbeat/TestRequest (M2)
- Bounded inbound queue + depth gauge (M3 — scheduled deliverable, see M3 scope)
- TLS client cert auth (M4)

**Deliverables:**
- ✅ `FIXSessionRunner` class with documented public API
- ✅ `FIXSession` slimmed down (no `_heartbeat_task`, no transport reference, no I/O)
- ✅ Refactor test suite that proves the protocol layer works without I/O
- ✅ **One integration test:** two sessions over a real WebSocket exchange Logon → Heartbeat → Logout (`tests/integration/test_engine_e2e.py`)
- ✅ Design doc: `docs/design/session-transport.md` documenting architecture and decisions
- ✅ Branch: merged to `develop` as `feature/engine-architecture`

**Test bar reached:** A (exhaustive unit for protocol layer; one happy-path integration).

---

## M2 — Protocol Hardening

**Goal:** Make the protocol layer conform to FIX 4.4 at the message-semantics level.

**Scope:**
- **Incoming sequence number verification.** Every received message's `MsgSeqNum` (34) is compared against the expected next. Mismatch → `Reject` (3) in non-strict, `Logout` (5) in strict.
- **Heartbeat timing per FIX 4.4:** `heartbeat_interval × 1.2` grace window before declaring peer dead.
- **TestRequest enforcement.** If a TestRequest is unanswered within spec window → log warning, escalate to `ERROR` then disconnect.
- **Reject (3) handling** in `_handle_reject` per spec semantics.
- **GapFill** vs full resend decision: gap fill if sequence > expected within range; full resend request if out of range (prepares M5).
- **Strict mode**: `FIXParser(strict_mode=True)` is the **default constructor**, not an opt-in.
- **Datetime fix.** `datetime.utcnow()` (deprecated in 3.12) → `datetime.now(timezone.utc)` or `datetime.now(UTC)` — done across the whole codebase, not just the new code.

**Deliverables:**
- Incoming sequence verifier with reject/logout behavior
- Heartbeat monitor with spec timing
- TestRequest enforcement with disconnect escalation
- Reject/gap-fill conformance tests
- Strict default across the parser
- Datetime migration

**Test bar reached:** B. Each protocol-level failure mode has its own named test.

---

## M3 — Resilience & Recovery

**Goal:** Survive process restart and transient network loss without operator intervention.

**Scope:**
- **`SequenceStore` protocol.** Pluggable, with in-memory and file-backed implementations. The in-memory store is the `SessionConfig` default, so a fresh process starts at zero unless the application opts into file storage. Saves are write-ahead with atomic replace; `fsync` is opt-in.
- **Reconnection with exponential backoff.** `FIXSessionRunner.reconnect(Strategy)` with `max_retries` and base `retry_delay`; honors `config.max_retries` and `config.retry_delay` from `SessionConfig`.
- **Crash-safe outbox** (foundation for M5). Outbound messages persisted before they hit the wire; restored on reconnect. *(Shipped: pluggable `Outbox` with in-memory and append-only journal implementations; `send()` persists before queueing, sequence first so a crash leaves a gap rather than a reused number. Replay on `ResendRequest` lands with M5.)*
- **Audit logging.** Every state transition, every msg in/out, every error — structured via `structlog`, levels correct (DEBUG for message traces, INFO for lifecycle, WARNING for recoverable, ERROR for sessions-ending, no CRITICAL). *(Shipped: `docs/AUDIT_LOGGING.md` defines the taxonomy and level meanings; `tests/unit/test_logging_taxonomy.py` enforces it and cross-checks the catalogue both ways.)*
- **Bounded inbound queue** (the M1 deferral lands here). Depth-bounded queue between transport and session, with queue-full policy: block with timeout → `ERROR` — **never drop**; sequence integrity is inviolable. Exposes queue depth for observability. *(Deferred — see `TODO.md` under Backpressure: nothing slow sits between transport and session now that app callbacks run off the receive path.)*
- **App callback isolation.** `on_message` callbacks must never block protocol handling (heartbeat/TestRequest responses). Hand off to their own task so a slow app degrades itself, not the session. *(Shipped: the runner owns an ordered callback task fed by a sync dispatcher; the queue is bounded and overflow fails the session rather than dropping events.)*
- **Time shutdown.** Clean shutdown on SIGTERM — graceful logout first, then transport close. *(Shipped: `fixwire.shutdown.GracefulShutdown` handles SIGTERM/SIGINT and runs stop callbacks in order with a per-step bound; `FIXServer.stop(timeout=...)` tears sessions down concurrently, so shutdown costs one `logout_timeout` rather than one per session.)*

**Deliverables:**
- `SequenceStore` interface + `FileSequenceStore` + `InMemorySequenceStore` (the latter for tests)
- Reconnect logic with exponential backoff (jittered)
- Outbox storage interface
- Audit log spec (event names, payloads, retention policy)
- Graceful shutdown

**Test bar reached:** B. Chaos scenarios for: process crash mid-message, network drop mid-stream, restart with persisted seq. *(Covered by `tests/unit/test_chaos.py`.)*

---

## M4 — Security

**Goal:** Encryption and certificate handling suitable for a financial institution.

**Scope:**
- **WSS first-class.** `WebSocketTransport` accepts `wss://` URLs; cert validation configurable (default: required).
- **TLS client certificate authentication** (mutual TLS) for FIX-over-TLS scenarios. Server-side: require client cert. Client-side: present cert.
- **Configurable CA bundle** for verification (system default, custom path, or disable for test environments).
- **No secrets in logs.** Audit of all `logger.info/warning/error` calls to verify no `sender_comp_id`/`target_comp_id` combos reveal anything beyond what's spec-public, no cert/keys/passwords in any log line.
- **Error message review.** No internal stack traces or library names in messages returned to the network.

**Deliverables:**
- WSS round-trip integration test
- mTLS round-trip integration test (mutual TLS)
- Log audit checklist (signed off by hand)
- Error message review checklist

**Test bar reached:** B. WSS + mTLS have their own integration tests; log audit is a manual sign-off.

---

## M5 — Full Resend

**Goal:** Replace the placeholder GapFill in `_handle_resend_request` with real resend of original messages per FIX 4.4 spec.

**Scope:**
- **Outbox persistence** (foundation laid in M3, completed here). Every sent message body stored until acknowledged or pruned.
- **Resend request handling.** On receiving ResendRequest (2), replay original messages from the outbox in order. If a message isn't available (e.g. never sent), send SequenceReset-GapFill (4, 123=Y) with appropriate NewSeqNo.
- **End-of-resend semantics.** Session sends `EndOfResend` (marker via SequenceReset with `NewSeqNo = last + 1`) per spec.
- **Time-bounded outbox pruning.** Configurable retention (default: configurable per session; sane production default).

**Deliverables:**
- Outbox-backed resend implementation
- Spec-compliant GapFill decision logic
- Tests for: resend a single message, resend a range, resend with missing messages (GapFill)

**Test bar reached:** B.

---

## M6 — FIX 4.4 Conformance & Roles

**Goal:** Conform to the FIX 4.4 specification. Add the missing session role(s) and prove conformance against the spec document.

**Scope:**
- **Accept-session role (server-side).** The accept path exists (`FIXSessionRunner.accept()` plus `FIXServer.serve_connection()`), but the role is still implicit. Add a `role: SessionRole` field in `SessionConfig` and make behaviour conditional on it. Server accepts incoming Logons, validates credentials, responds.
- **Initiate-session role (client-side).** Already supported but formalized as `SessionRole.INITIATOR`.
- **Spec cross-check matrix.** A doc (`docs/FIX44_CONFORMANCE.md`) listing every FIX 4.4 requirement with a test name that proves it. No requirement without a named test.
- **Full conformance test suite.** Each requirement → a passing test. The suite is the artifact a bank runs in CI before installing.
- **Logout handshake conformance.** Server-initiated logout and client-initiated logout both follow spec timing.
- **PossDup / PossResend flag handling** (prepares reload semantics).

**Deliverables:**
- `SessionRole` enum and conditional behavior in session
- Accept-session path (server message handler)
- `docs/FIX44_CONFORMANCE.md` matrix
- Conformance test suite

**Test bar reached:** **C**. This is where V1.0 reaches the target test bar.

---

## M7 — V1.0 Release ✅ Done

**Goal:** A banking institution can install and run the engine.

**Scope:**

#### Transports (before everything else)
- **FIX over TCP, both directions.** `TcpTransport` (dial) plus a TCP listener that hands each accepted connection to `FIXServer.serve_connection()`. Reuses `TLSConfig` for TLS; `Transport.security` reports what was negotiated, never what was configured.
- **Why first.** A counterparty connects over TCP. Until the shipped artifact accepts one, "a banking institution can install and run the engine" is untrue: the WebSocket-only stack is a message library, not a deployable FIX engine. Adding TCP after 1.0 would make an interoperability requirement look like a feature.
- **Bar proven by.** `tests/unit/test_tcp_transport.py` (byte movement, EOF as an error, TLS posture, listener lifecycle) and `tests/integration/test_tcp_e2e.py` (Logon → Heartbeat → Logout over TCP, and the same over TLS). The conformance matrix stays session-layer by its own scope statement, so transport proof lives here rather than in a new row.

#### Entry point
- **`fixwire serve` and `fixwire check`.** One TOML file, `FIXWIRE_*` environment overrides, flags last. The configuration is validated before a socket is bound, and `check` prints what `serve` would use — including whether the TLS files are usable.
- **Status endpoint.** `GET /health/live` and `/health/ready` for the container `HEALTHCHECK`; readiness reports the listener and the session count.
- **Configuration reference.** `docs/CONFIGURATION.md` tracks the schema. A knob that is not documented does not exist.

#### Packaging
- **Wheel.** `pyproject.toml` cleanup; `pip install fixwire` works on Python 3.11+.
- **Versioning policy** documented (`docs/VERSIONING.md`) following semver with a clear deprecation contract.
- **CHANGELOG.md** following Keep a Changelog format.
- **Migration notes** for any pre-V1.0 consumers (none yet, but the artifact exists).

#### Containerization
- **Multi-arch image.** `linux/amd64` and `linux/arm64`, published side by side.
- **Minimal base.** Distroless or equivalent — no shell, no package manager, no `apt`.
- **Non-root user.** Image runs as a fixed non-root UID; no privilege escalation possible.
- **Reproducible builds.** Same source + same build inputs = bit-identical image digest.
- **Pinned tags.** `v1.0.0`, `1.0`, `1.0.0-amd64` etc. **No `latest` tag.** Releases are immutable.
- **Image size budget.** < 200 MB compressed for the runtime image (track in CI; fail if exceeded).
- **Healthcheck.** `HEALTHCHECK` baked into the Dockerfile or `compose`-level default that maps to the engine's status endpoint.

#### Supply-chain security
- **SBOM** generated for every release (CycloneDX or SPDX), attached to the GitHub release and the container registry.
- **Vulnerability scanning** in CI (Trivy or Grype). Build fails on `HIGH`/`CRITICAL` for any base image or dependency CVE.
- **Image signing.** Sigstore/cosign signatures on every published tag; verifiable by anyone.
- **Wheel signing.** Signed wheel metadata; verifiability documented in `INSTALL.md`.

#### Documentation set
- **`INSTALL.md`** — install (wheel, docker run, docker-compose).
- **`CONFIGURATION.md`** — every config field, defaults, overrides, examples for common deployments.
- **`OPERATIONS.md`** — startup, shutdown, log interpretation, alerting hooks.
- **`TROUBLESHOOTING.md`** — common failures with diagnostic steps.
- **Migration notes** for pre-V1.0 users (none today; the artifact exists).

#### CI/CD pipeline
- GitHub Actions matrix: lint (`ruff`), typecheck (`mypy`), full test suite, conformance suite, coverage gate, build artifact, sign, publish.
- Branch protection on `main` and `develop` requires green CI.
- Coverage gate enforced in CI for `src/fixwire/core/` and `src/fixwire/transport/`.

#### Final sign-off
- **Final security review.** Checklist covering M2 (seq verify), M4 (TLS, no-secret logs).
- **Manual run-through** of `INSTALL.md` and `OPERATIONS.md` on a fresh machine by someone other than the author.
- **V1.0 tag** on `main` after all sign-off criteria are ticked.

**Deliverables:**
- FIX-over-TCP support: a counterparty connects to the shipped artifact
- Signed wheel on PyPI; signed multi-arch images on a container registry
- SBOMs published alongside each release
- Complete `docs/` set
- CI green on every commit
- V1.0 tag on `main`

**Test bar reached:** C.

---

## V1.0 Sign-Off Criteria

V1.0 ships when **all** of the following hold:

- [x] M1, M2, M3, M4, M5, M6, M7 all ✅
- [x] Test suite runs green on a clean clone: `mise run test`
- [x] Coverage on `src/fixwire/core/` and `src/fixwire/transport/` ≥ 95%
- [x] No open entries in `docs/KNOWN_ISSUES.md` under "Bugs" category
- [x] `docs/FIX44_CONFORMANCE.md` exists and every requirement row maps to a passing test name
- [x] An external FIX 4.4 client connects over TCP to the shipped artifact and completes Logon → Heartbeat → Logout, by hand rather than under pytest
- [x] All four tools (`ruff`, `mypy`, `pytest`, `uv-audit`) clean in CI
- [x] Signed wheel on PyPI; signed image on registry
- [ ] Manual run-through of `INSTALL.md`, `OPERATIONS.md` on a fresh machine by someone other than the author

---

## Beyond V1.0 — Roadmap (Not in V1.0 scope)

These are deferred from V1.0 because they are **deployment concerns** that a banking customer typically owns themselves. The engine must install into whatever infrastructure they have; it doesn't ship that infrastructure.

> Adding any item here to V1.0 requires a PR that updates this file and the V1.0 Sign-Off Criteria.

### Container orchestration
- **Helm chart** for Kubernetes deployment — generated from a chart that mirrors the Docker Compose layout.
- **Kubernetes manifests** (Deployment, Service, ConfigMap, Secret, NetworkPolicy) for the most common cloud platforms.
- **Pod-level hardening** — `securityContext`, `readOnlyRootFilesystem`, `runAsNonRoot`, `seccompProfile`, `capabilities.drop ALL`.

### Infrastructure as Code
- **Terraform / OpenTofu modules** for AWS, GCP, Azure — VPC, subnets, security groups, IAM, secrets manager wiring.
- **Ansible playbooks** for OS-level provisioning and configuration management.
- **Pulumi** TypeScript/Python module as an alternative to Terraform.
- **Multi-environment layouts** (dev/staging/prod) with parameterized modules and per-env backend configs.

### Observability stack
- **Prometheus exporter** built into the engine for: open sessions, message rate by type, sequence gaps detected, heartbeat latencies, queue depths.
- **Grafana dashboards** — one per major concern (sessions, throughput, errors, latency).
- **Alert rules** — pre-built alerting on: heartbeat violation, sequence gap > N, ERROR status duration > X seconds, ERROR rate / time, reconnect storm.
- **Structured logging sinks** — log routing adapters for common backends (Loki, Elasticsearch, Datadog).
- **OpenTelemetry traces** with FIX message correlation IDs; trace context propagated across the wire.
- **Runbook coverage** — every alert rule has a runbook section in `docs/RUNBOOKS.md`.

### Geo & resilience
- **Active-active failover** across data centers.
- **Session persistence across failover** — replays cleanly to the new peer using M5's outbox.
- **Dead-letter / quarantine queue** for messages that cannot be delivered or processed.

### Ecosystem
- **FIX 5.0+** support (spec compliance tracked separately).
- **FastAPI gateway layer** (already mentioned in `SPEC.md`); formalized as its own milestone once M5 ships.
- **Market / matching engine** (referenced in `KNOWN_ISSUES.md`) — separate product track; not a FIXwire dependency.

---

## Related Documents

- **`SPEC.md`** — protocol specification and architecture principles. Source of truth for **what** the engine does.
- **`TODO.md`** — short-term backlog for the current sprint. Source of truth for **immediate** work.
- **`docs/KNOWN_ISSUES.md`** — confirmed bugs and known debt. Source of truth for **what's broken or shaky**.
- **`docs/MILESTONE_TAGGING.md`** — which commit each milestone tag points at, and the cutoff rule. Source of truth for **what `M<n>` means in git**.
- **`docs/design/boundaries.md`** — core vs extension points vs applications. Source of truth for **what belongs in the engine** and what does not.
- **`docs/design/session-transport.md`** — architecture decision record for the M1 refactor. Source of truth for **why** the engine is shaped the way it is.
- **`docs/FIX44_CONFORMANCE.md`** (planned) — M6 deliverable. Source of truth for **what spec we conform to and how it's proven**.

---

## Update Discipline

This file is not aspirational — it's a **contract**. Changes are made by PR, not by edit. Every PR that closes a milestone or moves an item on this file must update it in the same PR. The diff on `MILESTONES.md` is part of the code review.
