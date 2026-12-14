from __future__ import annotations

import os
import site
import subprocess
import sys
from pathlib import Path

from control.firewall import expected_firewall_fingerprint
from control.settings import Settings

REPO = Path(__file__).resolve().parents[2]


def test_verify_refuses_inside_control_container() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "control.firewall", "--verify"],
        cwd=REPO,
        env={**os.environ, "GOBLIN_IN_CONTAINER": "1", "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "host only" in (proc.stderr + proc.stdout).lower()


def test_status_hash_cli_matches_settings(tmp_path, monkeypatch) -> None:
    env = {
        "GOBLIN_APPLIANCE": "1",
        "GOBLIN_BIND_IP": "203.0.113.50",
        "GOBLIN_PUBLIC_IP": "203.0.113.50",
        "GOBLIN_OPERATOR_TOKEN": "operator-token-16chars",
        "GOBLIN_OWNER_KEY": "o" * 32,
        "GOBLIN_HOP_CONTROL_IP": "172.31.1.2",
        "GOBLIN_CONTROL_SESSIONS_IP": "172.30.0.3",
        "GOBLIN_INTERNAL_BLOCK_SUBNETS": "10.0.0.0/8",
        "GOBLIN_APPLIANCE_HOST_IPS": "203.0.113.51",
        "GOBLIN_HOP_SUBNET": "172.31.1.0/28",
        "GOBLIN_PROXY_ENABLED": "false",
        "GOBLIN_DOCKER_GID": "1000",
        "GOBLIN_SESSION_IP_RANGE": "172.30.0.128/25",
        "GOBLIN_SESSION_SUBNET": "172.30.0.0/24",
        "GOBLIN_PROXY_IP": "172.30.0.2",
    }
    s = Settings(
        goblin_bind_ip="203.0.113.50",
        goblin_public_ip="203.0.113.50",
        goblin_operator_token="operator-token-16chars",
        goblin_owner_key="o" * 32,
        goblin_hop_control_ip="172.31.1.2",
        goblin_control_sessions_ip="172.30.0.3",
        goblin_internal_block_subnets="10.0.0.0/8",
        goblin_appliance_host_ips="203.0.113.51",
        goblin_hop_subnet="172.31.1.0/28",
        goblin_proxy_enabled=False,
        goblin_appliance=True,
        goblin_docker_gid=1000,
        goblin_session_subnet="172.30.0.0/24",
        goblin_session_ip_range="172.30.0.128/25",
        goblin_proxy_ip="172.30.0.2",
    )
    expected = expected_firewall_fingerprint(s)
    user_site = site.getusersitepackages()
    py_path = str(REPO)
    if user_site:
        py_path = os.pathsep.join([py_path, user_site])
    isolated_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": py_path,
        **env,
    }
    proc = subprocess.run(
        [sys.executable, "-m", "control.firewall", "--status-hash"],
        cwd=tmp_path,
        env=isolated_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == expected