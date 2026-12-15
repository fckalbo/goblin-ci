# shellcheck shell=bash
# Host-side TLS/TURN secret file prep for appliance-sim (sourced, not executed).
set_host_secret_file() {
  local mode="$1" uid="$2" gid="$3" path="$4"
  chmod "$mode" "$path"
  sudo -n chown "${uid}:${gid}" "$path"
}

prepare_host_secret_tree() {
  local sim_root="$1" sec="$2" cert="$3" key="$4" turn="${5:-}" turn_gid="${6:-10001}"
  chmod 711 "$sim_root" "$sec"
  set_host_secret_file 644 10001 10001 "$cert"
  set_host_secret_file 640 10001 10001 "$key"
  if [[ -n "$turn" && -f "$turn" ]]; then
  # root:goblin (10001), 0440 — turn-render (uid 10001) and coturn (65534 + group_add 10001) read via group.
    set_host_secret_file 440 0 "$turn_gid" "$turn"
  fi
}