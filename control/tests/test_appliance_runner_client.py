from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.runner_client import RunnerClient
from control.tests.conftest import BIND, HOP, _seed_catalog_images, _settings

DIGEST = "sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
REF = f"ghcr.io/m1k1o/neko/firefox@{DIGEST}"


class FakeRunnerSocket:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._down = False

    def start(self) -> None:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(4)

        def loop() -> None:
            while True:
                conn, _ = srv.accept()
                if self._down:
                    conn.close()
                    continue
                data = conn.recv(65536)
                req = json.loads(data.decode().split("\n", 1)[0])
                verb = req.get("verb")
                if verb == "image_status":
                    payload = {"ok": True, "digest": DIGEST, "pulled": True}
                elif verb == "health":
                    payload = {"ok": True}
                else:
                    payload = {"ok": False, "error": "forbidden"}
                conn.sendall((json.dumps(payload) + "\n").encode())

        threading.Thread(target=loop, daemon=True).start()

    def set_down(self) -> None:
        self._down = True


def test_runner_client_image_status(tmp_path) -> None:
    sock = tmp_path / "runner.sock"
    fake = FakeRunnerSocket(sock)
    fake.start()
    client = RunnerClient(sock)
    st = client.image_status(
        "ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
    )
    assert st.get("pulled") is True


def test_overview_runner_down(tmp_path) -> None:
    sock = tmp_path / "down.sock"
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
        goblin_runner_socket=sock,
        goblin_db_path=tmp_path / "r.db",
    )
    app = create_app(settings=settings, runner=RunnerClient(sock))
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {HOP}"
    from control.firewall import expected_firewall_fingerprint, write_firewall_status

    write_firewall_status(
        settings.goblin_firewall_status_path,
        expected_firewall_fingerprint(settings),
    )
    ov = client.get("/v1/overview")
    assert ov.json().get("runner") == "down"
    hz = client.get("/healthz")
    assert hz.status_code == 503
    cr = client.post("/v1/sessions", json={"image_id": "firefox"})
    assert cr.status_code == 503