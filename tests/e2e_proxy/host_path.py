"""Host L3/L4 reachability to a container IP on a session bridge (no ARP polling gate)."""

from __future__ import annotations

import logging
import socket
import time
from pathlib import Path
from typing import Callable

from .diagnostics import run_cmd

logger = logging.getLogger(__name__)

CmdRunner = Callable[[list[str]], object]


def _carrier_up(bridge_dev: str) -> bool:
    path = Path(f"/sys/class/net/{bridge_dev}/carrier")
    if not path.is_file():
        return True
    return path.read_text(encoding="utf-8").strip() == "1"


def route_get_text(target_ip: str, *, runner: CmdRunner = run_cmd) -> str:
    proc = runner(["ip", "route", "get", target_ip])
    stdout = getattr(proc, "stdout", "") or ""
    stderr = getattr(proc, "stderr", "") or ""
    return (stdout or stderr).strip()


def host_route_uses_dev(target_ip: str, bridge_dev: str, *, runner: CmdRunner = run_cmd) -> bool:
    text = route_get_text(target_ip, runner=runner)
    return bool(text) and bridge_dev in text


def tcp_connect_ok(ip: str, port: int, *, timeout: float = 2.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True, "connected"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def wait_host_path_ready(
    target_ip: str,
    *,
    port: int,
    bridge_dev: str,
    timeout: float = 45.0,
    runner: CmdRunner = run_cmd,
) -> None:
    """Wait until the host can TCP-connect to the container (bridge up + route + datapath)."""
    deadline = time.monotonic() + float(timeout)
    last_route = ""
    last_tcp = ""
    last_carrier = ""
    while time.monotonic() < deadline:
        last_carrier = "up" if _carrier_up(bridge_dev) else "down"
        if last_carrier != "up":
            time.sleep(0.2)
            continue
        last_route = route_get_text(target_ip, runner=runner)
        if bridge_dev not in last_route:
            time.sleep(0.25)
            continue
        ok, last_tcp = tcp_connect_ok(target_ip, port)
        if ok:
            logger.info(
                "e2e host path ready ip=%s port=%s bridge=%s",
                target_ip,
                port,
                bridge_dev,
            )
            return
        time.sleep(0.35)
    raise TimeoutError(
        f"host path to {target_ip}:{port} on {bridge_dev!r} not ready within {timeout}s "
        f"(carrier={last_carrier}; route={last_route or 'empty'}; tcp={last_tcp})"
    )