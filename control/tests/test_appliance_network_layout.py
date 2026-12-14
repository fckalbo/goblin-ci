from __future__ import annotations

import pytest

from control.appliance_network import validate_session_ip_layout


def test_fixed_ips_outside_dynamic_pool() -> None:
    validate_session_ip_layout(
        subnet="172.31.60.0/24",
        ip_range="172.31.60.128/25",
        proxy_ip="172.31.60.2",
        control_sessions_ip="172.31.60.3",
    )


def test_rejects_proxy_inside_pool() -> None:
    with pytest.raises(ValueError, match="outside dynamic pool"):
        validate_session_ip_layout(
            subnet="172.31.60.0/24",
            ip_range="172.31.60.128/25",
            proxy_ip="172.31.60.200",
            control_sessions_ip="172.31.60.3",
        )