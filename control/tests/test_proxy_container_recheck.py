from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.lanes import LaneMiddleware, ProxyLaneStatus
from control.network import SessionNetworkStatus
from control.proxy import RecordingRouteManager, RouteTable
from control.proxy_container import ProxyContainerStatus
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings


def test_create_rechecks_proxy_when_stale_then_succeeds(tmp_path: Path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("c")
    key.write_text("k")
    routes_dir = tmp_path / "routes"
    routes_dir.mkdir()
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=routes_dir,
        goblin_https_port=443,
    )
    table = RouteTable(bind_host=BIND, https_port=443)
    table.attach(RecordingRouteManager(table))

    calls: list[bool] = []
    state = {"ok": False}

    def flaky_check(_settings) -> ProxyContainerStatus:
        calls.append(state["ok"])
        return ProxyContainerStatus(ok=state["ok"], message="up" if state["ok"] else "not up")

    base = create_app(
        settings=settings,
        runner=runner,
        route_table=table,
        proxy_container_check=flaky_check,
        proxy_container_status=ProxyContainerStatus(ok=False, message="startup stale"),
        session_network_status=SessionNetworkStatus(ok=True),
        proxy_lane_status=ProxyLaneStatus(ok=True),
    )
    app = LaneMiddleware(base, "tcp")
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {HOP}"
        r1 = client.post("/v1/sessions", json={"image_id": "firefox"})
        assert r1.status_code == 503
        assert any(not ok for ok in calls)

        state["ok"] = True
        r2 = client.post("/v1/sessions", json={"image_id": "firefox"})
        assert r2.status_code == 201, r2.text
        assert calls[-1] is True


def test_api_deny_emits_control_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="goblin.control")
    runner = _seed_catalog_images(FakeRunner())
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("c")
    key.write_text("k")
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=tmp_path / "routes",
        goblin_https_port=443,
    )
    table = RouteTable(bind_host=BIND, https_port=443)
    table.attach(RecordingRouteManager(table))
    base = create_app(
        settings=settings,
        runner=runner,
        route_table=table,
        proxy_container_status=ProxyContainerStatus(ok=False, message="down"),
        session_network_status=SessionNetworkStatus(ok=True),
        proxy_lane_status=ProxyLaneStatus(ok=True),
    )
    app = LaneMiddleware(base, "tcp")
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {HOP}"
        r = client.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 503
    assert any(
        rec.name == "goblin.control"
        and "api deny" in rec.message
        and "proxy_unavailable" in rec.message
        for rec in caplog.records
    )