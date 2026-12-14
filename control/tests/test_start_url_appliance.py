from __future__ import annotations

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.firewall import expected_firewall_fingerprint, write_firewall_status
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings

DIGEST = "sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
REF = f"ghcr.io/m1k1o/neko/firefox@{DIGEST}"


class PolicyRunner(FakeRunner):
    def read_image_file(self, image_ref: str, path_in_image: str) -> bytes | None:
        if image_ref == REF and path_in_image.endswith("policies.json"):
            return b'{"policies": {"Bookmarks": {}}}'
        return None


class EmptyPolicyRunner(FakeRunner):
    def read_image_file(self, image_ref: str, path_in_image: str) -> bytes | None:
        return None


def test_appliance_create_with_policy_bind(tmp_path) -> None:
    runner = _seed_catalog_images(PolicyRunner())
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
        goblin_db_path=tmp_path / "pol.db",
    )
    write_firewall_status(settings.goblin_firewall_status_path, expected_firewall_fingerprint(settings))
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    r = client.post("/v1/sessions", json={"image_id": "firefox", "url": "https://example.test/"})
    assert r.status_code == 201


def test_appliance_create_503_when_policy_unreadable(tmp_path) -> None:
    runner = _seed_catalog_images(EmptyPolicyRunner())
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
        goblin_db_path=tmp_path / "nopol.db",
    )
    write_firewall_status(settings.goblin_firewall_status_path, expected_firewall_fingerprint(settings))
    app = create_app(settings=settings, runner=runner)
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    r = client.post("/v1/sessions", json={"image_id": "firefox", "url": "https://example.test/"})
    assert r.status_code == 503