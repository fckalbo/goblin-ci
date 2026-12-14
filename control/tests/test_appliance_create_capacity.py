from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings


def test_create_429_before_port_alloc_when_no_seats(tmp_path, monkeypatch) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_max_sessions=10,
        goblin_gateway_reserve_mib=12288,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_db_path=tmp_path / "cap.db",
    )
    monkeypatch.setattr("control.app.mem_total_mib", lambda: 7 * 1024)
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    with patch("control.app.allocate_ports") as alloc:
        r = client.post("/v1/sessions", json={"image_id": "firefox"})
        assert r.status_code == 429
        alloc.assert_not_called()


def test_reuse_body_parseable_by_bridge(tmp_path) -> None:
    from bridge.goblin_hop import GoblinHop

    client = GoblinHop("https://203.0.113.10:8443", "tok", allow_local=True)
    body = {
        "id": "gbl_deadbeef00000001",
        "connect_url": "https://203.0.113.10:4443/s/gbl_deadbeef00000001/?ticket=abc",
        "image_id": "firefox",
        "status": "running",
        "expires_at": "2099-01-01T00:00:00Z",
        "reused": True,
    }
    session = client._session_from_json(body)
    assert session.id == body["id"]
    assert session.connect_url == body["connect_url"]