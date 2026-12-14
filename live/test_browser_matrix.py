"""Live browser matrix: Brave and Chrome sessions (Firefox covered elsewhere)."""

from __future__ import annotations

import re
import subprocess
import time
from typing import Any

import httpx
import pytest

from control.catalog import image_pull_ref, load_catalog, resolve_image
from control.docker_runner import DockerRunner
from control.neko_policy import SESSION_USERNAME
from control.start_url import _IMAGE_POLICY
from live.helpers import (
    assert_http_status,
    bridge_gateway_ip,
    cgroup_memory_peak,
    container_for_session,
    create_session,
    exchange_ticket_cookies,
    inspect_session_container,
    load_config,
    neko_base_url,
    neko_http_verify,
    resolve_check,
    tcp_probe_from_container,
    wait_neko_login,
    wait_neko_ticket,
    wait_running,
)

pytestmark = pytest.mark.live

MATRIX_IDS = ("brave", "chrome")

_BROWSER_MATCH: dict[str, re.Pattern[str]] = {
    "brave": re.compile(r"(^|/)(brave|brave-browser)(\s|$)", re.I),
    "chrome": re.compile(r"(^|/)(chrome|google-chrome)(\s|$)", re.I),
}

_DISPLAY = ":99.0"


def _catalog_entry(cfg, image_id: str) -> dict[str, Any]:
    catalog = load_catalog(cfg.catalog_path)
    return resolve_image(catalog, image_id, enable_tor=False, require_digest=False)


def _pull_ref(cfg, image_id: str) -> str:
    return image_pull_ref(_catalog_entry(cfg, image_id))


def _image_pulled(ref: str) -> bool:
    return bool(DockerRunner().image_status(ref).get("pulled"))


def _skip_if_not_pulled(cfg, image_id: str) -> None:
    ref = _pull_ref(cfg, image_id)
    if not _image_pulled(ref):
        pytest.skip(f"image not pulled; run: docker pull {ref}")


def _policy_path(image_id: str) -> str:
    path, _wrap = _IMAGE_POLICY[image_id]
    return path


def _container_name(session_id: str) -> str:
    return f"goblin-{session_id}"


def _docker_exec(
    name: str,
    args: list[str],
    *,
    user: str = "neko",
    extra_env: list[str] | None = None,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "exec", "-u", user]
    for item in extra_env or []:
        cmd.extend(["-e", item])
    cmd.extend([name, *args])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _window_titles(name: str) -> str:
    proc = _docker_exec(
        name,
        [
            "xdotool",
            "search",
            "--onlyvisible",
            "--name",
            ".",
            "getwindowname",
            "%@",
        ],
        extra_env=[f"DISPLAY={_DISPLAY}"],
        timeout=20.0,
    )
    return (proc.stdout or "").strip()


def _wait_title(name: str, needle: str, timeout: float = 60.0) -> str:
    deadline = time.time() + timeout
    low = needle.lower()
    while time.time() < deadline:
        titles = _window_titles(name)
        if low in titles.lower():
            return titles
        time.sleep(2.0)
    raise TimeoutError(f"no window title containing {needle!r} within {timeout}s (last={titles!r})")


def _browser_main_pid(name: str, image_id: str) -> tuple[int, int]:
    """Return (pid, starttime jiffies) for the main browser process."""
    pattern = _BROWSER_MATCH[image_id].pattern
    code = rf"""
import os, re
pat = re.compile({pattern!r}, re.I)
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        with open(f'/proc/{{pid}}/cmdline','rb') as f:
            cmd = f.read().replace(b'\\0', b' ').decode('utf-8', 'replace')
        with open(f'/proc/{{pid}}/status') as st:
            user = next(l.split()[1] for l in st if l.startswith('Uid:'))
        if pat.search(cmd) and int(user) != 0:
            stat = open(f'/proc/{{pid}}/stat').read().split()
            print(pid, stat[21])
            break
    except (OSError, StopIteration):
        pass
"""
    proc = _docker_exec(name, ["python3", "-c", code], user="root", timeout=20.0)
    line = (proc.stdout or "").strip().splitlines()
    if not line:
        raise AssertionError(f"no browser process matched for {image_id}: stderr={(proc.stderr or '')[:200]}")
    pid_s, start_s = line[-1].split()
    return int(pid_s), int(start_s)


def _supervisor_has_browser_restart(name: str, image_id: str) -> bool:
    needle = {"brave": "brave", "chrome": "chrome"}.get(image_id, image_id)
    for log_path in ("/var/log/supervisor/supervisord.log", "/var/log/supervisor/supervisor.log"):
        proc = _docker_exec(name, ["bash", "-c", f"test -r {log_path} && tail -n 200 {log_path} || true"], user="root")
        text = proc.stdout or ""
        if not text.strip():
            continue
        for line in text.splitlines():
            if needle in line.lower() and "restart" in line.lower():
                return True
    return False


def _assert_browser_stable(name: str, image_id: str, seconds: float = 60.0) -> None:
    pid0, start0 = _browser_main_pid(name, image_id)
    time.sleep(seconds)
    pid1, start1 = _browser_main_pid(name, image_id)
    assert pid0 == pid1, f"browser pid changed {pid0} -> {pid1}"
    assert start0 == start1, "browser process starttime changed (restarted)"
    assert not _supervisor_has_browser_restart(name, image_id), "supervisor log shows browser restart"


def _login_user(base: str, password: str) -> dict[str, Any]:
    with httpx.Client(base_url=base, timeout=30.0, verify=False) as c:
        r = c.post("/api/login", json={"username": SESSION_USERNAME, "password": password})
    assert_http_status(r, 200)
    return r.json()


def _policy_bind_ro(attrs: dict[str, Any], image_id: str) -> None:
    path = _policy_path(image_id)
    binds = attrs.get("HostConfig", {}).get("Binds") or []
    hit = False
    for bind in binds:
        parts = str(bind).split(":")
        if len(parts) < 2:
            continue
        if parts[1] == path and (len(parts) < 3 or parts[2] == "ro"):
            hit = True
            break
    assert hit, f"expected ro policy bind at {path}, got {binds}"


@pytest.fixture(params=MATRIX_IDS, ids=MATRIX_IDS)
def image_id(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture()
def browser_session(
    operator,
    session_tracker: list[str],
    live_cfg,
    image_id: str,
) -> dict[str, Any]:
    _skip_if_not_pulled(live_cfg, image_id)
    r = create_session(operator, image_id=image_id, url="https://example.com")
    assert_http_status(r, 201)
    body = r.json()
    sid = body["id"]
    session_tracker.append(sid)
    wait_running(operator, sid, timeout=180.0)
    connect = body.get("connect_url") or ""
    assert connect
    if live_cfg.proxy_enabled:
        # H3: no session password; the one-time link sets the gate and Neko cookies.
        assert "session_password" not in body
        wait_neko_ticket(connect, live_cfg, timeout=180.0)
        cookies = exchange_ticket_cookies(operator, sid, live_cfg)
        return {**body, "id": sid, "image_id": image_id, "connect_url": connect, "cookies": cookies}
    password = body.get("session_password") or ""
    assert password
    wait_neko_login(neko_base_url(connect), password, timeout=180.0)
    return {**body, "id": sid, "image_id": image_id, "connect_url": connect, "session_password": password}


def test_digest_pinned_and_running(browser_session, live_cfg, image_id: str) -> None:
    ref = _pull_ref(live_cfg, image_id)
    attrs = inspect_session_container(browser_session["id"])
    assert attrs.get("State", {}).get("Running") is True
    from live.helpers import docker_client

    image_id_attr = str(attrs.get("Image") or "")
    dimg = docker_client().images.get(image_id_attr)
    digests = list(dimg.attrs.get("RepoDigests") or [])
    assert digests
    entry = _catalog_entry(live_cfg, image_id)
    assert any(ref in d or str(entry["digest"]) in d for d in digests)


def test_browser_process_unprivileged_stable_60s(browser_session, image_id: str) -> None:
    name = _container_name(browser_session["id"])
    _assert_browser_stable(name, image_id, seconds=60.0)


def test_start_url_example_domain_and_policy_mount(browser_session, image_id: str) -> None:
    attrs = inspect_session_container(browser_session["id"])
    _policy_bind_ro(attrs, image_id)
    name = _container_name(browser_session["id"])
    titles = _wait_title(name, "Example Domain", timeout=60.0)
    assert "example" in titles.lower()


def test_neko_user_login_clipboard_403(browser_session, live_cfg) -> None:
    base = neko_base_url(browser_session["connect_url"])
    if live_cfg.proxy_enabled:
        with httpx.Client(
            base_url=base,
            timeout=20.0,
            verify=neko_http_verify(live_cfg),
            cookies=browser_session["cookies"],
        ) as c:
            r = c.get("/api/whoami")
            assert_http_status(r, 200)
            body = r.json()
            profile = body.get("profile") or body
            assert profile.get("is_admin") is False
            assert profile.get("can_access_clipboard") is False
            assert c.get("/api/room/clipboard").status_code == 403
            assert c.post("/api/room/clipboard", json={"text": "probe"}).status_code == 403
        return
    password = browser_session["session_password"]
    profile = (_login_user(base, password).get("profile") or {})
    assert profile.get("is_admin") is False
    assert profile.get("can_access_clipboard") is False
    tok = _login_user(base, password).get("token")
    assert tok
    with httpx.Client(
        base_url=base,
        timeout=20.0,
        verify=False,
        headers={"Authorization": f"Bearer {tok}"},
    ) as c:
        assert c.get("/api/room/clipboard").status_code == 403
        assert c.post("/api/room/clipboard", json={"text": "probe"}).status_code == 403


def test_isolation_from_session(browser_session, live_cfg) -> None:
    c = container_for_session(browser_session["id"])
    assert not tcp_probe_from_container(c, live_cfg.bind_ip, 8088)
    gw = bridge_gateway_ip(live_cfg.session_network)
    assert not tcp_probe_from_container(c, gw, 22)
    assert resolve_check(c)
    assert tcp_probe_from_container(c, "example.com", 443)


def test_cgroup_no_oom_record_peak(browser_session, request: pytest.FixtureRequest) -> None:
    cid = inspect_session_container(browser_session["id"])["Id"]
    peak, oom = cgroup_memory_peak(cid)
    if peak == 0 and oom == 0:
        pytest.skip("cgroup memory stats unavailable on this host")
    request.node.user_properties.append(("memory_peak_bytes", peak))
    request.node.user_properties.append(("image_id", browser_session["image_id"]))
    assert oom == 0, f"oom_kill={oom} peak={peak}"


def test_tor_browser_lab_rules(operator, hop_client, session_tracker: list[str]) -> None:
    cfg = load_config()
    images = operator.get("/v1/images").json().get("images") or []
    ids = {str(i.get("id")) for i in images}
    if "tor-browser" not in ids:
        pytest.skip("tor-browser not in GET /v1/images (control started without GOBLIN_ENABLE_TOR=true)")
    r = operator.post(
        "/v1/sessions",
        json={"image_id": "tor-browser", "url": "https://example.com"},
    )
    assert_http_status(r, 201)
    body = r.json()
    sid = body["id"]
    session_tracker.append(sid)
    assert body.get("url_ignored") is True
    row = wait_running(operator, sid, timeout=180.0)
    assert row.get("off_path") is True
    hop = hop_client.post("/v1/sessions", json={"image_id": "tor-browser"})
    assert hop.status_code == 422