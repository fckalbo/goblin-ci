"""Destructive live checks (firewall remove, Docker/control restart)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from live.conftest import wait_audit
from live.helpers import (
    assert_http_status,
    create_session,
    httpx_response_for_assert,
    load_config,
    wait_control_ready,
    wait_running,
)

pytestmark = [pytest.mark.live, pytest.mark.destructive]


@pytest.fixture(autouse=True)
def _require_destructive() -> None:
    if os.environ.get("GOBLIN_LIVE_DESTRUCTIVE") != "1":
        pytest.skip("GOBLIN_LIVE_DESTRUCTIVE=1 required")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _firewall_unit_installed() -> bool:
    if not shutil.which("systemctl"):
        return False
    proc = subprocess.run(
        ["systemctl", "is-enabled", "goblin-session-firewall.service"],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def test_remove_firewall_returns_503_then_reinstall_201(operator, session_tracker) -> None:
    script = _repo_root() / "scripts" / "g0-session-firewall.sh"
    env = {**os.environ}
    subprocess.run([str(script), "--remove"], check=True, env=env, cwd=_repo_root())
    try:
        deadline = time.time() + 20
        last = None
        while time.time() < deadline:
            r = operator.post("/v1/sessions", json={"image_id": "firefox"})
            last = r
            if r.status_code == 503:
                break
            time.sleep(0.5)
        assert last is not None and last.status_code == 503
        assert "firewall" in httpx_response_for_assert(last).lower()
    finally:
        subprocess.run([str(script)], check=True, env=env, cwd=_repo_root())
        wait_control_ready(operator, timeout=90.0)
    r2 = create_session(operator, retry_503_once=True)
    assert_http_status(r2, 201)
    session_tracker.append(r2.json()["id"])


def _proxy_https_base() -> str | None:
    if os.environ.get("GOBLIN_PROXY_ENABLED", "").strip().lower() not in {"1", "true", "yes"}:
        return None
    cfg = load_config()
    port = (os.environ.get("GOBLIN_HTTPS_PORT") or "443").strip()
    port_s = "" if port == "443" else f":{port}"
    return f"https://{cfg.bind_ip}{port_s}"


def _wait_proxy_https(timeout: float = 30.0) -> None:
    base = _proxy_https_base()
    if not base:
        pytest.skip("proxy mode only")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with httpx.Client(verify=False, timeout=5.0) as client:
                if client.get(f"{base}/").status_code == 200:
                    return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    pytest.fail("front proxy did not answer on HTTPS within timeout")


def test_restart_goblin_proxy_https_and_session_survives(operator, session_tracker) -> None:
    base = _proxy_https_base()
    if not base:
        pytest.skip("proxy mode only")
    r = create_session(operator)
    assert_http_status(r, 201)
    sid = r.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    ticket = operator.post(f"/v1/sessions/{sid}/ticket").json()["connect_url"]
    jar: dict[str, str] = {}
    with httpx.Client(verify=False, timeout=60.0, follow_redirects=True) as client:
        client.get(ticket)
        jar = dict(client.cookies)
    subprocess.run(["docker", "restart", "goblin-proxy"], check=True)
    _wait_proxy_https(30.0)
    with httpx.Client(verify=False, base_url=base, cookies=jar, timeout=30.0) as client:
        page = client.get(f"/s/{sid}/")
        assert page.status_code == 200


def test_restart_docker_firewall_restored_create_works(operator, session_tracker) -> None:
    if not _firewall_unit_installed():
        pytest.skip("goblin-session-firewall.service is not installed")
    r0 = create_session(operator)
    assert_http_status(r0, 201)
    sid = r0.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)

    subprocess.run(["sudo", "-n", "systemctl", "restart", "docker"], check=True)
    wait_control_ready(operator, timeout=90.0)

    overview = operator.get("/v1/overview")
    assert overview.status_code == 200
    assert overview.json().get("session_firewall") is True

    rows = operator.get("/v1/sessions", params={"include_dead": True}).json().get("sessions") or []
    row = next((s for s in rows if s.get("id") == sid), None)
    assert row is not None and row.get("status") == "dead", f"pre-restart session {sid} should be dead"
    wait_audit(operator, "session.destroy", session_id=sid, timeout=90.0)

    if sid in session_tracker:
        session_tracker.remove(sid)

    r = create_session(operator, retry_503_once=True)
    assert_http_status(r, 201)
    session_tracker.append(r.json()["id"])


def test_restart_control_while_session_running_survives(operator, session_tracker) -> None:
    r = create_session(operator)
    assert_http_status(r, 201)
    sid = r.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    restart = (
        os.environ.get("GOBLIN_CONTROL_RESTART_CMD") or "sudo -n systemctl restart goblin-control"
    ).strip()
    subprocess.run(restart, shell=True, check=True, cwd=_repo_root())
    wait_control_ready(operator, timeout=90.0)
    rows = operator.get("/v1/sessions").json().get("sessions") or []
    assert any(s.get("id") == sid and s.get("status") == "running" for s in rows)