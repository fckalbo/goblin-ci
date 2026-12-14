from __future__ import annotations

import pytest

from control.firewall import subnet_to_turn_peer_range
from control.network import validate_session_subnet


def test_session_subnet_default_ok() -> None:
    assert validate_session_subnet("172.30.0.0/24") == "172.30.0.0/24"


def test_subnet_to_turn_peer_range() -> None:
    assert subnet_to_turn_peer_range("172.30.0.0/24") == "172.30.0.0-172.30.0.255"


def test_session_subnet_rejects_amastan_overlap() -> None:
    with pytest.raises(ValueError, match="192.168.122"):
        validate_session_subnet("192.168.122.0/24")