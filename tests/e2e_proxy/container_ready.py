"""Wait until Neko is running and enslaved to the session bridge."""

from __future__ import annotations

import logging
import time
from typing import Any

from .container_capture import capture_neko_container_bundle
from .diagnostics import run_cmd
from .host_path import wait_host_path_ready

logger = logging.getLogger(__name__)


class NekoContainerNotReadyError(RuntimeError):
    """Neko container missing, exited, or not attached to the session bridge."""


def bridge_has_slave(bridge_dev: str) -> bool:
    proc = run_cmd(["bridge", "link", "show"])
    text = (proc.stdout or "") + (proc.stderr or "")
    return f"master {bridge_dev}" in text


def _container_state(client: Any, container_id: str) -> tuple[str, dict[str, Any]]:
    try:
        box = client.containers.get(container_id)
        box.reload()
        state = box.attrs.get("State") or {}
        return str(state.get("Status") or "unknown"), state
    except Exception as exc:
        return "missing", {"Error": str(exc)}


def _ip_on_network(client: Any, container_id: str, network_name: str) -> str:
    box = client.containers.get(container_id)
    box.reload()
    nets = box.attrs.get("NetworkSettings", {}).get("Networks") or {}
    entry = nets.get(network_name) or {}
    return (entry.get("IPAddress") or "").strip()


def wait_neko_container_attached(
    client: Any,
    container_id: str,
    *,
    network_name: str,
    bridge_dev: str,
    timeout: float = 60.0,
    failure_ctx: dict[str, Any] | None = None,
) -> str:
    """Return container IP on ``network_name`` once the veth is on ``bridge_dev``."""
    deadline = time.monotonic() + float(timeout)
    last_status = ""
    last_state: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last_status, last_state = _container_state(client, container_id)
        if last_status in {"exited", "dead", "removing", "missing"}:
            break
        if last_status == "running":
            if bridge_has_slave(bridge_dev):
                ip = _ip_on_network(client, container_id, network_name)
                if ip:
                    logger.info(
                        "e2e neko attached id=%s ip=%s bridge=%s",
                        container_id[:12],
                        ip,
                        bridge_dev,
                    )
                    return ip
        time.sleep(0.3)
    sid = (failure_ctx or {}).get("session_id")
    since = (failure_ctx or {}).get("test_started_at")
    bundle = capture_neko_container_bundle(
        docker_client=client,
        container_id=container_id,
        session_id=sid,
        since_unix=since,
    )
    if failure_ctx is not None:
        failure_ctx["container_capture"] = bundle
        failure_ctx["neko_exit"] = {
            "status": last_status,
            "exit_code": last_state.get("ExitCode"),
            "oom_killed": last_state.get("OOMKilled"),
            "error": last_state.get("Error"),
        }
    raise NekoContainerNotReadyError(
        f"neko container {container_id[:12]} not attached on {bridge_dev!r} "
        f"(status={last_status}; exit={last_state.get('ExitCode')}; "
        f"oom={last_state.get('OOMKilled')}; bridge_slave={bridge_has_slave(bridge_dev)})\n"
        f"{bundle[:2000]}"
    )


def wait_neko_reachable_from_host(
    client: Any,
    container_id: str,
    *,
    ip: str,
    network_name: str,
    bridge_dev: str,
    failure_ctx: dict[str, Any] | None = None,
    timeout: float = 45.0,
) -> None:
    """Re-check attach + host TCP:8080 (container may exit after attach)."""
    try:
        wait_host_path_ready(ip, port=8080, bridge_dev=bridge_dev, timeout=timeout)
    except TimeoutError:
        status, state = _container_state(client, container_id)
        if status != "running" or not bridge_has_slave(bridge_dev):
            sid = (failure_ctx or {}).get("session_id")
            bundle = capture_neko_container_bundle(
                docker_client=client,
                container_id=container_id,
                session_id=sid,
                since_unix=(failure_ctx or {}).get("test_started_at"),
            )
            if failure_ctx is not None:
                failure_ctx["container_capture"] = bundle
            raise NekoContainerNotReadyError(
                f"host path failed; container status={status} exit={state.get('ExitCode')} "
                f"bridge_slave={bridge_has_slave(bridge_dev)}\n{bundle[:1500]}"
            ) from None
        raise