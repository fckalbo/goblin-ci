"""HTTPS front proxy + ticket connect (requires GOBLIN_PROXY_ENABLED on goblin-01)."""

from __future__ import annotations

import os
import re
import time
from urllib.parse import urlparse

import httpx
import pytest

from live.helpers import (
    assert_http_status,
    container_for_session,
    create_session,
    delete_session,
    docker_client,
    exec_python,
    exchange_ticket_cookies,
    load_config,
    neko_http_verify,
    tcp_probe_from_container,
    wait_running,
)

pytestmark = pytest.mark.live

_PROXY = (os.environ.get("GOBLIN_PROXY_ENABLED") or "").strip().lower() in {"1", "true", "yes"}


@pytest.fixture(scope="module")
def proxy_base_url() -> str:
    if not _PROXY:
        pytest.skip("GOBLIN_PROXY_ENABLED not set for live proxy tests")
    cfg = load_config()
    bind = cfg.bind_ip
    port = (os.environ.get("GOBLIN_HTTPS_PORT") or "443").strip()
    port_s = "" if port == "443" else f":{port}"
    return f"https://{bind}{port_s}"


@pytest.fixture(scope="module")
def hop_http_base() -> str:
    cfg = load_config()
    port = (os.environ.get("GOBLIN_HTTP_PORT") or "8088").strip()
    return f"http://{cfg.bind_ip}:{port}"


def test_operator_token_with_fake_proxy_header_rejected(hop_http_base: str, live_cfg) -> None:
    if not _PROXY:
        pytest.skip("proxy disabled")
    with httpx.Client(base_url=hop_http_base, timeout=15.0) as client:
        r = client.get(
            "/v1/images",
            headers={
                "Authorization": f"Bearer {live_cfg.operator_token}",
                "X-Goblin-Via-Proxy": "1",
            },
        )
    assert r.status_code in {401, 403}


def test_internal_verify_404_on_tcp_hop(hop_http_base: str) -> None:
    if not _PROXY:
        pytest.skip("proxy disabled")
    with httpx.Client(base_url=hop_http_base, timeout=10.0) as client:
        r = client.get("/internal/v1/proxy/verify?s=gbl_nope")
    assert r.status_code == 404


def test_arbitrary_cookie_rejected_at_session_path(
    proxy_base_url: str, firefox_session
) -> None:
    sid = firefox_session["id"]
    with httpx.Client(verify=False, timeout=20.0) as client:
        r = client.get(
            f"{proxy_base_url}/s/{sid}/",
            cookies={"random": "value"},
        )
    assert r.status_code in {401, 403}


def test_session_gate_isolated(proxy_base_url: str, operator, session_tracker) -> None:
    r1 = create_session(operator)
    r2 = create_session(operator)
    assert r1.status_code == 201 and r2.status_code == 201
    s1, s2 = r1.json()["id"], r2.json()["id"]
    session_tracker.extend([s1, s2])
    wait_running(operator, s1)
    wait_running(operator, s2)
    t1 = operator.post(f"/v1/sessions/{s1}/ticket").json()["connect_url"]
    with httpx.Client(verify=False, timeout=30.0, follow_redirects=True) as client:
        client.get(t1)
        gate_cookie = client.cookies.get("goblin_gate")
        assert gate_cookie
        r_bad = client.get(
            f"{proxy_base_url}/s/{s2}/",
            cookies={"goblin_gate": gate_cookie},
        )
    assert r_bad.status_code in {401, 403}


def test_ticket_reuse_refused(operator, firefox_session, proxy_base_url: str) -> None:
    sid = firefox_session["id"]
    ticket = operator.post(f"/v1/sessions/{sid}/ticket").json()["connect_url"]
    with httpx.Client(verify=False, timeout=30.0, follow_redirects=False) as client:
        client.get(ticket)
        again = client.get(ticket)
    assert again.status_code in {403, 401}


def test_route_gone_after_delete_within_reaper(
    operator, session_tracker, live_cfg, proxy_base_url: str
) -> None:
    created = create_session(operator).json()
    sid = created["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    delete_session = operator.delete(f"/v1/sessions/{sid}")
    assert delete_session.status_code == 200
    deadline = time.time() + live_cfg.reaper_seconds + 15
    while time.time() < deadline:
        with httpx.Client(verify=False, timeout=10.0) as client:
            code = client.get(f"{proxy_base_url}/s/{sid}/").status_code
        if code == 404:
            return
        time.sleep(1.0)
    pytest.fail("session path still answered after delete")


def test_session_cannot_open_proxy_admin(firefox_session, live_cfg) -> None:
    if not _PROXY:
        pytest.skip("proxy disabled")
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, live_cfg.bind_ip, 2019)
    code = """
import socket
p = '/run/goblin/caddy-admin.sock'
try:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(p)
    print('open')
except OSError as e:
    print(f'closed:{e}')
"""
    _rc, out = exec_python(c, code)
    assert "open" not in out


def test_websocket_without_cookie_gets_401(proxy_base_url: str, firefox_session) -> None:
    if not _PROXY:
        pytest.skip("proxy disabled")
    sid = firefox_session["id"]
    headers = {
        "Connection": "Upgrade",
        "Upgrade": "websocket",
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Key": "dGVzdCBnYXRlCg==",
    }
    for path in (f"/s/{sid}/ws", f"/s/{sid}/api/ws"):
        with httpx.Client(verify=False, base_url=proxy_base_url, timeout=20.0) as client:
            r = client.get(path, headers=headers)
        assert r.status_code == 401, path


def test_websocket_wrong_session_cookie_gets_401(
    operator, proxy_base_url: str, firefox_session, live_cfg
) -> None:
    if not _PROXY:
        pytest.skip("proxy disabled")
    other = create_session(operator, image_id="firefox", ttl_minutes=10).json()
    wait_running(operator, other["id"], timeout=120)
    sid = firefox_session["id"]
    ticket = operator.post(f"/v1/sessions/{sid}/ticket").json()["connect_url"]
    with httpx.Client(verify=False, timeout=60.0, follow_redirects=True) as client:
        client.get(ticket)
        cookies = dict(client.cookies)
    other_sid = other["id"]
    ws_headers = {
        "Connection": "Upgrade",
        "Upgrade": "websocket",
        "Sec-WebSocket-Version": "13",
        "Sec-WebSocket-Key": "dGVzdCBnYXRlCg==",
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
    }
    with httpx.Client(verify=False, base_url=proxy_base_url, timeout=20.0) as client:
        r = client.get(f"/s/{other_sid}/ws", headers=ws_headers)
    assert r.status_code == 401
    try:
        operator.delete(f"/v1/sessions/{other['id']}")
    except Exception:
        pass


def test_neko_page_and_websocket_upgrade(operator, firefox_session, proxy_base_url: str) -> None:
    cfg = load_config()
    verify = neko_http_verify(cfg)
    sid = firefox_session["id"]
    tr = operator.post(f"/v1/sessions/{sid}/ticket")
    assert_http_status(tr, 201)
    ticket = tr.json()["connect_url"]
    with httpx.Client(verify=verify, timeout=60.0, follow_redirects=True) as client:
        page = client.get(ticket)
        assert page.status_code == 200
        assert "neko" in page.text.lower() or "<html" in page.text.lower()
        jar = client.cookies
    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    ws_url = f"wss://{urlparse(proxy_base_url).netloc}/s/{sid}/api/ws"
    import websocket

    ca = verify if isinstance(verify, str) else None
    sslopt = {"ca_certs": ca} if ca else {"cert_reqs": 0}
    ws = websocket.create_connection(
        ws_url,
        header=[f"Cookie: {cookie_header}"],
        sslopt=sslopt,
        timeout=30,
    )
    try:
        ws.recv()
    finally:
        ws.close()


def test_primary_session_survives_peer_churn(
    operator,
    firefox_session,
    proxy_base_url: str,
    live_cfg,
    session_tracker,
) -> None:
    """Session A page + WS stay healthy while peer sessions are created and destroyed."""
    if not _PROXY:
        pytest.skip("proxy disabled")
    sid = firefox_session["id"]
    prefix = f"/s/{sid}/"
    verify = neko_http_verify(live_cfg)
    cookies = exchange_ticket_cookies(operator, sid, live_cfg)
    ws_url = f"wss://{urlparse(proxy_base_url).netloc}/s/{sid}/api/ws"
    cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
    import websocket

    ca = verify if isinstance(verify, str) else None
    sslopt = {"ca_certs": ca} if ca else {"cert_reqs": 0}

    with httpx.Client(
        base_url=proxy_base_url, verify=verify, cookies=cookies, timeout=60.0
    ) as client:
        for _ in range(3):
            peer = create_session(operator, image_id="firefox", ttl_minutes=15)
            assert peer.status_code == 201, peer.text
            peer_id = peer.json()["id"]
            session_tracker.append(peer_id)
            wait_running(operator, peer_id)
            page = client.get(prefix)
            assert page.status_code == 200, page.text[:200]
            whoami = client.get(prefix + "api/whoami")
            assert whoami.status_code == 200, whoami.text
            ws = websocket.create_connection(
                ws_url,
                header=[f"Cookie: {cookie_header}"],
                sslopt=sslopt,
                timeout=30,
            )
            try:
                ws.recv()
            finally:
                ws.close()
            delete_session(operator, peer_id)