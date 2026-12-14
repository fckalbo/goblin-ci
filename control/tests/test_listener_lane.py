from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.lanes import LaneMiddleware
from control.tests.conftest import BIND, TOKEN, _settings


def _proxy_app(tmp_path: Path, runner: FakeRunner):
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    cert.write_text("c")
    key.write_text("k")
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=tmp_path / "routes",
    )
    base = create_app(settings=settings, runner=runner)
    return settings, base


def test_internal_proxy_404_on_tcp_lane(tmp_path: Path, runner: FakeRunner) -> None:
    _, base = _proxy_app(tmp_path, runner)
    app = LaneMiddleware(base, "tcp")
    with TestClient(app) as client:
        r = client.get("/internal/v1/proxy/verify?s=gbl_test")
    assert r.status_code == 404


def test_internal_proxy_reachable_on_unix_lane(tmp_path: Path, runner: FakeRunner) -> None:
    _, base = _proxy_app(tmp_path, runner)
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as client:
        r = client.get("/internal/v1/proxy/verify?s=gbl_test")
    assert r.status_code in {401, 404}


def test_operator_ui_404_on_tcp_when_proxy(tmp_path: Path, runner: FakeRunner) -> None:
    settings, base = _proxy_app(tmp_path, runner)
    app = LaneMiddleware(base, "tcp")
    with TestClient(app) as client:
        assert client.get("/").status_code == 404
        hop = client.get("/v1/images", headers={"Authorization": f"Bearer {settings.goblin_hop_token}"})
        assert hop.status_code == 200
        op = client.get("/v1/overview", headers={"Authorization": f"Bearer {TOKEN}"})
        assert op.status_code == 403


def test_operator_ok_on_unix_lane(tmp_path: Path, runner: FakeRunner) -> None:
    _, base = _proxy_app(tmp_path, runner)
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        r = client.get("/v1/overview", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200


def test_appliance_v1_api_404_on_unix_lane(tmp_path: Path, runner: FakeRunner) -> None:
    cert, key = tmp_path / "c.crt", tmp_path / "k.key"
    cert.write_text("c")
    key.write_text("k")
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=tmp_path / "routes",
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
    )
    base = create_app(settings=settings, runner=runner)
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as client:
        r = client.post(
            "/v1/sessions",
            json={"image_id": "firefox"},
            headers={"Authorization": f"Bearer {settings.goblin_hop_token}"},
        )
    assert r.status_code == 404