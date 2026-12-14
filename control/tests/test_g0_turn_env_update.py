from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "g0_turn_env_update.py"


def test_turn_env_update_stdout_empty(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "GOBLIN_BIND_IP=203.0.113.10\nGOBLIN_OPERATOR_TOKEN=abcdefghijklmnop\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            "--env",
            str(env),
            "--host",
            "203.0.113.10",
            "--remote",
            str(tmp_path / "goblin"),
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == ""
    assert proc.stderr == ""
    text = env.read_text(encoding="utf-8")
    assert "GOBLIN_TURN_SECRET=" in text
    assert "GOBLIN_TURN_USER" not in text
    assert "GOBLIN_TURN_PASS" not in text