from __future__ import annotations

import json
from pathlib import Path

from control.bind import BindError
from control.docker_runner import build_spec, spec_is_safe
from control.tests.conftest import BIND

Firefox = {
    "id": "firefox",
    "repo": "ghcr.io/m1k1o/neko/firefox",
    "ref": "ghcr.io/m1k1o/neko/firefox:latest",
    "digest": "sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3",
    "shm_size": "2gb",
    "off_path": False,
}


def test_session_spec_has_no_docker_sock_and_not_privileged() -> None:
    spec = build_spec(
        session_id="gbl_abc",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="secret-session-pass",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        target_url="https://example.com",
    )
    assert spec.privileged is False
    assert spec_is_safe(spec) == []
    assert "NEKO_WEBSITE" not in spec.environment
    assert spec.mem_soft_mib == (1536 * 9) // 10
    assert "ALL" in spec.cap_drop
    assert "CHOWN" in spec.cap_add
    assert "SYS_ADMIN" not in spec.cap_add
    assert spec.environment["NEKO_CAPTURE_MICROPHONE_ENABLED"] == "false"
    assert spec.environment["NEKO_PLUGINS_ENABLED"] == "false"
    assert spec.environment["NEKO_MEMBER_PROVIDER"] == "object"
    assert "NEKO_MEMBER_MULTIUSER" not in "".join(spec.environment)
    users = json.loads(spec.environment["NEKO_MEMBER_OBJECT_USERS"])
    assert users[0]["profile"]["can_access_clipboard"] is False
    assert "@sha256:" in spec.image_ref
    assert "/var/run/docker.sock" not in str(spec)
    mapped_ips = {m[0] for m in spec.ports.values()}
    assert mapped_ips == {BIND}
    assert "0.0.0.0" not in mapped_ips
    assert "NEKO_WEBRTC_ICESERVERS" not in spec.environment
    assert "NEKO_ICELITE" not in spec.environment


def test_spec_rejects_multiuser_env() -> None:
    spec = build_spec(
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
    )
    spec.environment["NEKO_MEMBER_PROVIDER"] = "multiuser"
    assert "multiuser_provider" in spec_is_safe(spec)


def test_spec_rejects_unpinned_when_required() -> None:
    spec = build_spec(
        session_id="gbl_x",
        image={**Firefox, "digest": None},
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="x",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        require_digest=True,
    )
    assert "unpinned_image" in spec_is_safe(spec)


def test_spec_proxy_required_rejects_non_proxy_spec() -> None:
    spec = build_spec(
        session_id="gbl_x",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="x",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        behind_proxy=False,
        proxy_required=True,
    )
    assert "proxy_required" in spec_is_safe(spec)


def test_spec_behind_proxy_no_tls_or_tcp() -> None:
    spec = build_spec(
        session_id="gbl_proxy",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="secret-session-pass",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        behind_proxy=True,
    )
    assert spec_is_safe(spec) == []
    assert spec.environment["NEKO_SERVER_PROXY"] == "true"
    assert spec.environment["NEKO_SERVER_PATH_PREFIX"] == "/s/gbl_proxy/"
    assert spec.environment["NEKO_SESSION_COOKIE_ENABLED"] == "true"
    assert spec.environment["NEKO_LEGACY"] == "false"
    assert all(not str(k).endswith("/tcp") for k in spec.ports)


def test_spec_tls_and_turn_without_docker_sock(tmp_path: Path) -> None:
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    ice = '[{"urls":["turn:203.0.113.10:3478"],"username":"goblin","credential":"x"}]'
    spec = build_spec(
        session_id="gbl_tls",
        image=Firefox,
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="secret-session-pass",
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        tls_cert=cert,
        tls_key=key,
        ice_servers_json=ice,
    )
    assert "tls_key_mount" in spec_is_safe(spec)
    assert "/var/run/docker.sock" not in str(spec.binds)
    assert spec.environment["NEKO_WEBRTC_ICESERVERS"] == ice
    assert spec.environment["NEKO_WEBRTC_ICESERVERSFRONTEND"] == ice
    assert any(str(cert) in b and ":ro" in b for b in spec.binds)


def test_spec_rejects_bridge_network() -> None:
    spec = build_spec(
        session_id="gbl_br",
        image={"id": "firefox", "ref": "ghcr.io/m1k1o/neko/firefox:latest"},
        bind_ip=BIND,
        http_port=9000,
        udp_port=52000,
        session_password="x",
        network="bridge",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
    )
    assert "network" in spec_is_safe(spec)


def test_spec_rejects_amastan_bind() -> None:
    try:
        build_spec(
            session_id="gbl_x",
            image=Firefox,
            bind_ip="192.168.122.79",
            http_port=9000,
            udp_port=52000,
            session_password="x",
            network="goblin-sessions",
            mem_limit_mib=1536,
            cpus=1.5,
            pids_limit=1024,
        )
        raise AssertionError("expected BindError")
    except BindError:
        pass