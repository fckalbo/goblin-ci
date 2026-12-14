from __future__ import annotations

from control.settings import Settings
from control.tests.conftest import _settings


def test_connect_url_uses_public_port_4443(tmp_path) -> None:
    (tmp_path / "c.crt").write_text("c", encoding="utf-8")
    (tmp_path / "k.key").write_text("k", encoding="utf-8")
    s = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_proxy_enabled=True,
        goblin_public_port=4443,
        goblin_public_ip="192.168.122.80",
        goblin_bind_ip="192.168.122.80",
        goblin_hop_control_ip="172.31.1.2",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_owner_key="k" * 32,
        goblin_session_subnet="172.30.0.0/24",
        goblin_session_ip_range="172.30.0.128/25",
        goblin_proxy_ip="172.30.0.2",
        goblin_tls_cert=tmp_path / "c.crt",
        goblin_tls_key=tmp_path / "k.key",
    )
    url = s.connect_url_for("gbl_deadbeef00000001", ticket="tok")
    assert ":4443/" in url
    assert "192.168.122.80" in url