from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.db import connect
from control.docker_runner import build_spec
from control.lanes import LaneMiddleware, ProxyLaneStatus
from control.network import SessionNetworkStatus
from control.proxy import FileRouteManager, ProxySyncResult, RouteTable
from control.proxy_container import ProxyContainerStatus
from control.reaper import reap_once
from control.runner_client import RunnerClient
from control.tests.conftest import BIND, HOP, _settings
from control.tickets import TicketStore
from runner.broker import DockerBroker
from runner.registry import SessionRegistry
from runner.server import run_server
from runner.tests.test_broker import CATALOG, FakeClient, _broker


def _start_runner_server(tmp_path: Path) -> tuple[Path, DockerBroker]:
    sock = tmp_path / "runner.sock"
    state = tmp_path / "runner-var"
    state.mkdir(parents=True, exist_ok=True)
    broker = DockerBroker(
        FakeClient(),
        catalog_path=CATALOG,
        registry=SessionRegistry(),
        sessions_network="goblin-sessions",
        state_root=state,
        public_ip=BIND,
        appliance=True,
    )
    broker._proxy_status_calls = 0
    broker._proxy_running = True
    _real_proxy_status = broker.proxy_status

    def _counted_proxy_status() -> dict:
        broker._proxy_status_calls = int(getattr(broker, "_proxy_status_calls", 0)) + 1
        if not getattr(broker, "_proxy_running", True):
            return {"ok": False, "status": "exited"}
        return _real_proxy_status()

    broker.proxy_status = _counted_proxy_status  # type: ignore[method-assign]
    uid = os.getuid()
    gid = os.getgid()
    thread = threading.Thread(
        target=run_server,
        args=(sock, broker),
        kwargs={"allowed_control_uid": uid, "socket_gid": gid, "runner_uid": uid + 1},
        daemon=True,
    )
    thread.start()
    for _ in range(100):
        if sock.is_socket():
            break
        time.sleep(0.05)
    assert sock.is_socket()
    time.sleep(0.1)
    return sock, broker


def test_runner_client_reaper_and_rpc(tmp_path: Path) -> None:
    sock, _broker = _start_runner_server(tmp_path)
    client = RunnerClient(sock)
    for _ in range(30):
        if client.health():
            break
        time.sleep(0.05)
    assert client.health()
    assert client.list_session_containers(instance_id="instance-a") == []

    firefox_ref = "ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
    client.pull(firefox_ref)
    from control.catalog import load_catalog, resolve_image

    image = resolve_image(load_catalog(CATALOG), "firefox", enable_tor=False, require_digest=True)
    spec = build_spec(
        session_id="gbl_0000000000000001",
        image=image,
        bind_ip=BIND,
        http_port=9001,
        udp_port=52001,
        session_password="secret-pass-16chars",
        network="goblin-sessions",
        mem_limit_mib=2560,
        cpus=1.5,
        pids_limit=1024,
        appliance=True,
        instance_id="instance-a",
    )
    cid = client.start(spec)
    assert cid
    assert client.alive(cid)
    rows = client.list_session_containers(instance_id="instance-a")
    assert any(r.get("id") == cid for r in rows)

    store = connect(tmp_path / "db.sqlite")
    from control import db
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    db.insert_session(
        store,
        {
            "id": "gbl_0000000000000001",
            "image_id": "firefox",
            "status": "running",
            "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "container_id": cid,
        },
    )
    n = reap_once(store, client, instance_id="instance-a", audit_path=tmp_path / "audit.jsonl")
    assert n == 0
    _broker._registry._by_id.clear()
    _broker._registry._by_session.clear()
    assert client.alive(cid)
    client.stop(cid)

    mock_validate = MagicMock(return_value=ProxySyncResult(ok=True))
    _broker._caddy_exec = mock_validate
    out = client._call({"verb": "proxy_exec", "op": "validate"})
    assert out.get("ok") is True


def test_appliance_create_through_runner_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sock, broker = _start_runner_server(tmp_path)
    firefox_ref = "ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
    broker._runner.pull(firefox_ref)

    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("c")
    key.write_text("k")
    routes_dir = tmp_path / "routes"
    routes_dir.mkdir()
    os.chmod(routes_dir, 0o2775)
    settings = _settings(
        tmp_path,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=routes_dir,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_session_subnet="172.31.60.0/24",
        goblin_proxy_ip="172.31.60.2",
        goblin_hop_control_ip="172.31.61.10",
        goblin_control_sessions_ip="172.31.60.3",
        goblin_session_ip_range="172.31.60.128/25",
        goblin_docker_gid=1000,
        goblin_owner_key="a" * 32,
        goblin_runner_socket=sock,
        goblin_instance_id="instance-a",
        goblin_session_network="goblin-sessions",
        goblin_require_session_firewall=False,
    )
    table = RouteTable(bind_host=BIND, https_port=settings.public_https_port)
    table.attach(
        FileRouteManager(
            table,
            routes_dir=routes_dir,
            validate_fn=lambda: ProxySyncResult(ok=True),
            reload_fn=lambda: ProxySyncResult(ok=True),
            fmt_fn=lambda _p: ProxySyncResult(ok=True),
        )
    )
    db_store = connect(settings.goblin_db_path)
    tickets = TicketStore(db_store, pepper=settings.ticket_pepper, ttl_seconds=120)
    proxy_calls_before = int(getattr(broker, "_proxy_status_calls", 0))
    app = LaneMiddleware(
        create_app(
            settings=settings,
            database=db_store,
            route_table=table,
            ticket_store=tickets,
            session_network_status=SessionNetworkStatus(ok=True),
            proxy_lane_status=ProxyLaneStatus(ok=True),
            proxy_container_status=ProxyContainerStatus(ok=False, message="startup stale"),
        ),
        "tcp",
    )
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {HOP}"
        r = client.post("/v1/sessions", json={"image_id": "firefox", "owner": "int-test"})
    assert r.status_code in (200, 201), r.text
    assert broker._proxy_status_calls > proxy_calls_before
    sid = r.json().get("id")
    assert sid
    from control import db

    row = db.get_session(db_store, str(sid))
    assert row and row.get("status") == "running" and row.get("container_id")
    runner = RunnerClient(sock)
    assert runner.alive(str(row["container_id"]))
    runner.stop(str(row["container_id"]))


def test_runner_start_session_slow_reply(tmp_path: Path) -> None:
    import time

    sock, broker = _start_runner_server(tmp_path)
    firefox_ref = "ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3"
    broker._runner.pull(firefox_ref)
    real_start = broker._runner.start

    def slow_start(spec):
        time.sleep(2)
        return real_start(spec)

    broker._runner.start = slow_start  # type: ignore[method-assign]
    client = RunnerClient(sock)
    from control.catalog import load_catalog, resolve_image
    from control.spec_codec import spec_to_dict
    from runner.tests.test_broker import CATALOG

    image = resolve_image(load_catalog(CATALOG), "firefox", enable_tor=False, require_digest=True)
    spec = build_spec(
        session_id="gbl_0000000000000002",
        image=image,
        bind_ip=BIND,
        http_port=9010,
        udp_port=52010,
        session_password="secret-pass-16chars",
        network="goblin-sessions",
        mem_limit_mib=2560,
        cpus=1.5,
        pids_limit=1024,
        appliance=True,
        instance_id="instance-a",
    )
    cid = client.start(spec)
    assert cid