from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from control import db
from control.app import create_app
from control.docker_runner import FakeRunner
from control.reaper import reap_once
from control.tests.conftest import BIND, TOKEN, _settings


def test_images_pack_catalog(settings, tmp_path) -> None:
    from control.app import create_app
    from control.docker_runner import FakeRunner
    from fastapi.testclient import TestClient as TC

    from control.tests.conftest import TOKEN

    app = create_app(settings=settings, runner=FakeRunner())
    with TC(app) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        r = client.get("/v1/images")
    assert r.status_code == 200
    body = r.json()
    assert body["max_sessions"] == 100
    assert body["product_max_sessions"] == 100
    ids = [i["id"] for i in body["images"]]
    assert ids == ["firefox", "brave", "chrome"]
    for img in body["images"]:
        assert "digest" in img
        assert img["digest"] and str(img["digest"]).startswith("sha256:")
        assert img["pulled"] is False


def test_images_tor_when_flag_on(tor_client: TestClient) -> None:
    r = tor_client.get("/v1/images")
    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["images"]]
    assert ids == ["firefox", "brave", "chrome", "tor-browser"]


def test_unknown_image_id_422(client: TestClient) -> None:
    r = client.post("/v1/sessions", json={"image_id": "edge"})
    assert r.status_code == 422


def test_create_firefox_201(client: TestClient, runner: FakeRunner) -> None:
    r = client.post("/v1/sessions", json={"image_id": "firefox", "url": "https://example.com", "ttl_minutes": 15})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"].startswith("gbl_")
    assert body["status"] == "running"
    assert body["image_id"] == "firefox"
    assert body["connect_url"].startswith(f"http://{BIND}:")
    assert body["off_path"] is False
    assert body["session_password"]
    assert body["session_username"] == "user"
    assert len(runner.started) == 1
    spec = next(iter(runner.started.values()))
    assert spec.privileged is False
    assert "NEKO_WEBSITE" not in spec.environment
    assert any("policies.json" in b and ":ro" in b for b in spec.binds)
    assert BIND in spec.environment["NEKO_WEBRTC_NAT1TO1"]
    assert spec.environment["NEKO_PLUGINS_ENABLED"] == "false"
    assert spec.environment["NEKO_MEMBER_PROVIDER"] == "object"
    assert "@sha256:" in spec.image_ref
    assert body["created_by"] == "operator"
    assert body["source"] == "operator"


def test_create_https_connect_url_when_proxy(tmp_path: Path, runner: FakeRunner, monkeypatch) -> None:
    from control.proxy_container import ProxyContainerStatus

    monkeypatch.setattr(
        "control.app.ensure_proxy_container",
        lambda *a, **k: ProxyContainerStatus(ok=True),
    )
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
        goblin_turn_url=f"turn:{BIND}:3478",
        goblin_turn_secret="turn-secret-pass-16chars",
        goblin_db_path=tmp_path / "proxy-tls.db",
        goblin_audit_path=tmp_path / "proxy-tls-audit.jsonl",
        goblin_proxy_routes_dir=tmp_path / "routes",
    )
    from control.lanes import LaneMiddleware
    from control.proxy import RecordingRouteManager, RouteTable

    table = RouteTable(bind_host=BIND, https_port=443)
    table.attach(RecordingRouteManager(table))
    base = create_app(settings=settings, runner=runner, route_table=table)
    app = LaneMiddleware(base, "unix")
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 201, r.text
    assert r.json()["connect_url"].startswith(f"https://{BIND}/s/")
    assert "?t=" in r.json()["connect_url"]
    spec = next(iter(runner.started.values()))
    assert spec.behind_proxy is True
    assert "NEKO_SERVER_CERT" not in spec.environment
    assert f"turn:{BIND}:3478" in spec.environment["NEKO_WEBRTC_ICESERVERS"]


def test_unauthenticated_401(settings, runner) -> None:
    from control.app import create_app
    from fastapi.testclient import TestClient as TC

    app = create_app(settings=settings, runner=runner)
    with TC(app) as tc:
        r = tc.get("/v1/images")
        assert r.status_code == 401


def test_list_and_delete(client: TestClient, runner: FakeRunner) -> None:
    created = client.post("/v1/sessions", json={}).json()
    sid = created["id"]
    listed = client.get("/v1/sessions")
    assert listed.status_code == 200
    assert any(s["id"] == sid for s in listed.json()["sessions"])
    gone = client.delete(f"/v1/sessions/{sid}")
    assert gone.status_code == 200
    assert gone.json()["status"] == "dead"
    again = client.delete(f"/v1/sessions/{sid}")
    assert again.status_code == 200
    assert again.json()["status"] == "dead"
    assert runner.stopped


def test_cap_100_then_429(client: TestClient, monkeypatch) -> None:
    import control.app as appmod

    monkeypatch.setattr(appmod, "mem_total_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "mem_available_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "cpu_count", lambda: 512)
    for i in range(100):
        r = client.post("/v1/sessions", json={"ttl_minutes": 30})
        assert r.status_code == 201, f"create {i}: {r.text}"
    r = client.post("/v1/sessions", json={"ttl_minutes": 30})
    assert r.status_code == 429
    detail = r.json()["detail"]
    assert detail["retry_after_seconds"] >= 1
    assert detail["reason"] == "max_sessions"
    assert detail["max_sessions"] == 100
    assert detail["active"] == 100


def test_ram_gate_429(client: TestClient, monkeypatch) -> None:
    import control.app as appmod

    monkeypatch.setattr(appmod, "mem_available_mib", lambda proc="/proc": 200)
    r = client.post("/v1/sessions", json={})
    assert r.status_code == 429
    assert r.json()["detail"]["reason"] == "ram"


def test_chrome_is_new_session(client: TestClient, runner: FakeRunner) -> None:
    a = client.post("/v1/sessions", json={"image_id": "firefox"}).json()
    b = client.post("/v1/sessions", json={"image_id": "chrome"}).json()
    assert a["id"] != b["id"]
    assert b["image_id"] == "chrome"
    assert b["off_path"] is False
    specs = list(runner.started.values())
    assert {s.image_id for s in specs} == {"firefox", "chrome"}


def test_tor_disabled_422(client: TestClient) -> None:
    r = client.post("/v1/sessions", json={"image_id": "tor-browser"})
    assert r.status_code == 422


def test_tor_off_path_ignores_url(tor_client: TestClient, runner: FakeRunner) -> None:
    r = tor_client.post(
        "/v1/sessions",
        json={"image_id": "tor-browser", "url": "https://example.com"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["off_path"] is True
    assert body["url_ignored"] is True
    spec = next(s for s in runner.started.values() if s.image_id == "tor-browser")
    assert "NEKO_WEBSITE" not in spec.environment


def test_audit_records_create(client: TestClient, settings) -> None:
    client.post("/v1/sessions", json={"image_id": "brave", "url": "https://example.com/path"})
    r = client.get("/v1/audit")
    assert r.status_code == 200
    entries = r.json()["entries"]
    actions = [e["action"] for e in entries]
    assert "session.create" in actions
    created = next(e for e in entries if e["action"] == "session.create")
    assert created["target_host"] == "example.com"
    assert "session_password" not in created
    assert all(e.get("verdict") is None for e in entries)


def test_overview_operator_and_hop(client: TestClient, hop_client: TestClient) -> None:
    created = client.post("/v1/sessions", json={"image_id": "firefox"}).json()
    r = client.get("/v1/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["active"] == 1
    assert body["max_sessions"] == 100
    assert body["product_max_sessions"] == 100
    assert body["remaining"] == 99
    assert "ram_available_mib" in body
    assert body["sandbox"] == "docker"
    assert [i["id"] for i in body["images"]] == ["firefox", "brave", "chrome"]
    sess = next(s for s in body["sessions"] if s["id"] == created["id"])
    assert sess["image_id"] == "firefox"
    assert sess["created_by"] == "operator"
    assert sess["status"] == "running"
    assert "remaining_seconds" in sess
    assert sess["connect_url"]
    assert "session_password" not in sess
    hop = hop_client.get("/v1/overview")
    assert hop.status_code == 200
    assert "active" in hop.json()
    assert hop_client.get("/v1/audit").status_code == 403
    assert hop_client.post("/v1/images/firefox/pull").status_code == 403


def test_429_audits_session_denied(client: TestClient, settings, monkeypatch) -> None:
    import control.app as appmod

    monkeypatch.setattr(appmod, "mem_total_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "mem_available_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "cpu_count", lambda: 512)
    for i in range(100):
        assert client.post("/v1/sessions", json={"ttl_minutes": 30}).status_code == 201
    r = client.post("/v1/sessions", json={"ttl_minutes": 30})
    assert r.status_code == 429
    audit = client.get("/v1/audit").json()["entries"]
    denied = [e for e in audit if e["action"] == "session.denied"]
    assert denied
    assert denied[-1]["reason"] == "max_sessions"
    assert denied[-1]["active"] == 100
    assert denied[-1]["max_sessions"] == 100


def test_destroy_reason_admin(client: TestClient) -> None:
    sid = client.post("/v1/sessions", json={}).json()["id"]
    gone = client.delete(f"/v1/sessions/{sid}")
    assert gone.status_code == 200
    destroy = next(e for e in client.get("/v1/audit").json()["entries"] if e["action"] == "session.destroy")
    assert destroy["reason"] == "admin"
    assert destroy["session_id"] == sid


def test_operator_ui_unauthenticated(settings, runner) -> None:
    from control.app import create_app
    from fastapi.testclient import TestClient as TC

    app = create_app(settings=settings, runner=runner)
    with TC(app) as tc:
        r = tc.get("/")
        assert r.status_code == 200
        assert "Goblin" in r.text
        assert "Remote browsers" in r.text
        assert "Start session" in r.text
        assert "Last hops" in r.text
        assert "not Kasm" in r.text
        assert "Trust this farm" in r.text
        assert "Not the Amastan inspection cert" in r.text
        assert "Open safely" not in r.text
        markup = r.text.split("<script>", 1)[0]
        assert "session_password" not in markup


def test_ca_crt_unauthenticated(tmp_path: Path, runner: FakeRunner) -> None:
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIBGoblinFarmCA\n-----END CERTIFICATE-----\n")
    settings = _settings(
        tmp_path,
        goblin_tls_ca=ca,
        goblin_db_path=tmp_path / "ca.db",
        goblin_audit_path=tmp_path / "ca-audit.jsonl",
    )
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        r = tc.get("/ca.crt")
    assert r.status_code == 200
    assert "BEGIN CERTIFICATE" in r.text
    assert "GoblinFarmCA" in r.text
    disp = r.headers.get("content-disposition", "")
    assert "goblin-ca.crt" in disp


def test_ca_crt_404_when_unset(settings, runner: FakeRunner) -> None:
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        r = tc.get("/ca.crt")
    assert r.status_code == 404


def test_hop_creates_firefox(hop_client: TestClient, runner: FakeRunner) -> None:
    r = hop_client.post(
        "/v1/sessions",
        json={"image_id": "firefox", "created_by": "alice"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["image_id"] == "firefox"
    assert body["created_by"] == "amastan:alice"
    assert body["source"] == "amastan_hop"


def test_hop_cannot_create_tor(tor_settings, runner: FakeRunner) -> None:
    from control.app import create_app
    from fastapi.testclient import TestClient as TC

    from control.tests.conftest import HOP

    app = create_app(settings=tor_settings, runner=runner)
    with TC(app) as tc:
        r = tc.post(
            "/v1/sessions",
            json={"image_id": "tor-browser"},
            headers={"Authorization": f"Bearer {HOP}"},
        )
        assert r.status_code == 422


def test_hop_forbidden_on_audit_and_pull(hop_client: TestClient) -> None:
    assert hop_client.get("/v1/audit").status_code == 403
    assert hop_client.get("/v1/sandbox").status_code == 403
    assert hop_client.post("/v1/images/firefox/pull").status_code == 403


def test_hop_can_list_pack_images(hop_client: TestClient) -> None:
    r = hop_client.get("/v1/images")
    assert r.status_code == 200
    ids = [i["id"] for i in r.json()["images"]]
    assert ids == ["firefox", "brave", "chrome"]


def test_operator_pull_records(client: TestClient, runner: FakeRunner) -> None:
    r = client.post("/v1/images/firefox/pull")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["pulled"] is True
    assert body["digest"]
    assert runner.pulled
    listed = client.get("/v1/images").json()["images"]
    ff = next(i for i in listed if i["id"] == "firefox")
    assert ff["pulled"] is True
    pull = next(e for e in client.get("/v1/audit").json()["entries"] if e["action"] == "image.pull")
    assert pull["image_id"] == "firefox"
    assert pull["digest"] == body["digest"]


def test_bundled_cap_10_then_429(cap10_settings, runner: FakeRunner, monkeypatch) -> None:
    from control.app import create_app
    from fastapi.testclient import TestClient as TC

    from control.tests.conftest import TOKEN

    import control.app as appmod

    monkeypatch.setattr(appmod, "mem_total_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "mem_available_mib", lambda proc="/proc": 999999)
    monkeypatch.setattr(appmod, "cpu_count", lambda: 512)
    app = create_app(settings=cap10_settings, runner=runner)
    with TC(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        for i in range(10):
            r = tc.post("/v1/sessions", json={"ttl_minutes": 30})
            assert r.status_code == 201, f"create {i}: {r.text}"
        r = tc.post("/v1/sessions", json={"ttl_minutes": 30})
        assert r.status_code == 429
        assert r.json()["detail"]["max_sessions"] == 10


def test_sandbox_probe_keeps_docker(client: TestClient) -> None:
    r = client.get("/v1/sandbox")
    assert r.status_code == 200
    assert r.json()["recommendation"] == "keep_docker"


def test_reaper_ttl_destroys(settings, runner: FakeRunner, tmp_path) -> None:
    conn = db.connect(settings.goblin_db_path)
    now = datetime.now(timezone.utc)
    past = (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = (now - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    spec_id = "gbl_expiredtest01"
    db.insert_session(
        conn,
        {
            "id": spec_id,
            "image_id": "firefox",
            "connect_url": "http://203.0.113.10:9000/",
            "status": "running",
            "created_at": created,
            "expires_at": past,
            "created_by": "operator",
            "container_id": "fake-box",
            "http_port": 9000,
            "udp_port": 52000,
        },
    )
    n = reap_once(conn, runner, now=now, instance_id=runner._instance_id, audit_path=settings.goblin_audit_path)
    assert n == 1
    row = db.get_session(conn, spec_id)
    assert row is not None
    assert row["status"] == "dead"
    assert "fake-box" in runner.stopped
    from control.audit import read_audit

    destroy = next(e for e in read_audit(settings.goblin_audit_path) if e["action"] == "session.destroy")
    assert destroy["reason"] == "ttl"
    assert destroy["session_id"] == spec_id


def test_reaper_marks_crashed_container(settings, runner: FakeRunner) -> None:
    conn = db.connect(settings.goblin_db_path)
    now = datetime.now(timezone.utc)
    future = (now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    sid = "gbl_crashtest0001"
    db.insert_session(
        conn,
        {
            "id": sid,
            "image_id": "firefox",
            "connect_url": "http://203.0.113.10:9001/",
            "status": "running",
            "created_at": created,
            "expires_at": future,
            "created_by": "operator",
            "container_id": "fake-missing",
            "http_port": 9001,
            "udp_port": 52001,
        },
    )
    n = reap_once(conn, runner, now=now, instance_id=runner._instance_id, audit_path=settings.goblin_audit_path)
    assert n == 1
    row = db.get_session(conn, sid)
    assert row is not None
    assert row["status"] == "dead"
    from control.audit import read_audit

    destroy = next(e for e in read_audit(settings.goblin_audit_path) if e["action"] == "session.destroy")
    assert destroy["reason"] == "crash"
    assert destroy["session_id"] == sid
