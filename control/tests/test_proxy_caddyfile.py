from __future__ import annotations

from control.proxy import render_caddyfile


def test_session_route_forward_auth_syntax() -> None:
    from control.proxy import RouteTable, render_session_routes

    table = RouteTable(bind_host="203.0.113.1", https_port=443)
    table.routes["gbl_test01"] = "127.0.0.1:18080"
    text = render_session_routes(table)
    assert "forward_auth unix///run/goblin/control.sock {" in text
    assert "header_up -Connection" in text
    assert "header_up -Sec-WebSocket-Key" in text
    assert "reverse_proxy unix///run/goblin/control.sock" in text
    assert "handle /s/gbl_test01/" in text
    assert "handle /s/gbl_test01/*" in text
    assert "@ws header Connection *Upgrade*" not in text


def test_caddyfile_unknown_session_falls_through_to_404() -> None:
    text = render_caddyfile(bind_host="203.0.113.1", https_port=443)
    assert "auto_https disable_redirects" in text
    assert "respond 404" in text
    assert "output stdout" in text
    assert "/var/log/caddy/access.log" not in text