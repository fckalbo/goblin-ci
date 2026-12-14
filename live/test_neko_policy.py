"""Neko policy against the session HTTP(S) port"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest

from live.helpers import (
    LiveConfig,
    assert_http_status,
    container_for_session,
    create_session,
    exchange_ticket_cookies,
    inspect_session_container,
    load_config,
    neko_base_url,
    neko_http_verify,
    redact_sensitive,
    wait_firefox_window_title,
    wait_neko_login,
    wait_running,
)

pytestmark = pytest.mark.live


@dataclass
class NekoCtx:
    base: str
    proxy: bool
    session_id: str
    password: str | None = None
    cookies: httpx.Cookies | None = None
    operator: httpx.Client | None = None


@pytest.fixture()
def neko(operator, firefox_session, live_cfg: LiveConfig) -> NekoCtx:
    sid = firefox_session["id"]
    base = neko_base_url(firefox_session["connect_url"])
    if live_cfg.proxy_enabled:
        cookies = exchange_ticket_cookies(operator, sid, live_cfg)
        return NekoCtx(base=base, proxy=True, session_id=sid, cookies=cookies, operator=operator)
    password = firefox_session["session_password"]
    wait_neko_login(base.rstrip("/"), password, verify=neko_http_verify(live_cfg))
    return NekoCtx(base=base, proxy=False, session_id=sid, password=password)


def _neko_verify() -> bool | str:
    return neko_http_verify(load_config())


def _login(base: str, username: str, password: str, *, cookies: httpx.Cookies | None = None) -> httpx.Response:
    with httpx.Client(
        base_url=base,
        timeout=30.0,
        verify=_neko_verify(),
        cookies=cookies or httpx.Cookies(),
    ) as c:
        return c.post("/api/login", json={"username": username, "password": password})


def _login_token(base: str, password: str) -> str:
    r = _login(base, "user", password)
    assert_http_status(r, 200)
    token = r.json().get("token")
    assert token
    return str(token)


def _user_client(base: str, token: str) -> httpx.Client:
    return httpx.Client(
        base_url=base,
        timeout=30.0,
        verify=_neko_verify(),
        headers={"Authorization": f"Bearer {token}"},
    )


def _gate_client(ctx: NekoCtx) -> httpx.Client:
    assert ctx.cookies is not None
    return httpx.Client(
        base_url=ctx.base,
        timeout=30.0,
        verify=_neko_verify(),
        cookies=ctx.cookies,
    )


def _profile_from_whoami(client: httpx.Client) -> dict[str, Any]:
    r = client.get("/api/whoami")
    assert_http_status(r, 200)
    body = r.json()
    return body.get("profile") or body


def test_post_api_login_user_with_session_password_200(neko: NekoCtx, operator, live_cfg: LiveConfig) -> None:
    if neko.proxy:
        assert neko.operator is not None
        rows = operator.get("/v1/sessions").json().get("sessions") or []
        row = next((s for s in rows if s.get("id") == neko.session_id), None)
        assert row is not None
        assert "session_password" not in row
        tr = operator.post(f"/v1/sessions/{neko.session_id}/ticket")
        assert_http_status(tr, 201)
        assert "session_password" not in tr.json()
        assert _login(neko.base, "user", "irrelevant", cookies=httpx.Cookies()).status_code == 401
        with _gate_client(neko) as c:
            profile = _profile_from_whoami(c)
        assert profile.get("is_admin") is False
        assert profile.get("can_access_clipboard") is False
        return
    assert neko.password
    r = _login(neko.base, "user", neko.password)
    assert_http_status(r, 200)
    profile = r.json().get("profile") or {}
    assert profile.get("is_admin") is False
    assert profile.get("can_access_clipboard") is False


def test_post_api_login_admin_with_same_password_401(neko: NekoCtx) -> None:
    if neko.proxy:
        assert neko.password is None
        cookies = httpx.Cookies()
        r = _login(neko.base, "admin", "not-used", cookies=cookies)
        assert r.status_code == 401
        return
    assert neko.password
    assert _login(neko.base, "admin", neko.password).status_code == 401


def test_post_api_login_user_wrong_password_401(neko: NekoCtx) -> None:
    if neko.proxy:
        assert _login(neko.base, "user", "not-the-session-password", cookies=httpx.Cookies()).status_code == 401
        return
    assert _login(neko.base, "user", "not-the-session-password").status_code == 401


def test_clipboard_read_and_write_403(neko: NekoCtx) -> None:
    if neko.proxy:
        with _gate_client(neko) as c:
            assert c.get("/api/room/clipboard").status_code == 403
            assert c.post("/api/room/clipboard", json={"text": "x"}).status_code == 403
        return
    assert neko.password
    tok = _login_token(neko.base, neko.password)
    with _user_client(neko.base, tok) as c:
        assert c.get("/api/room/clipboard").status_code == 403
        assert c.post("/api/room/clipboard", json={"text": "x"}).status_code == 403


def test_upload_drop_403(neko: NekoCtx) -> None:
    if neko.proxy:
        with _gate_client(neko) as c:
            assert c.post("/api/room/upload/drop", content=b"x").status_code == 403
        return
    assert neko.password
    tok = _login_token(neko.base, neko.password)
    with _user_client(neko.base, tok) as c:
        assert c.post("/api/room/upload/drop", content=b"x").status_code == 403


def test_room_settings_403(neko: NekoCtx) -> None:
    if neko.proxy:
        with _gate_client(neko) as c:
            assert c.post("/api/room/settings", json={}).status_code == 403
        return
    assert neko.password
    tok = _login_token(neko.base, neko.password)
    with _user_client(neko.base, tok) as c:
        assert c.post("/api/room/settings", json={}).status_code == 403


def test_second_login_succeeds_first_token_gets_401(neko: NekoCtx, live_cfg: LiveConfig) -> None:
    if neko.proxy:
        assert neko.operator is not None
        jar1 = exchange_ticket_cookies(neko.operator, neko.session_id, live_cfg)
        jar2 = exchange_ticket_cookies(neko.operator, neko.session_id, live_cfg)
        verify = _neko_verify()
        with httpx.Client(base_url=neko.base, verify=verify, cookies=jar1, timeout=30.0) as stale:
            assert stale.get("/api/whoami").status_code == 401
        with httpx.Client(base_url=neko.base, verify=verify, cookies=jar2, timeout=30.0) as fresh:
            assert_http_status(fresh.get("/api/whoami"), 200)
        return
    assert neko.password
    tok1 = _login_token(neko.base, neko.password)
    _login_token(neko.base, neko.password)
    with _user_client(neko.base, tok1) as c:
        assert c.get("/api/whoami").status_code == 401


def test_video_frame_or_websocket_init_event(neko: NekoCtx, request) -> None:
    verify = _neko_verify()
    if neko.proxy:
        with _gate_client(neko) as c:
            shot = c.get("/api/room/screen/shot.jpg")
        if shot.status_code == 200 and shot.content[:2] == b"\xff\xd8":
            request.node.live_video_method = "shot.jpg"
            return
        import websocket

        assert neko.cookies is not None
        cookie_header = "; ".join(f"{k}={v}" for k, v in neko.cookies.items())
        p = urlparse(neko.base)
        ws_url = f"wss://{p.netloc}{p.path.rstrip('/')}/api/ws"
        ca = verify if isinstance(verify, str) else None
        sslopt = {"ca_certs": ca} if ca else {"cert_reqs": 0}
        ws = websocket.create_connection(
            ws_url,
            timeout=30,
            sslopt=sslopt,
            header=[f"Cookie: {cookie_header}"],
        )
        try:
            raw = ws.recv()
            msg = json.loads(raw)
            assert msg.get("event") or msg.get("type") or "member" in json.dumps(redact_sensitive(msg)).lower()
            request.node.live_video_method = "websocket_init"
        finally:
            ws.close()
        return
    assert neko.password
    tok = _login_token(neko.base, neko.password)
    with _user_client(neko.base, tok) as c:
        shot = c.get("/api/room/screen/shot.jpg")
    if shot.status_code == 200 and shot.content[:2] == b"\xff\xd8":
        request.node.live_video_method = "shot.jpg"
        return
    import websocket

    ws_url = neko.base.replace("https://", "wss://").replace("http://", "ws://") + "/ws"
    sslopt = {"cert_reqs": 0}
    ws = websocket.create_connection(
        ws_url,
        timeout=30,
        sslopt=sslopt,
        header=[f"Authorization: Bearer {tok}"],
    )
    try:
        raw = ws.recv()
        msg = json.loads(raw)
        assert msg.get("event") or msg.get("type") or "member" in json.dumps(redact_sensitive(msg)).lower()
        request.node.live_video_method = "websocket_init"
    finally:
        ws.close()


def test_start_url_is_applied(firefox_session) -> None:
    target = "https://example.com"
    env_list = inspect_session_container(firefox_session["id"]).get("Config", {}).get("Env") or []
    env = {k: v for item in env_list for k, _, v in [item.partition("=")]}
    assert "NEKO_WEBSITE" not in env
    binds = inspect_session_container(firefox_session["id"]).get("HostConfig", {}).get("Binds") or []
    assert any("policies.json" in b for b in binds)
    c = container_for_session(firefox_session["id"])
    title = wait_firefox_window_title(c, "Example Domain", timeout=40.0)
    assert "example" in title.lower()


def test_start_url_distinct_url_shows_correct_title(
    operator, live_cfg: LiveConfig, session_tracker
) -> None:
    url = "https://www.iana.org/domains/reserved"
    r = create_session(operator, url=url)
    assert_http_status(r, 201)
    body = r.json()
    sid = body["id"]
    session_tracker.append(sid)
    row = wait_running(operator, sid)
    connect = row.get("connect_url") or body.get("connect_url")
    assert connect
    if live_cfg.proxy_enabled:
        from live.helpers import session_member_password, wait_neko_ticket

        tr = operator.post(f"/v1/sessions/{sid}/ticket")
        assert_http_status(tr, 201)
        connect = tr.json().get("connect_url") or connect
        wait_neko_ticket(connect, live_cfg)
        _ = session_member_password(sid)
    else:
        assert body.get("session_password")
        password = body["session_password"]
        wait_neko_login(connect.rstrip("/"), password, verify=neko_http_verify(live_cfg))
    c = container_for_session(sid)
    title = wait_firefox_window_title(c, "IANA", timeout=40.0)
    assert "iana" in title.lower()