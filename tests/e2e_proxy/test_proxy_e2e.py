"""End-to-end front proxy through real Caddy and real Neko (Docker)."""

from __future__ import annotations

import logging
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from control.app import create_app
from control.catalog import image_pull_ref, load_catalog
from control.control_socket import assert_control_socket_mode, bind_control_socket
from control.lanes import LaneMiddleware, ProxyLaneStatus
from control.network import SessionNetworkStatus
from control.proxy import proxy_route_probe_url, render_caddyfile
from control.tests.conftest import CATALOG, TOKEN, _settings
from tests.e2e_proxy.caddy_binary import ensure_caddy_binary
from tests.e2e_proxy.container_ready import wait_neko_container_attached
from tests.e2e_proxy.docker_neko import E2eDockerRunner, docker_available
from tests.e2e_proxy.neko_ready import wait_neko_health
from tests.e2e_proxy.route_ready import wait_session_route
from tests.e2e_proxy.session_network import (
    create_ephemeral_session_network,
    destroy_session_network,
    warm_docker_network,
)
from tests.e2e_proxy.host_caddy_routes import E2eRouteTable, HostCaddyRouteManager
from tests.e2e_proxy.diagnostics import attach_failure_diagnostics
from tests.e2e_proxy.local_caddy import start_caddy_process
from tests.e2e_proxy.proxy_health import (
    caddy_admin_socket_probe,
    probe_control_unix,
    wait_caddy_front_ready,
    wait_control_unix_ready,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _gen_tls(tmp: Path) -> tuple[Path, Path, Path]:
    cert, key, ca = tmp / "tls.crt", tmp / "tls.key", tmp / "ca.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    ca.write_bytes(cert.read_bytes())
    return cert, key, ca


@pytest.fixture(scope="module")
def caddy_bin():
    path = ensure_caddy_binary()
    if path is None:
        pytest.skip("Caddy binary download or checksum verification failed")
    return path


def _start_control(
    socket_path: Path,
    settings,
    app,
    e2e_failure_ctx: dict,
) -> tuple[threading.Thread, threading.Thread]:
    unix_app = LaneMiddleware(app, "unix")
    tcp_app = LaneMiddleware(app, "tcp")
    sock_holder: list[object] = []
    notes: list[str] = e2e_failure_ctx.setdefault("control_startup_notes", [])

    def _unix() -> None:
        notes.append("unix thread entered")
        sock = bind_control_socket(socket_path)
        sock_holder.append(sock)
        notes.append("unix socket bound")
        config = uvicorn.Config(unix_app, fd=sock.fileno(), access_log=False, log_level="error")
        uvicorn.Server(config).run()

    def _tcp() -> None:
        notes.append("tcp thread entered")
        port = int(settings.goblin_http_port)
        uvicorn.run(tcp_app, host="127.0.0.1", port=port, access_log=False, log_level="error")

    e2e_failure_ctx["control_started_at_monotonic"] = time.monotonic()
    tu = threading.Thread(target=_unix, name="e2e-control-unix", daemon=True)
    tt = threading.Thread(target=_tcp, name="e2e-control-tcp", daemon=True)
    tu.start()
    tt.start()
    e2e_failure_ctx["control_unix_thread"] = tu
    e2e_failure_ctx["control_tcp_thread"] = tt
    for _ in range(100):
        if sock_holder:
            notes.append("unix listen socket ready")
            break
        time.sleep(0.05)
    else:
        notes.append("unix socket not ready after 5s (sock_holder empty)")
    assert_control_socket_mode(socket_path)
    assert stat.S_IMODE(socket_path.stat().st_mode) == 0o660
    return tu, tt


def _ws_denied(
    ws_url: str,
    *,
    verify: str,
    cookie: str | None = None,
    expect_status: str = "401",
) -> None:
    import websocket

    kwargs: dict = {"sslopt": {"ca_certs": verify}, "timeout": 20}
    if cookie:
        kwargs["header"] = [f"Cookie: {cookie}"]
    try:
        ws = websocket.create_connection(ws_url, **kwargs)
        ws.close()
        raise AssertionError("expected WebSocket handshake denial")
    except Exception as exc:
        msg = str(exc)
        assert expect_status in msg, msg


def _ws_upgrade_ok(ws_url: str, *, verify: str, cookie: str) -> None:
    import websocket

    ws = websocket.create_connection(
        ws_url,
        header=[f"Cookie: {cookie}"],
        sslopt={"ca_certs": verify},
        timeout=20,
    )
    ws.recv()
    ws.close()


@pytest.mark.e2e_proxy
def test_proxy_happy_path_through_real_caddy(
    tmp_path: Path,
    caddy_bin: Path,
    e2e_failure_ctx: dict,
    e2e_instance: str,
) -> None:
    if not docker_available():
        pytest.skip("docker required for e2e proxy (real Neko image)")
    import docker

    e2e_failure_ctx["test_started_at"] = time.time()
    control_log: list[str] = []
    e2e_failure_ctx["control_log_buffer"] = control_log

    class _LogHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            control_log.append(self.format(record))

    log_handler = _LogHandler()
    log_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    for logger_name in ("goblin", "goblin.docker"):
        log = logging.getLogger(logger_name)
        log.addHandler(log_handler)
        log.setLevel(logging.DEBUG)

    docker_client = docker.from_env()
    e2e_net = create_ephemeral_session_network(docker_client)
    session_network = e2e_net.name
    session_bridge = e2e_net.bridge
    e2e_failure_ctx.update(
        {
            "network_name": session_network,
            "bridge_dev": session_bridge,
            "subnet": e2e_net.subnet,
            "docker_client": docker_client,
        }
    )
    warm_docker_network(docker_client, session_network, bridge_dev=session_bridge)

    catalog = load_catalog(CATALOG)
    firefox = catalog["by_id"]["firefox"]
    image_ref = image_pull_ref(firefox)
    assert image_ref

    runner = E2eDockerRunner()
    if not runner.image_status(image_ref).get("pulled"):
        runner.pull(image_ref)

    cert, key, ca = _gen_tls(tmp_path)
    run_dir = tmp_path / "run"
    routes_dir = tmp_path / "routes"
    run_dir.mkdir()
    routes_dir.mkdir()
    control_sock = run_dir / "control.sock"
    admin_sock = run_dir / "caddy-admin.sock"
    https_port = _free_port()
    hop_port = _free_port()
    routes_path = routes_dir / "goblin-sessions.caddy"

    settings = _settings(
        tmp_path,
        goblin_bind_ip="127.0.0.1",
        goblin_http_port=hop_port,
        goblin_https_port=https_port,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_tls_ca=ca,
        goblin_proxy_enabled=True,
        goblin_proxy_routes_dir=routes_dir,
        goblin_control_socket=control_sock,
        goblin_reaper_seconds=60,
        goblin_require_session_firewall=False,
        goblin_session_network=session_network,
        goblin_firefox_limit_mib=2560,
        goblin_instance_id=e2e_instance,
        goblin_state_dir=tmp_path / "goblin-state",
    )
    ctl_upstream = f"unix//{control_sock.resolve().as_posix()}"
    routes = E2eRouteTable(
        bind_host="127.0.0.1",
        https_port=https_port,
        runner=runner,
        control_upstream=ctl_upstream,
        session_network=session_network,
    )
    caddyfile_path = tmp_path / "Caddyfile"
    caddy_text = render_caddyfile(
        bind_host="127.0.0.1",
        https_port=https_port,
        tls_cert=str(cert),
        tls_key=str(key),
        control_upstream=ctl_upstream,
        session_routes_file=str(routes_path),
        admin_socket=str(admin_sock),
    )
    caddyfile_path.write_text(caddy_text, encoding="utf-8")
    routes_path.write_text("", encoding="utf-8")

    e2e_failure_ctx.update(
        {
            "caddyfile": caddyfile_path,
            "routes_file": routes_path,
            "network_name": session_network,
            "bridge_dev": session_bridge,
            "control_socket": control_sock,
            "docker_client": docker_client,
            "container_ids": [],
        }
    )

    routes.attach(
        HostCaddyRouteManager(
            routes,
            routes_dir=routes_dir,
            caddy_bin=caddy_bin,
            caddyfile=caddyfile_path,
            admin_socket=admin_sock,
        )
    )

    proxy_lane = ProxyLaneStatus(ok=True)
    app = create_app(
        settings=settings,
        runner=runner,
        route_table=routes,
        session_network_status=SessionNetworkStatus(ok=True),
        proxy_lane_status=proxy_lane,
        proxy_container_check=caddy_admin_socket_probe(admin_sock),
    )

    caddy_proc = start_caddy_process(caddy_bin, caddyfile_path)
    e2e_failure_ctx["caddy_pid"] = caddy_proc.pid
    log_tail: list[str] = []

    def _drain_caddy() -> None:
        if caddy_proc.stdout:
            for line in caddy_proc.stdout:
                log_tail.append(line)

    drain = threading.Thread(target=_drain_caddy, daemon=True)

    def _track_cid(session_id: str) -> None:
        cid = runner.container_id_for(session_id)
        if cid and cid not in e2e_failure_ctx["container_ids"]:
            e2e_failure_ctx["container_ids"].append(cid)

    try:
        base = f"https://127.0.0.1:{https_port}"
        verify = str(ca)
        wait_caddy_front_ready(base, verify=verify, admin_socket=admin_sock, timeout=45.0)
        _start_control(control_sock, settings, app, e2e_failure_ctx)
        try:
            wait_control_unix_ready(control_sock, timeout=45.0)
        except TimeoutError:
            ok, msg = probe_control_unix(control_sock)
            e2e_failure_ctx["control_last_probe"] = msg if not ok else f"unexpected ok: {msg}"
            raise
        ok, msg = probe_control_unix(control_sock)
        e2e_failure_ctx["control_last_probe"] = msg if ok else f"post-wait failed: {msg}"

        with httpx.Client(base_url=base, verify=verify, timeout=30.0) as client:
            assert client.get("/").status_code == 200
            r = client.get("/v1/overview", headers={"Authorization": f"Bearer {TOKEN}"})
            assert r.status_code == 200
            assert r.json().get("proxy_lane_ok") is True

        with httpx.Client(base_url=f"http://127.0.0.1:{hop_port}", timeout=15.0) as hop:
            assert hop.get("/v1/overview", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 403

        unix_app = LaneMiddleware(app, "unix")
        with TestClient(unix_app) as tc:
            tc.headers["Authorization"] = f"Bearer {TOKEN}"
            created = tc.post("/v1/sessions", json={"image_id": "firefox"})
            assert created.status_code == 201, created.text
            body = created.json()
            sid = body["id"]
            _track_cid(sid)
            cid = runner.container_id_for(sid)
            assert cid
            docker_client.containers.get(cid).reload()
            assert docker_client.containers.get(cid).labels.get("goblin.instance") == e2e_instance
            e2e_failure_ctx["session_id"] = sid
            e2e_failure_ctx["focus_container_id"] = cid
            probe = proxy_route_probe_url(settings, sid)
            assert probe == f"{base}/s/{sid}/", (probe, base)
            neko_ip = wait_neko_container_attached(
                docker_client,
                cid,
                network_name=session_network,
                bridge_dev=session_bridge,
                failure_ctx=e2e_failure_ctx,
            )
            neko_base = f"http://{neko_ip}:8080/s/{sid}/"
            wait_neko_health(
                neko_base,
                timeout=90.0,
                bridge_dev=session_bridge,
                container_id=cid,
                network_name=session_network,
                failure_ctx=e2e_failure_ctx,
            )
            wait_session_route(base, f"/s/{sid}/", verify=verify, session_id=sid, timeout=30.0)
            ticket = tc.post(f"/v1/sessions/{sid}/ticket").json()["connect_url"]
            prefix = f"/s/{sid}/"

            with httpx.Client(verify=verify, timeout=60.0, follow_redirects=False) as plain:
                before_logs = len(log_tail)
                resp = plain.get(ticket)
                assert resp.status_code == 302, resp.text
                cookies = resp.headers.get_list("set-cookie")
                assert cookies
                joined = " ".join(log_tail[before_logs:])
                assert '"t"' not in joined and "?t=" not in joined

            assert any("goblin_gate=" in c for c in cookies), cookies
            assert any("NEKO_SESSION=" in c for c in cookies), cookies
            for c in cookies:
                if "Path=" in c:
                    assert f"/s/{sid}/" in c

            with httpx.Client(verify=verify, timeout=15.0, follow_redirects=False) as plain:
                again = plain.get(ticket)
                assert again.status_code == 403, again.text

            jar = httpx.Cookies()
            for c in cookies:
                bit = c.split(";", 1)[0]
                k, v = bit.split("=", 1)
                jar.set(k.strip(), v.strip())

            cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())

            with httpx.Client(base_url=base, verify=verify, cookies=jar, timeout=60.0) as neko:
                page = neko.get(prefix)
                assert page.status_code == 200
                assert "n.eko" in page.text.lower() or "<title>" in page.text.lower()
                whoami = neko.get(prefix + "api/whoami")
                assert whoami.status_code == 200, whoami.text

            ws_url = base.replace("https", "wss") + prefix + "api/ws"
            _ws_denied(ws_url, verify=verify)
            _ws_upgrade_ok(ws_url, verify=verify, cookie=cookie_header)

            other_created = tc.post("/v1/sessions", json={"image_id": "firefox"})
            assert other_created.status_code == 201, other_created.text
            other = other_created.json()["id"]
            _track_cid(other)
            other_cid = runner.container_id_for(other)
            assert other_cid
            e2e_failure_ctx["session_id"] = other
            e2e_failure_ctx["focus_container_id"] = other_cid
            other_prefix = f"/s/{other}/"
            other_ip = wait_neko_container_attached(
                docker_client,
                other_cid,
                network_name=session_network,
                bridge_dev=session_bridge,
                failure_ctx=e2e_failure_ctx,
            )
            other_base = f"http://{other_ip}:8080/s/{other}/"
            wait_neko_health(
                other_base,
                timeout=90.0,
                bridge_dev=session_bridge,
                container_id=other_cid,
                network_name=session_network,
                failure_ctx=e2e_failure_ctx,
            )
            wait_session_route(
                base, other_prefix, verify=verify, session_id=other, timeout=30.0
            )
            other_ws = base.replace("https", "wss") + other_prefix + "api/ws"
            _ws_denied(other_ws, verify=verify, cookie=cookie_header)
            del_other = tc.delete(f"/v1/sessions/{other}")
            assert del_other.status_code == 200, del_other.text
            _track_cid(other)
            wait_session_route(base, prefix, verify=verify, session_id=sid)

            with httpx.Client(base_url=base, verify=verify, timeout=15.0) as anon:
                assert anon.get(prefix).status_code == 401

            with httpx.Client(base_url=base, verify=verify, timeout=15.0) as bad:
                bad.cookies.set("goblin_gate", "not-valid")
                assert bad.get(prefix).status_code == 401

            assert httpx.get(f"{base}/s/nope/", verify=verify, timeout=10.0).status_code == 404

            del_sid = tc.delete(f"/v1/sessions/{sid}")
            assert del_sid.status_code == 200, del_sid.text
            deadline = time.monotonic() + 60.0
            gone = False
            while time.monotonic() < deadline:
                if httpx.get(f"{base}{prefix}", verify=verify, timeout=5.0).status_code == 404:
                    gone = True
                    break
                time.sleep(0.5)
            assert gone
    except BaseException:
        e2e_failure_ctx["diag_snapshot"] = attach_failure_diagnostics(e2e_failure_ctx)
        raise
    finally:
        try:
            runner.stop_all_sessions()
        except Exception:
            pass
        try:
            caddy_proc.terminate()
            caddy_proc.wait(timeout=10)
        except Exception:
            try:
                caddy_proc.kill()
            except Exception:
                pass
        drain.start()
        destroy_session_network(docker_client, session_network)