"""Wait for Neko HTTP health before ticket exchange (same URL as control neko_login)."""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from .connectivity_capture import capture_connectivity_bundle
from .container_ready import wait_neko_reachable_from_host

logger = logging.getLogger(__name__)


def _record_connectivity_failure(failure_ctx: dict[str, Any] | None, *, health_url: str) -> None:
    if failure_ctx is None:
        return
    target_ip = (failure_ctx.get("target_ip") or urlparse(health_url).hostname or "").strip()
    bridge_dev = (failure_ctx.get("bridge_dev") or "").strip()
    net_name = (failure_ctx.get("network_name") or "").strip()
    if not (target_ip and bridge_dev and net_name):
        return
    cid = failure_ctx.get("focus_container_id")
    if not cid:
        ids = failure_ctx.get("container_ids") or []
        if ids:
            cid = ids[-1]
    failure_ctx["health_url"] = health_url
    failure_ctx["connectivity_capture"] = capture_connectivity_bundle(
        bridge_dev=bridge_dev,
        target_ip=target_ip,
        network_name=net_name,
        container_id=cid,
        docker_client=failure_ctx.get("docker_client"),
        health_url=health_url,
        session_id=failure_ctx.get("session_id"),
        since_unix=failure_ctx.get("test_started_at"),
    )


def wait_neko_health(
    http_base: str,
    *,
    timeout: float = 90.0,
    bridge_dev: str | None = None,
    container_id: str | None = None,
    network_name: str | None = None,
    failure_ctx: dict[str, Any] | None = None,
) -> None:
    """Poll ``{http_base}/health`` until status 200 (no secrets logged)."""
    base = http_base if http_base.endswith("/") else f"{http_base}/"
    health_url = urljoin(base, "health")
    target_ip = urlparse(health_url).hostname or ""
    if failure_ctx is not None and target_ip:
        failure_ctx["target_ip"] = target_ip
        failure_ctx["health_url"] = health_url
    logger.info("e2e neko health wait url=%s timeout=%s", health_url, timeout)
    path_timeout = min(45.0, float(timeout) * 0.5)
    client = failure_ctx.get("docker_client") if failure_ctx else None
    if bridge_dev and target_ip and container_id and client:
        try:
            wait_neko_reachable_from_host(
                client,
                container_id,
                ip=target_ip,
                network_name=network_name or "",
                bridge_dev=bridge_dev,
                failure_ctx=failure_ctx,
                timeout=path_timeout,
            )
        except Exception:
            _record_connectivity_failure(failure_ctx, health_url=health_url)
            raise
    deadline = time.monotonic() + float(timeout)
    last_status: int | None = None
    last_exc: str | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(health_url, timeout=3.0)
            last_status = response.status_code
            if response.status_code == 200:
                logger.info("e2e neko health ready url=%s status=200", health_url)
                return
            logger.debug(
                "e2e neko health probe url=%s status=%s",
                health_url,
                response.status_code,
            )
        except httpx.HTTPError as exc:
            last_exc = f"{type(exc).__name__}: {exc}"
            logger.debug("e2e neko health probe url=%s err=%s", health_url, last_exc)
        time.sleep(0.5)
    _record_connectivity_failure(failure_ctx, health_url=health_url)
    logger.warning(
        "e2e neko health gave up url=%s last_status=%s last_error=%s",
        health_url,
        last_status,
        last_exc,
    )
    if last_status is not None:
        raise TimeoutError(
            f"neko health not ready within {timeout}s url={health_url} last_status={last_status}"
        )
    raise TimeoutError(
        f"neko health not ready within {timeout}s url={health_url} last_error={last_exc or 'unknown'}"
    )