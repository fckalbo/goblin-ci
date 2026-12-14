from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from control.firewall import firewall_rules_for_settings, session_firewall_rules
from control.settings import Settings
from control.tests.conftest import BIND, _settings

_REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("turn", "proxy"),
    [
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ],
)
def test_cli_output_matches_settings_generator(tmp_path, turn: bool, proxy: bool) -> None:
    overrides: dict[str, object] = {
        "goblin_session_subnet": "172.30.0.0/24",
        "goblin_session_bridge": "goblin-sess0",
    }
    if turn:
        overrides["goblin_turn_url"] = f"turn:{BIND}:3478"
        overrides["goblin_turn_secret"] = "turn-secret-pass-16chars"
    if proxy:
        overrides["goblin_proxy_enabled"] = True
        overrides["goblin_proxy_ip"] = "172.30.0.2"
        cert, key = tmp_path / "c.crt", tmp_path / "c.key"
        cert.write_text("c")
        key.write_text("k")
        overrides["goblin_tls_cert"] = cert
        overrides["goblin_tls_key"] = key
        overrides["goblin_proxy_routes_dir"] = tmp_path / "routes"
    settings = _settings(tmp_path, **overrides)
    expected = firewall_rules_for_settings(settings)
    args = [
        sys.executable,
        "-m",
        "control.firewall",
        "--subnet",
        settings.goblin_session_subnet,
        "--bridge",
        settings.goblin_session_bridge,
        "--bind-ip",
        settings.goblin_bind_ip,
    ]
    if turn:
        args.append("--turn")
    if proxy:
        args.extend(["--proxy-ip", settings.goblin_proxy_ip])
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        cwd=_REPO,
        env={**dict(__import__("os").environ), "PYTHONPATH": str(_REPO)},
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    expected_lines = [" ".join(rule) for rule in expected]
    assert cli_lines == expected_lines


def test_sessions_cannot_initiate_to_proxy_rule_present() -> None:
    rules = session_firewall_rules(
        "172.30.0.0/24",
        "goblin-sess0",
        BIND,
        turn_enabled=False,
        proxy_ip="172.30.0.2",
    )
    drop_new = [
        "-A",
        "GOBLIN-SESSIONS-FWD",
        "-i",
        "goblin-sess0",
        "-s",
        "172.30.0.0/24",
        "-d",
        "172.30.0.2",
        "-m",
        "conntrack",
        "--ctstate",
        "NEW",
        "-j",
        "DROP",
    ]
    assert drop_new in rules