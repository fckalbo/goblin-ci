"""Offline tests for host path readiness."""

from __future__ import annotations

from subprocess import CompletedProcess
from unittest.mock import patch

from tests.e2e_proxy.host_path import host_route_uses_dev, wait_host_path_ready


def test_host_route_uses_dev() -> None:
    def run(cmd: list[str]) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 0, "172.31.80.5 dev gbl-e2e-01 src 172.31.80.1 uid", "")

    assert host_route_uses_dev("172.31.80.5", "gbl-e2e-01", runner=run) is True
    assert host_route_uses_dev("172.31.80.5", "other", runner=run) is False


def test_wait_host_path_ready_succeeds_on_tcp() -> None:
    def run(cmd: list[str]) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 0, "172.31.80.5 dev gbl-e2e-01", "")

    with (
        patch("tests.e2e_proxy.host_path._carrier_up", return_value=True),
        patch("tests.e2e_proxy.host_path.tcp_connect_ok", return_value=(True, "connected")),
    ):
        wait_host_path_ready(
            "172.31.80.5",
            port=8080,
            bridge_dev="gbl-e2e-01",
            timeout=2.0,
            runner=run,
        )