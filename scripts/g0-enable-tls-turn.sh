#!/usr/bin/env bash
# Issue farm TLS + coturn. With GOBLIN_PROXY_ENABLED, Caddy uses these certs on :443 (not :8443).
# Never .78 / .79 / 0.0.0.0.
# HTTP :8088 stays for the sidecar hop. Session signaling uses the same cert.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/swg-vm-ed25519}"
HOST="${GOBLIN_IP:-192.168.122.80}"
USER="${GOBLIN_SSH_USER:-goblin}"
REMOTE="${GOBLIN_REMOTE_DIR:-/home/goblin/goblin}"

if [[ "$HOST" == "192.168.122.78" || "$HOST" == "192.168.122.79" || "$HOST" == "0.0.0.0" ]]; then
  echo "refusing bind/deploy IP $HOST" >&2
  exit 1
fi

SSH=(ssh -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$USER@$HOST")

"${SSH[@]}" "mkdir -p '$REMOTE/scripts' '$REMOTE/certs'"
scp -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  "$ROOT/scripts/issue-goblin-ca.sh" "$USER@$HOST:$REMOTE/scripts/issue-goblin-ca.sh"
scp -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  "$ROOT/scripts/g0_turn_env_update.py" "$USER@$HOST:$REMOTE/scripts/g0_turn_env_update.py"
scp -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  "$ROOT/scripts/g0_turn_verify.py" "$USER@$HOST:$REMOTE/scripts/g0_turn_verify.py"
scp -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  "$ROOT/scripts/g0_coturn_conf_acl.sh" "$USER@$HOST:$REMOTE/scripts/g0_coturn_conf_acl.sh"
"${SSH[@]}" "HOST='$HOST' REMOTE='$REMOTE' bash -s" <<'REMOTE'
set -euo pipefail
cd "$REMOTE"
umask 077
chmod +x scripts/issue-goblin-ca.sh scripts/g0_coturn_conf_acl.sh
HOST="$HOST" CERTS_DIR="$REMOTE/certs" ./scripts/issue-goblin-ca.sh

python3 scripts/g0_turn_env_update.py --env .env --host "$HOST" --remote "$REMOTE"

read_env() {
  local key="$1"
  grep -E "^${key}=" .env | head -1 | cut -d= -f2- | tr -d '"'
}

TURN_SECRET="$(read_env GOBLIN_TURN_SECRET)"
if [[ -z "$TURN_SECRET" || ${#TURN_SECRET} -lt 16 ]]; then
  echo "GOBLIN_TURN_SECRET missing or too short in .env" >&2
  exit 1
fi

TURN_PEER_RANGE="$(python3 - <<'PY'
import ipaddress
from pathlib import Path
subnet = "172.30.0.0/24"
p = Path(".env")
if p.exists():
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("GOBLIN_SESSION_SUBNET="):
            subnet = line.split("=", 1)[1].strip() or subnet
            break
net = ipaddress.ip_network(subnet, strict=False)
print(f"{net.network_address}-{net.broadcast_address}")
PY
)"

COTURN_DIR="$REMOTE/coturn"
mkdir -p "$COTURN_DIR"
chmod 700 "$COTURN_DIR"
CONF="$COTURN_DIR/turnserver.conf"
TURN_MARKER="$(python3 - <<'PY'
import secrets
print(secrets.token_hex(8))
PY
)"
umask 077
cat >"$CONF" <<EOF
listening-port=3478
fingerprint
lt-cred-mech
use-auth-secret
static-auth-secret=${TURN_SECRET}
realm=goblin
server-name=goblin
external-ip=${HOST}
min-port=49160
max-port=49200
no-cli
no-tls
no-dtls
no-multicast-peers
no-loopback-peers
denied-peer-ip=0.0.0.0-0.255.255.255
denied-peer-ip=10.0.0.0-10.255.255.255
denied-peer-ip=100.64.0.0-100.127.255.255
denied-peer-ip=127.0.0.0-127.255.255.255
denied-peer-ip=169.254.0.0-169.254.255.255
denied-peer-ip=172.16.0.0-172.31.255.255
denied-peer-ip=192.168.0.0-192.168.255.255
allowed-peer-ip=${TURN_PEER_RANGE}
EOF
./scripts/g0_coturn_conf_acl.sh "$CONF"

g0_turn_teardown() {
  docker rm -f goblin-turn >/dev/null 2>&1 || true
}

docker rm -f goblin-turn >/dev/null 2>&1 || true
docker run -d --name goblin-turn --restart unless-stopped \
  --security-opt no-new-privileges:true \
  --label goblin.turn.marker="$TURN_MARKER" \
  -p "${HOST}:3478:3478/udp" \
  -p "${HOST}:3478:3478/tcp" \
  -p "${HOST}:49160-49200:49160-49200/udp" \
  -v "${CONF}:/etc/coturn/turnserver.conf:ro" \
  coturn/coturn:4.6.2 \
  -n --log-file=stdout -c /etc/coturn/turnserver.conf

sleep 2
turn_logs="$(docker logs goblin-turn 2>&1 | tail -80 || true)"
if echo "$turn_logs" | grep -q 'Cannot find config file'; then
  echo "coturn started without readable config (check config mode/group)" >&2
  g0_turn_teardown
  exit 1
fi
if ! docker exec goblin-turn test -r /etc/coturn/turnserver.conf; then
  echo "coturn user cannot read mounted turnserver.conf" >&2
  g0_turn_teardown
  exit 1
fi
TURN_VERIFY_SECRET="$(mktemp)"
trap 'rm -f "$TURN_VERIFY_SECRET"' EXIT
printf '%s' "$TURN_SECRET" >"$TURN_VERIFY_SECRET"
chmod 600 "$TURN_VERIFY_SECRET"
if ! python3 scripts/g0_turn_verify.py --host "$HOST" --secret-file "$TURN_VERIFY_SECRET"; then
  echo "TURN fail-closed verification failed" >&2
  g0_turn_teardown
  exit 1
fi

sudo systemctl restart goblin-control.service
REMOTE

echo "TLS certs in certs/ for Caddy :443 (see scripts/g0-enable-proxy.sh). TURN turn:${HOST}:3478  hop HTTP http://${HOST}:8088/"
echo "Session users: http://${HOST}:8088/ca.crt  (Goblin CA, not Amastan cert-rotator)."