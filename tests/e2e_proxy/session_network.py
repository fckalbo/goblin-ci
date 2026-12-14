"""Ephemeral Docker session network for e2e (per-run subnet, labelled teardown)."""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any

from control.network import ensure_session_network

from .e2e_context import e2e_labels
from .subnet_pick import default_proxy_ip_for_subnet, pick_free_session_subnet
from .host_path import wait_host_path_ready
from .teardown import destroy_session_network, purge_leftover_e2e_labeled

logger = logging.getLogger(__name__)

WARM_HTTP_PORT = 18080


@dataclass(frozen=True)
class E2eSessionNetwork:
    name: str
    bridge: str
    subnet: str
    proxy_ip: str


def new_network_name() -> str:
    return f"goblin-e2e-{secrets.token_hex(4)}"


def new_bridge_name() -> str:
    # Linux interface names max 15 chars.
    return f"gbl-e2e-{secrets.token_hex(2)}"


def _overlap_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "pool overlaps" in text or "overlaps with other" in text


def create_ephemeral_session_network(
    client: Any,
    *,
    subnet: str | None = None,
) -> E2eSessionNetwork:
    """Create a fresh session bridge with a non-colliding /28 subnet."""
    last_exc: Exception | None = None
    fixed = (subnet or "").strip()
    for attempt in range(10):
        name = new_network_name()
        bridge = new_bridge_name()
        picked = fixed or pick_free_session_subnet(client)
        proxy_ip = default_proxy_ip_for_subnet(picked)
        labels = {**e2e_labels(), "goblin.e2e.role": "session-network"}
        try:
            status = ensure_session_network(
                client,
                name,
                picked,
                proxy_ip=proxy_ip,
                require_ip_range=True,
                bridge_name=bridge,
                labels=labels,
            )
            if not status.ok:
                raise RuntimeError(f"e2e session network not ready: {status.message}")
        except Exception as exc:
            last_exc = exc if isinstance(exc, Exception) else Exception(str(exc))
            if _overlap_error(exc):
                logger.warning(
                    "e2e subnet overlap attempt=%s subnet=%s: %s",
                    attempt + 1,
                    picked,
                    exc,
                )
                time.sleep(0.4 + attempt * 0.1)
                fixed = ""
                continue
            raise
        logger.info(
            "e2e created session network name=%s bridge=%s subnet=%s proxy_ip=%s attempt=%s",
            name,
            bridge,
            picked,
            proxy_ip,
            attempt + 1,
        )
        return E2eSessionNetwork(name=name, bridge=bridge, subnet=picked, proxy_ip=proxy_ip)
    raise RuntimeError(f"e2e could not allocate session network after retries: {last_exc}")


def bridge_for_network(client: Any, network_name: str) -> str:
    net = client.networks.get(network_name)
    opts = net.attrs.get("Options") or {}
    bridge = (opts.get("com.docker.network.bridge.name") or "").strip()
    if bridge:
        return bridge
    raise RuntimeError(f"bridge name missing for network {network_name}")


def _container_ip_on_network(container: Any, network_name: str) -> str:
    container.reload()
    nets = container.attrs.get("NetworkSettings", {}).get("Networks") or {}
    entry = nets.get(network_name) or {}
    return (entry.get("IPAddress") or "").strip()


def warm_docker_network(client: Any, network_name: str, *, bridge_dev: str, timeout: float = 60.0) -> None:
    """Prime Docker iptables and confirm host→container TCP on a new bridge before Neko."""
    warm_ref = "busybox:1.36"
    try:
        client.images.get(warm_ref)
    except Exception:
        try:
            client.images.pull(warm_ref)
        except Exception as exc:
            logger.warning("e2e network warm-up skipped (no busybox): %s", exc)
            return
    c = None
    try:
        c = client.containers.run(
            warm_ref,
            command=["sh", "-c", f"busybox httpd -f -p {WARM_HTTP_PORT}"],
            network=network_name,
            detach=True,
            labels={**e2e_labels(), "goblin.e2e.role": "network-warmup"},
        )
        ip = _container_ip_on_network(c, network_name)
        if not ip:
            raise RuntimeError(f"warm-up container has no IP on {network_name}")
        wait_host_path_ready(
            ip,
            port=WARM_HTTP_PORT,
            bridge_dev=bridge_dev,
            timeout=timeout,
        )
        logger.info(
            "e2e network warm-up host path ready ip=%s bridge=%s",
            ip,
            bridge_dev,
        )
    except Exception as exc:
        logger.warning("e2e network warm-up failed: %s", exc)
        raise
    finally:
        if c is not None:
            try:
                c.stop(timeout=5)
            except Exception:
                pass
            try:
                c.remove(force=True)
            except Exception:
                pass


# Backwards-compatible aliases for older imports.
purge_leftover_e2e_networks = purge_leftover_e2e_labeled