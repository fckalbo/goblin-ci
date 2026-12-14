from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.lanes import LaneMiddleware
from control.network import SessionNetworkStatus
from control.proxy import FileRouteManager, ProxySyncResult, RouteTable
from control.proxy_container import ProxyContainerStatus
from control.tests.conftest import BIND, TOKEN, _settings


def test_create_returns_503_proxy_unavailable_on_validate_fail(
    tmp_path: Path, runner: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    routes_dir = tmp_path / "routes"
    routes_dir.mkdir()
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=routes_dir,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_session_subnet="172.31.60.0/24",
        goblin_proxy_ip="172.31.60.2",
        goblin_hop_control_ip="172.31.61.10",
        goblin_control_sessions_ip="172.31.60.3",
        goblin_session_ip_range="172.31.60.128/25",
        goblin_docker_gid=1000,
        goblin_owner_key="a" * 32,
    )

    table = RouteTable(bind_host=BIND, https_port=settings.public_https_port)

    def bad_validate() -> ProxySyncResult:
        return ProxySyncResult(
            ok=False,
            stderr='{"level":"info","msg":"using config from file"}\n'
            "Error: permission denied on routes file\n",
        )

    table.attach(
        FileRouteManager(
            table,
            routes_dir=routes_dir,
            validate_fn=bad_validate,
            reload_fn=lambda: ProxySyncResult(ok=True),
            fmt_fn=lambda _p: ProxySyncResult(ok=True),
        )
    )
    monkeypatch.setattr(
        "control.app.ensure_proxy_container",
        lambda *a, **k: ProxyContainerStatus(ok=True),
    )
    monkeypatch.setattr(
        "control.app.make_session_firewall_check",
        lambda *a, **k: (lambda **kw: True),
    )
    app = LaneMiddleware(
        create_app(
            settings=settings,
            runner=runner,
            route_table=table,
            session_network_status=SessionNetworkStatus(ok=True),
            proxy_lane_status=__import__("control.lanes", fromlist=["ProxyLaneStatus"]).ProxyLaneStatus(
                ok=True
            ),
            proxy_container_status=ProxyContainerStatus(ok=True),
            proxy_container_check=lambda s: ProxyContainerStatus(ok=True),
        ),
        "tcp",
    )
    with TestClient(app) as client:
        from control.tests.conftest import HOP

        client.headers["Authorization"] = f"Bearer {HOP}"
        r = client.post("/v1/sessions", json={"image_id": "firefox", "owner": "t1"})
    assert r.status_code == 503, r.text
    body = r.json()
    assert body.get("detail", {}).get("error") == "proxy_unavailable"
    assert "permission denied" in body["detail"]["reason"].lower()