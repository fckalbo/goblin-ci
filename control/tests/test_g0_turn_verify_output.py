from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "g0_turn_verify.py"


def test_turn_verify_emits_lines_when_container_missing(tmp_path: Path) -> None:
    secret = tmp_path / "turn.secret"
    secret.write_text("turn-secret-pass-16chars", encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-u",
            str(SCRIPT),
            "--host",
            "127.0.0.1",
            "--secret-file",
            str(secret),
            "--container",
            "goblin-turn-definitely-missing",
            "--checks",
            "minted,wrong",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=30,
    )
    blob = (proc.stdout or "") + (proc.stderr or "")
    assert "TURN_VERIFY\tauth_accept_minted\t" in blob
    assert "TURN_VERIFY\tauth_reject_wrong\t" in blob