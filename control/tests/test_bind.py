from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from control.bind import BindError, validate_bind_ip
from control.settings import Settings

COMPOSE = Path(__file__).resolve().parents[2] / "deploy" / "docker-compose.example.yml"


def test_reject_wildcard() -> None:
    with pytest.raises(BindError):
        validate_bind_ip("0.0.0.0")
    with pytest.raises(BindError):
        validate_bind_ip("::")


def test_reject_amastan_lab_ips() -> None:
    with pytest.raises(BindError):
        validate_bind_ip("192.168.122.78")
    with pytest.raises(BindError):
        validate_bind_ip("192.168.122.79")


def test_accept_own_ip() -> None:
    assert validate_bind_ip("203.0.113.10") == "203.0.113.10"


def test_settings_reject_wildcard() -> None:
    with pytest.raises(ValidationError):
        Settings(goblin_bind_ip="0.0.0.0", goblin_operator_token="x" * 16)


def test_settings_default_pack_cap_and_tor_off() -> None:
    s = Settings(
        goblin_bind_ip="203.0.113.10",
        goblin_operator_token="x" * 16,
    )
    assert s.goblin_max_sessions == 10
    assert s.goblin_enable_tor is False
    assert s.goblin_hop_token == ""


def test_settings_clamps_max_sessions_to_100() -> None:
    s = Settings(
        goblin_bind_ip="203.0.113.10",
        goblin_operator_token="x" * 16,
        goblin_max_sessions=500,
    )
    assert s.goblin_max_sessions == 100


def test_listen_host_is_bind_ip_on_host() -> None:
    s = Settings(
        goblin_bind_ip="203.0.113.10",
        goblin_operator_token="x" * 16,
        goblin_in_container=False,
    )
    assert s.listen_host == "203.0.113.10"
    assert s.listen_host != "0.0.0.0"


def test_compose_publishes_on_bind_ip_not_wildcard() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    assert "${GOBLIN_BIND_IP}:8088:8088" in text
    assert ":8443" not in text
    assert "${GOBLIN_BIND_IP}:3478:3478/udp" in text
    assert "goblin-firefox-example" not in text
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- \"${GOBLIN_BIND_IP}:") or stripped.startswith("- '${GOBLIN_BIND_IP}:"):
            assert "0.0.0.0" not in stripped
            assert "192.168.122.78" not in stripped
            assert "192.168.122.79" not in stripped


def test_settings_reject_turn_on_amastan_or_wildcard() -> None:
    with pytest.raises(ValidationError):
        Settings(
            goblin_bind_ip="203.0.113.10",
            goblin_operator_token="x" * 16,
            goblin_turn_url="turn:0.0.0.0:3478",
            goblin_turn_secret="x" * 16,
        )
    with pytest.raises(ValidationError):
        Settings(
            goblin_bind_ip="203.0.113.10",
            goblin_operator_token="x" * 16,
            goblin_turn_url="turn:192.168.122.79:3478",
            goblin_turn_secret="x" * 16,
        )


def test_tls_and_turn_optional(tmp_path: Path) -> None:
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("cert")
    key.write_text("key")
    ca = tmp_path / "ca.crt"
    ca.write_text("ca")
    s = Settings(
        goblin_bind_ip="203.0.113.10",
        goblin_operator_token="x" * 16,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_tls_ca=ca,
        goblin_turn_url="turn:203.0.113.10:3478",
        goblin_turn_secret="secret-turn-pass-ok",
    )
    assert s.goblin_tls_ca == ca
    assert s.tls_enabled is True
    assert s.session_scheme == "https"
    assert s.connect_url_for("gbl_unit", http_port=9000) == "https://203.0.113.10:9000/"
    ice = s.ice_servers_json(session_id="gbl_unit", ttl_seconds=900)
    assert ice is not None
    assert "turn:203.0.113.10:3478" in ice
    assert "0.0.0.0" not in ice
    assert "gbl_unit" in ice
