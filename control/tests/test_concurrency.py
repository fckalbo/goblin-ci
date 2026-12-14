from __future__ import annotations

import threading

from fastapi.testclient import TestClient

import control.app as appmod
from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import HOP, TOKEN, _settings


def test_concurrent_create_respects_cap(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(appmod, "mem_total_mib", lambda proc="/proc": 65536)
    monkeypatch.setattr(appmod, "mem_available_mib", lambda proc="/proc": 65536)
    monkeypatch.setattr(appmod, "cpu_count", lambda: 64)
    settings = _settings(
        tmp_path,
        goblin_max_sessions=5,
        goblin_db_path=tmp_path / "conc.db",
        goblin_audit_path=tmp_path / "conc-audit.jsonl",
    )
    from control.tests.conftest import _seed_catalog_images

    runner = _seed_catalog_images(FakeRunner())
    app = create_app(settings=settings, runner=runner)
    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        with TestClient(app) as tc:
            tc.headers["Authorization"] = f"Bearer {TOKEN}"
            code = tc.post("/v1/sessions", json={"ttl_minutes": 30}).status_code
        with lock:
            results.append(code)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count(201) == 5
    assert results.count(429) == 15
    http_ports = {spec.http_port for spec in runner.started.values()}
    udp_ports = {spec.udp_port for spec in runner.started.values()}
    assert len(http_ports) == 5
    assert len(udp_ports) == 5


def test_two_lifespans_start_one_reaper(tmp_path) -> None:
    from control.tests.conftest import _seed_catalog_images

    settings = _settings(tmp_path, goblin_db_path=tmp_path / "life.db")
    runner = _seed_catalog_images(FakeRunner())
    app = create_app(settings=settings, runner=runner)
    with TestClient(app):
        pass
    with TestClient(app):
        pass
    assert app.state.reaper_started is True