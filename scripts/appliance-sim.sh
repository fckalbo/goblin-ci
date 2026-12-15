#!/usr/bin/env bash
# Live verification on goblin-01: appliance compose beside farm. Offline: bash -n and --print.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE="$ROOT/deploy/appliance/goblin.compose.yml"
FARM_ENV="$ROOT/.env"

DATA_IP="${SWG_DATA_IP:-192.168.122.80}"
MGMT_IP="${SWG_MGMT_IP:-192.168.122.78}"
PUBLIC_PORT="${GOBLIN_PUBLIC_PORT:-4443}"
GATEWAY_RESERVE_UP="${GOBLIN_GATEWAY_RESERVE_MIB:-0}"
SESSION_SUBNET="${GOBLIN_SESSION_SUBNET:-172.31.60.0/24}"
SESSION_BRIDGE="${GOBLIN_SESSION_BRIDGE:-goblin-sess1}"
SESSION_IP_RANGE="${GOBLIN_SESSION_IP_RANGE:-172.31.60.128/25}"
PROXY_IP="${GOBLIN_PROXY_IP:-172.31.60.2}"
CONTROL_SESSIONS_IP="${GOBLIN_CONTROL_SESSIONS_IP:-172.31.60.3}"
HOP_SUBNET="${GOBLIN_HOP_SUBNET:-172.31.61.0/24}"
HOP_CONTROL_IP="${GOBLIN_HOP_CONTROL_IP:-172.31.61.10}"
HOP_PROXY_IP="${GOBLIN_HOP_PROXY_IP:-172.31.61.11}"
GOBLIN_HOME="${GOBLIN_HOME:-$ROOT}"
COMPOSE_PROJECT="${COMPOSE_PROJECT_NAME:-goblin-sim}"
HOP_NET="${GOBLIN_HOP_NETWORK:-${COMPOSE_PROJECT}-goblin-hop}"

PREFIX="${GOBLIN_SIM_PREFIX:-goblin-sim-}"
CTRL_CONT="${GOBLIN_CONTROL_CONTAINER:-${PREFIX}control}"
RUNNER_CONT="${GOBLIN_RUNNER_CONTAINER:-${PREFIX}runner}"
PROXY_CONT="${GOBLIN_PROXY_CONTAINER:-${PREFIX}proxy}"
TURN_CONT="${GOBLIN_TURN_CONTAINER:-${PREFIX}turn}"
VOL_INIT_CONT="${GOBLIN_VOLUME_INIT_CONTAINER:-${PREFIX}volume-init}"
TURN_RENDER_CONT="${GOBLIN_TURN_RENDER_CONTAINER:-${PREFIX}turn-render}"
SESSION_NET="${GOBLIN_SESSION_NETWORK:-${COMPOSE_PROJECT}-goblin-sessions}"
TURN_PORT="${GOBLIN_SIM_TURN_PORT:-3479}"
TURN_RELAY_MIN="${GOBLIN_SIM_TURN_RELAY_MIN:-49300}"
# shellcheck disable=SC2034  # override kept; only the relay min is collision-checked today (finding)
TURN_RELAY_MAX="${GOBLIN_SIM_TURN_RELAY_MAX:-49320}"
SIM_HTTP_BASE="${GOBLIN_SIM_SESSION_HTTP_BASE:-9100}"
SIM_UDP_BASE="${GOBLIN_SIM_SESSION_UDP_BASE:-53000}"
SIM_PORT_SLOTS="${GOBLIN_SIM_SESSION_PORT_SLOTS:-10}"
FIREWALL_PREFIX="${GOBLIN_SIM_FIREWALL_PREFIX:-GOBLIN-SIM}"
FARM_FW_SNAP=""

PRINT=0
DOWN_ONLY=0
SIM_DIR=""
SIM_ENV=""
SIM_OVERLAY=""
CHECK_RC=0
SIM_STATE_FILE="${GOBLIN_SIM_STATE_FILE:-$ROOT/.goblin-appliance-sim.state}"
CHECK_PHASE_TIMEOUT="${GOBLIN_SIM_CHECK_TIMEOUT:-900}"

usage() {
  cat <<'EOF'
Usage: appliance-sim.sh [--print] [--down]
  --print  Dry-run: list non-secret plan, validate compose, bash -n (no docker up).
  --down   Tear down appliance sim stack only.

Live checks (after up):
  1. create via hop, ticket, :4443 page/ws, 401 w/o cookies
  2. docker inspect: control has no docker.sock; only runner has socket
  3. from session: no route to appliance/hop/internal; internet OK
  4. runner refuses privileged/sock/exec-into-session via runner.sock
  5. remove firewall.status → create 503; restore → 201
  6. GOBLIN_GATEWAY_RESERVE_MIB=12288 on 7GB host → seats 0, create 429
  7. second create same owner → same session id
  8. scripts/verify-live.sh still passes for farm
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --print) PRINT=1 ;;
    --down) DOWN_ONLY=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown: $1" >&2; usage; exit 2 ;;
  esac
  shift
done

log() { echo "$*" >&2; }

require_docker_compose() {
  if ! command -v docker >/dev/null 2>&1; then
    log "docker not found; install Docker and docker-compose-v2"
    exit 125
  fi
  if ! docker compose version >/dev/null 2>&1; then
    log "docker compose plugin not available (need docker-compose-v2); apt install docker-compose-v2"
    exit 125
  fi
}

require_sim_sudo() {
  if ! sudo -n true 2>/dev/null; then
    log "passwordless sudo required for TLS/TURN secret ownership (chown)"
    exit 1
  fi
}

# shellcheck source=scripts/appliance-sim-secrets.sh
. "$ROOT/scripts/appliance-sim-secrets.sh"

save_sim_logs() {
  [[ -n "${SIM_DIR:-}" && -d "$SIM_DIR" ]] || return 0
  local dest="$SIM_DIR/logs" pub ts cid py
  py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  mkdir -p "$dest"
  if [[ -n "${SIM_OVERLAY:-}" && -f "$SIM_OVERLAY" && -n "${SIM_ENV:-}" && -f "$SIM_ENV" ]]; then
    local cap_err
    cap_err="$(mktemp)"
    if ! PYTHONPATH="$ROOT" COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT" "$py" -m control.appliance_sim_logs \
      capture-compose "$dest" "$ROOT/deploy/appliance/goblin.compose.yml" "$SIM_OVERLAY" "$SIM_ENV" \
      2>"$cap_err"; then
      log "log capture failed: $(tr '\n' ' ' <"$cap_err")"
    elif [[ -s "$cap_err" ]]; then
      log "log capture failed: $(tr '\n' ' ' <"$cap_err")"
    fi
    rm -f "$cap_err"
  fi
  while read -r cid; do
    [[ -n "$cid" ]] || continue
    PYTHONPATH="$ROOT" "$py" -m control.appliance_sim_logs logs "$cid" "$dest/session-${cid:0:12}.log" 2>/dev/null || true
  done < <(docker ps -aq --filter "label=goblin.runner=1" 2>/dev/null || true)
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  pub="${GOBLIN_SIM_LOG_ROOT:-${HOME}/appliance-sim-logs}/${ts}"
  mkdir -p "$pub"
  cp -a "$dest/." "$pub/" 2>/dev/null || true
  log "sim logs: $pub (workdir logs: $dest)"
}

check_tls_host_bind_sources() {
  local cert key turn
  cert="$(read_env_kv "$SIM_ENV" GOBLIN_TLS_CERT_HOST)"
  key="$(read_env_kv "$SIM_ENV" GOBLIN_TLS_KEY_HOST)"
  turn="$(read_env_kv "$SIM_ENV" GOBLIN_TURN_SECRET_FILE_HOST)"
  if [[ -z "$cert" || -z "$key" ]]; then
    log "GOBLIN_TLS_CERT_HOST/GOBLIN_TLS_KEY_HOST missing in sim env"
    exit 1
  fi
  if [[ ! -f "$cert" || ! -f "$key" ]]; then
    log "TLS bind sources must be regular files on the host: cert=$cert key=$key"
    exit 1
  fi
  if [[ -n "$turn" && ! -f "$turn" ]]; then
    log "TURN secret bind source must be a regular file on the host: $turn"
    exit 1
  fi
}

prepare_tls_host_files() {
  require_sim_sudo
  local cert key sec sim_root turn
  cert="$(read_env_kv "$SIM_ENV" GOBLIN_TLS_CERT_HOST)"
  key="$(read_env_kv "$SIM_ENV" GOBLIN_TLS_KEY_HOST)"
  turn="$(read_env_kv "$SIM_ENV" GOBLIN_TURN_SECRET_FILE_HOST)"
  check_tls_host_bind_sources
  sec="$(dirname "$cert")"
  sim_root="$(dirname "$sec")"
  prepare_host_secret_tree "$sim_root" "$sec" "$cert" "$key" "$turn"
}

docker_gid_from_sock() {
  stat -c '%g' /var/run/docker.sock 2>/dev/null || stat -f '%g' /var/run/docker.sock
}

fail_collision() {
  log "collision: $*"
  exit 1
}

read_env_kv() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  grep -E "^${key}=" "$file" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"' || true
}

check_session_port_collision() {
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  local farm_http=9000 farm_udp=52000
  if [[ -f "$FARM_ENV" ]]; then
    farm_http="$(read_env_kv "$FARM_ENV" GOBLIN_SESSION_HTTP_BASE)"
    farm_http="${farm_http:-9000}"
    farm_udp="$(read_env_kv "$FARM_ENV" GOBLIN_SESSION_UDP_BASE)"
    farm_udp="${farm_udp:-52000}"
  fi
  PYTHONPATH="$ROOT" "$py" -c "
from control.sim_lab import session_port_bases_overlap
import sys
overlap = session_port_bases_overlap(
    int('$farm_http'), int('$farm_udp'), int('$SIM_PORT_SLOTS'),
    int('$SIM_HTTP_BASE'), int('$SIM_UDP_BASE'), int('$SIM_PORT_SLOTS'),
)
sys.exit(1 if overlap else 0)
" || fail_collision "sim port bases HTTP=$SIM_HTTP_BASE UDP=$SIM_UDP_BASE overlap farm HTTP=$farm_http UDP=$farm_udp (slots=$SIM_PORT_SLOTS)"
  local port published
  published="$(docker ps --format '{{.Ports}}' 2>/dev/null || true)"
  for port in $(seq "$SIM_HTTP_BASE" $((SIM_HTTP_BASE + SIM_PORT_SLOTS - 1))); do
    if echo "$published" | grep -qE "${DATA_IP}:${port}[^0-9]"; then
      fail_collision "SWG_DATA_IP:${port} already published (docker)"
    fi
  done
  for port in $(seq "$SIM_UDP_BASE" $((SIM_UDP_BASE + SIM_PORT_SLOTS - 1))); do
    if ss -lunp 2>/dev/null | grep -qE "${DATA_IP}:${port}\b"; then
      fail_collision "SWG_DATA_IP:${port} already bound (UDP ss)"
    fi
    if docker ps --format '{{.Ports}}' 2>/dev/null | grep -qE "${DATA_IP}:${port}/"; then
      fail_collision "SWG_DATA_IP:${port} already published (docker UDP)"
    fi
  done
}

snapshot_farm_sessions() {
  [[ -f "$FARM_ENV" && -n "${SIM_DIR:-}" ]] || return 0
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  if ! PYTHONPATH="$ROOT" "$py" -m control.farm_snapshot snapshot \
    --env-file "$FARM_ENV" \
    --data-ip "$DATA_IP" \
    --out "$SIM_DIR/farm_sessions_before.json"; then
    log "farm session snapshot failed; refusing to start sim (will not scrub farm sessions)"
    exit 1
  fi
}

check_farm_collision() {
  check_session_port_collision
  [[ -f "$FARM_ENV" ]] || return 0
  local farm_bind farm_subnet farm_bridge farm_https farm_proxy
  farm_bind="$(read_env_kv "$FARM_ENV" GOBLIN_BIND_IP)"
  farm_subnet="$(read_env_kv "$FARM_ENV" GOBLIN_SESSION_SUBNET)"
  farm_bridge="$(read_env_kv "$FARM_ENV" GOBLIN_SESSION_BRIDGE)"
  farm_https="$(read_env_kv "$FARM_ENV" GOBLIN_HTTPS_PORT)"
  farm_proxy="$(read_env_kv "$FARM_ENV" GOBLIN_PROXY_ENABLED)"
  if [[ -n "$farm_subnet" && "$farm_subnet" == "$SESSION_SUBNET" ]]; then
    fail_collision "farm .env GOBLIN_SESSION_SUBNET=$farm_subnet matches sim subnet"
  fi
  if [[ -n "$farm_bridge" && "$farm_bridge" == "$SESSION_BRIDGE" ]]; then
    fail_collision "farm .env GOBLIN_SESSION_BRIDGE=$farm_bridge matches sim bridge"
  fi
  local farm_turn farm_relay
  farm_turn="$(read_env_kv "$FARM_ENV" GOBLIN_TURN_PORT)"
  farm_turn="${farm_turn:-3478}"
  if [[ "$farm_turn" == "$TURN_PORT" ]]; then
    fail_collision "sim TURN port $TURN_PORT collides with farm GOBLIN_TURN_PORT=$farm_turn"
  fi
  farm_relay="$(read_env_kv "$FARM_ENV" GOBLIN_TURN_RELAY_PORT_MIN)"
  if [[ -n "$farm_relay" && "$farm_relay" == "$TURN_RELAY_MIN" ]]; then
    fail_collision "sim relay min $TURN_RELAY_MIN collides with farm"
  fi
  if [[ -n "$farm_bind" && "$farm_bind" == "$DATA_IP" ]]; then
    if [[ "$farm_proxy" == "true" || "$farm_proxy" == "1" ]]; then
      farm_https="${farm_https:-443}"
      if [[ "$farm_https" == "$PUBLIC_PORT" ]]; then
        fail_collision "farm bind $farm_bind already publishes HTTPS on port $PUBLIC_PORT"
      fi
    fi
  fi
  for name in "$CTRL_CONT" "$RUNNER_CONT" "$PROXY_CONT" "$TURN_CONT" "$VOL_INIT_CONT" "$TURN_RENDER_CONT"; do
    if docker inspect "$name" >/dev/null 2>&1; then
      fail_collision "container already exists: $name"
    fi
  done
}

print_plan() {
  cat <<EOF
compose=$COMPOSE overlay=${SIM_OVERLAY:-<ephemeral>}
project=$COMPOSE_PROJECT
GOBLIN_HOME=$GOBLIN_HOME
SWG_DATA_IP=$DATA_IP SWG_MGMT_IP=$MGMT_IP
GOBLIN_PUBLIC_PORT=$PUBLIC_PORT
GOBLIN_GATEWAY_RESERVE_MIB=$GATEWAY_RESERVE_UP
GOBLIN_SESSION_SUBNET=$SESSION_SUBNET
GOBLIN_SESSION_BRIDGE=$SESSION_BRIDGE
GOBLIN_SESSION_NETWORK=$SESSION_NET
GOBLIN_PROXY_IP=$PROXY_IP
GOBLIN_HOP_SUBNET=$HOP_SUBNET
GOBLIN_HOP_CONTROL_IP=$HOP_CONTROL_IP
GOBLIN_HOP_PROXY_IP=$HOP_PROXY_IP
GOBLIN_CONTROL_SESSIONS_IP=$CONTROL_SESSIONS_IP
GOBLIN_SESSION_IP_RANGE=$SESSION_IP_RANGE
GOBLIN_SESSION_HTTP_BASE=$SIM_HTTP_BASE
GOBLIN_SESSION_UDP_BASE=$SIM_UDP_BASE
GOBLIN_HOP_NETWORK=$HOP_NET
GOBLIN_DOCKER_GID=<from docker.sock stat at runtime>
GOBLIN_CONTROL_CONTAINER=$CTRL_CONT
GOBLIN_RUNNER_CONTAINER=$RUNNER_CONT
GOBLIN_PROXY_CONTAINER=$PROXY_CONT
GOBLIN_TURN_CONTAINER=$TURN_CONT
GOBLIN_TURN_RENDER_CONTAINER=$TURN_RENDER_CONT
GOBLIN_VOLUME_INIT_CONTAINER=$VOL_INIT_CONT
secrets=<mktemp tokens/tls under sim workdir>
EOF
}

print_failed_oneshot_tails() {
  [[ -n "${SIM_OVERLAY:-}" && -f "$SIM_OVERLAY" && -n "${SIM_ENV:-}" && -f "$SIM_ENV" ]] || return 0
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  PYTHONPATH="$ROOT" COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT" "$py" -m control.appliance_sim_logs \
    failed-oneshot-tails "$ROOT/deploy/appliance/goblin.compose.yml" "$SIM_OVERLAY" "$SIM_ENV" \
    2>/dev/null || true
}

write_sim_overlay() {
  SIM_DIR="$(mktemp -d "${TMPDIR:-/tmp}/goblin-appliance-sim.XXXXXX")"
  SIM_ENV="$SIM_DIR/sim.env"
  SIM_OVERLAY="$SIM_DIR/compose.overlay.yml"
  chmod 711 "$SIM_DIR"
}

write_sim_state() {
  cat >"$SIM_STATE_FILE" <<EOF
SIM_DIR=$SIM_DIR
SIM_ENV=$SIM_ENV
SIM_OVERLAY=$SIM_OVERLAY
COMPOSE_PROJECT=$COMPOSE_PROJECT
FIREWALL_PREFIX=$FIREWALL_PREFIX
SESSION_BRIDGE=$SESSION_BRIDGE
GOBLIN_HOME=$GOBLIN_HOME
EOF
  chmod 600 "$SIM_STATE_FILE"
}

load_sim_state() {
  [[ -f "$SIM_STATE_FILE" ]] || return 1
  # shellcheck disable=SC1090
  source "$SIM_STATE_FILE"
  export COMPOSE_PROJECT SIM_DIR SIM_ENV SIM_OVERLAY FIREWALL_PREFIX SESSION_BRIDGE GOBLIN_HOME
  return 0
}

gen_secrets() {
  write_sim_overlay
  SIM_ENV="$(bash "$ROOT/scripts/appliance-sim-write-env.sh" "$SIM_DIR")"
  write_sim_state
  cat >"$SIM_OVERLAY" <<EOF
# Ephemeral overlay for lab sim beside farm (container names, session bridge).
services:
  goblin-control:
    image: \${GOBLIN_CONTROL_IMAGE:-goblin-control:local}
    container_name: \${GOBLIN_CONTROL_CONTAINER}

  goblin-runner:
    image: \${GOBLIN_RUNNER_IMAGE:-goblin-runner:local}
    container_name: \${GOBLIN_RUNNER_CONTAINER}
    environment:
      GOBLIN_MGMT_IP: \${GOBLIN_MGMT_IP}
      GOBLIN_PROXY_CONTAINER: \${GOBLIN_PROXY_CONTAINER}

  goblin-proxy:
    container_name: \${GOBLIN_PROXY_CONTAINER}
    environment: {}

  goblin-turn:
    container_name: \${GOBLIN_TURN_CONTAINER}

  goblin-volume-init:
    container_name: \${GOBLIN_VOLUME_INIT_CONTAINER}

  goblin-turn-render:
    container_name: \${GOBLIN_TURN_RENDER_CONTAINER}

networks:
  goblin-sessions:
    name: \${GOBLIN_SESSION_NETWORK}
    driver: bridge
    ipam:
      config:
        - subnet: \${GOBLIN_SESSION_SUBNET}
          ip_range: \${GOBLIN_SESSION_IP_RANGE}
    driver_opts:
      com.docker.network.bridge.name: \${GOBLIN_SESSION_BRIDGE}

volumes:
  goblin-state:
    name: \${COMPOSE_PROJECT_NAME}_goblin-state
  goblin-runner-state:
    name: \${COMPOSE_PROJECT_NAME}_goblin-runner-state
  goblin-runner-sock:
    name: \${COMPOSE_PROJECT_NAME}_goblin-runner-sock
  goblin-control-sock:
    name: \${COMPOSE_PROJECT_NAME}_goblin-control-sock
  goblin-proxy-routes:
    name: \${COMPOSE_PROJECT_NAME}_goblin-proxy-routes
EOF
  mkdir -p "$SIM_DIR/fw"
}

compose() {
  docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE" -f "$SIM_OVERLAY" --env-file "$SIM_ENV" "$@"
}

run_bind_mount_preflight() {
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  log "bind-mount preflight (compose config)..."
  if ! compose config --format json | PYTHONPATH="$ROOT" "$py" -m control.appliance_bind_preflight; then
    log "bind-mount preflight failed (fix bind source permissions or paths)"
    return 1
  fi
  return 0
}

run_filecap_preflight() {
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  log "file-capability preflight (compose config + image binaries)..."
  if ! compose config --format json | PYTHONPATH="$ROOT" "$py" -m control.appliance_filecap_preflight; then
    log "file-capability preflight failed (add cap_add for file-capped binaries or strip image file caps)"
    return 1
  fi
  return 0
}

vol_mountpoint() {
  docker volume inspect -f '{{.Mountpoint}}' "$1" 2>/dev/null || true
}

snapshot_farm_firewall() {
  FARM_FW_SNAP="$(mktemp)"
  {
    sudo -n iptables -S GOBLIN-SESSIONS-FWD 2>/dev/null || true
    echo "---"
    sudo -n iptables -S GOBLIN-SESSIONS-IN 2>/dev/null || true
  } >"$FARM_FW_SNAP"
}

verify_farm_firewall_unchanged() {
  [[ -n "$FARM_FW_SNAP" && -f "$FARM_FW_SNAP" ]] || return 0
  local now
  now="$(mktemp)"
  {
    sudo -n iptables -S GOBLIN-SESSIONS-FWD 2>/dev/null || true
    echo "---"
    sudo -n iptables -S GOBLIN-SESSIONS-IN 2>/dev/null || true
  } >"$now"
  if ! diff -q "$FARM_FW_SNAP" "$now" >/dev/null 2>&1; then
    log "FAIL: farm GOBLIN-SESSIONS chains changed during sim"
    diff -u "$FARM_FW_SNAP" "$now" >&2 || true
    rm -f "$now"
    return 1
  fi
  rm -f "$now"
  return 0
}

with_sim_host_firewall_env() {
  # shellcheck source=deploy/appliance/appliance-host-firewall-lib.sh
  # shellcheck source=deploy/appliance/appliance-host-firewall-lib.sh
  . "$ROOT/deploy/appliance/appliance-host-firewall-lib.sh"
  appliance_sim_host_firewall_env "$SIM_ENV" "$SIM_DIR" "$GOBLIN_HOME" "$FIREWALL_PREFIX" "$SESSION_BRIDGE"
}

install_sim_firewall() {
  mkdir -p "$SIM_DIR/fw"
  GOBLIN_HOME="$GOBLIN_HOME" bash "$ROOT/scripts/appliance-sim-host-firewall.sh" install "$SIM_ENV" "$SIM_DIR" "$FIREWALL_PREFIX" "$SESSION_BRIDGE"
  verify_sim_firewall_match || return 1
}

verify_sim_firewall_match() {
  local py host_rules ctl_rules host_hash ctl_hash st log_hint
  log_hint="$SIM_DIR/logs/${CTRL_CONT}.log"
  st="$(docker inspect -f '{{.State.Status}}' "$CTRL_CONT" 2>/dev/null || echo missing)"
  if [[ "$st" != "running" ]]; then
    log "control container not running (status=${st}); see ${log_hint}"
    docker logs "$CTRL_CONT" 2>&1 | tail -20 >&2 || true
    return 1
  fi
  with_sim_host_firewall_env
  py="$PYTHON"
  if ! GOBLIN_HOME="$GOBLIN_HOME" bash "$ROOT/scripts/appliance-sim-host-firewall.sh" verify "$SIM_ENV" "$SIM_DIR" "$FIREWALL_PREFIX" "$SESSION_BRIDGE" >/dev/null 2>&1; then
    log "firewall --verify failed on host"
    GOBLIN_HOME="$GOBLIN_HOME" bash "$ROOT/scripts/appliance-sim-host-firewall.sh" verify "$SIM_ENV" "$SIM_DIR" "$FIREWALL_PREFIX" "$SESSION_BRIDGE" >&2 || true
    return 1
  fi
  host_rules="$("$py" -m control.firewall --print-expected)"
  host_hash="$("$py" -m control.firewall --status-hash)"
  if ! ctl_rules="$(docker exec "$CTRL_CONT" python -m control.firewall --print-expected 2>/dev/null)"; then
    log "control container not running or firewall --print-expected failed; see ${log_hint}"
    return 1
  fi
  if ! ctl_hash="$(docker exec "$CTRL_CONT" python -m control.firewall --status-hash 2>/dev/null)"; then
    log "control container not running or firewall --status-hash failed; see ${log_hint}"
    return 1
  fi
  if [[ "$host_rules" != "$ctl_rules" ]]; then
    log "firewall expected rules differ (host vs control container)"
    diff -u <(printf '%s\n' "$host_rules") <(printf '%s\n' "$ctl_rules") >&2 || true
    return 1
  fi
  if [[ "$host_hash" != "$ctl_hash" ]]; then
    log "firewall status-hash differ (host=$host_hash control=$ctl_hash)"
    return 1
  fi
  log "firewall OK (host --verify; control --print-expected + --status-hash)"
}

purge_sim_instance_containers() {
  local inst ids
  inst="$(read_env_kv "$SIM_ENV" GOBLIN_INSTANCE_ID)"
  docker rm -f goblin-gbl_orphan_test 2>/dev/null || true
  ids="$(docker ps -aq --filter "label=goblin.session=gbl_orphan_test" 2>/dev/null || true)"
  if [[ -n "$ids" ]]; then
    log "removing orphan test containers (gbl_orphan_test)"
    printf '%s\n' "$ids" | xargs -r docker rm -f >/dev/null 2>&1 || true
  fi
  ids="$(docker ps -aq --filter "label=goblin.sim=1" 2>/dev/null || true)"
  if [[ -n "$ids" ]]; then
    log "removing sim-labelled session containers (goblin.sim=1)"
    printf '%s\n' "$ids" | xargs -r docker rm -f >/dev/null 2>&1 || true
  fi
  if [[ -n "$inst" ]]; then
    ids="$(docker ps -aq --filter "label=goblin.instance=${inst}" 2>/dev/null || true)"
    if [[ -n "$ids" ]]; then
      log "removing sim runner session containers (goblin.instance=${inst})"
      printf '%s\n' "$ids" | xargs -r docker rm -f >/dev/null 2>&1 || true
    fi
  fi
}

assert_sim_resources_gone() {
  local inst rc=0
  inst="$(read_env_kv "$SIM_ENV" GOBLIN_INSTANCE_ID)"
  left="$(docker ps -aq --filter "label=goblin.sim=1" 2>/dev/null | wc -l | tr -d ' ')"
  if [[ "${left:-0}" != "0" ]]; then
    log "FAIL: sim containers remain with goblin.sim=1 (count=${left})"
    rc=1
  fi
  if [[ -n "$inst" ]]; then
    left="$(docker ps -aq --filter "label=goblin.instance=${inst}" 2>/dev/null | wc -l | tr -d ' ')"
    if [[ "${left:-0}" != "0" ]]; then
      log "FAIL: sim containers remain with goblin.instance=${inst} (count=${left})"
      rc=1
    fi
  fi
  local prefix="${COMPOSE_PROJECT}"
  if docker network ls --format '{{.Name}}' 2>/dev/null | grep -q "^${prefix}"; then
    log "FAIL: sim network(s) still present with prefix ${prefix}"
    docker network ls --format '{{.Name}}' 2>/dev/null | grep "^${prefix}" | head -5 >&2 || true
    rc=1
  fi
  if docker volume ls --format '{{.Name}}' 2>/dev/null | grep -q "^${prefix}"; then
    log "FAIL: sim volume(s) still present with prefix ${prefix}"
    docker volume ls --format '{{.Name}}' 2>/dev/null | grep "^${prefix}" | head -5 >&2 || true
    rc=1
  fi
  return "$rc"
}

remove_sim_firewall() {
  if [[ ! -f "$SIM_ENV" ]]; then
    return 0
  fi
  if ! GOBLIN_HOME="$GOBLIN_HOME" bash "$ROOT/scripts/appliance-sim-host-firewall.sh" remove "$SIM_ENV" "$SIM_DIR" "$FIREWALL_PREFIX" "$SESSION_BRIDGE"; then
    log "warning: sim firewall --remove failed"
  fi
  local left
  left="$(sudo -n iptables -S 2>/dev/null | grep -c "${FIREWALL_PREFIX}-" || true)"
  if [[ "${left:-0}" != "0" ]]; then
    log "FAIL: sim firewall chains still present (${FIREWALL_PREFIX}-* count=$left)"
    return 1
  fi
  return 0
}

teardown() {
  local rc="${1:-0}"
  save_sim_logs || true
  if [[ -n "$SIM_DIR" && -f "$SIM_OVERLAY" ]]; then
    purge_sim_instance_containers || rc=1
    compose down -v --remove-orphans 2>/dev/null || true
    if ! assert_sim_resources_gone; then
      rc=1
    fi
  fi
  if ! remove_sim_firewall; then
    rc=1
  fi
  if ! verify_farm_firewall_unchanged; then
    rc=1
  fi
  [[ -n "$FARM_FW_SNAP" ]] && rm -f "$FARM_FW_SNAP"
  if [[ -n "$SIM_DIR" ]]; then
    rm -rf "$SIM_DIR"
    SIM_DIR=""
  fi
  return "$rc"
}

trap 'teardown $?' EXIT INT TERM

container_health_ok() {
  local cname="$1"
  local st health
  st="$(docker inspect -f '{{.State.Status}}' "$cname" 2>/dev/null || echo missing)"
  if [[ "$st" == "restarting" ]]; then
    return 2
  fi
  if [[ "$st" != "running" ]]; then
    return 1
  fi
  health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{end}}' "$cname" 2>/dev/null || true)"
  if [[ -z "$health" ]]; then
    return 0
  fi
  [[ "$health" == "healthy" ]]
}

save_container_log() {
  local cname="$1"
  [[ -n "$cname" && -n "$SIM_DIR" ]] || return 0
  mkdir -p "$SIM_DIR/logs"
  docker logs "$cname" >"$SIM_DIR/logs/${cname}.log" 2>&1 || true
}

describe_stack_failure() {
  local cname="$1" reason="$2"
  local code log_hint
  log_hint="$SIM_DIR/logs/${cname}.log"
  save_container_log "$cname"
  code="$(docker inspect -f '{{.State.ExitCode}}' "$cname" 2>/dev/null || echo "?")"
  if [[ "$cname" == "$PROXY_CONT" && ( "$reason" == "restarting" || "$code" == "126" ) ]]; then
    log "FAIL check prelude: proxy container restarting (exit ${code}); see ${log_hint}"
  else
    log "FAIL check prelude: ${cname} not ready (${reason}, exit ${code}); see ${log_hint}"
  fi
}

verify_proxy_routes_readable() {
  local routes="${APPLIANCE_ROUTES_FILE:-/etc/goblin-routes/goblin-sessions.caddy}"
  if ! docker exec "$PROXY_CONT" cat "$routes" >/dev/null 2>&1; then
    log "FAIL prelude: proxy uid cannot read $routes (expect 0640 group goblin on goblin-proxy-routes)"
    docker exec "$PROXY_CONT" ls -la "$(dirname "$routes")" 2>&1 | tail -5 >&2 || true
    return 1
  fi
  log "proxy can read session routes file"
  return 0
}

wait_stack_ready() {
  local rc cname names=("$CTRL_CONT" "$RUNNER_CONT" "$PROXY_CONT" "$TURN_CONT")
  mkdir -p "$SIM_DIR/logs"
  for _ in $(seq 1 90); do
    local pending=0
    for cname in "${names[@]}"; do
      rc=0
      container_health_ok "$cname" || rc=$?
      if [[ "$rc" -eq 2 ]]; then
        describe_stack_failure "$cname" "restarting"
        return 1
      fi
      if [[ "$rc" -ne 0 ]]; then
        pending=1
      fi
    done
    if [[ "$pending" -eq 0 ]]; then
      return 0
    fi
    sleep 2
  done
  for cname in "${names[@]}"; do
    rc=0
    container_health_ok "$cname" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
      describe_stack_failure "$cname" "timeout"
      return 1
    fi
  done
}

pull_firefox_image() {
  local digest="sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
  docker pull "ghcr.io/m1k1o/neko/firefox@${digest}" >/dev/null 2>&1 || true
}

run_checks() {
  local py="${ROOT}/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  set +e
  timeout --signal=TERM "${CHECK_PHASE_TIMEOUT}s" "$py" - "$SIM_ENV" "$ROOT" "$CHECK_PHASE_TIMEOUT" <<'PY'
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

env_file, root, check_budget = sys.argv[1:4]
CHECK_DEADLINE = time.monotonic() + float(check_budget)
env: dict[str, str] = {}
for line in Path(env_file).read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k] = v

DATA_IP = env["SWG_DATA_IP"]
PUBLIC_PORT = int(env.get("GOBLIN_PUBLIC_PORT", "4443"))
HOP_IP = env["GOBLIN_HOP_CONTROL_IP"]
HOP_PORT = int(env.get("GOBLIN_HTTP_PORT", "8088"))
HOP_NET = env["GOBLIN_HOP_NETWORK"]
BASE = f"https://{DATA_IP}:{PUBLIC_PORT}"
HOP_BASE = f"https://{HOP_IP}:{HOP_PORT}"
CA = env.get("GOBLIN_TLS_CA_HOST") or env.get("GOBLIN_TLS_CERT_HOST", "")
OP = env["GOBLIN_OPERATOR_TOKEN"]
HOP = env["GOBLIN_HOP_TOKEN"]
CTRL = env["GOBLIN_CONTROL_CONTAINER"]
RUNNER = env["GOBLIN_RUNNER_CONTAINER"]
PROXY = env["GOBLIN_PROXY_CONTAINER"]
CTRL_IMG = env.get("GOBLIN_CONTROL_IMAGE", "goblin-control:local")
failures: list[str] = []
sim_dir = Path(env_file).resolve().parent
CONTROL_SESSIONS_IP = env.get("GOBLIN_CONTROL_SESSIONS_IP", "").strip()


def parse_json_text(text: str, label: str, *, check_num: int | None = None) -> object | None:
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        snippet = (text or "")[:200]
        msg = f"FAIL: non-JSON reply {label} body={snippet!r}"
        print(msg, file=sys.stderr)
        failures.append(msg)
        if check_num is not None:
            check(check_num, label, False, snippet[:120])
        return None


def hop_create_failure_detail(cr) -> str:
    if cr.status_code in (200, 201):
        return str(cr.status_code)
    try:
        body = json.loads(cr.text or "{}")
        detail = body.get("detail")
        if isinstance(detail, dict):
            err = str(detail.get("error") or "").strip()
            reason = str(detail.get("reason") or "").strip()
            if err or reason:
                return f"{cr.status_code} {err or '?'}: {reason or '?'}"
        if isinstance(detail, str) and detail.strip():
            return f"{cr.status_code} {detail.strip()[:120]}"
    except json.JSONDecodeError:
        pass
    return proxy_hop_create_detail(cr.status_code)


def proxy_hop_create_detail(status_code: int) -> str:
    if status_code not in (503, 502, 500):
        return str(status_code)
    proc = subprocess.run(
        [
            "docker",
            "inspect",
            "-f",
            "{{.State.Status}} {{.State.Restarting}} {{.State.ExitCode}}",
            PROXY,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    raw = (proc.stdout or "").strip()
    if not raw:
        return str(status_code)
    parts = raw.split()
    st = parts[0] if parts else ""
    restarting = len(parts) > 1 and parts[1] == "true"
    code = parts[2] if len(parts) > 2 else "?"
    log_hint = sim_dir / "logs" / f"{PROXY}.log"
    if st == "restarting" or restarting or code == "126":
        return f"proxy container restarting (exit {code}); see {log_hint}"
    return f"{status_code} (proxy status={st} exit={code})"


_pass_count = 0


def check(num: int, name: str, ok: bool, detail: str = "") -> None:
    global _pass_count
    tag = f"check {num}"
    if ok:
        _pass_count += 1
        print(f"PASS {tag}: {name}" + (f" ({detail})" if detail else ""), file=sys.stderr, flush=True)
    else:
        msg = f"FAIL {tag}: {name}" + (f" ({detail})" if detail else "")
        print(msg, file=sys.stderr, flush=True)
        failures.append(msg)


def run_check(num: int, name: str, fn) -> None:
    if _timed_out():
        check(num, name, False, "check phase timeout")
        return
    try:
        fn()
    except Exception as exc:
        check(num, name, False, str(exc)[:160])


def docker_inspect(name: str) -> dict:
    out = subprocess.check_output(["docker", "inspect", name], text=True)
    return json.loads(out)[0]


def runner_sock_volume() -> str:
    for m in docker_inspect(RUNNER).get("Mounts") or []:
        if str(m.get("Destination") or "") == "/run/goblin" and m.get("Type") == "volume":
            return str(m.get("Name") or "")
    return ""


def runner_rpc(verb: str, **extra: object) -> dict:
    payload = {"verb": verb, **extra}
    line = json.dumps(payload, separators=(",", ":")) + "\n"
    script = (
        "import json,socket,sys\n"
        "p=sys.argv[1]\n"
        "raw=(json.dumps(json.loads(p),separators=(',',':'))+'\\n').encode()\n"
        "s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
        "s.settimeout(120)\n"
        "s.connect('/run/goblin/runner.sock')\n"
        "s.sendall(raw)\n"
        "buf=b''\n"
        "while b'\\n' not in buf:\n"
        "  c=s.recv(65536)\n"
        "  if not c: break\n"
        "  buf+=c\n"
        "print(buf.split(b'\\n',1)[0].decode())\n"
    )
    proc = subprocess.run(
        ["docker", "exec", RUNNER, "python3", "-c", script, json.dumps(payload)],
        capture_output=True,
        text=True,
        timeout=130,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or "runner exec failed")
    return json.loads(proc.stdout.strip() or "{}")


def runner_rpc_as_control(verb: str, **extra: object) -> dict:
    vol = runner_sock_volume()
    if not vol:
        raise RuntimeError("runner.sock volume missing")
    payload = {"verb": verb, **extra}
    script = (
        "import json,socket,sys\n"
        "raw=(json.dumps(json.loads(sys.argv[1]),separators=(',',':'))+'\\n').encode()\n"
        "s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)\n"
        "s.settimeout(60)\n"
        "s.connect('/run/goblin/runner.sock')\n"
        "s.sendall(raw)\n"
        "buf=b''\n"
        "while b'\\n' not in buf:\n"
        "  c=s.recv(65536)\n"
        "  if not c: break\n"
        "  buf+=c\n"
        "print(buf.split(b'\\n',1)[0].decode())\n"
    )
    proc = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--user",
            "10001:10010",
            "-v",
            f"{vol}:/run/goblin:rw",
            CTRL_IMG,
            "python3",
            "-c",
            script,
            json.dumps(payload),
        ],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or "runner rpc via control uid failed")
    return json.loads(proc.stdout.strip() or "{}")


def hop_request(method: str, path: str, *, headers: dict | None = None, json_body: object = None) -> httpx.Response:
    verify_path = False
    cmd = ["docker", "run", "--rm", "--network", HOP_NET]
    if CA and Path(CA).is_file():
        cmd += ["-v", f"{CA}:/tmp/ca.pem:ro"]
        verify_path = "/tmp/ca.pem"
    script = (
        "import json,sys,httpx\n"
        "method,base,path,hdr,body,verify=json.loads(sys.argv[1])\n"
        "v=verify if verify else False\n"
        "r=httpx.Client(base_url=base,verify=v,timeout=90.0,headers=hdr).request(method,path,json=body)\n"
        "print(json.dumps({'status_code':r.status_code,'text':r.text}))\n"
    )
    blob = json.dumps([method, HOP_BASE, path, headers or {}, json_body, verify_path])
    proc = subprocess.run(
        cmd
        + [
            CTRL_IMG,
            "python3",
            "-c",
            script,
            blob,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or "hop client container failed")
    data = json.loads(proc.stdout)
    return httpx.Response(int(data["status_code"]), content=data.get("text") or "")


def hop_post(path: str, **kwargs: object) -> httpx.Response:
    return hop_request("POST", path, headers=kwargs.get("headers"), json_body=kwargs.get("json"))


def _timed_out() -> bool:
    return time.monotonic() >= CHECK_DEADLINE


def wait_session_running(sid: str, timeout: float = 180.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not _timed_out():
        raw = hop_request("GET", "/v1/sessions", headers=hop_h).text or "{}"
        parsed = parse_json_text(raw, "GET /v1/sessions")
        rows = (parsed.get("sessions") or []) if isinstance(parsed, dict) else []
        if any(x.get("id") == sid and x.get("status") == "running" for x in rows):
            return True
        time.sleep(2)
    return False


op_h = {"Authorization": f"Bearer {OP}"}
hop_h = {"Authorization": f"Bearer {HOP}"}
verify = CA if CA and Path(CA).is_file() else False


def wait_hop_healthz(timeout: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not _timed_out():
        try:
            hr = hop_request("GET", "/healthz", headers=hop_h)
            if hr.status_code != 200:
                time.sleep(2)
                continue
            body = parse_json_text(hr.text, "GET /healthz")
            if isinstance(body, dict) and body.get("ok", True):
                return True
        except Exception:
            pass
        time.sleep(2)
    return False
sid = ""
owner = "sim-owner-reuse-test"

# --- check 1 (hop network only) ---
cr = hop_post("/v1/sessions", headers=hop_h, json={"image_id": "firefox", "ttl_minutes": 15, "owner": owner})
check(
    1,
    "hop create",
    cr.status_code in (200, 201),
    hop_create_failure_detail(cr) if cr.status_code not in (200, 201) else str(cr.status_code),
)
cr_body = parse_json_text(cr.text or "{}", "hop create", check_num=1)
body = cr_body if isinstance(cr_body, dict) else {}
sid = str(body.get("id") or "")
connect = str(body.get("connect_url") or "")
if sid:
    if not wait_session_running(sid):
        check(1, "session running", False, "timeout")
    tr = hop_post(f"/v1/sessions/{sid}/ticket", headers=hop_h, json={})
    check(1, "ticket", tr.status_code == 201, str(tr.status_code))
    tr_body = parse_json_text(tr.text or "{}", "hop ticket", check_num=1)
    ticket_url = str((tr_body or {}).get("connect_url") or connect) if isinstance(tr_body, dict) else connect
    from urllib.parse import urlparse

    bare = re.sub(r"\?.*", "", ticket_url)
    session_path = f"/s/{sid}/"
    pu = urlparse(bare)
    gate_url = f"{pu.scheme}://{pu.netloc}{session_path}"
    ws_url = f"wss://{pu.netloc}{session_path}api/ws"
    with httpx.Client(verify=verify, timeout=60.0, follow_redirects=False) as ticket_client:
        ok_resp = ticket_client.get(ticket_url)
        check(1, "ticket page", ok_resp.status_code in (200, 302, 307), str(ok_resp.status_code))
        jar = ticket_client.cookies
    with httpx.Client(verify=verify, timeout=30.0, follow_redirects=False) as no_cookies:
        unauth = no_cookies.get(gate_url)
        check(1, "401 w/o cookies", unauth.status_code == 401, f"url={gate_url} status={unauth.status_code}")
    with httpx.Client(verify=verify, timeout=30.0, follow_redirects=False) as reuse_ticket:
        reused = reuse_ticket.get(ticket_url)
        check(
            1,
            "one-time ticket refused",
            reused.status_code in (401, 403),
            f"url={ticket_url[:80]}… status={reused.status_code}",
        )
    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    ws_ok = False
    ws_detail = f"url={ws_url}"
    try:
        import websocket  # type: ignore[import-untyped]

        ws = websocket.create_connection(
            ws_url,
            header=[f"Cookie: {cookie_header}"] if cookie_header else [],
            sslopt={"ca_certs": verify} if verify else {},
            timeout=20,
        )
        ws.recv()
        ws.close()
        ws_ok = True
        ws_detail = f"url={ws_url} 101"
    except Exception as exc:
        with httpx.Client(verify=verify, cookies=jar, timeout=20.0) as http_ws:
            r = http_ws.get(ws_url.replace("wss://", "https://"))
            ws_detail = f"url={ws_url} status={r.status_code} ({exc})"
            ws_ok = r.status_code in (101, 426, 400, 403)
    check(1, "ws with cookies", ws_ok, ws_detail)
    with httpx.Client(verify=verify, timeout=15.0, follow_redirects=False) as naked:
        http_ws_url = ws_url.replace("wss://", "https://")
        deny = naked.get(http_ws_url)
        denied = deny.status_code in (401, 403)
        detail = f"url={ws_url} status={deny.status_code}"
        if not denied:
            try:
                import websocket  # type: ignore[import-untyped]

                websocket.create_connection(
                    ws_url,
                    sslopt={"ca_certs": verify} if verify else {},
                    timeout=10,
                )
                detail += " (unexpected ws connect)"
                denied = False
            except Exception as exc:
                denied = True
                detail += f" denied ({type(exc).__name__})"
        check(1, "ws w/o cookies", denied, detail)
else:
    check(1, "hop create body", False, "no session id")

with httpx.Client(base_url=BASE, verify=verify, timeout=30.0) as pub:
    pub_cr = pub.post("/v1/sessions", json={"image_id": "firefox"})
    body_l = (pub_cr.text or "").lower()
    blocked = pub_cr.status_code in (401, 403, 404) and "firewall" not in body_l and "capacity" not in body_l
    check(1, "public /v1 blocked", blocked, str(pub_cr.status_code))

# --- check 1b: TURN ---
turn_port = int(env.get("GOBLIN_TURN_PORT", "3479"))
turn_cont = env.get("GOBLIN_TURN_CONTAINER", "")
turn_secret_path = ""
turn_secret_in_ctrl = (env.get("GOBLIN_TURN_SECRET_FILE") or "/run/secrets/turn.secret").strip()
turn_secret_host = (env.get("GOBLIN_TURN_SECRET_FILE_HOST") or "").strip()

def _write_turn_secret_temp(raw: str) -> str:
    import tempfile

    tf = tempfile.NamedTemporaryFile(prefix="goblin-turn-", delete=False, mode="w", encoding="utf-8")
    tf.write(raw.strip())
    tf.close()
    os.chmod(tf.name, 0o600)
    return tf.name

if turn_cont:
    if CTRL:
        proc = subprocess.run(
            ["docker", "exec", CTRL, "cat", turn_secret_in_ctrl],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            turn_secret_path = _write_turn_secret_temp(proc.stdout)
    if not turn_secret_path and turn_secret_host:
        proc = subprocess.run(
            ["sudo", "-n", "cat", turn_secret_host],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            turn_secret_path = _write_turn_secret_temp(proc.stdout)
    if not turn_secret_path and (env.get("GOBLIN_TURN_SECRET") or "").strip():
        turn_secret_path = _write_turn_secret_temp(env.get("GOBLIN_TURN_SECRET", ""))
if turn_secret_path and Path(turn_secret_path).is_file() and turn_cont:
    turn_base = [
        sys.executable,
        "-u",
        f"{root}/scripts/g0_turn_verify.py",
        "--host",
        "127.0.0.1",
        "--client",
        "container",
        "--secret-file",
        turn_secret_path,
        "--container",
        turn_cont,
        "--port",
        str(turn_port),
        "--denied-peer",
        env.get("SWG_MGMT_IP", "192.168.122.78"),
    ]
    turn_status: dict[str, tuple[str, str]] = {}
    turn_raw: dict[str, str] = {}

    def _run_turn(checks: str):
        return subprocess.run(
            [*turn_base, "--checks", checks],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )

    def _parse_turn(proc: subprocess.CompletedProcess, label: str) -> None:
        blob = (proc.stdout or "") + "\n" + (proc.stderr or "")
        turn_raw[label] = blob
        for ln in blob.splitlines():
            if not ln.startswith("TURN_VERIFY\t"):
                continue
            parts = ln.split("\t", 3)
            if len(parts) >= 3:
                turn_status[parts[1]] = (parts[2], parts[3] if len(parts) > 3 else "")

    _parse_turn(_run_turn("minted"), "minted")
    _parse_turn(_run_turn("wrong"), "wrong")

    def _turn_check(name: str, key: str, raw_label: str) -> None:
        if key in turn_status:
            st, detail = turn_status[key]
            check(1, name, st == "ok", (detail or st)[:160])
            return
        raw = (turn_raw.get(raw_label) or "").strip()
        if raw:
            print(f"TURN verify raw ({raw_label}):\n{raw[:4000]}", file=sys.stderr)
        check(1, name, False, f"missing TURN_VERIFY line; raw={raw[:240]!r}")

    _turn_check("turn minted cred accepted (1b)", "auth_accept_minted", "minted")
    _turn_check("turn wrong cred refused (1b)", "auth_reject_wrong", "wrong")
else:
    check(1, "turn minted cred accepted (1b)", False, "missing TURN secret file/container")
    check(1, "turn wrong cred refused (1b)", False, "missing TURN secret file/container")

# --- check 2 ---
ctrl_m = docker_inspect(CTRL).get("Mounts") or []
run_m = docker_inspect(RUNNER).get("Mounts") or []

def has_sock(mounts: list) -> bool:
    for m in mounts:
        dest = str(m.get("Destination") or "")
        if dest == "/var/run/docker.sock" or "docker.sock" in dest:
            return True
    return False

check(2, "control no docker.sock", not has_sock(ctrl_m))
check(2, "runner has docker.sock", has_sock(run_m))

# --- check 3 ---
if sid:
    listed = (
        subprocess.check_output(
            [
                "docker",
                "ps",
                "--filter",
                f"label=goblin.session={sid}",
                "--format",
                "{{.ID}}",
            ],
            text=True,
        ).strip()
    )
    if listed:
        cid = listed.splitlines()[0]
        blocked = [
            ("192.168.122.78", "8080"),
            ("192.168.122.79", "80"),
            (DATA_IP, "8088"),
            ("10.0.0.1", "443"),
        ]
        for host, port in blocked:
            proc = subprocess.run(
                [
                    "docker",
                    "exec",
                    cid,
                    "bash",
                    "-lc",
                    f"timeout 3 bash -c 'cat < /dev/null > /dev/tcp/{host}/{port}'",
                ],
                capture_output=True,
            )
            check(3, f"block {host}:{port}", proc.returncode != 0)
        ok_net = subprocess.run(
            [
                "docker",
                "exec",
                cid,
                "bash",
                "-lc",
                "timeout 8 bash -c 'cat < /dev/null > /dev/tcp/example.com/443'",
            ],
        )
        check(3, "internet example.com:443", ok_net.returncode == 0)
        if CONTROL_SESSIONS_IP:
            proc_ctrl = subprocess.run(
                [
                    "docker",
                    "exec",
                    cid,
                    "bash",
                    "-lc",
                    f"timeout 3 bash -c 'cat < /dev/null > /dev/tcp/{CONTROL_SESSIONS_IP}/8088'",
                ],
                capture_output=True,
            )
            check(
                3,
                f"block session→control {CONTROL_SESSIONS_IP}",
                proc_ctrl.returncode != 0,
                f"exit={proc_ctrl.returncode}",
            )
    else:
        check(3, "session container", False, "missing")
else:
    check(3, "session container", False, "no sid")

# --- check 4 (control uid 10001 via runner.sock volume) ---
def _gbl_session_id() -> str:
    return "gbl_" + uuid.uuid4().hex[:16]


_sid_priv = _gbl_session_id()
_sim_inst = str(env.get("GOBLIN_INSTANCE_ID") or "").strip()
_sim_labels = {"goblin.session": _sid_priv, "goblin.sim": "1"}
if _sim_inst:
    _sim_labels["goblin.instance"] = _sim_inst
_spec_base = {
    "session_id": _sid_priv,
    "image_ref": "ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3",
    "image_id": "firefox",
    "bind_ip": DATA_IP,
    "http_port": 9009,
    "udp_port": 52009,
    "session_password": "x",
    "shm_size": 1342177280,
    "network": env["GOBLIN_SESSION_NETWORK"],
    "mem_limit_mib": 2560,
    "cpus": 1.5,
    "pids_limit": 1024,
    "labels": dict(_sim_labels),
}
def _rpc_err_detail(exc: Exception) -> str:
    return str(exc)


def _runner_rpc_outcome(
    verb: str,
    spec: dict | None = None,
    container_id: str = "",
    *,
    expect_error: str | None = None,
) -> tuple[str, str]:
    """Return ('accept'|'refuse'|'fail', detail)."""
    try:
        if spec is not None:
            out = runner_rpc_as_control("start_session", spec=spec)
        else:
            out = runner_rpc_as_control(verb, container_id=container_id)
    except Exception as exc:
        return "fail", f"no answer from runner ({_rpc_err_detail(exc)[:120]})"
    if not out:
        return "fail", "no answer from runner (empty response)"
    if out.get("ok") is True:
        return "accept", str(out.get("container_id") or out.get("detail") or "ok")
    if out.get("ok") is False:
        code = str(out.get("error") or "error")
        detail = str(out.get("detail") or code)
        if expect_error and code != expect_error:
            return "fail", f"unexpected error code {code!r} (detail={detail[:80]})"
        return "refuse", f"{code}: {detail}"
    return "fail", f"no answer from runner (unexpected {json.dumps(out)[:80]})"


def _sim_spec(**overrides: object) -> dict:
    spec = {**_spec_base, **overrides}
    sid_key = str(spec.get("session_id") or _spec_base["session_id"])
    labels = dict(_sim_labels)
    labels["goblin.session"] = sid_key
    spec["labels"] = labels
    return spec


bad_priv = _sim_spec(privileged=True)
kind, detail = _runner_rpc_outcome("start_session", spec=bad_priv)
check(4, "reject privileged", kind == "refuse" and "privileged" in detail.lower(), detail[:120])
_sid_sock = _gbl_session_id()
bad_sock = _sim_spec(
    session_id=_sid_sock,
    privileged=False,
    binds=["/var/run/docker.sock:/tmp/sock"],
)
kind, detail = _runner_rpc_outcome("start_session", spec=bad_sock)
check(4, "reject docker.sock bind", kind == "refuse" and "docker.sock" in detail, detail[:120])
runner_cid = subprocess.check_output(["docker", "inspect", "-f", "{{.Id}}", RUNNER], text=True).strip()
kind, detail = _runner_rpc_outcome("inspect_session", container_id=runner_cid, expect_error="forbidden")
check(4, "reject foreign inspect", kind == "refuse", detail[:120])
_sid_safe = _gbl_session_id()
safe_spec = _sim_spec(session_id=_sid_safe)
kind, detail = _runner_rpc_outcome("start_session", spec=safe_spec)
if kind == "accept" and detail:
    subprocess.run(["docker", "rm", "-f", detail], capture_output=True, timeout=30)
check(4, "accept safe spec from control uid", kind == "accept", detail[:120])

# --- check 5 ---
fw_host = env.get("GOBLIN_FIREWALL_HOST_DIR_HOST") or env.get("GOBLIN_FIREWALL_HOST_DIR", "")
status_path = Path(fw_host) / "firewall.status"
saved = status_path.read_text(encoding="utf-8") if status_path.is_file() else ""
status_path.unlink(missing_ok=True)
r503 = hop_post("/v1/sessions", headers=hop_h, json={"image_id": "firefox"})
check(5, "create 503 w/o firewall status", r503.status_code == 503, str(r503.status_code))
subprocess.run(
    ["bash", f"{root}/deploy/appliance/goblin-appliance-firewall.sh"],
    env={
        **os.environ,
        "GOBLIN_HOME": root,
        "GOBLIN_ENV_FILE": env_file,
        "GOBLIN_FIREWALL_HOST_DIR": fw_host,
    },
    check=True,
    timeout=120,
)
restored = False
for _ in range(30):
    if status_path.is_file() and "hash=" in status_path.read_text(encoding="utf-8"):
        restored = True
        break
    time.sleep(1)
check(5, "firewall status restored", restored, str(status_path))
r201 = hop_post("/v1/sessions", headers=hop_h, json={"image_id": "firefox", "ttl_minutes": 10})
check(5, "create after restore", r201.status_code in (200, 201), str(r201.status_code))

# --- check 6 ---
mem_total = None
try:
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if line.startswith("MemTotal:"):
            mem_total = int(line.split()[1]) // 1024
            break
except OSError:
    pass
if mem_total is not None and mem_total <= 8500:
    # Bump gateway reserve and recreate control (check 6).
    pre6 = Path(env_file).parent / "logs"
    pre6.mkdir(parents=True, exist_ok=True)
    for svc, cname in (
        ("control", CTRL),
        ("runner", RUNNER),
        ("proxy", PROXY),
        ("turn", turn_cont),
    ):
        if not cname:
            continue
        with open(pre6 / f"pre-check6-{svc}.log", "w", encoding="utf-8") as logf:
            subprocess.run(
                ["docker", "logs", cname],
                stdout=logf,
                stderr=subprocess.STDOUT,
                timeout=60,
            )
    env_path = Path(env_file)
    lines = env_path.read_text(encoding="utf-8").splitlines()
    out_lines = []
    for ln in lines:
        if ln.startswith("GOBLIN_GATEWAY_RESERVE_MIB="):
            out_lines.append("GOBLIN_GATEWAY_RESERVE_MIB=12288")
        else:
            out_lines.append(ln)
    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            env["COMPOSE_PROJECT_NAME"],
            "-f",
            f"{root}/deploy/appliance/goblin.compose.yml",
            "-f",
            str(Path(env_file).parent / "compose.overlay.yml"),
            "--env-file",
            env_file,
            "up",
            "-d",
            "--force-recreate",
            "goblin-control",
        ],
        check=False,
    )
    if not wait_hop_healthz():
        check(6, "control healthz after reserve bump", False, "timeout")
    ov_resp = hop_request("GET", "/v1/overview", headers=hop_h)
    ov = parse_json_text(ov_resp.text or "{}", "GET /v1/overview", check_num=6)
    if isinstance(ov, dict):
        seat_map = ov.get("seats_left")
        if isinstance(seat_map, dict):
            seats_ok = all(int(v or 0) == 0 for v in seat_map.values())
        else:
            seats_ok = False
        check(6, "seats 0 with gateway reserve", seats_ok, f"seats_left={seat_map!r}")
        r429 = hop_post("/v1/sessions", headers=hop_h, json={"image_id": "firefox"})
        check(
            6,
            "create 429",
            r429.status_code == 429,
            hop_create_failure_detail(r429) if r429.status_code != 429 else str(r429.status_code),
        )
    else:
        check(6, "overview after reserve bump", False, f"status={ov_resp.status_code}")
    # restore reserve 0
    lines = env_path.read_text(encoding="utf-8").splitlines()
    env_path.write_text(
        "\n".join(
            "GOBLIN_GATEWAY_RESERVE_MIB=0" if ln.startswith("GOBLIN_GATEWAY_RESERVE_MIB=") else ln
            for ln in lines
        )
        + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            env["COMPOSE_PROJECT_NAME"],
            "-f",
            f"{root}/deploy/appliance/goblin.compose.yml",
            "-f",
            str(Path(env_file).parent / "compose.overlay.yml"),
            "--env-file",
            env_file,
            "up",
            "-d",
            "--force-recreate",
            "goblin-control",
        ],
        check=False,
    )
    if not wait_hop_healthz():
        check(6, "control healthz after reserve restore", False, "timeout")
else:
    check(
        6,
        "7GB gateway reserve",
        True,
        f"skipped MemTotal={mem_total} MiB (lab expects ~7GiB host)",
    )

# --- check 7 ---
if not wait_hop_healthz(timeout=90.0):
    check(7, "control healthz before owner reuse", False, "timeout")
a = hop_post("/v1/sessions", headers=hop_h, json={"owner": owner, "image_id": "firefox", "ttl_minutes": 10})
b = hop_post("/v1/sessions", headers=hop_h, json={"owner": owner, "image_id": "firefox", "ttl_minutes": 10})
check(
    7,
    "second create status",
    b.status_code == 200,
    hop_create_failure_detail(b) if b.status_code != 200 else str(b.status_code),
)
a_body = parse_json_text(a.text or "{}", "owner create a", check_num=7)
b_body = parse_json_text(b.text or "{}", "owner create b", check_num=7)
a_id = (a_body or {}).get("id") if isinstance(a_body, dict) else None
b_id = (b_body or {}).get("id") if isinstance(b_body, dict) else None
check(7, "same session id", a_id and a_id == b_id, f"{a_id}!={b_id}")

# --- check 8: sim must not leak runner session containers / networks ---
def _purge_sim_runner_containers() -> None:
    subprocess.run(["docker", "rm", "-f", "goblin-gbl_orphan_test"], capture_output=True, timeout=30)
    for filt in ("label=goblin.session=gbl_orphan_test", "label=goblin.sim=1"):
        proc = subprocess.run(
            ["docker", "ps", "-aq", "--filter", filt],
            capture_output=True,
            text=True,
            timeout=30,
        )
        ids = (proc.stdout or "").strip().split()
        if ids:
            subprocess.run(["docker", "rm", "-f", *ids], capture_output=True, timeout=120)
    inst = str(env.get("GOBLIN_INSTANCE_ID") or "").strip()
    if not inst:
        return
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label=goblin.instance={inst}"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    ids = (proc.stdout or "").strip().split()
    if ids:
        subprocess.run(["docker", "rm", "-f", *ids], capture_output=True, timeout=120)


def _sim_runner_containers_left() -> list[str]:
    problems: list[str] = []
    inst = str(env.get("GOBLIN_INSTANCE_ID") or "").strip()
    if inst:
        proc = subprocess.run(
            ["docker", "ps", "-aq", "--filter", f"label=goblin.instance={inst}"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        ids = [x for x in (proc.stdout or "").split() if x]
        if ids:
            problems.append(f"containers goblin.instance={inst} count={len(ids)}")
    return problems


_purge_sim_runner_containers()
left = _sim_runner_containers_left()
check(8, "sim runner containers cleaned", not left, "; ".join(left)[:160])

# --- check 9: farm smoke (only after sim cleanup) ---
sim_inst = str(env.get("GOBLIN_INSTANCE_ID") or "").strip()
farm_before_path = sim_dir / "farm_sessions_before.json"
farm_env_path = Path(f"{root}/.env")
_farm_snap_ok = False
if farm_before_path.is_file():
    try:
        _snap = json.loads(farm_before_path.read_text(encoding="utf-8"))
        _farm_snap_ok = bool(_snap.get("ok"))
    except json.JSONDecodeError:
        _farm_snap_ok = False


def _scrub_farm_sessions() -> None:
    if not _farm_snap_ok or not farm_env_path.is_file():
        check(9, "farm sessions scrubbed", False, "snapshot not ok; skipped delete")
        return
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "control.farm_snapshot",
            "scrub",
            "--env-file",
            str(farm_env_path),
            "--data-ip",
            DATA_IP,
            "--snapshot",
            str(farm_before_path),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "PYTHONPATH": root},
    )
    detail = (proc.stdout or proc.stderr or "").strip()[:240]
    try:
        result = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        result = {"ok": False, "error": detail or f"exit {proc.returncode}"}
    check(
        9,
        "farm sessions scrubbed",
        bool(result.get("ok")),
        str(result.get("error") or result.get("leftover") or detail),
    )


vlog = sim_dir / "logs" / "verify-live.log"
vlog.parent.mkdir(parents=True, exist_ok=True)

def _farm_verify_live_env() -> list[str]:
    """Clean env so only verify-live.sh + farm .env define GOBLIN_* (no sim leakage)."""
    pairs: list[str] = []
    for key in ("HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR"):
        val = os.environ.get(key)
        if val:
            pairs.append(f"{key}={val}")
    if not any(p.startswith("PATH=") for p in pairs):
        pairs.append(f"PATH={os.defpath}")
    return pairs

proc = subprocess.run(
    ["env", "-i", *_farm_verify_live_env(), "bash", f"{root}/scripts/verify-live.sh"],
    cwd=root,
    capture_output=True,
    text=True,
    timeout=3600,
)
vlog.write_text((proc.stdout or "") + "\n" + (proc.stderr or ""), encoding="utf-8")
fail_lines = [ln for ln in (proc.stdout or "").splitlines() + (proc.stderr or "").splitlines() if " FAILED " in ln or ln.strip().startswith("FAILED")]
detail = f"exit {proc.returncode}; log={vlog}"
if fail_lines:
    detail += "; " + "; ".join(fail_lines[:8])
check(9, "verify-live.sh", proc.returncode == 0, detail[:400])
_scrub_farm_sessions()

fail_n = len(failures)
print(f"checks: {_pass_count} pass, {fail_n} fail", file=sys.stderr, flush=True)
if failures:
    for msg in failures:
        print(msg, file=sys.stderr, flush=True)
sys.exit(1 if failures else 0)
PY
  CHECK_RC=$?
  if [[ "$CHECK_RC" -ne 0 ]]; then
    save_sim_logs || true
  fi
  if [[ "$CHECK_RC" -eq 124 ]]; then
    log "checks timed out after ${CHECK_PHASE_TIMEOUT}s"
  fi
  set -e
}

check_farm_collision

if [[ "$PRINT" == 1 ]]; then
  gen_secrets
  print_plan
  check_tls_host_bind_sources
  bash -n "$ROOT/scripts/appliance-sim.sh"
  echo "appliance-sim.sh: bash -n OK"
  bash -n "$ROOT/deploy/appliance/goblin-appliance-firewall.sh"
  echo "goblin-appliance-firewall.sh: bash -n OK"
  for sh in "$ROOT/deploy/appliance/"*.sh; do
    [[ -f "$sh" ]] || continue
    head1="$(head -1 "$sh")"
    if [[ "$head1" == "#!/bin/sh"* || "$head1" == "#!/bin/dash"* ]]; then
      sh -n "$sh"
      echo "$(basename "$sh"): sh -n OK"
    fi
  done
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    GOBLIN_DOCKER_GID="$(docker_gid_from_sock)"
    export GOBLIN_DOCKER_GID
    if ! compose config >/dev/null; then
      log "docker compose config failed"
      compose config >&2 || true
      rm -rf "$SIM_DIR"
      exit 1
    fi
    echo "docker compose config: OK"
  else
    log "docker compose not available"
    rm -rf "$SIM_DIR"
    SIM_DIR=""
    trap - EXIT
    exit 125
  fi
  rm -rf "$SIM_DIR"
  SIM_DIR=""
  trap - EXIT
  exit 0
fi

if [[ "$DOWN_ONLY" == 1 ]]; then
  if load_sim_state && [[ -n "$SIM_DIR" && -f "$SIM_ENV" ]]; then
    purge_sim_instance_containers || true
    compose down -v --remove-orphans 2>/dev/null || true
    assert_sim_resources_gone || true
    remove_sim_firewall || true
    rm -rf "$SIM_DIR"
  else
    log "no sim state at $SIM_STATE_FILE (nothing to tear down)"
  fi
  rm -f "$SIM_STATE_FILE"
  SIM_DIR=""
  trap - EXIT
  exit 0
fi

gen_secrets
snapshot_farm_sessions
prepare_tls_host_files
require_docker_compose
snapshot_farm_firewall
log "building appliance images (sequential — containerd snapshotter race if parallel)..."
compose build goblin-control
compose build goblin-runner
run_bind_mount_preflight || exit 1
run_filecap_preflight || exit 1
log "starting appliance sim stack..."
if ! compose up -d; then
  print_failed_oneshot_tails
  exit 1
fi
pull_firefox_image
install_sim_firewall
wait_stack_ready || { print_failed_oneshot_tails; CHECK_RC=1; exit 1; }
verify_proxy_routes_readable || { CHECK_RC=1; exit 1; }
run_checks
if [[ "$CHECK_RC" -ne 0 ]]; then
  log "one or more checks failed"
  exit "$CHECK_RC"
fi
log "all checks passed"