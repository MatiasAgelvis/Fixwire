# Interop harness

Proves FIXwire's FIX 4.4 session layer against a third-party engine:
[QuickFIX/J](https://www.quickfixj.org/) 3.0.2. This is a manual release
check, not part of pytest: it builds two Docker images and speaks over a
real TCP socket.

## What it does

`run.sh` starts the shipped FIXwire image as an acceptor, then runs a small
QuickFIX/J initiator against it. It requires:

- `INTEROP logon` and `INTEROP logout` from QuickFIX/J;
- `session.logon_received` and `session.logout_received` in the FIXwire log;
- a Heartbeat (`msg_type=0`) between them, which FIXwire logs at `DEBUG`.

It exits non-zero if any of those is missing.

## Run

```sh
./interop/run.sh            # plaintext TCP
./interop/run.sh tls        # mTLS, client certificate required
```

Prerequisites: Docker, and network access on the first run (Maven Central
for QuickFIX/J). Java is not required on the host; the initiator is built in
a Maven image.

Expected tail:

```
INTEROP logon FIX.4.4:CLIENT->VENUE
INTEROP logout FIX.4.4:CLIENT->VENUE
INTEROP success
==> server events
... session.message_received       msg_type=A seq=1
... session.logon_received         sender=CLIENT target=VENUE
... session.message_received       msg_type=0 seq=2
... session.message_received       msg_type=5 seq=3
... session.logout_received
==> heartbeat observed
interop passed: plaintext
```

## How it works

- Both containers share a private Docker network; the initiator resolves the
  server by container name.
- The server configuration is generated into a temp directory: TCP 9876,
  health on `0.0.0.0:8080`, `heartbeat_interval = 5`, `DEBUG` logging.
- QuickFIX/J sends a Heartbeat after five quiet seconds; the harness waits
  seven before logging out.
- For `tls`, it generates a CA, a server certificate whose SAN is the
  container name, and a client certificate. FIXwire requires and verifies
  the client certificate. The QuickFIX/J side uses a PKCS12 keystore and
  truststore with `EndpointIdentificationAlgorithm=HTTPS`, so hostname
  verification is exercised too.
- Containers, the network, and the temp directory are removed on exit.

## Files

| Path | Purpose |
|---|---|
| `run.sh` | Orchestration and assertions |
| `quickfixj/pom.xml` | QuickFIX/J 3.0.2, shaded into one jar |
| `quickfixj/src/main/java/fixwire/interop/InteropInitiator.java` | Log on, wait past a heartbeat, log out, exit non-zero on failure |
| `quickfixj/Dockerfile` | Maven build stage, JRE runtime |

## Scope and limits

- FIX 4.4 over TCP. QuickFIX/J speaks TCP; FIXwire's WebSocket transport is
  covered by its own integration tests.
- One session, no application messages. A ResendRequest/gap-fill scenario is
  a natural follow-up.
- Not in CI: it needs Docker and a Maven download. Run it before a release
  and record the result in [the release checklist](../docs/RELEASE_CHECKLIST.md).
