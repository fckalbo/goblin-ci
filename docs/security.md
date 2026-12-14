# Security

| Threat | Control |
|---|---|
| User gets page DOM/JS | Pixels / WebRTC only. No CDP to the PC. |
| Session reaches Goblin docker.sock | Do not mount it. Unprivileged. `cap_drop: ALL`, `no-new-privileges`. |
| Appliance: control instance | Each control instance has **`GOBLIN_INSTANCE_ID`** (or auto-generated `instance.id` in state). Session containers get **`goblin.instance`**; the reaper only stops orphans for its own id. Unlabelled legacy containers are reaped only when **`container_id`** matches a row in **this** control's database; other instances' containers are left alone. |
| Appliance: control vs runner | Control has **no** Docker socket. **goblin-runner** alone holds `/var/run/docker.sock` (`network_mode: none` elsewhere). Runner API on volume **goblin-runner-sock** at `/run/goblin/runner.sock` mode **660**, group **GOBLIN_RUNNER_GID** (10010); control joins that group. **SO_PEERCRED** accepts only **GOBLIN_CONTROL_UID** (10001); the runner’s own UID may call **`health`** for the container healthcheck only. Verbs: `start_session`, `stop_session`, `inspect_session`, `list_sessions`, `pull_image`, `image_status`, `oom_snapshot`, `read_image_file` (catalog ref + H4 policy paths only), `proxy_exec` (fmt/validate/reload on proxy only — no `container_id` override), `proxy_status`, `health`. Refuses `exec` / `exec_run` and non-catalog images. |
| Appliance: hop listener | TLS on **GOBLIN_HOP_CONTROL_IP** (hop network); not `0.0.0.0` or sessions IP. Certs from mounted secrets. |
| Appliance: hop network exposure | **`goblin-hop`** is **internal** (no internet egress). Members: control, front proxy, and later the gateway sidecar. Attaching **goblin-proxy** at **GOBLIN_HOP_PROXY_IP** only lets control confirm routes over HTTPS without punching a sessions-firewall hole to **GOBLIN_PROXY_IP**; the proxy still serves the same public vhost there (TLS + session paths). Sessions remain blocked from **GOBLIN_PROXY_IP** on the sessions bridge. |

### Appliance: what listens where

| Service | Network | Address | Listener / role |
|---|---|---|---|
| goblin-control | hop (`goblin-hop`) | **GOBLIN_HOP_CONTROL_IP** | Hop HTTPS API (`/v1/*` for sidecar) |
| goblin-control | sessions | **GOBLIN_CONTROL_SESSIONS_IP** | Internal control (firewall: sessions cannot connect) |
| goblin-proxy | sessions | **GOBLIN_PROXY_IP** | Caddy → Neko upstreams on session bridge |
| goblin-proxy | hop | **GOBLIN_HOP_PROXY_IP** | Same Caddy public site; control route probes only |
| goblin-proxy | host publish | **SWG_DATA_IP:4443** | User-facing HTTPS |
| Appliance: firewall status | Host `GOBLIN_FIREWALL_HOST_DIR` → control `/run/goblin-fw` (read-only). Prefix **GOBLIN_FIREWALL_CHAIN_PREFIX** (farm default `GOBLIN-SESSIONS`; lab sim uses `GOBLIN-SIM` so farm chains are not flushed). Hash from `python -m control.firewall --status-hash`; **goblin-session-firewall.timer** runs `--verify` ~60s. |
| Appliance: volumes | **goblin-state** (control DB); **goblin-runner-state** (runner id/registry; runner only); **goblin-runner-sock** (runner+control); **goblin-control-sock** (control+proxy); **goblin-proxy-routes** (control+runner+proxy); host **GOBLIN_FIREWALL_HOST_DIR** (control only). Proxy does **not** mount runner.sock. Runner does **not** mount goblin-state. |
| Appliance: `goblin-proxy` caps | `cap_drop: ALL` and `no-new-privileges` on all Goblin services. Caddy ships `/usr/bin/caddy` with **file** `cap_net_bind_service`; exec as non-root fails with `cap_drop: ALL` unless **`cap_add: NET_BIND_SERVICE`** restores only that capability in the **bounding set** (listener is **4443** inside the container — the file cap is still required to exec the binary, not to bind 1024 ports). |
| Appliance: `goblin-turn` caps | Same pattern as proxy: coturn's `/usr/bin/turnserver` carries **file** `cap_net_bind_service`; with `cap_drop: ALL` the service needs **`cap_add: NET_BIND_SERVICE`** or `execve` fails with EPERM (exit **126**). |
| Session reaches Amastan / LAN / host | Dedicated `goblin-sessions` bridge (ICC off) + host `GOBLIN-SESSIONS` iptables. Appliance host script blocks gateway compose subnets + appliance IPs; see [appliance-mode.md](appliance-mode.md). Until H5, egress is **isolated, not filtered** (internet allowed; company proxy path not enforced yet). |
| Breakout | Per-session mem/CPU/pid cgroup limits; dedicated bridge; G4: microVM. |
| File steal | Upload/download off by default. |
| Tor used as silent SWG bypass | Tor only on Goblin; audit `off_path`; never `verdict=rbi`. |
| UDP on the wrong NIC | ICE candidates use `GOBLIN_BIND_IP` only. |
| Multi-user hijack | One controller per session. No Neko room. |
| Secrets in images | Catalog pins; no `.env` in git. |
| Oversubscribed VM | Admission uses reserved RAM + CPU budget, not a single `MemAvailable` sample. |

## Session isolation (H1)

- Containers attach only to `GOBLIN_SESSION_NETWORK` (default `goblin-sessions`), not the default Docker bridge.
- Host firewall (`scripts/g0-session-firewall.sh`): chains `{GOBLIN_FIREWALL_CHAIN_PREFIX}-FWD` / `-IN` (default `GOBLIN-SESSIONS-*`) jumped from `DOCKER-USER` / `INPUT` on the session bridge. `--remove` drops only that prefix and bridge. Appliance with proxy: **GOBLIN_CONTROL_SESSIONS_IP** may open **TCP 8080** to session containers only (Neko health/login); sessions remain **DROP**ped to control's IP and **NEW** to **GOBLIN_PROXY_IP**.
- Coturn (optional) uses `--use-auth-secret`; the shared secret lives in `coturn/turnserver.conf` on the guest (mode `0640`, group = coturn image gid via `sudo -n chgrp`, see `scripts/g0_coturn_conf_acl.sh`) and in `.env` for control. Control mints a time-limited username/credential per session (HMAC-SHA1 REST scheme, TTL + 5 minutes). `scripts/g0-enable-tls-turn.sh` refuses to leave a running container if the config is unreadable or auth checks fail.
- Each session has `mem_limit` (no swap), `nano_cpus`, and `pids_limit`.

## Residual risks (honest)

- Shared host kernel with session processes (G4 microVM is the stronger story).
- With `GOBLIN_PROXY_ENABLED=true`, the farm TLS key lives in Caddy only; sessions use `NEKO_SERVER_PROXY` and never bind-mount `.key` files.
- HTTP `:8088` rejects the operator bearer (hop + `/ca.crt` only); operators use HTTPS via the front proxy.
- Operator must install and keep the session firewall on the host: farm uses `scripts/g0-session-firewall.sh`; appliance uses `deploy/appliance/goblin-appliance-firewall.sh` (writes `/run/goblin/firewall.status` for control). Control reports `session_firewall` on `GET /v1/overview` and blocks create when `GOBLIN_REQUIRE_SESSION_FIREWALL=true` and rules are missing or status is stale.
- Per-session OOM: reaper reads `OOMKilled` and cgroup `oom_kill`; audit action `session.oom`; `GET /v1/overview` lists `oom_events` per session.

Honesty: Goblin is **isolation of the browser from the PC**, not anonymity, not DLP, not a VPN. Tor’s anonymity properties are Tor’s; Goblin only sandboxes the client.