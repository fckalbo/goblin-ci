from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_set_host_secret_file_chmods_before_chown(tmp_path: Path) -> None:
    secret = tmp_path / "tls.crt"
    secret.write_text("cert", encoding="utf-8")
    sudo_log = tmp_path / "sudo.log"
    fake_sudo = tmp_path / "sudo"
    fake_sudo.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "' + str(sudo_log) + "\"\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_sudo.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}"}
    order_log = tmp_path / "order.log"
    subprocess.run(
        [
            "bash",
            "-c",
            f"source {REPO}/scripts/appliance-sim-secrets.sh; "
            f"chmod() {{ echo chmod >> {order_log}; command chmod \"$@\"; }}; "
            f"export -f chmod; "
            f"set_host_secret_file 644 10001 10001 {secret}",
        ],
        env=env,
        check=True,
    )
    mode = stat.S_IMODE(secret.stat().st_mode)
    assert mode == 0o644
    order = order_log.read_text(encoding="utf-8").strip().splitlines()
    sudo_log.read_text(encoding="utf-8")
    assert order == ["chmod"]
    assert "chown" in sudo_log.read_text(encoding="utf-8")