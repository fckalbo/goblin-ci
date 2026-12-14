from __future__ import annotations

from control.hop_bind import appliance_hop_listen_host
from control.tests.conftest import BIND, _settings


def test_appliance_hop_listen_not_wildcard_or_sessions_ip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "control.hop_bind.assert_ip_on_local_interface",
        lambda ip: ip,
    )
    s = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_public_ip=BIND,
        goblin_owner_key="k" * 32,
        goblin_hop_control_ip=BIND,
        goblin_control_sessions_ip="172.30.0.3",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
    )
    host = appliance_hop_listen_host(s)
    assert host not in {"0.0.0.0", "::", ""}
    assert host != s.goblin_control_sessions_ip
    assert s.listen_host == host
    assert s.listen_host != "0.0.0.0"