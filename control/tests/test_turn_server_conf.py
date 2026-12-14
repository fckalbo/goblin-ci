from __future__ import annotations

from pathlib import Path

import pytest

from control.settings import Settings
from control.tests.conftest import BIND
from control.turn_server_conf import TurnConfigError, read_turn_secret, render_turnserver_conf_from_settings


def _settings(tmp_path: Path, **kw) -> Settings:
    base = {
        "goblin_bind_ip": BIND,
        "goblin_operator_token": "op-token-16-chars",
        "goblin_hop_token": "hop-token-16-chars",
        "goblin_appliance": True,
        "goblin_public_ip": BIND,
        "goblin_turn_secret": "turn-secret-pass-16chars",
        "goblin_turn_url": f"turn:{BIND}:3478",
        "goblin_session_subnet": "172.30.0.0/24",
        "goblin_session_ip_range": "172.30.0.128/25",
        "goblin_hop_subnet": "172.31.1.0/28",
        "goblin_hop_control_ip": "172.31.1.2",
        "goblin_control_sessions_ip": "172.30.0.3",
        "goblin_proxy_ip": "172.30.0.2",
        "goblin_internal_block_subnets": "10.0.0.0/8",
        "goblin_appliance_host_ips": "203.0.113.51",
        "goblin_owner_key": "a" * 32,
        "goblin_docker_gid": 1000,
        "goblin_state_dir": tmp_path,
    }
    base.update(kw)
    return Settings(**base)  # type: ignore[arg-type]


def test_render_includes_secret_ports_and_denials(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    text = render_turnserver_conf_from_settings(s)
    assert "static-auth-secret=turn-secret-pass-16chars" in text
    assert "listening-port=3478" in text
    assert "min-port=49160" in text
    assert "max-port=49200" in text
    assert f"external-ip={BIND}" in text
    assert "denied-peer-ip=127.0.0.0-127.255.255.255" in text
    assert "denied-peer-ip=172.31.1.0-172.31.1.15" in text
    assert "denied-peer-ip=203.0.113.51-203.0.113.51" in text
    assert "allowed-peer-ip=172.30.0.0-172.30.0.255" in text


def test_missing_secret_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = tmp_path / "missing.secret"
    monkeypatch.setenv("GOBLIN_TURN_SECRET_FILE", str(secret))
    s = _settings(tmp_path, goblin_turn_secret="", goblin_turn_url="")
    with pytest.raises(TurnConfigError, match="missing turn secret"):
        read_turn_secret(s)


def test_secret_from_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "turn.secret"
    f.write_text("file-secret-16chars\n", encoding="utf-8")
    monkeypatch.setenv("GOBLIN_TURN_SECRET_FILE", str(f))
    s = _settings(tmp_path, goblin_turn_secret="", goblin_turn_url="")
    assert read_turn_secret(s) == "file-secret-16chars"