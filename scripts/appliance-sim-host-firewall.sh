#!/usr/bin/env bash
# Run one host firewall step exactly as appliance-sim (tests must use this entrypoint).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=deploy/appliance/appliance-host-firewall-lib.sh
. "$ROOT/deploy/appliance/appliance-host-firewall-lib.sh"

CMD="${1:?usage: appliance-sim-host-firewall.sh install|verify|remove|print}"
SIM_ENV="${2:?sim.env path required}"
SIM_DIR="${3:?sim workdir required}"
CHAIN_PREFIX="${4:-GOBLIN-SIM}"
SESSION_BRIDGE="${5:-goblin-sess1}"
GOBLIN_HOME="${GOBLIN_HOME:-$ROOT}"

appliance_sim_host_firewall_env "$SIM_ENV" "$SIM_DIR" "$GOBLIN_HOME" "$CHAIN_PREFIX" "$SESSION_BRIDGE"

FW_SH="$ROOT/deploy/appliance/goblin-appliance-firewall.sh"
case "$CMD" in
  print) exec bash "$FW_SH" --print ;;
  install) exec bash "$FW_SH" ;;
  verify) exec bash "$FW_SH" --verify ;;
  remove) exec bash "$FW_SH" --remove ;;
  *)
    echo "unknown command: $CMD" >&2
    exit 2
    ;;
esac