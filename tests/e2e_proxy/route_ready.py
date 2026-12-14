"""Wait until Caddy has imported a session route (not the snippet 404 fallback)."""

from __future__ import annotations

import time

import httpx


def wait_session_route(
    https_base: str,
    session_prefix: str,
    *,
    verify: str,
    timeout: float = 15.0,
    session_id: str | None = None,
) -> None:
    base = https_base.rstrip("/")
    path = session_prefix if session_prefix.startswith("/") else f"/{session_prefix}"
    deadline = time.monotonic() + float(timeout)
    last = None
    while time.monotonic() < deadline:
        try:
            last = httpx.get(f"{base}{path}", verify=verify, timeout=3.0).status_code
            if last == 401:
                return
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(0.25)
    sid = session_id or path.strip("/").split("/")[-1] or path
    raise TimeoutError(
        f"session route {path!r} session_id={sid!r} still missing after {timeout}s (last={last!r})"
    )