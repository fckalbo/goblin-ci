from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.lanes import LaneMiddleware, ProxyLaneStatus
from control.network import SessionNetworkStatus
from control.proxy import RecordingRouteManager, RouteTable
from control.tests.conftest import TOKEN, _seed_catalog_images, _settings


@pytest.fixture()
def proxy_unix_app(tmp_path, monkeypatch):
    runner = _seed_catalog_images(FakeRunner())
    runner.reachable_base_for = lambda sid: "http://127.0.0.1:9/s/{sid}/"
    routes = RouteTable(bind_host="127.0.0.1", https_port=443)
    (tmp_path / "routes").mkdir(exist_ok=True)
    routes.attach(RecordingRouteManager(routes))
    cert, key = tmp_path / "tls.crt", tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    settings = _settings(
        tmp_path,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=tmp_path / "routes",
        goblin_control_socket=tmp_path / "control.sock",
        goblin_tls_cert=cert,
        goblin_tls_key=key,
    )
    app = create_app(
        settings=settings,
        runner=runner,
        route_table=routes,
        session_network_status=SessionNetworkStatus(ok=True),
        proxy_lane_status=ProxyLaneStatus(ok=True),
    )
    unix_app = LaneMiddleware(app, "unix")
    with TestClient(unix_app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        yield tc, app, monkeypatch


def _seed_running(fastapi_app, sid: str = "gbl_ticket01") -> tuple[str, str]:
    from control import db

    store = fastapi_app.state.db
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    exp = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.insert_session(
        store,
        {
            "id": sid,
            "image_id": "firefox",
            "connect_url": f"https://x/s/{sid}/",
            "target_url": None,
            "status": "running",
            "off_path": False,
            "policy_json": "{}",
            "created_at": stamp,
            "expires_at": exp,
            "created_by": "operator",
            "neko_password": "session-secret",
            "neko_http_base": f"http://127.0.0.1:9/s/{sid}/",
        },
    )
    ticket = fastapi_app.state.ticket_store.issue(sid).token
    return sid, ticket


def test_ticket_exchange_sets_gate_and_neko_session(proxy_unix_app, monkeypatch) -> None:
    tc, fastapi_app, _ = proxy_unix_app
    sid, ticket = _seed_running(fastapi_app)

    def _login_ok(session_id, password, **kwargs):
        from control.neko_auth import NekoLoginResult

        return NekoLoginResult(
            cookies=[
                f"NEKO_SESSION=fake; Path=/s/{session_id}/; Secure; HttpOnly; SameSite=Strict; Max-Age=60"
            ],
            token="t",
        )

    import control.app as app_mod

    monkeypatch.setattr(app_mod, "neko_login", _login_ok)
    resp = tc.get(f"/internal/v1/proxy/auth?s={sid}&t={ticket}", follow_redirects=False)
    assert resp.status_code == 302
    cookies = resp.headers.get_list("set-cookie")
    joined = " ".join(cookies)
    assert "goblin_gate=" in joined
    assert "NEKO_SESSION=fake" in joined
    assert f"Path=/s/{sid}/" in joined
    assert fastapi_app.state.ticket_store.validate(sid, ticket) is False


def test_ticket_exchange_302_after_login_transport_resets(proxy_unix_app, monkeypatch) -> None:
    import httpx

    from control import neko_auth

    tc, fastapi_app, _ = proxy_unix_app
    sid, ticket = _seed_running(fastapi_app)
    login_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_calls
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok"})
        login_calls += 1
        if login_calls <= 2:
            raise httpx.ReadError("Connection reset by peer")
        return httpx.Response(
            200,
            json={"token": "t"},
            headers={"set-cookie": "NEKO_SESSION=fake; Path=/; HttpOnly"},
        )

    def _login_with_transport(session_id, password, **kwargs):
        base = kwargs.get("http_base") or f"http://127.0.0.1:9/s/{session_id}/"
        transport = httpx.MockTransport(handler)
        client = httpx.Client(transport=transport, base_url=base)
        try:
            return neko_auth.neko_login(
                session_id,
                password,
                http_base=base,
                client=client,
                startup_timeout=5.0,
                **{k: v for k, v in kwargs.items() if k not in {"http_base"}},
            )
        finally:
            client.close()

    import control.app as app_mod

    monkeypatch.setattr(app_mod, "neko_login", _login_with_transport)
    resp = tc.get(f"/internal/v1/proxy/auth?s={sid}&t={ticket}", follow_redirects=False)
    assert resp.status_code == 302, resp.text
    assert login_calls == 3
    assert fastapi_app.state.ticket_store.validate(sid, ticket) is False


def test_ticket_exchange_503_when_neko_has_no_cookie(proxy_unix_app, monkeypatch) -> None:
    tc, fastapi_app, _ = proxy_unix_app
    sid, ticket = _seed_running(fastapi_app)

    def _login_bare(session_id, password, **kwargs):
        from control.neko_auth import NekoLoginNoCookieError

        raise NekoLoginNoCookieError("no cookie")

    import control.app as app_mod

    monkeypatch.setattr(app_mod, "neko_login", _login_bare)
    resp = tc.get(f"/internal/v1/proxy/auth?s={sid}&t={ticket}", follow_redirects=False)
    assert resp.status_code == 503
    assert "try again" in resp.text.lower()
    assert fastapi_app.state.ticket_store.validate(sid, ticket) is True