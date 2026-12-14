from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from control.settings import Settings

REPO = Path(__file__).resolve().parents[2]


def test_load_settings_reads_goblin_env_file(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / "appliance.env"
    env_file.write_text(
        "\n".join(
            [
                "GOBLIN_BIND_IP=203.0.113.99",
                "GOBLIN_OPERATOR_TOKEN=operator-token-16chars",
                "GOBLIN_OWNER_KEY=" + "k" * 32,
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("GOBLIN_BIND_IP", raising=False)
    monkeypatch.setenv("GOBLIN_ENV_FILE", str(env_file))
    s = Settings()
    assert s.goblin_bind_ip == "203.0.113.99"
    monkeypatch.setenv("GOBLIN_BIND_IP", "203.0.113.50")
    s2 = Settings()
    assert s2.goblin_bind_ip == "203.0.113.50"


def test_status_hash_subprocess_uses_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / "appliance.env"
    env_file.write_text(
        "\n".join(
            [
                "GOBLIN_APPLIANCE=1",
                "GOBLIN_BIND_IP=203.0.113.50",
                "GOBLIN_OPERATOR_TOKEN=operator-token-16chars",
                "GOBLIN_OWNER_KEY=" + "o" * 32,
                "GOBLIN_HOP_CONTROL_IP=172.31.1.2",
                "GOBLIN_CONTROL_SESSIONS_IP=172.30.0.3",
                "GOBLIN_PROXY_ENABLED=false",
                "GOBLIN_DOCKER_GID=1000",
                "GOBLIN_SESSION_IP_RANGE=172.30.0.128/25",
                "GOBLIN_FIREWALL_CHAIN_PREFIX=GOBLIN-SESSIONS",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(REPO), "GOBLIN_ENV_FILE": str(env_file)}
    for line in env_file.read_text().splitlines():
        if "=" in line:
            k, v = line.strip().split("=", 1)
            env[k] = v
    proc = subprocess.run(
        [sys.executable, "-m", "control.firewall", "--status-hash"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr