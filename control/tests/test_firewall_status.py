from __future__ import annotations

from pathlib import Path

from control.firewall import expected_firewall_fingerprint, firewall_status_ok, write_firewall_status
from control.tests.conftest import BIND, _settings


def test_firewall_status_ok_when_hash_matches(tmp_path: Path) -> None:
    status = tmp_path / "firewall.status"
    s = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_bind_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
    )
    fp = expected_firewall_fingerprint(s)
    write_firewall_status(status, fp)
    s = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_bind_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_firewall_host_dir=tmp_path,
        goblin_firewall_status_max_age=3600,
    )
    assert firewall_status_ok(s) is True


def test_firewall_status_stale_or_wrong_hash(tmp_path: Path) -> None:
    status = tmp_path / "firewall.status"
    status.write_text("hash=deadbeef\nts=1\n", encoding="utf-8")
    s = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_bind_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_firewall_host_dir=tmp_path,
    )
    assert firewall_status_ok(s) is False