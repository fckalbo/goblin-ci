from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
APPLIANCE_SH = REPO / "deploy" / "appliance"


_SKIP_SHELL = frozenset({"turn-entrypoint.sh"})


def _shell_scripts() -> list[Path]:
    return sorted(p for p in APPLIANCE_SH.glob("*.sh") if p.name not in _SKIP_SHELL)


@pytest.mark.parametrize("path", _shell_scripts(), ids=lambda p: p.name)
def test_appliance_sh_passes_sh_n(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0] if text else ""
    assume_sh = first.startswith("#!/bin/sh") or first.startswith("#!/bin/dash")
    if not assume_sh:
        pytest.skip("bash-only script")
    proc = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("path", _shell_scripts(), ids=lambda p: p.name)
def test_appliance_sh_checkbashisms_when_available(path: Path) -> None:
    if shutil.which("checkbashisms") is None:
        pytest.skip("checkbashisms not installed")
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0] if text else ""
    if not first.startswith("#!/bin/sh"):
        pytest.skip("not a /bin/sh script")
    proc = subprocess.run(["checkbashisms", "-s", "sh", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout