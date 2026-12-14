from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_ACL = _REPO / "scripts" / "g0_coturn_conf_acl.sh"


def test_coturn_conf_acl_uses_sudo_n_chgrp(tmp_path: Path) -> None:
    stub_bin = tmp_path / "bin"
    stub_bin.mkdir()
    log = tmp_path / "sudo.log"
    conf = tmp_path / "turnserver.conf"
    conf.write_text("static-auth-secret=test\n", encoding="utf-8")

    sudo_sh = stub_bin / "sudo"
    sudo_sh.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> '{log}'
if [[ "$1" != "-n" || "$2" != "chgrp" ]]; then
  echo "unexpected sudo invocation: $*" >&2
  exit 1
fi
exit 0
""",
        encoding="utf-8",
    )
    sudo_sh.chmod(stat.S_IRWXU)

    env = os.environ.copy()
    env["PATH"] = f"{stub_bin}:{env.get('PATH', '')}"
    env["COTURN_CONFIG_GID"] = "65534"

    proc = subprocess.run(
        ["bash", str(_ACL), str(conf)],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    assert log.read_text(encoding="utf-8").strip() == f"-n chgrp 65534 {conf}"
    assert (conf.stat().st_mode & 0o777) == 0o640