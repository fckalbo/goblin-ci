#!/usr/bin/env bash
# Set turnserver.conf group/mode so coturn/coturn's nobody user can read the bind-mount.
set -euo pipefail

CONF="${1:?usage: g0_coturn_conf_acl.sh /path/to/turnserver.conf}"
COTURN_IMAGE="${COTURN_IMAGE:-coturn/coturn:4.6.2}"

coturn_config_gid() {
  if [[ -n "${COTURN_CONFIG_GID:-}" ]]; then
    echo "$COTURN_CONFIG_GID"
    return 0
  fi
  local user_field=""
  user_field="$(docker image inspect "$COTURN_IMAGE" --format '{{.Config.User}}' 2>/dev/null || true)"
  if [[ "$user_field" =~ ^[^:]+:([0-9]+)$ ]]; then
    echo "${BASH_REMATCH[1]}"
    return 0
  fi
  if [[ "$user_field" =~ ^[0-9]+:([0-9]+)$ ]]; then
    echo "${BASH_REMATCH[1]}"
    return 0
  fi
  # coturn/coturn:4.6.x Dockerfile: USER nobody:nogroup
  echo 65534
}

COTURN_GID="$(coturn_config_gid)"
if ! sudo -n chgrp "$COTURN_GID" "$CONF"; then
  echo "passwordless sudo required: sudo -n chgrp $COTURN_GID $CONF (see scripts/g0-session-firewall.sh)" >&2
  exit 1
fi
chmod 0640 "$CONF"