from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_print_exits_nonzero_when_compose_config_fails() -> None:
    fake_bin = tempfile.mkdtemp()
    docker = Path(fake_bin) / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = compose ] && [ "$2" = version ]; then exit 0; fi\n'
        "if [ \"$1\" = compose ]; then\n"
        '  for a in "$@"; do if [ "$a" = config ]; then exit 1; fi; done\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}:/bin:/usr/bin",
        "HOME": os.environ.get("HOME", "/tmp"),
        "USER": os.environ.get("USER", "test"),
    }
    proc = subprocess.run(
        ["bash", str(REPO / "scripts/appliance-sim.sh"), "--print"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1