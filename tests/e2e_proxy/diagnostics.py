"""Host connectivity diagnostics for e2e (no secrets)."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_REDACT = (
    (re.compile(r"(?i)(goblin_gate|NEKO_SESSION|Bearer\s+)\S+"), r"\1<redacted>"),
    (re.compile(r"[?&]t=[^&\s]+"), "?t=<redacted>"),
    (re.compile(r'"t"\s*:\s*"[^"]+"'), '"t":"<redacted>"'),
)


def _redact(text: str) -> str:
    out = text
    for pattern, repl in _REDACT:
        out = pattern.sub(repl, out)
    return out


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    sudo = shutil.which("sudo")
    if sudo:
        try:
            proc = subprocess.run(
                [sudo, "-n", *cmd],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0 or proc.stdout.strip() or proc.stderr.strip():
                return proc
        except (OSError, subprocess.TimeoutExpired):
            pass
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10)


_runner = run_cmd


def _reject_summary() -> str:
    parts: list[str] = []
    for chain in ("DOCKER-USER", "DOCKER-FORWARD", "FORWARD"):
        proc = _runner(["iptables", "-L", chain, "-n", "-v", "-x"])
        if proc.returncode != 0:
            continue
        hits = [
            line.strip()
            for line in proc.stdout.splitlines()
            if "REJECT" in line or "DROP" in line
        ]
        if hits:
            parts.append(f"{chain}:" + " ; ".join(hits[:8]))
    return " | ".join(parts) if parts else "(no reject/drop rules listed)"


def log_connectivity_diagnostics(
    target_ip: str,
    *,
    label: str,
    bridge_dev: str | None = None,
) -> None:
    route = _runner(["ip", "route", "get", target_ip])
    logger.warning(
        "e2e diagnostics %s ip_route_get target=%s rc=%s out=%s err=%s",
        label,
        target_ip,
        route.returncode,
        route.stdout.strip(),
        route.stderr.strip(),
    )
    if bridge_dev:
        carrier_path = Path(f"/sys/class/net/{bridge_dev}/carrier")
        carrier = carrier_path.read_text().strip() if carrier_path.is_file() else "unknown"
        oper = _runner(["ip", "link", "show", bridge_dev])
        neigh_ip = _runner(["ip", "neigh", "show", target_ip, "dev", bridge_dev])
        neigh_dev = _runner(["ip", "neigh", "show", "dev", bridge_dev])
        logger.warning(
            "e2e diagnostics %s bridge=%s carrier=%s link=%s",
            label,
            bridge_dev,
            carrier,
            oper.stdout.strip().replace("\n", " | "),
        )
        logger.warning(
            "e2e diagnostics %s ip_neigh_show target=%s rc=%s out=%s",
            label,
            target_ip,
            neigh_ip.returncode,
            neigh_ip.stdout.strip(),
        )
        logger.warning(
            "e2e diagnostics %s ip_neigh_show_dev=%s lines=%s",
            label,
            bridge_dev,
            neigh_dev.stdout.strip().replace("\n", " | ")[:1500],
        )
    docker_user = _runner(["iptables", "-S", "DOCKER-USER"])
    logger.warning(
        "e2e diagnostics %s iptables_DOCKER-USER rc=%s lines=%s",
        label,
        docker_user.returncode,
        docker_user.stdout.strip().replace("\n", " | "),
    )
    logger.warning("e2e diagnostics %s reject_counters=%s", label, _reject_summary())
    for chain in ("GOBLIN-SESSIONS-FWD", "GOBLIN-SESSIONS-IN"):
        ctrs = _runner(["iptables", "-L", chain, "-n", "-v", "-x"])
        logger.warning(
            "e2e diagnostics %s %s rc=%s lines=%s",
            label,
            chain,
            ctrs.returncode,
            ctrs.stdout.strip().replace("\n", " | ")[:2000],
        )


def network_interface_diag(network_name: str, *, client: Any | None = None) -> str:
    parts: list[str] = [f"network_name={network_name}"]
    bridge_dev = ""
    if client is not None:
        try:
            net = client.networks.get(network_name)
            opts = net.attrs.get("Options") or {}
            bridge_dev = (opts.get("com.docker.network.bridge.name") or "").strip()
            ipam = (net.attrs.get("IPAM") or {}).get("Config") or []
            parts.append(f"ipam={ipam}")
        except Exception as exc:
            parts.append(f"docker inspect err={exc}")
    if bridge_dev:
        link = _runner(["ip", "addr", "show", bridge_dev])
        route = _runner(["ip", "route", "show", "dev", bridge_dev])
        parts.append(f"ip addr show {bridge_dev}:\n{link.stdout.strip()}")
        parts.append(f"ip route show dev {bridge_dev}:\n{route.stdout.strip()}")
    return _redact("\n\n".join(parts))


def control_startup_diag(ctx: dict[str, Any]) -> str:
    sock_path = ctx.get("control_socket")
    lines: list[str] = []
    if sock_path:
        path = Path(sock_path)
        lines.append(f"control_socket={path}")
        if path.is_socket():
            st = path.stat()
            lines.append(f"socket_mode={oct(st.st_mode & 0o777)} size={st.st_size}")
        else:
            lines.append("socket_present=no")
    for key in ("control_unix_thread", "control_tcp_thread"):
        th = ctx.get(key)
        if th is not None:
            lines.append(f"{key}_alive={th.is_alive()}")
    started = ctx.get("control_started_at_monotonic")
    if started is not None:
        import time

        lines.append(f"control_elapsed_s={time.monotonic() - float(started):.2f}")
    notes = ctx.get("control_startup_notes") or []
    for note in notes:
        lines.append(f"note: {note}")
    last_probe = ctx.get("control_last_probe")
    if last_probe:
        lines.append(f"last_probe: {last_probe}")
    caddy_pid = ctx.get("caddy_pid")
    if caddy_pid:
        lines.append(f"caddy_pid={caddy_pid}")
    return "\n".join(lines) if lines else "(no control startup context)"


def control_session_log_diag(ctx: dict[str, Any]) -> str:
    sid = (ctx.get("session_id") or "").strip()
    buf = list(ctx.get("control_log_buffer") or [])
    if not buf:
        return "(no control log lines captured)"
    if sid:
        lines = [line for line in buf if sid in line]
        if not lines:
            lines = buf[-60:]
    else:
        lines = buf[-60:]
    return _redact("\n".join(lines[-80:]))


def attach_failure_diagnostics(ctx: dict[str, Any]) -> str:
    """Build a redacted text blob for pytest failure reports."""
    from .connectivity_capture import capture_connectivity_bundle

    chunks: list[str] = []
    chunks.append(f"=== control startup ===\n{control_startup_diag(ctx)}")
    chunks.append(f"=== control log (session) ===\n{control_session_log_diag(ctx)}")
    if ctx.get("container_capture"):
        chunks.append(f"=== neko container (at failure) ===\n{ctx.get('container_capture')}")
    pre = ctx.get("connectivity_capture")
    if pre:
        chunks.append(f"=== connectivity (at failure) ===\n{pre}")
    elif (ctx.get("target_ip") or "").strip() and (ctx.get("bridge_dev") or "").strip():
        target_ip = (ctx.get("target_ip") or "").strip()
        bridge_dev = (ctx.get("bridge_dev") or "").strip()
        net_name = (ctx.get("network_name") or "").strip()
        cid = (ctx.get("container_ids") or [None])[0]
        if net_name:
            chunks.append(
                capture_connectivity_bundle(
                    bridge_dev=bridge_dev,
                    target_ip=target_ip,
                    network_name=net_name,
                    container_id=cid,
                    docker_client=ctx.get("docker_client"),
                    health_url=ctx.get("health_url"),
                    session_id=ctx.get("session_id"),
                    since_unix=ctx.get("test_started_at"),
                )
            )
    caddyfile = ctx.get("caddyfile")
    if caddyfile:
        path = Path(caddyfile)
        if path.is_file():
            chunks.append(f"=== Caddyfile ({path}) ===\n{_redact(path.read_text(encoding='utf-8'))}")
    routes_file = ctx.get("routes_file")
    if routes_file:
        path = Path(routes_file)
        if path.is_file():
            chunks.append(f"=== session routes ({path}) ===\n{_redact(path.read_text(encoding='utf-8'))}")
    client = ctx.get("docker_client")
    for cid in ctx.get("container_ids") or []:
        if not client or not cid:
            continue
        try:
            box = client.containers.get(cid)
            logs = box.logs(tail=200).decode("utf-8", errors="replace")
            chunks.append(f"=== docker logs {box.name} ({cid[:12]}) ===\n{_redact(logs)}")
        except Exception as exc:
            chunks.append(f"=== docker logs {cid[:12]} unavailable: {exc} ===")
    net_name = ctx.get("network_name")
    bridge_dev = ctx.get("bridge_dev")
    if net_name:
        parts = network_interface_diag(str(net_name), client=client)
        if bridge_dev:
            link = _runner(["ip", "addr", "show", str(bridge_dev)])
            route = _runner(["ip", "route", "show", "dev", str(bridge_dev)])
            parts += (
                f"\n\nip addr show {bridge_dev} (cached):\n{link.stdout.strip()}\n"
                f"ip route show dev {bridge_dev}:\n{route.stdout.strip()}"
            )
        chunks.append(f"=== harness network ===\n{parts}")
    return "\n\n".join(chunks)