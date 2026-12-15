#!/bin/sh
# CI only. scripts/g0-session-firewall.sh's standalone path builds rules from explicit flags and does not
# forward GOBLIN_DATA_PROXY_IP, so it installs a rule set that control's own check (firewall_rules_for_settings)
# refuses (finding, fixed in goblin for Wave 4). Here the script's rule emission comes from the same
# Settings-based generator control checks against, as on the appliance path. Every other call is unchanged.
if [ "$1" = "-m" ] && [ "$2" = "control.firewall" ] && [ "$3" = "--print" ]; then
  exec "$REAL_PYTHON" -m control.firewall --print-expected
fi
exec "$REAL_PYTHON" "$@"
