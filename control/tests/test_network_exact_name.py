from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from control.network import network_get_exact, networks_list_exact, probe_session_network


class _FakeNets:
    def __init__(self, items: list[SimpleNamespace]) -> None:
        self._items = items
        self.list_calls: list[list[str]] = []

    def list(self, *, names: list[str] | None = None, **_kw: object) -> list[SimpleNamespace]:
        self.list_calls.append(list(names or []))
        return list(self._items)

    def get(self, name: str) -> SimpleNamespace:
        for item in self._items:
            if item.name == name:
                return item
        raise Exception("not found")


def _net(name: str, subnet: str = "172.30.0.0/24") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        attrs={
            "IPAM": {
                "Config": [
                    {
                        "Subnet": subnet,
                        "IPRange": "172.30.0.128/25",
                    }
                ]
            }
        },
    )


def test_networks_list_exact_filters_substring_collisions() -> None:
    client = SimpleNamespace(
        networks=_FakeNets(
            [
                _net("goblin-sim-goblin-sessions"),
                _net("goblin-sessions"),
                _net("x-goblin-sessions-y"),
            ]
        )
    )
    exact = networks_list_exact(client, "goblin-sessions")
    assert len(exact) == 1
    assert exact[0].name == "goblin-sessions"


def test_network_get_exact_ignores_sim_network_for_farm_probe() -> None:
    client = SimpleNamespace(
        networks=_FakeNets(
            [
                _net("goblin-sim-goblin-sessions", subnet="172.31.60.0/24"),
            ]
        )
    )
    assert network_get_exact(client, "goblin-sessions") is None
    status = probe_session_network(
        client,
        "goblin-sessions",
        "172.30.0.0/24",
        proxy_ip="172.30.0.2",
        proxy_enabled=True,
    )
    assert status.ok is True


def test_network_get_exact_returns_farm_network() -> None:
    client = SimpleNamespace(
        networks=_FakeNets(
            [
                _net("goblin-sim-goblin-sessions"),
                _net("goblin-sessions"),
            ]
        )
    )
    net = network_get_exact(client, "goblin-sessions")
    assert net is not None
    assert net.name == "goblin-sessions"