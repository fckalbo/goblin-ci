"""Connectivity capture at failure time (pytest attachment / offline tests)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from .container_capture import capture_neko_container_bundle
from .diagnostics import _redact, run_cmd

CmdRunner = Callable[[list[str]], Any]

_IPTABLES_CHAINS = (
    ("-S", "DOCKER-USER"),
    ("-S", "DOCKER-FORWARD"),
    ("-S", "DOCKER"),
    ("-L", "FORWARD"),
    ("-L", "INPUT"),
    ("-L", "OUTPUT"),
    ("-L", "GOBLIN-SESSIONS-FWD"),
    ("-L", "GOBLIN-SESSIONS-IN"),
)


def _section(title: str, body: str) -> str:
    return f"=== {title} ===\n{body.strip() or '(empty)'}"


def _proc_text(proc: Any) -> str:
    rc = getattr(proc, "returncode", "?")
    out = (getattr(proc, "stdout", "") or "").strip()
    err = (getattr(proc, "stderr", "") or "").strip()
    return f"rc={rc}\n{out}\n{err}".strip()


def _inspect_network(client: Any, network_name: str) -> str:
    try:
        net = client.networks.get(network_name)
        attrs = net.attrs
        summary = {
            "Name": attrs.get("Name"),
            "Driver": attrs.get("Driver"),
            "Options": attrs.get("Options"),
            "IPAM": attrs.get("IPAM"),
        }
        return _redact(json.dumps(summary, indent=2, sort_keys=True))
    except Exception as exc:
        return f"error: {exc}"


def _inspect_container(client: Any, container_id: str) -> str:
    try:
        box = client.containers.get(container_id)
        box.reload()
        attrs = box.attrs
        nets = (attrs.get("NetworkSettings") or {}).get("Networks") or {}
        summary = {
            "Id": attrs.get("Id"),
            "Name": attrs.get("Name"),
            "State": attrs.get("State"),
            "Networks": nets,
        }
        return _redact(json.dumps(summary, indent=2, sort_keys=True))
    except Exception as exc:
        return f"error: {exc}"


def probe_health_from_network(
    client: Any,
    network_name: str,
    health_url: str,
) -> tuple[bool, str]:
    """Run curl inside the session network (container-to-container path)."""
    if client is None:
        return False, "no docker client"
    images = ("curlimages/curl:8.10.0", "curlimages/curl:8.5.0", "alpine:3.20")
    last = ""
    from .e2e_context import e2e_labels

    for ref in images:
        try:
            client.images.get(ref)
        except Exception:
            try:
                client.images.pull(ref)
            except Exception as exc:
                last = f"{ref}: pull failed: {exc}"
                continue
        try:
            if ref.startswith("alpine"):
                cmd = ["wget", "-qO-", "--timeout=3", health_url]
            else:
                cmd = [
                    "curl",
                    "-sS",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "--max-time",
                    "3",
                    health_url,
                ]
            out = client.containers.run(
                ref,
                command=cmd,
                network=network_name,
                remove=True,
                labels={**e2e_labels(), "goblin.e2e.role": "net-curl-probe"},
            )
            body = out.decode("utf-8", errors="replace").strip() if isinstance(out, bytes) else str(out).strip()
            return True, f"{ref}: {body or 'ok'}"
        except Exception as exc:
            last = f"{ref}: {exc}"
    return False, last or "probe failed"


def capture_connectivity_bundle(
    *,
    bridge_dev: str,
    target_ip: str,
    network_name: str,
    container_id: str | None = None,
    docker_client: Any | None = None,
    health_url: str | None = None,
    session_id: str | None = None,
    since_unix: float | None = None,
    runner: CmdRunner = run_cmd,
) -> str:
    chunks: list[str] = []
    chunks.append(_section(f"ip -d link show {bridge_dev}", _proc_text(runner(["ip", "-d", "link", "show", bridge_dev]))))
    chunks.append(_section("bridge link", _proc_text(runner(["bridge", "link"]))))
    chunks.append(
        _section(
            f"ip neigh show dev {bridge_dev}",
            _proc_text(runner(["ip", "neigh", "show", "dev", bridge_dev])),
        )
    )
    chunks.append(
        _section(f"ip route get {target_ip}", _proc_text(runner(["ip", "route", "get", target_ip])))
    )
    chunks.append(
        _section(
            "sysctl net.bridge.bridge-nf-call-iptables",
            _proc_text(runner(["sysctl", "net.bridge.bridge-nf-call-iptables"])),
        )
    )
    for flag, chain in _IPTABLES_CHAINS:
        extra = ["-n", "-v", "-x"] if flag == "-L" else []
        chunks.append(_section(f"iptables {flag} {chain}", _proc_text(runner(["iptables", flag, chain, *extra]))))
    if docker_client and network_name:
        chunks.append(_section(f"docker network {network_name}", _inspect_network(docker_client, network_name)))
    if docker_client and container_id:
        chunks.append(
            capture_neko_container_bundle(
                docker_client=docker_client,
                container_id=container_id,
                session_id=session_id,
                since_unix=since_unix,
            )
        )
    if docker_client and network_name and health_url:
        ok, msg = probe_health_from_network(docker_client, network_name, health_url)
        chunks.append(_section("in-network probe to health url", f"ok={ok}\n{msg}"))
    return _redact("\n\n".join(chunks))