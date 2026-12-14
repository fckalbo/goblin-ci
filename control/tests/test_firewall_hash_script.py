from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _env_from_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out[key] = val
    return out


def test_status_hash_with_unit_env_file(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / "appliance.env"
    env_file.write_text(
        "\n".join(
            [
                "GOBLIN_APPLIANCE=1",
                "GOBLIN_BIND_IP=203.0.113.50",
                "SWG_DATA_IP=203.0.113.50",
                "GOBLIN_PUBLIC_IP=203.0.113.50",
                "GOBLIN_OPERATOR_TOKEN=operator-token-16chars",
                "GOBLIN_OWNER_KEY=o" * 32,
                "GOBLIN_HOP_SUBNET=172.31.1.0/28",
                "GOBLIN_HOP_CONTROL_IP=172.31.1.2",
                "GOBLIN_CONTROL_SESSIONS_IP=172.30.0.3",
                "GOBLIN_PROXY_ENABLED=false",
                "GOBLIN_INTERNAL_BLOCK_SUBNETS=10.0.0.0/8",
                "GOBLIN_APPLIANCE_HOST_IPS=203.0.113.51",
                "GOBLIN_SESSION_SUBNET=172.30.0.0/24",
                "GOBLIN_SESSION_IP_RANGE=172.30.0.128/25",
                "GOBLIN_SESSION_BRIDGE=goblin-sess0",
                "GOBLIN_PROXY_IP=172.30.0.2",
                "GOBLIN_DOCKER_GID=1000",
                "GOBLIN_FIREWALL_CHAIN_PREFIX=GOBLIN-SESSIONS",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    file_env = _env_from_file(env_file)
    for key, val in file_env.items():
        monkeypatch.setenv(key, val)
    monkeypatch.setenv("GOBLIN_ENV_FILE", str(env_file))
    run_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(REPO),
        "GOBLIN_ENV_FILE": str(env_file),
        **file_env,
    }

    def hash_once() -> str:
        proc = subprocess.run(
            [sys.executable, "-m", "control.firewall", "--status-hash"],
            cwd=REPO,
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    from control.firewall import expected_firewall_fingerprint
    from control.settings import Settings

    expected = expected_firewall_fingerprint(Settings())
    assert hash_once() == expected
    assert hash_once() == expected