from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
WRITE_ENV = REPO / "scripts" / "appliance-sim-write-env.sh"


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key] = value
    return out


def _gen_sim_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    proc = subprocess.run(
        ["bash", str(WRITE_ENV), str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    sim_env = Path(proc.stdout.strip())
    secret = tmp_path / "secrets" / "turn.secret"
    out_dir = tmp_path / "turn-out"
    out_dir.mkdir()
    os.chmod(out_dir, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    os.chown(out_dir, os.getuid(), os.getgid())
    return sim_env, secret, out_dir


def test_turn_render_matches_sim_compose_command(tmp_path: Path) -> None:
    """Offline repro: sim.env + container-side paths like goblin-turn-render."""
    sim_env, secret, out_dir = _gen_sim_tree(tmp_path)
    env = _parse_env_file(sim_env)
    # In-container: env_file injects vars; host path GOBLIN_ENV_FILE is not readable in the image.
    env.pop("GOBLIN_ENV_FILE", None)
    env["GOBLIN_IN_CONTAINER"] = "1"
    env["GOBLIN_APPLIANCE"] = "1"
    env["GOBLIN_TURN_SECRET_FILE"] = str(secret)
    out_file = out_dir / "turnserver.conf"
    proc = subprocess.run(
        [sys.executable, "-m", "control.turn", "--render-conf", "--out", str(out_file)],
        cwd=str(REPO),
        env={**os.environ, **env, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    text = out_file.read_text(encoding="utf-8")
    assert "static-auth-secret=" in text
    assert "external-ip=" in text
    assert env["SWG_DATA_IP"] in text


def test_turn_render_requires_writable_out_dir(tmp_path: Path) -> None:
    sim_env, secret, _ = _gen_sim_tree(tmp_path)
    env = _parse_env_file(sim_env)
    env.pop("GOBLIN_ENV_FILE", None)
    env.update(
        {
            "GOBLIN_IN_CONTAINER": "1",
            "GOBLIN_APPLIANCE": "1",
            "GOBLIN_TURN_SECRET_FILE": str(secret),
        }
    )
    root_owned = tmp_path / "root-out"
    root_owned.mkdir()
    os.chmod(root_owned, stat.S_IRUSR | stat.S_IXUSR)
    out_file = root_owned / "turnserver.conf"
    if os.getuid() == 0:
        pytest.skip("cannot simulate non-writable dir as root")
    proc = subprocess.run(
        [sys.executable, "-m", "control.turn", "--render-conf", "--out", str(out_file)],
        cwd=str(REPO),
        env={**os.environ, **env, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "cannot write" in proc.stderr.lower()