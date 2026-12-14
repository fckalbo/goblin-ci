from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.db import connect
from control.lanes import LaneMiddleware, ProxyLaneStatus
from control.network import SessionNetworkStatus
from control.proxy import FileRouteManager, ProxySyncResult, RouteTable
from control.proxy_container import ProxyContainerStatus
from control.tests.conftest import BIND, HOP, _settings
from control.tests.test_appliance_runner_integration import _start_runner_server
from control.tickets import TicketStore


def test_create_after_stale_proxy_runs_proxy_status_rpc(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    sock, broker = _start_runner_server(tmp_path)

    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("c")
    key.write_text("k")
    routes_dir = tmp_path / "routes"
    routes_dir.mkdir()
    os.chmod(routes_dir, 0o2775)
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
        goblin_runner_socket=sock,
        goblin_session_network="goblin-sessions",
        goblin_require_session_firewall=False,
    )
    table = RouteTable(bind_host=BIND, https_port=settings.public_https_port)
    table.attach(
        FileRouteManager(
            table,
            routes_dir=routes_dir,
            validate_fn=lambda: ProxySyncResult(ok=True),
            reload_fn=lambda: ProxySyncResult(ok=True),
            fmt_fn=lambda _p: ProxySyncResult(ok=True),
        )
    )
    broker._proxy_running = False
    calls_before = int(getattr(broker, "_proxy_status_calls", 0))
    base = create_app(
        settings=settings,
        database=connect(settings.goblin_db_path),
        route_table=table,
        ticket_store=TicketStore(connect(settings.goblin_db_path), pepper=settings.ticket_pepper, ttl_seconds=120),
        session_network_status=SessionNetworkStatus(ok=True),
        proxy_lane_status=ProxyLaneStatus(ok=True),
        proxy_container_status=ProxyContainerStatus(ok=False, message="stale at boot"),
    )
    app = LaneMiddleware(base, "tcp")

    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {HOP}"
        denied = client.post("/v1/sessions", json={"image_id": "firefox"})
    assert denied.status_code == 503
    assert broker._proxy_status_calls > calls_before
    assert any(
        ("api deny" in rec.message and "proxy_unavailable" in rec.message)
        for rec in caplog.records
        if rec.levelno >= logging.WARNING
    )

    broker._proxy_running = True
    calls_mid = int(broker._proxy_status_calls)
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {HOP}"
        ok = client.post("/v1/sessions", json={"image_id": "firefox", "owner": "proxy-recheck"})
    assert ok.status_code in (200, 201), ok.text
    assert broker._proxy_status_calls > calls_mid