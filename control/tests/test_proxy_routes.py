from __future__ import annotations

import httpx

from control.proxy import (
    RecordingRouteManager,
    RouteTable,
    build_caddy_reload_argv,
    caddy_admin_unix_address,
    confirm_running_session_routes,
    confirm_session_route_live,
    render_session_routes,
)


def test_route_reconcile_rewrites_full_table() -> None:
    table = RouteTable(bind_host="203.0.113.10", https_port=443)
    recorder = RecordingRouteManager(table)
    table.attach(recorder)
    table.routes["gbl_stale"] = "dead:8080"
    table.reconcile({"gbl_live": "goblin-gbl_live:8080"})
    assert table.snapshot() == {"gbl_live": "goblin-gbl_live:8080"}
    assert recorder.sync_count == 1


def test_route_render_no_ws_bypass_and_paths() -> None:
    table = RouteTable(bind_host="203.0.113.10", https_port=443)
    table.routes["gbl_xyz"] = "goblin-gbl_xyz:8080"
    text = render_session_routes(table)
    assert "@ws header Connection *Upgrade*" not in text
    assert "handle /s/gbl_xyz {" in text
    assert "redir /s/gbl_xyz/ permanent" in text
    assert "handle /s/gbl_xyz/" in text
    assert "handle /s/gbl_xyz/*" in text
    assert "handle_path" not in text
    assert "forward_auth unix///run/goblin/control.sock {" in text
    assert "header_up -Connection" in text
    assert "header_up -Upgrade" in text
    assert "header_up -Sec-WebSocket-Key" in text
    assert "header_up -Sec-WebSocket-Version" in text
    assert "header_up -Sec-WebSocket-Extensions" in text
    assert "header_up -Sec-WebSocket-Protocol" in text
    assert "flush_interval -1" in text


def test_caddy_admin_unix_address_form() -> None:
    assert caddy_admin_unix_address("/run/goblin/caddy-admin.sock") == "unix//run/goblin/caddy-admin.sock"
    assert caddy_admin_unix_address("unix:///run/goblin/caddy-admin.sock") == "unix//run/goblin/caddy-admin.sock"


def test_build_caddy_reload_argv_uses_unix_address() -> None:
    argv = build_caddy_reload_argv(
        caddy_executable_prefix=["docker", "exec", "goblin-proxy", "caddy"],
        config_path="/etc/caddy/Caddyfile",
        admin_socket="/run/goblin/caddy-admin.sock",
    )
    assert argv[-1] == "unix//run/goblin/caddy-admin.sock"


def _probe_settings(bind: str, port: int = 443):
    from types import SimpleNamespace

    port_s = "" if port == 443 else f":{port}"

    def connect_url_for(session_id: str, **_kwargs: object) -> str:
        return f"https://{bind}{port_s}/s/{session_id}/"

    return SimpleNamespace(
        goblin_proxy_enabled=True,
        goblin_bind_ip=bind,
        goblin_https_port=port,
        goblin_tls_ca=None,
        connect_url_for=connect_url_for,
    )


def _patch_httpx_client(monkeypatch, get_fn) -> None:
    class _FakeClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> _FakeClient:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def get(self, url: str, **kwargs: object) -> httpx.Response:
            return get_fn(url, **kwargs)

    monkeypatch.setattr(httpx, "Client", _FakeClient)


def test_confirm_session_route_live_accepts_gate_401(monkeypatch) -> None:
    codes = [404, 401]

    def fake_get(url: str, **_kwargs: object) -> httpx.Response:
        assert url == "https://203.0.113.10/s/gbl_x/"
        return httpx.Response(codes.pop(0) if codes else 401)

    _patch_httpx_client(monkeypatch, fake_get)
    assert confirm_session_route_live(_probe_settings("203.0.113.10"), "gbl_x", timeout=2.0)


def test_confirm_session_route_live_false_when_stays_404(monkeypatch) -> None:
    _patch_httpx_client(monkeypatch, lambda *_a, **_k: httpx.Response(404))
    assert not confirm_session_route_live(_probe_settings("203.0.113.10"), "gbl_y", timeout=0.6)


def test_confirm_running_session_routes_waits_for_all_running(monkeypatch, tmp_path) -> None:
    from control import db

    store = db.connect(tmp_path / "t.db")
    now = "2026-01-01T00:00:00Z"
    later = "2030-01-01T00:00:00Z"
    for sid in ("gbl_one", "gbl_two"):
        db.insert_session(
            store,
            {
                "id": sid,
                "image_id": "firefox",
                "connect_url": f"https://203.0.113.10/s/{sid}/",
                "target_url": None,
                "status": "running",
                "off_path": False,
                "policy_json": "{}",
                "created_at": now,
                "expires_at": later,
                "created_by": "operator",
                "container_id": f"cid-{sid}",
                "http_port": 9000,
                "udp_port": 52000,
                "ram_class": "firefox",
                "reserved_mib": 1536,
                "cpus": 1.5,
                "neko_password": "x",
            },
        )
    seen: dict[str, int] = {"gbl_one": 0, "gbl_two": 0}

    def fake_get(url: str, **_kwargs: object) -> httpx.Response:
        for sid in seen:
            if f"/s/{sid}/" in url:
                seen[sid] += 1
                if seen[sid] < 2 and sid == "gbl_two":
                    return httpx.Response(404)
                return httpx.Response(401)
        return httpx.Response(404)

    _patch_httpx_client(monkeypatch, fake_get)
    ok, _ = confirm_running_session_routes(_probe_settings("203.0.113.10"), store, timeout=2.0)
    assert ok


def test_confirm_session_route_live_rejects_502(monkeypatch) -> None:
    _patch_httpx_client(monkeypatch, lambda *_a, **_k: httpx.Response(502))
    assert not confirm_session_route_live(_probe_settings("203.0.113.10"), "gbl_z", timeout=0.6)