from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.firewall import expected_firewall_fingerprint, write_firewall_status
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings


def test_owner_129_chars_422(tmp_path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_db_path=tmp_path / "422.db",
    )
    write_firewall_status(settings.goblin_firewall_status_path, expected_firewall_fingerprint(settings))
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    r = client.post("/v1/sessions", json={"owner": "x" * 129, "image_id": "firefox"})
    assert r.status_code == 422


def test_reuse_with_missing_firewall_503(tmp_path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_require_session_firewall=True,
        goblin_db_path=tmp_path / "fw.db",
    )
    write_firewall_status(settings.goblin_firewall_status_path, expected_firewall_fingerprint(settings))
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    first = client.post("/v1/sessions", json={"owner": "same", "image_id": "firefox"})
    assert first.status_code == 201
    settings.goblin_firewall_status_path.unlink(missing_ok=True)
    second = client.post("/v1/sessions", json={"owner": "same", "image_id": "firefox"})
    assert second.status_code == 503


def test_concurrent_owner_creates_one_session(tmp_path) -> None:
    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_gateway_reserve_mib=0,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_proxy_enabled=False,
        goblin_db_path=tmp_path / "conc.db",
    )
    write_firewall_status(settings.goblin_firewall_status_path, expected_firewall_fingerprint(settings))
    app = create_app(settings=settings, runner=runner)
    barrier = threading.Barrier(2)
    results: list[tuple[int, str]] = []

    def worker() -> None:
        client = TestClient(app)
        client.headers["Authorization"] = f"Bearer {HOP}"
        barrier.wait()
        r = client.post("/v1/sessions", json={"owner": "race-user", "image_id": "firefox"})
        results.append((r.status_code, r.json().get("id", "")))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    codes = sorted(c[0] for c in results)
    assert codes == [200, 201] or codes == [201, 201]
    ids = {c[1] for c in results}
    assert len(ids) == 1