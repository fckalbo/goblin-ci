from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner, build_spec, spec_is_safe
from control.lanes import LaneMiddleware
from control.proxy import RecordingRouteManager, RouteTable
from control.proxy_container import ProxyContainerStatus
from control.tests.conftest import BIND, TOKEN, _settings
from control.tickets import TicketStore


def _proxy_settings(tmp_path: Path):
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    return _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_https_port=443,
        goblin_db_path=tmp_path / "proxy.db",
        goblin_audit_path=tmp_path / "proxy-audit.jsonl",
        goblin_proxy_routes_dir=tmp_path / "routes",
    )


def test_proxy_spec_rejects_tcp_and_key_mount(tmp_path: Path) -> None:
    from control.tests.test_docker_spec import Firefox

    spec = build_spec(
        session_id="gbl_proxy01",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="secret",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        behind_proxy=True,
    )
    assert spec.environment["NEKO_SERVER_PROXY"] == "true"
    assert spec.environment["NEKO_SERVER_PATH_PREFIX"] == "/s/gbl_proxy01/"
    assert spec.environment["NEKO_SESSION_COOKIE_ENABLED"] == "true"
    assert spec.environment["NEKO_LEGACY"] == "false"
    assert "8080/tcp" not in spec.ports
    assert spec_is_safe(spec) == []
    key = tmp_path / "tls.key"
    cert = tmp_path / "tls.crt"
    key.write_text("k")
    cert.write_text("c")
    bad = build_spec(
        session_id="gbl_bad",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="x",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        tls_cert=cert,
        tls_key=key,
        behind_proxy=False,
    )
    assert "tls_key_mount" in spec_is_safe(bad)
    spec.ports["8080/tcp"] = (BIND, 9000)
    spec.behind_proxy = True
    assert "published_tcp" in spec_is_safe(spec)


def test_create_session_connect_url_has_ticket(tmp_path: Path, runner: FakeRunner, monkeypatch) -> None:
    monkeypatch.setattr(
        "control.app.ensure_proxy_container",
        lambda *a, **k: ProxyContainerStatus(ok=True),
    )
    settings = _proxy_settings(tmp_path)
    table = RouteTable(bind_host=BIND, https_port=443)
    table.attach(RecordingRouteManager(table))
    tickets = TicketStore(
        __import__("control.db", fromlist=["connect"]).connect(settings.goblin_db_path),
        pepper=settings.ticket_pepper,
        ttl_seconds=120,
    )
    base = create_app(settings=settings, runner=runner, route_table=table, ticket_store=tickets)
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        r = client.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["connect_url"].startswith(f"https://{BIND}/s/")
    assert "?t=" in body["connect_url"]
    assert "session_password" not in body
    assert table.snapshot()


def test_operator_rejected_on_plain_http_with_proxy(tmp_path: Path, runner: FakeRunner) -> None:
    settings = _proxy_settings(tmp_path)
    base = create_app(settings=settings, runner=runner)
    app = LaneMiddleware(base, "tcp")
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        client.headers["X-Goblin-Via-Proxy"] = "1"
        r = client.get("/v1/images")
    assert r.status_code == 403