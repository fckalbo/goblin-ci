from __future__ import annotations

import pytest

from control.bind import BindError, validate_appliance_public_ip, validate_bind_ip


def test_farm_still_rejects_amastan_ips() -> None:
    with pytest.raises(BindError):
        validate_bind_ip("192.168.122.79")
    with pytest.raises(BindError):
        validate_bind_ip("192.168.122.78")


def test_appliance_accepts_data_ip_rejects_mgmt() -> None:
    assert validate_appliance_public_ip("192.168.122.79", mgmt_ip="192.168.122.78") == "192.168.122.79"
    with pytest.raises(BindError):
        validate_appliance_public_ip("192.168.122.78", mgmt_ip="192.168.122.78")


def test_appliance_appliance_mode_bind_allows_data() -> None:
    assert validate_bind_ip("192.168.122.79", appliance=True, mgmt_ip="192.168.122.78") == "192.168.122.79"