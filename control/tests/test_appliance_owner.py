from __future__ import annotations

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import BIND, HOP, TOKEN, _seed_catalog_images, _settings


def test_appliance_owner_reuse_returns_same_session(tmp_path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_max_sessions=10,
        goblin_gateway_reserve_mib=0,
        goblin_owner_key="x" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_db_path=tmp_path / "own.db",
    )
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    first = client.post("/v1/sessions", json={"owner": "user-alpha"})
    assert first.status_code == 201
    sid = first.json()["id"]
    second = client.post("/v1/sessions", json={"owner": "user-alpha"})
    assert second.status_code == 200
    assert second.json()["id"] == sid
    assert second.json().get("reused") is True


def test_appliance_owner_not_reused_on_farm(tmp_path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(tmp_path, goblin_appliance=False, goblin_db_path=tmp_path / "farm.db")
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    a = client.post("/v1/sessions", json={"owner": "user-beta"})
    b = client.post("/v1/sessions", json={"owner": "user-beta"})
    assert a.status_code == 201 and b.status_code == 201
    assert a.json()["id"] != b.json()["id"]