#!/usr/bin/env bash
#
# Run a FIX 4.4 session between QuickFIX/J and FIXwire.
#
#   ./interop/run.sh            # plaintext TCP
#   ./interop/run.sh tls        # mTLS: the client presents a certificate
#
# Both sides run in Docker on a private network, so this needs Docker. The
# first run builds the QuickFIX/J initiator and downloads its dependencies
# from Maven Central. This is a manual release check, not part of pytest.

set -euo pipefail

MODE="${1:-plaintext}"
case "$MODE" in
  plaintext|tls) ;;
  *)
    echo "usage: $0 [plaintext|tls]" >&2
    exit 2
    ;;
esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
NETWORK="fixwire-interop-$$"
SERVER="fixwire-interop-server-$$"
CERTS="$WORK/certs"
mkdir -p "$CERTS"

cleanup() {
  docker rm -f "$SERVER" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}

on_error() {
  echo "==> FIXwire server log" >&2
  docker logs "$SERVER" >&2 2>&1 || true
}

trap cleanup EXIT
trap on_error ERR

echo "==> building the FIXwire and QuickFIX/J images"
docker build -q -t fixwire:interop "$ROOT" >/dev/null
docker build -q -t fixwire-interop-quickfixj "$ROOT/interop/quickfixj" >/dev/null

docker network create "$NETWORK" >/dev/null

# --- configuration -------------------------------------------------------

server_toml="$WORK/fixwire.toml"
cat > "$server_toml" <<EOF
[transport]
kind = "tcp"
host = "0.0.0.0"
port = 9876

[session]
sender_comp_id = "VENUE"
target_comp_id = "CLIENT"
heartbeat_interval = 5

[server]
require_tls = $([ "$MODE" = "tls" ] && echo true || echo false)

[health]
enabled = true
host = "0.0.0.0"
port = 8080

[log]
level = "DEBUG"
EOF

initiator_cfg="$WORK/initiator.cfg"
cat > "$initiator_cfg" <<EOF
[DEFAULT]
ConnectionType=initiator
ReconnectInterval=1
FileStorePath=/tmp/quickfixj/store
FileLogPath=/tmp/quickfixj/log
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary=FIX44.xml
SocketConnectHost=$SERVER
SocketConnectPort=9876
EOF

if [ "$MODE" = "tls" ]; then
  echo "==> generating certificates"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
    -keyout "$CERTS/ca.key" -out "$CERTS/ca.pem" \
    -subj "/CN=fixwire-interop-ca" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" >/dev/null 2>&1
  openssl req -new -newkey rsa:2048 -nodes \
    -keyout "$CERTS/server.key" -out "$CERTS/server.csr" \
    -subj "/CN=$SERVER" \
    -addext "subjectAltName=DNS:$SERVER" \
    -addext "keyUsage=critical,digitalSignature,keyEncipherment" \
    -addext "extendedKeyUsage=serverAuth" >/dev/null 2>&1
  openssl x509 -req -in "$CERTS/server.csr" \
    -CA "$CERTS/ca.pem" -CAkey "$CERTS/ca.key" -CAcreateserial \
    -out "$CERTS/server.pem" -days 1 -copy_extensions copy >/dev/null 2>&1
  openssl req -new -newkey rsa:2048 -nodes \
    -keyout "$CERTS/client.key" -out "$CERTS/client.csr" \
    -subj "/CN=CLIENT" \
    -addext "keyUsage=critical,digitalSignature" \
    -addext "extendedKeyUsage=clientAuth" >/dev/null 2>&1
  openssl x509 -req -in "$CERTS/client.csr" \
    -CA "$CERTS/ca.pem" -CAkey "$CERTS/ca.key" -CAcreateserial \
    -out "$CERTS/client.pem" -days 1 -copy_extensions copy >/dev/null 2>&1
  openssl pkcs12 -export -in "$CERTS/client.pem" -inkey "$CERTS/client.key" \
    -name client -out "$CERTS/client.p12" -passout pass:changeit
  # OpenSSL's cert-only PKCS12 has no key entries, which Java's trust store
  # reports as "trustAnchors must be non-empty". Import through keytool.
  docker run --rm -v "$CERTS:/certs" eclipse-temurin:21-jdk \
    keytool -importcert -noprompt -alias ca -file /certs/ca.pem \
    -keystore /certs/truststore.p12 -storetype PKCS12 \
    -storepass changeit >/dev/null

  cat >> "$server_toml" <<EOF

[transport.tls]
ca_file = "/certs/ca.pem"
cert_file = "/certs/server.pem"
key_file = "/certs/server.key"
require_client_cert = true
EOF

  cat >> "$initiator_cfg" <<EOF
SocketUseSSL=Y
SocketKeyStore=/certs/client.p12
SocketKeyStorePassword=changeit
KeyStoreType=PKCS12
SocketTrustStore=/certs/truststore.p12
SocketTrustStorePassword=changeit
TrustStoreType=PKCS12
EndpointIdentificationAlgorithm=HTTPS
EOF
fi

cat >> "$initiator_cfg" <<EOF

[SESSION]
BeginString=FIX.4.4
SenderCompID=CLIENT
TargetCompID=VENUE
HeartBtInt=5
EOF

# --- run -----------------------------------------------------------------

echo "==> starting FIXwire ($MODE)"
docker run -d --name "$SERVER" --network "$NETWORK" \
  -v "$server_toml:/etc/fixwire/fixwire.toml:ro" \
  -v "$CERTS:/certs:ro" \
  fixwire:interop serve --config /etc/fixwire/fixwire.toml >/dev/null

echo "==> waiting for readiness"
ready=0
for _ in $(seq 1 30); do
  if docker run --rm --network "$NETWORK" fixwire:interop \
      healthcheck --url "http://$SERVER:8080/health/ready" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then
  echo "server did not become ready" >&2
  docker logs "$SERVER" >&2 || true
  exit 1
fi

echo "==> running the QuickFIX/J initiator"
docker run --rm --network "$NETWORK" \
  -v "$initiator_cfg:/app/initiator.cfg:ro" \
  -v "$CERTS:/certs:ro" \
  fixwire-interop-quickfixj | tee "$WORK/initiator.out"

# --- assertions ----------------------------------------------------------

grep -q "INTEROP logon" "$WORK/initiator.out"
grep -q "INTEROP logout" "$WORK/initiator.out"

docker logs "$SERVER" >"$WORK/server.out" 2>&1
grep -q "session.logon_received" "$WORK/server.out"
grep -q "session.logout_received" "$WORK/server.out"

echo "==> server events"
grep -E "session\.(logon_received|logout_received|message_received)" \
  "$WORK/server.out" | tail -n 6

if grep -Eq "msg_type='?0'?" "$WORK/server.out"; then
  echo "==> heartbeat observed"
else
  echo "warning: no Heartbeat observed in the server log" >&2
fi

echo "interop passed: $MODE"
