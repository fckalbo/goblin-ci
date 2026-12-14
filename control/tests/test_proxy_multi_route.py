"""Multi-session proxy route table must reflect full DB on every sync."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from control import db
from control.proxy import FileRouteManager, ProxySyncResult, RouteTable, sync_proxy_routes


def _running_row(session_id: str) -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    later = datetime(2030, 1, 1, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": session_id,
        "image_id": "firefox",
        "connect_url": f"https://203.0.113.10/s/{session_id}/",
        "target_url": None,
        "status": "running",
        "off_path": False,
        "policy_json": "{}",
        "created_at": now,
        "expires_at": later,
        "created_by": "operator",
        "container_id": f"cid-{session_id}",
        "http_port": 9000,
        "udp_port": 52000,
        "ram_class": "firefox",
        "reserved_mib": 1536,
        "cpus": 1.5,
        "neko_password": "secret",
    }


def _setup_table(tmp_path: Path) -> tuple[RouteTable, Path]:
    routes_dir = tmp_path / "routes"
    routes_dir.mkdir()
    table = RouteTable(bind_host="203.0.113.10", https_port=443)
    mgr = FileRouteManager(
        table,
        routes_dir=routes_dir,
        validate_fn=lambda: ProxySyncResult(ok=True),
        reload_fn=lambda: ProxySyncResult(ok=True),
        fmt_fn=lambda _p: ProxySyncResult(ok=True),
    )
    table.attach(mgr)
    return table, routes_dir


def test_sync_keeps_peer_route_after_destroy(tmp_path: Path) -> None:
    store = db.connect(tmp_path / "t.db")
    table, routes_dir = _setup_table(tmp_path)
    db.insert_session(store, _running_row("gbl_alpha"))
    assert sync_proxy_routes(store, table)
    text = (routes_dir / "goblin-sessions.caddy").read_text(encoding="utf-8")
    assert "gbl_alpha" in text

    db.insert_session(store, _running_row("gbl_bravo"))
    assert sync_proxy_routes(store, table)
    text = (routes_dir / "goblin-sessions.caddy").read_text(encoding="utf-8")
    assert "gbl_alpha" in text and "gbl_bravo" in text

    db.set_status(store, "gbl_bravo", "dead", destroyed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert sync_proxy_routes(store, table)
    text = (routes_dir / "goblin-sessions.caddy").read_text(encoding="utf-8")
    assert "gbl_alpha" in text
    assert "gbl_bravo" not in text

    assert sync_proxy_routes(store, table)
    text = (routes_dir / "goblin-sessions.caddy").read_text(encoding="utf-8")
    assert "gbl_alpha" in text
    assert "gbl_bravo" not in text