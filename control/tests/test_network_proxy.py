from __future__ import annotations

import pytest

from control.network import (
    default_bridge_gateway,
    proxy_inside_alloc,
    session_alloc_network,
    session_container_ip_range,
    validate_proxy_and_gateway_not_in_alloc,
    validate_proxy_ip,
)


def test_proxy_ip_must_be_in_subnet() -> None:
    validate_proxy_ip("172.30.0.0/24", "172.30.0.2")
    with pytest.raises(ValueError):
        validate_proxy_ip("172.30.0.0/24", "172.30.1.2")


@pytest.mark.parametrize(
    ("subnet", "proxy", "expected"),
    [
        ("172.30.0.0/24", "172.30.0.2", "172.30.0.128/25"),
        ("172.30.0.0/25", "172.30.0.2", "172.30.0.64/26"),
        ("172.30.0.0/26", "172.30.0.2", "172.30.0.32/27"),
    ],
)
def test_session_ip_range_upper_half_aligned(subnet: str, proxy: str, expected: str) -> None:
    assert str(session_alloc_network(subnet)) == expected
    assert session_container_ip_range(subnet, proxy) == expected


def test_proxy_inside_range_rejected() -> None:
    with pytest.raises(ValueError):
        validate_proxy_and_gateway_not_in_alloc("172.30.0.0/26", "172.30.0.34")
    assert proxy_inside_alloc("172.30.0.0/26", "172.30.0.34")


def test_gateway_must_not_fall_in_alloc() -> None:
    gw = default_bridge_gateway("172.30.0.0/24")
    assert str(gw) == "172.30.0.1"
    validate_proxy_and_gateway_not_in_alloc("172.30.0.0/24", "172.30.0.2")