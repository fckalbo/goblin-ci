from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from control.firewall import session_firewall_rules
from control.tests.conftest import BIND

REPO = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).parent / "data" / "farm_firewall_rules_golden.txt"


def test_farm_defaults_rules_byte_stable() -> None:
    rules = session_firewall_rules("172.30.0.0/24", "goblin-sess0", BIND, turn_enabled=False)
    text = "\n".join(" ".join(r) for r in rules)
    golden = GOLDEN.read_text(encoding="utf-8").strip()
    assert text == golden


def test_sim_prefix_never_names_farm_chains() -> None:
    rules = session_firewall_rules(
        "172.31.60.0/24",
        "goblin-sess1",
        BIND,
        turn_enabled=False,
        chain_prefix="GOBLIN-SIM",
    )
    text = "\n".join(" ".join(r) for r in rules)
    assert "GOBLIN-SESSIONS" not in text
    assert "goblin-sess0" not in text
    assert "GOBLIN-SIM-FWD" in text
    assert "goblin-sess1" in text


def test_cli_print_matches_farm_golden() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "control.firewall",
            "--print",
            "--subnet",
            "172.30.0.0/24",
            "--bridge",
            "goblin-sess0",
            "--bind-ip",
            BIND,
        ],
        cwd=REPO,
        env={**dict(__import__("os").environ), "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == GOLDEN.read_text(encoding="utf-8").strip()


def test_g0_remove_print_sim_prefix_does_not_mention_farm_chains(tmp_path: Path) -> None:
    script = REPO / "scripts" / "g0-session-firewall.sh"
    cert = tmp_path / "tls.crt"
    key = tmp_path / "tls.key"
    cert.write_text("c", encoding="utf-8")
    key.write_text("k", encoding="utf-8")
    proc = subprocess.run(
        ["bash", str(script), "--print"],
        cwd=REPO,
        env={
            "GOBLIN_BIND_IP": BIND,
            "GOBLIN_SESSION_SUBNET": "172.31.60.0/24",
            "GOBLIN_SESSION_BRIDGE": "goblin-sess1",
            "GOBLIN_FIREWALL_CHAIN_PREFIX": "GOBLIN-SIM",
            "GOBLIN_APPLIANCE": "1",
            "GOBLIN_OWNER_KEY": "k" * 32,
            "GOBLIN_OPERATOR_TOKEN": "operator-token-16chars",
            "GOBLIN_HOP_CONTROL_IP": "172.31.61.10",
            "GOBLIN_HOP_PROXY_IP": "172.31.61.11",
            "GOBLIN_CONTROL_SESSIONS_IP": "172.31.60.3",
            "GOBLIN_HOP_SUBNET": "172.31.61.0/24",
            "GOBLIN_PROXY_IP": "172.31.60.2",
            "GOBLIN_PROXY_ENABLED": "true",
            "GOBLIN_SESSION_IP_RANGE": "172.31.60.128/25",
            "GOBLIN_DOCKER_GID": "1000",
            "PYTHONPATH": str(REPO),
            "PYTHON": sys.executable,
            "GOBLIN_TLS_CERT": str(cert),
            "GOBLIN_TLS_KEY": str(key),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    out = proc.stdout
    assert "GOBLIN-SESSIONS-FWD" not in out
    assert "GOBLIN-SESSIONS-IN" not in out
    assert "GOBLIN-SIM-FWD" in out