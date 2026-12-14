#!/usr/bin/env bash
# Ordered migration to front-proxy mode (idempotent). Use --rollback to undo.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

ROLLBACK=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --rollback) ROLLBACK=1; shift ;;
    -h|--help)
      echo "Usage: $(basename "$0") [--rollback]" >&2
      exit 0
      ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

BIND_IP="${GOBLIN_BIND_IP:-}"
ENV_POINTER="${ROOT}/.env.goblin-proxy-migrate.pointer"
PROXY_NAME="goblin-proxy"
SESSION_NET="${GOBLIN_SESSION_NETWORK:-goblin-sessions}"
PROXY_NET="${GOBLIN_PROXY_NETWORK:-goblin-proxy}"

die() {
  echo "g0-migrate-to-proxy: $*" >&2
  exit 1
}

check_no_active_sessions() {
  if ! command -v curl >/dev/null 2>&1; then
    return 0
  fi
  local base="http://${BIND_IP}:${GOBLIN_HTTP_PORT:-8088}"
  local tok="${GOBLIN_OPERATOR_TOKEN:-}"
  if [[ -z "$tok" ]]; then
    return 0
  fi
  local active
  active="$(curl -fsS -H "Authorization: Bearer ${tok}" "${base}/v1/overview" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("active",0))' 2>/dev/null || echo 0)"
  if [[ "${active:-0}" -gt 0 ]]; then
    die "refusing: ${active} active session(s); drain or delete sessions first"
  fi
}

backup_env() {
  if [[ ! -f .env ]]; then
    die ".env missing"
  fi
  if [[ -f "$ENV_POINTER" ]]; then
    echo "keeping first backup $(cat "$ENV_POINTER")"
    return 0
  fi
  local ts dest
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  dest="${ROOT}/.env.goblin-proxy-migrate.${ts}.bak"
  cp -a .env "$dest"
  chmod 600 "$dest" 2>/dev/null || true
  echo "$dest" >"$ENV_POINTER"
  chmod 600 "$ENV_POINTER" 2>/dev/null || true
  echo "backed up .env → $dest"
}

set_proxy_enabled() {
  if grep -q '^GOBLIN_PROXY_ENABLED=' .env; then
    sed -i 's/^GOBLIN_PROXY_ENABLED=.*/GOBLIN_PROXY_ENABLED=true/' .env
  else
    echo "GOBLIN_PROXY_ENABLED=true" >>.env
  fi
}

set_https_port_443() {
  if grep -q '^GOBLIN_HTTPS_PORT=' .env; then
    sed -i 's/^GOBLIN_HTTPS_PORT=.*/GOBLIN_HTTPS_PORT=443/' .env
  else
    echo "GOBLIN_HTTPS_PORT=443" >>.env
  fi
  echo "set GOBLIN_HTTPS_PORT=443 (Caddy owns TLS on :443; control hop stays on :8088)"
  export GOBLIN_HTTPS_PORT=443
}

ensure_tls_env() {
  grep -q '^GOBLIN_TLS_CERT=' .env || die "GOBLIN_TLS_CERT not in .env (run scripts/g0-enable-tls-turn.sh first)"
  grep -q '^GOBLIN_TLS_KEY=' .env || die "GOBLIN_TLS_KEY not in .env"
}

recreate_session_network() {
  if docker network inspect "$SESSION_NET" >/dev/null 2>&1; then
    local has_range
    has_range="$(docker network inspect "$SESSION_NET" --format '{{json .IPAM.Config}}' | python3 -c 'import json,sys; c=json.load(sys.stdin); print(any((x or {}).get("IPRange") for x in (c if isinstance(c,list) else [c])))')"
    if [[ "$has_range" == "True" ]]; then
      echo "session network $SESSION_NET already has IPRange"
      return 0
    fi
    docker network rm "$SESSION_NET"
    echo "removed $SESSION_NET (missing IPRange)"
  fi
}

restart_control() {
  if systemctl is-active goblin-control >/dev/null 2>&1; then
    sudo systemctl restart goblin-control
  else
    echo "restart control manually: python3 -m control"
  fi
}

wait_overview_ok() {
  local base="http://${BIND_IP}:${GOBLIN_HTTP_PORT:-8088}"
  for _ in $(seq 1 30); do
    if curl -fsS "${base}/ca.crt" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  die "control did not answer on ${base} after restart"
}

migrate_forward() {
  [[ -n "$BIND_IP" ]] || die "GOBLIN_BIND_IP required"
  check_no_active_sessions
  backup_env
  ensure_tls_env
  set_proxy_enabled
  set_https_port_443

  recreate_session_network

  if ! docker network inspect "$PROXY_NET" >/dev/null 2>&1; then
    if systemctl is-active goblin-control >/dev/null 2>&1; then
      restart_control
      wait_overview_ok
    else
      python3 -m control &
      cpid=$!
      sleep 3
      kill "$cpid" 2>/dev/null || true
    fi
  fi
  docker network inspect "$PROXY_NET" >/dev/null 2>&1 || die "proxy network $PROXY_NET missing after control start"

  set -a
  # shellcheck disable=SC1091
  source .env
  set +a

  if ! bash "$ROOT/scripts/g0-enable-proxy.sh"; then
    die "g0-enable-proxy.sh failed"
  fi

  if [[ -x "$ROOT/scripts/g0-session-firewall.sh" ]]; then
    bash "$ROOT/scripts/g0-session-firewall.sh" || die "session firewall update failed"
  fi

  restart_control
  wait_overview_ok

  local hp="${GOBLIN_HTTPS_PORT:-443}"
  if ! curl -kfsS --max-time 5 "https://${BIND_IP}:${hp}/" >/dev/null; then
    die "HTTPS probe failed after migration"
  fi
  echo "migration complete: https://${BIND_IP}:${hp}/"
  echo "next: bash scripts/proxy-smoke.sh"
}

rollback() {
  check_no_active_sessions
  docker rm -f "$PROXY_NAME" >/dev/null 2>&1 || true
  if docker network inspect "$PROXY_NET" >/dev/null 2>&1; then
    docker network rm "$PROXY_NET" >/dev/null 2>&1 || true
  fi
  if [[ -f "$ENV_POINTER" ]]; then
    local bak
    bak="$(cat "$ENV_POINTER")"
    [[ -f "$bak" ]] || die "backup missing: $bak"
    cp -a "$bak" .env
    chmod 600 .env 2>/dev/null || true
    echo "restored .env from $bak"
  elif [[ -f .env ]]; then
    if grep -q '^GOBLIN_PROXY_ENABLED=' .env; then
      sed -i 's/^GOBLIN_PROXY_ENABLED=.*/GOBLIN_PROXY_ENABLED=false/' .env
    fi
  fi
  if [[ -x "$ROOT/scripts/g0-session-firewall.sh" ]]; then
    GOBLIN_PROXY_ENABLED=false bash "$ROOT/scripts/g0-session-firewall.sh" || true
  fi
  restart_control
  echo "rollback complete (session network unchanged; disable proxy mode)"
}

if [[ "$ROLLBACK" == 1 ]]; then
  rollback
else
  migrate_forward
fi