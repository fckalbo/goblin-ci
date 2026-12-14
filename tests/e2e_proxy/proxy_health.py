"""Injectable front-proxy health probe for e2e (local Caddy, no goblin-proxy container)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from control.proxy_container import ProxyContainerCheck, ProxyContainerStatus

logger = logging.getLogger(__name__)

CADDY_SESSION_PROBE_PATH = "/s/__probe__/"


def caddy_admin_socket_probe(admin_socket: Path) -> ProxyContainerCheck:
    sock = Path(admin_socket)

    def _check(_settings) -> ProxyContainerStatus:
        if sock.is_socket():
            return ProxyContainerStatus(ok=True)
        return ProxyContainerStatus(ok=False, message="local Caddy admin socket not reachable")

    return _check


def _httpx_uds_client(socket_path: Path) -> httpx.Client:
    transport = httpx.HTTPTransport(uds=str(socket_path.resolve()))
    return httpx.Client(transport=transport, base_url="http://localhost", timeout=3.0)


def probe_caddy_admin_config(admin_socket: Path) -> tuple[bool, str]:
    sock = Path(admin_socket)
    if not sock.is_socket():
        return False, "admin unix socket missing"
    try:
        with _httpx_uds_client(sock) as client:
            resp = client.get("/config/")
            if resp.status_code == 200:
                return True, f"GET /config/ -> {resp.status_code}"
            return False, f"GET /config/ -> {resp.status_code}"
    except httpx.HTTPError as exc:
        return False, f"admin GET /config/: {type(exc).__name__}: {exc}"


def probe_caddy_https_session_miss(https_base: str, *, verify: str) -> tuple[bool, str]:
    """Empty routes file: unknown session paths fall through to Caddy ``respond 404``."""
    url = f"{https_base.rstrip('/')}{CADDY_SESSION_PROBE_PATH}"
    try:
        resp = httpx.get(url, verify=verify, timeout=3.0)
        if resp.status_code == 404:
            return True, f"GET {CADDY_SESSION_PROBE_PATH} -> 404"
        return False, f"GET {CADDY_SESSION_PROBE_PATH} -> {resp.status_code}"
    except httpx.HTTPError as exc:
        return False, f"GET {CADDY_SESSION_PROBE_PATH}: {type(exc).__name__}: {exc}"


def wait_caddy_front_ready(
    https_base: str,
    *,
    verify: str,
    admin_socket: Path,
    timeout: float = 30.0,
) -> None:
    """Wait until Caddy (not control upstream) answers on HTTPS and admin API."""
    deadline = time.monotonic() + float(timeout)
    last_admin = "not probed"
    last_https = "not probed"
    while time.monotonic() < deadline:
        admin_ok, last_admin = probe_caddy_admin_config(admin_socket)
        https_ok, last_https = probe_caddy_https_session_miss(https_base, verify=verify)
        if admin_ok and https_ok:
            logger.info(
                "e2e caddy ready admin=%s https=%s",
                last_admin,
                last_https,
            )
            return
        time.sleep(0.25)
    raise TimeoutError(
        f"caddy not ready within {timeout}s "
        f"(admin: {last_admin}; https: {last_https})"
    )


def probe_control_unix(control_socket: Path) -> tuple[bool, str]:
    sock = Path(control_socket)
    if not sock.is_socket():
        return False, "control unix socket missing"
    try:
        with _httpx_uds_client(sock) as client:
            for path, ok_status in (
                ("/healthz", {200, 204}),
                ("/internal/v1/proxy/verify?s=e2e0", {401}),
            ):
                try:
                    resp = client.get(path)
                except httpx.HTTPError as exc:
                    return False, f"GET {path}: {type(exc).__name__}: {exc}"
                if resp.status_code in ok_status:
                    return True, f"GET {path} -> {resp.status_code}"
                if path == "/healthz" and resp.status_code == 404:
                    continue
                return False, f"GET {path} -> {resp.status_code}"
        return False, "no control probe path matched"
    except OSError as exc:
        return False, f"control socket: {type(exc).__name__}: {exc}"


def wait_control_unix_ready(control_socket: Path, *, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + float(timeout)
    last = "not probed"
    while time.monotonic() < deadline:
        ok, last = probe_control_unix(control_socket)
        if ok:
            logger.info("e2e control unix ready %s", last)
            return
        time.sleep(0.25)
    raise TimeoutError(f"control not ready within {timeout}s ({last})")


# Backwards-compatible name (deprecated: probed control via GET /).
wait_caddy_https_ready = wait_caddy_front_ready