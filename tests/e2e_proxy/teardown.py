"""Remove Docker objects labelled goblin.e2e (any value)."""

from __future__ import annotations

import logging
from typing import Any

from .e2e_context import E2E_LABEL_KEY

logger = logging.getLogger(__name__)


def _stop_remove_container(client: Any, container_id: str) -> bool:
    try:
        box = client.containers.get(container_id)
    except Exception:
        return False
    name = (box.name or container_id[:12]).strip()
    try:
        box.stop(timeout=10)
    except Exception:
        pass
    try:
        box.remove(force=True)
        logger.info("e2e purged container name=%s", name)
        return True
    except Exception as exc:
        logger.warning("e2e failed to remove container %s: %s", name, exc)
        return False


def destroy_session_network(client: Any, network_name: str) -> None:
    try:
        net = client.networks.get(network_name)
    except Exception:
        return
    try:
        net.reload()
        for endpoint in list(net.containers or []):
            cid = getattr(endpoint, "id", None) or str(endpoint)
            _stop_remove_container(client, str(cid))
        net.remove()
        logger.info("e2e removed session network name=%s", network_name)
    except Exception as exc:
        logger.warning("e2e failed to remove network %s: %s", network_name, exc)


def purge_leftover_e2e_labeled(client: Any) -> list[str]:
    """Stop containers and networks left from prior e2e runs. Returns human lines for logging."""
    lines: list[str] = []
    filters = {"label": E2E_LABEL_KEY}
    for box in client.containers.list(all=True, filters=filters):
        name = (box.name or box.short_id or "?").strip()
        if _stop_remove_container(client, box.id):
            lines.append(f"container {name}")
    for net in client.networks.list(filters=filters):
        nname = (net.attrs.get("Name") or "").strip()
        if not nname:
            continue
        destroy_session_network(client, nname)
        lines.append(f"network {nname}")
    if lines:
        logger.warning("e2e purge removed prior leftovers: %s", "; ".join(lines))
    return lines


def assert_no_e2e_labels(client: Any) -> None:
    left_c = client.containers.list(all=True, filters={"label": E2E_LABEL_KEY})
    left_n = client.networks.list(filters={"label": E2E_LABEL_KEY})
    if left_c or left_n:
        names = [c.name for c in left_c] + [
            (n.attrs.get("Name") or "") for n in left_n
        ]
        raise AssertionError(
            f"e2e leak: labelled resources remain: {', '.join(n for n in names if n)}"
        )