#!/usr/bin/env bash
# Start Caddy front proxy on GOBLIN_BIND_IP:443 (TLS in proxy only).
# Requires Docker Engine 25+ (29+ exercised for dual --network --ip).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

BIND_IP="${GOBLIN_BIND_IP:-}"
HTTPS_PORT="${GOBLIN_HTTPS_PORT:-443}"
CERT="${GOBLIN_TLS_CERT:-}"
KEY="${GOBLIN_TLS_KEY:-}"
PROXY_IP="${GOBLIN_PROXY_IP:-172.30.0.2}"
SESSION_NET="${GOBLIN_SESSION_NETWORK:-goblin-sessions}"
PROXY_NET="${GOBLIN_PROXY_NETWORK:-goblin-proxy}"
ROUTES_DIR="${GOBLIN_PROXY_ROUTES_DIR:-$ROOT/deploy/routes}"
RUN_DIR="${ROOT}/run"
PROXY_NAME="goblin-proxy"

PROXY_UID="$(id -u)"
PROXY_GID="$(id -g)"

fail() {
  echo "g0-enable-proxy: $*" >&2
  docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true
  exit 1
}

require_docker_version() {
  local raw major minor
  raw="$(docker version -f '{{.Server.Version}}' 2>/dev/null || true)"
  [[ -n "$raw" ]] || fail "docker not available"
  major="${raw%%.*}"
  minor="${raw#*.}"
  minor="${minor%%.*}"
  if [[ "${major:-0}" -lt 25 ]]; then
    fail "Docker Engine >= 25 required for goblin-proxy (dual --network --ip; tested on 29.x); got ${raw}"
  fi
}

if [[ -z "$BIND_IP" || "$BIND_IP" == "0.0.0.0" ]]; then
  fail "GOBLIN_BIND_IP must be set and not 0.0.0.0"
fi
if [[ -z "$CERT" || -z "$KEY" || ! -f "$CERT" || ! -f "$KEY" ]]; then
  fail "GOBLIN_TLS_CERT and GOBLIN_TLS_KEY must point to issued files"
fi

require_docker_version

CADDY_IMAGE="$(python3 - <<'PY'
from pathlib import Path
from control.infrastructure import caddy_image
print(caddy_image(Path("catalog/images.json")))
PY
)" || fail "could not resolve Caddy image from catalog/images.json infrastructure.caddy"

mkdir -p "$ROUTES_DIR" "$RUN_DIR"
chmod 750 "$RUN_DIR"
touch "$ROUTES_DIR/goblin-sessions.caddy"

if ! python3 -c "
from pathlib import Path
from control.proxy import render_caddyfile
text = render_caddyfile(bind_host='${BIND_IP}', https_port=int('${HTTPS_PORT}'))
Path('deploy/Caddyfile').write_text(text, encoding='utf-8')
print('wrote deploy/Caddyfile')
"; then
  fail "failed to render deploy/Caddyfile"
fi

docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true

if ! docker run -d --name "$PROXY_NAME" --restart unless-stopped \
  --user "${PROXY_UID}:${PROXY_GID}" \
  --cap-drop ALL \
  --cap-add NET_BIND_SERVICE \
  --sysctl net.ipv4.ip_unprivileged_port_start=0 \
  --security-opt no-new-privileges:true \
  --read-only \
  --tmpfs /tmp:exec,mode=1777 \
  --tmpfs "/data:uid=${PROXY_UID},gid=${PROXY_GID}" \
  --tmpfs "/config:uid=${PROXY_UID},gid=${PROXY_GID}" \
  --network "$SESSION_NET" --ip "$PROXY_IP" \
  --network "$PROXY_NET" \
  -p "${BIND_IP}:${HTTPS_PORT}:${HTTPS_PORT}" \
  -v "${CERT}:/etc/goblin/tls.crt:ro" \
  -v "${KEY}:/etc/goblin/tls.key:ro" \
  -v "$ROOT/deploy/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v "${ROUTES_DIR}:/etc/caddy/routes" \
  -v "${RUN_DIR}:/run/goblin" \
  "$CADDY_IMAGE"; then
  fail "docker run $PROXY_NAME failed"
fi

ready=0
for _ in $(seq 1 30); do
  if curl -kfsS --max-time 3 "https://${BIND_IP}:${HTTPS_PORT}/" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  fail "https://${BIND_IP}:${HTTPS_PORT}/ did not answer after start"
fi

code="$(curl -k -o /dev/null -s -w '%{http_code}' --max-time 5 "https://${BIND_IP}:${HTTPS_PORT}/s/does-not-exist/")"
if [[ "$code" != "404" && "$code" != "401" && "$code" != "403" ]]; then
  fail "expected 404/401/403 for unknown session, got $code"
fi

if docker run --rm --network "$SESSION_NET" alpine:3.20 wget -qO- --timeout=3 "http://${PROXY_IP}:2019/config/" 2>/dev/null; then
  fail "Caddy admin API reachable from session network on :2019"
fi

echo "goblin-proxy listening on https://${BIND_IP}:${HTTPS_PORT}/ (uid:gid ${PROXY_UID}:${PROXY_GID})"