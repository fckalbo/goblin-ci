from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from control.firewall import firewall_rules_for_settings
from control.settings import Settings
from control.tests.conftest import BIND, _settings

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


def _appliance_env_file(tmp_path: Path) -> Path:
    cert, key = tmp_path / "tls.crt", tmp_path / "tls.key"
    cert.write_text("x", encoding="utf-8")
    key.write_text("y", encoding="utf-8")
    p = tmp_path / "appliance.env"
    p.write_text(
        "\n".join(
            [
                "GOBLIN_APPLIANCE=1",
                f"GOBLIN_BIND_IP={BIND}",
                f"SWG_DATA_IP={BIND}",
                f"GOBLIN_PUBLIC_IP={BIND}",
                "GOBLIN_OPERATOR_TOKEN=operator-token-16chars",
                "GOBLIN_OWNER_KEY=" + "o" * 32,
                "GOBLIN_HOP_CONTROL_IP=172.31.61.10",
                "GOBLIN_HOP_PROXY_IP=172.31.61.11",
                "GOBLIN_HOP_SUBNET=172.31.61.0/24",
                "GOBLIN_CONTROL_SESSIONS_IP=172.31.60.3",
                "GOBLIN_SESSION_SUBNET=172.31.60.0/24",
                "GOBLIN_SESSION_IP_RANGE=172.31.60.128/25",
                "GOBLIN_SESSION_BRIDGE=goblin-sess1",
                "GOBLIN_PROXY_IP=172.31.60.2",
                "GOBLIN_PROXY_ENABLED=true",
                "GOBLIN_FIREWALL_CHAIN_PREFIX=GOBLIN-SIM",
                "GOBLIN_TURN_URL=turn:203.0.113.50:3479",
                "GOBLIN_TURN_SECRET=turn-secret-pass-16chars",
                "GOBLIN_TURN_PORT=3479",
                "GOBLIN_TURN_RELAY_PORT_MIN=49300",
                "GOBLIN_TURN_RELAY_PORT_MAX=49320",
                "GOBLIN_INTERNAL_BLOCK_SUBNETS=10.0.0.0/8,172.16.0.0/12,192.168.122.0/24",
                "GOBLIN_APPLIANCE_HOST_IPS=203.0.113.51",
                "GOBLIN_DOCKER_GID=1000",
                f"GOBLIN_TLS_CERT={cert}",
                f"GOBLIN_TLS_KEY={key}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return p


def test_shell_print_matches_load_settings(tmp_path: Path) -> None:
    env_file = _appliance_env_file(tmp_path)
    proc = subprocess.run(
        ["bash", str(REPO / "deploy/appliance/goblin-appliance-firewall.sh"), "--print"],
        cwd=REPO,
        env={
            "GOBLIN_HOME": str(REPO),
            "GOBLIN_ENV_FILE": str(env_file),
            "GOBLIN_FIREWALL_HOST_DIR": str(tmp_path / "fw"),
            "PYTHONPATH": str(REPO),
            "PYTHON": sys.executable,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    shell_lines = proc.stdout.strip().splitlines()
    file_env = _env_from_file(env_file)
    py_proc = subprocess.run(
        [sys.executable, "-m", "control.firewall", "--print"],
        cwd=REPO,
        env={
            "GOBLIN_ENV_FILE": str(env_file),
            "PYTHONPATH": str(REPO),
            **file_env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert py_proc.returncode == 0, py_proc.stderr
    expected = py_proc.stdout.strip().splitlines()
    assert shell_lines == expected
    joined = "\n".join(expected)
    assert "172.31.60.3" in joined
    assert "172.31.61.0/24" in joined
    assert "49300:49320" in joined or "49300" in joined


def test_appliance_status_path_mount_contract() -> None:
    text = (REPO / "deploy/appliance/goblin.compose.yml").read_text(encoding="utf-8")
    assert "GOBLIN_FIREWALL_STATUS_PATH: /run/goblin-fw/firewall.status" in text
    assert "/run/goblin-fw:ro" in text


def test_internal_block_deduped_against_defaults(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        goblin_appliance=True,
        goblin_internal_block_subnets="10.0.0.0/8,172.16.0.0/12",
        goblin_hop_control_ip="172.31.61.10",
        goblin_control_sessions_ip="172.31.60.3",
        goblin_hop_subnet="172.31.61.0/24",
        goblin_session_subnet="172.31.60.0/24",
        goblin_session_ip_range="172.31.60.128/25",
        goblin_proxy_ip="172.31.60.2",
        goblin_owner_key="o" * 32,
        goblin_tls_cert=tmp_path / "c.crt",
        goblin_tls_key=tmp_path / "c.key",
    )
    (tmp_path / "c.crt").write_text("c", encoding="utf-8")
    (tmp_path / "c.key").write_text("k", encoding="utf-8")
    rules = firewall_rules_for_settings(settings)
    lines = [" ".join(r) for r in rules]
    assert sum("10.0.0.0/8" in ln for ln in lines) == 1
    assert sum("172.16.0.0/12" in ln for ln in lines) == 1