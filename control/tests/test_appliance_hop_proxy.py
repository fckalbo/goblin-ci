from __future__ import annotations

import pytest

from control.appliance_network import validate_hop_proxy_ip
from control.firewall import firewall_rules_for_settings, session_firewall_rules
from control.tests.conftest import _settings
from control.proxy import proxy_route_probe_url
from types import SimpleNamespace


def test_validate_hop_proxy_ip_in_subnet() -> None:
    assert validate_hop_proxy_ip(
        hop_subnet="172.31.61.0/24",
        hop_control_ip="172.31.61.10",
        hop_proxy_ip="172.31.61.11",
    ) == "172.31.61.11"


def test_validate_hop_proxy_ip_rejects_control_collision() -> None:
    with pytest.raises(ValueError, match="must differ"):
        validate_hop_proxy_ip(
            hop_subnet="172.31.61.0/24",
            hop_control_ip="172.31.61.10",
            hop_proxy_ip="172.31.61.10",
        )


def test_control_sessions_ip_may_reach_neko_8080() -> None:
    rules = session_firewall_rules(
        "172.31.60.0/24",
        "goblin-sess1",
        "192.168.122.80",
        turn_enabled=False,
        proxy_ip="172.31.60.2",
        control_sessions_ip="172.31.60.3",
    )
    accept = [
        "-A",
        "GOBLIN-SESSIONS-FWD",
        "-i",
        "goblin-sess1",
        "-s",
        "172.31.60.3",
        "-d",
        "172.31.60.0/24",
        "-p",
        "tcp",
        "--dport",
        "8080",
        "-j",
        "ACCEPT",
    ]
    assert accept in rules


def test_sessions_still_blocked_to_control_ip() -> None:
    rules = session_firewall_rules(
        "172.31.60.0/24",
        "goblin-sess1",
        "192.168.122.80",
        turn_enabled=False,
        proxy_ip="172.31.60.2",
        control_sessions_ip="172.31.60.3",
        block_host_ips=("172.31.60.3",),
    )
    drop_ctrl = [
        "-A",
        "GOBLIN-SESSIONS-FWD",
        "-i",
        "goblin-sess1",
        "-s",
        "172.31.60.0/24",
        "-d",
        "172.31.60.3",
        "-j",
        "DROP",
    ]
    assert drop_ctrl in rules


def test_firewall_still_drops_sessions_new_to_sessions_proxy_ip() -> None:
    rules = session_firewall_rules(
        "172.31.60.0/24",
        "goblin-sess1",
        "192.168.122.80",
        turn_enabled=False,
        proxy_ip="172.31.60.2",
    )
    drop_new = [
        r
        for r in rules
        if r[-1] == "DROP"
        and "-d" in r
        and "172.31.60.2" in r
        and "NEW" in r
    ]
    assert drop_new, "sessions must not open NEW connections to goblin-proxy on sessions network"


def test_firewall_rules_for_settings_includes_control_neko_accept(tmp_path) -> None:
    cert = tmp_path / "c.crt"
    key = tmp_path / "c.key"
    cert.write_text("c")
    key.write_text("k")
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_proxy_enabled=True,
        goblin_tls_cert=cert,
        goblin_tls_key=key,
        goblin_session_subnet="172.31.60.0/24",
        goblin_session_ip_range="172.31.60.128/25",
        goblin_proxy_ip="172.31.60.2",
        goblin_control_sessions_ip="172.31.60.3",
        goblin_hop_control_ip="172.31.61.10",
        goblin_hop_proxy_ip="172.31.61.11",
        goblin_hop_subnet="172.31.61.0/24",
    )
    rules = firewall_rules_for_settings(settings)
    accept = [
        "-A",
        f"{settings.goblin_firewall_chain_prefix}-FWD",
        "-i",
        settings.goblin_session_bridge,
        "-s",
        "172.31.60.3",
        "-d",
        "172.31.60.0/24",
        "-p",
        "tcp",
        "--dport",
        "8080",
        "-j",
        "ACCEPT",
    ]
    assert accept in rules


def test_appliance_probe_prefers_hop_proxy_ip() -> None:
    settings = SimpleNamespace(
        goblin_appliance=True,
        goblin_proxy_enabled=True,
        goblin_hop_proxy_ip="172.31.61.11",
        goblin_proxy_ip="172.31.60.2",
        public_https_port=4443,
        connect_url_for=lambda sid, **_kw: f"https://example/s/{sid}/",
    )
    url = proxy_route_probe_url(settings, "gbl_abc")
    assert url == "https://172.31.61.11:4443/s/gbl_abc/"