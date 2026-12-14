from __future__ import annotations

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings

TABLE = (
    (16 * 1024, 1),
    (24 * 1024, 4),
    (32 * 1024, 7),
    (40 * 1024, 10),
)


def _appliance_settings(tmp_path, mem_total_mib: int):
    return _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_max_sessions=10,
        goblin_gateway_reserve_mib=12288,
        goblin_ram_reserve_mib=1024,
        goblin_firefox_limit_mib=2560,
        goblin_require_session_firewall=True,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_db_path=tmp_path / f"seats-{mem_total_mib}.db",
        goblin_firewall_status_max_age=3600,
    )


def test_overview_seats_table(tmp_path, monkeypatch) -> None:
    runner = _seed_catalog_images(FakeRunner())
    for mem_total, expect in TABLE:
        monkeypatch.setattr("control.app.mem_total_mib", lambda m=mem_total: m)
        monkeypatch.setattr(
            "control.app.mem_available_mib",
            lambda m=mem_total: max(0, m - 12288),
        )
        settings = _appliance_settings(tmp_path, mem_total)
        from control.firewall import expected_firewall_fingerprint, write_firewall_status

        write_firewall_status(
            settings.goblin_firewall_status_path,
            expected_firewall_fingerprint(settings),
        )
        app = create_app(settings=settings, runner=runner)
        client = TestClient(app)
        client.headers["Authorization"] = f"Bearer {HOP}"
        ov = client.get("/v1/overview").json()
        seats = int(ov.get("remaining") if ov.get("remaining") is not None else ov.get("max_sessions"))
        assert seats == expect, f"MemTotal={mem_total} expected {expect} got {seats}"


def test_create_count_then_429(tmp_path, monkeypatch) -> None:
    mem_total = 24 * 1024
    expect = 4
    monkeypatch.setattr("control.app.mem_total_mib", lambda: mem_total)
    monkeypatch.setattr("control.app.mem_available_mib", lambda: mem_total - 12288)
    runner = _seed_catalog_images(FakeRunner())
    settings = _appliance_settings(tmp_path, mem_total)
    from control.firewall import expected_firewall_fingerprint, write_firewall_status

    write_firewall_status(
        settings.goblin_firewall_status_path,
        expected_firewall_fingerprint(settings),
    )
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    for i in range(expect):
        r = client.post("/v1/sessions", json={"image_id": "firefox", "owner": f"u{i}"})
        assert r.status_code == 201, r.text
    extra = client.post("/v1/sessions", json={"image_id": "firefox", "owner": "overflow"})
    assert extra.status_code == 429