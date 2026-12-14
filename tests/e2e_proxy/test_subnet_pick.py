"""Subnet selection for e2e session networks (offline)."""

from __future__ import annotations

import ipaddress

from tests.e2e_proxy.subnet_pick import (
    _overlaps_any,
    default_proxy_ip_for_subnet,
    iter_e2e_subnet_candidates,
    pick_free_session_subnet,
)


def test_default_proxy_ip_is_second_host() -> None:
    subnet = "172.31.80.0/28"
    assert default_proxy_ip_for_subnet(subnet) == "172.31.80.2"


def test_pick_skips_reserved_and_existing() -> None:
    occupied = [ipaddress.ip_network("172.31.62.0/28")]
    for candidate in iter_e2e_subnet_candidates():
        if candidate == ipaddress.ip_network("172.31.62.0/28"):
            assert _overlaps_any(candidate, occupied)
            break
    chosen = pick_free_session_subnet(client=None)
    net = ipaddress.ip_network(chosen)
    assert net.prefixlen == 28
    assert not net.overlaps(ipaddress.ip_network("172.30.0.0/24"))
    assert not net.overlaps(ipaddress.ip_network("172.31.60.0/24"))


class _FakeNet:
    def __init__(self, subnet: str) -> None:
        self.attrs = {"IPAM": {"Config": [{"Subnet": subnet}]}}


class _FakeClient:
    def __init__(self, subnets: list[str]) -> None:
        self.networks = _FakeNetworks(subnets)


class _FakeNetworks:
    def __init__(self, subnets: list[str]) -> None:
        self._subnets = subnets

    def list(self) -> list[_FakeNet]:
        return [_FakeNet(s) for s in self._subnets]


def test_pick_avoids_docker_subnets() -> None:
    client = _FakeClient(["172.31.62.0/28", "172.31.62.16/28"])
    picked = pick_free_session_subnet(client)
    assert picked == "172.31.62.32/28"