"""Offline tests for connectivity capture layout."""

from __future__ import annotations

from subprocess import CompletedProcess
from unittest.mock import MagicMock

from tests.e2e_proxy.connectivity_capture import capture_connectivity_bundle


def _fake_runner(cmd: list[str]) -> CompletedProcess[str]:
    key = " ".join(cmd[:4])
    if "route get" in key:
        return CompletedProcess(cmd, 0, "172.31.80.5 dev gbl-e2e-ab src 172.31.80.1", "")
    if "bridge link" in key:
        return CompletedProcess(cmd, 0, "2: veth0@if3", "")
    if "neigh show" in key:
        return CompletedProcess(cmd, 0, "172.31.80.5 lladdr aa:bb:cc:dd:ee:ff REACHABLE", "")
    if "sysctl" in cmd[0]:
        return CompletedProcess(cmd, 0, "net.bridge.bridge-nf-call-iptables = 1", "")
    return CompletedProcess(cmd, 0, f"stub {key}", "")


def test_capture_bundle_includes_route_and_bridge() -> None:
    client = MagicMock()
    client.networks.get.return_value.attrs = {
        "Name": "goblin-e2e-test",
        "Driver": "bridge",
        "IPAM": {"Config": [{"Subnet": "172.31.80.0/28"}]},
        "Options": {"com.docker.network.bridge.name": "gbl-e2e-ab"},
    }
    box = client.containers.get.return_value
    box.reload = lambda: None
    box.logs.return_value = b"neko start\n"
    box.attrs = {
        "Id": "abc",
        "Name": "/goblin-gbl_x",
        "RestartCount": 0,
        "State": {"Status": "running", "ExitCode": 0, "OOMKilled": False},
        "NetworkSettings": {"Networks": {"goblin-e2e-test": {"IPAddress": "172.31.80.5"}}},
    }
    text = capture_connectivity_bundle(
        bridge_dev="gbl-e2e-ab",
        target_ip="172.31.80.5",
        network_name="goblin-e2e-test",
        container_id="abc123",
        docker_client=client,
        health_url=None,
        runner=_fake_runner,
    )
    assert "ip route get 172.31.80.5" in text
    assert "gbl-e2e-ab" in text
    assert "docker network goblin-e2e-test" in text
    assert "bridge link" in text
    assert "sysctl" in text