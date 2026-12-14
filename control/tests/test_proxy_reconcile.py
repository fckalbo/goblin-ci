from __future__ import annotations

from pathlib import Path

from control.proxy import FileRouteManager, ProxySyncResult, RouteTable, render_session_routes


def test_dead_session_route_removed_after_reconcile(tmp_path: Path) -> None:
    table = RouteTable(bind_host="127.0.0.1", https_port=443)
    table.routes["gbl_dead"] = "goblin-gbl_dead:8080"
    table.routes["gbl_live"] = "goblin-gbl_live:8080"

    mgr = FileRouteManager(
        table,
        routes_dir=tmp_path,
        validate_fn=lambda: ProxySyncResult(ok=True),
        reload_fn=lambda: ProxySyncResult(ok=True),
        fmt_fn=lambda _p: ProxySyncResult(ok=True),
    )
    table.attach(mgr)
    table.reconcile({"gbl_live": "goblin-gbl_live:8080"})
    text = (tmp_path / "goblin-sessions.caddy").read_text(encoding="utf-8")
    assert "gbl_dead" not in text
    assert "gbl_live" in text
    assert "gbl_dead" not in render_session_routes(table)