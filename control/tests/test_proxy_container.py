from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.lanes import LaneMiddleware
from control.proxy import RecordingRouteManager, RouteTable
from control.proxy_container import ProxyContainerStatus, ensure_proxy_container
from control.tests.conftest import BIND, TOKEN, _settings


def test_ensure_proxy_skipped_when_disabled(tmp_path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("should not run")

    monkeypatch.setattr("control.proxy_container._docker_inspect_status", boom)
    settings = SimpleNamespace(goblin_proxy_enabled=False)
    st = ensure_proxy_container(settings)
    assert st.ok is True


def test_ensure_proxy_running_probe_ok(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("control.proxy_container._docker_cli", lambda: "/bin/docker")
    monkeypatch.setattr("control.proxy_container._docker_inspect_status", lambda _n: "running")
    monkeypatch.setattr("control.proxy_container._https_probe", lambda _s: True)
    settings = SimpleNamespace(goblin_proxy_enabled=True)
    st = ensure_proxy_container(settings)
    assert st.ok is True


def test_ensure_proxy_missing_reports_false(monkeypatch) -> None:
    monkeypatch.setattr("control.proxy_container._docker_cli", lambda: "/bin/docker")
    monkeypatch.setattr("control.proxy_container._docker_inspect_status", lambda _n: None)
    settings = SimpleNamespace(goblin_proxy_enabled=True)
    st = ensure_proxy_container(settings)
    assert st.ok is False
    assert "missing" in st.message


def test_create_app_proxy_container_check_injected(tmp_path: Path, runner: FakeRunner, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("default docker container check must not run")

    monkeypatch.setattr("control.proxy_container.ensure_proxy_container", boom)
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_https_port=443,
        goblin_proxy_routes_dir=tmp_path / "routes",
    )
    table = RouteTable(bind_host=BIND, https_port=443)
    table.attach(RecordingRouteManager(table))

    def stub_check(_settings) -> ProxyContainerStatus:
        return ProxyContainerStatus(ok=True, message="injected")

    base = create_app(
        settings=settings,
        runner=runner,
        route_table=table,
        proxy_container_check=stub_check,
    )
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        r = client.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 201, r.text