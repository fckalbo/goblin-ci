from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from control.firewall import expected_firewall_fingerprint
from control.settings import load_settings

REPO = Path(__file__).resolve().parents[2]
WRITE_ENV = REPO / "scripts" / "appliance-sim-write-env.sh"
SIM_FW = REPO / "scripts" / "appliance-sim-host-firewall.sh"
FAKE_IPTABLES = REPO / "control/tests/support/fake_iptables.py"
FAKE_SUDO = REPO / "control/tests/support/fake_sudo.sh"

CHAIN_PREFIX = "GOBLIN-SIM"
SESSION_BRIDGE = "goblin-sess1"

COMPOSE_CONTROL_ENV = {
    "GOBLIN_IN_CONTAINER": "1",
    "GOBLIN_APPLIANCE": "1",
    "GOBLIN_RUNNER_SOCKET": "/run/goblin/runner.sock",
    "GOBLIN_CONTROL_SOCKET": "/run/goblin-proxy/control.sock",
    "GOBLIN_PROXY_ADMIN_SOCKET": "/run/goblin-proxy/caddy-admin.sock",
    "GOBLIN_FIREWALL_STATUS_PATH": "/run/goblin-fw/firewall.status",
}


def _env_from_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out[key] = val
    return out


def _fake_path(tmp_path: Path) -> dict[str, str]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    state = tmp_path / "fake-iptables.json"
    if state.is_file():
        state.unlink()
    ipt = fake_bin / "iptables"
    ipt.write_text(
        f"#!/bin/sh\nexec {sys.executable} {FAKE_IPTABLES} \"$@\"\n",
        encoding="utf-8",
    )
    ipt.chmod(0o755)
    sudo = fake_bin / "sudo"
    sudo.write_text(f"#!/bin/sh\nexec sh {FAKE_SUDO} \"$@\"\n", encoding="utf-8")
    sudo.chmod(0o755)
    return {
        "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
        "FAKE_IPTABLES_STATE": str(state),
    }


def _write_sim_env(tmp_path: Path) -> tuple[Path, Path]:
    sim_dir = tmp_path / "sim-workdir"
    sim_dir.mkdir()
    proc = subprocess.run(
        ["bash", str(WRITE_ENV), str(sim_dir)],
        cwd=REPO,
        env={**os.environ, "ROOT": str(REPO), "GOBLIN_HOME": str(REPO)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    sim_env = Path(proc.stdout.strip())
    assert sim_env.is_file()
    return sim_dir, sim_env


def _sim_fw_cmd(
    cmd: str,
    sim_env: Path,
    sim_dir: Path,
    path_extra: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Same entrypoint as appliance-sim; do not set GOBLIN_FIREWALL_HOST_DIR in path_extra."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "GOBLIN_FIREWALL_HOST_DIR"
    }
    env.update(path_extra)
    env["GOBLIN_HOME"] = str(REPO)
    env["PYTHON"] = sys.executable
    env["PYTHONPATH"] = str(REPO)
    return subprocess.run(
        [
            "bash",
            str(SIM_FW),
            cmd,
            str(sim_env),
            str(sim_dir),
            CHAIN_PREFIX,
            SESSION_BRIDGE,
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_load_settings_sim_env_without_tls_files_on_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, sim_env = _write_sim_env(tmp_path)
    file_env = _env_from_file(sim_env)
    for k, v in file_env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GOBLIN_ENV_FILE", str(sim_env))
    monkeypatch.setenv("GOBLIN_FIREWALL_HOST_DIR", str(tmp_path / "fw"))
    s = load_settings()
    assert s.goblin_proxy_enabled
    assert s.tls_configured
    assert not s.tls_enabled
    h = expected_firewall_fingerprint(s)
    assert len(h) == 64


def test_sim_env_host_and_container_firewall_commands(tmp_path: Path) -> None:
    sim_dir, sim_env = _write_sim_env(tmp_path)
    path_extra = _fake_path(tmp_path)
    fw_dir = sim_dir / "fw"
    fw_dir.mkdir(exist_ok=True)

    proc = _sim_fw_cmd("print", sim_env, sim_dir, path_extra)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip()

    proc = _sim_fw_cmd("install", sim_env, sim_dir, path_extra)
    assert proc.returncode == 0, proc.stderr
    assert (fw_dir / "firewall.status").is_file()

    proc = _sim_fw_cmd("verify", sim_env, sim_dir, path_extra)
    assert proc.returncode == 0, proc.stderr

    host_hash = ""
    host_expected = ""
    with_sim_env = {**os.environ, **path_extra, **_env_from_file(sim_env)}
    with_sim_env["GOBLIN_HOME"] = str(REPO)
    with_sim_env["GOBLIN_ENV_FILE"] = str(sim_env)
    with_sim_env["GOBLIN_FIREWALL_HOST_DIR"] = str(fw_dir)
    with_sim_env["PYTHONPATH"] = str(REPO)
    with_sim_env["PYTHON"] = sys.executable
    for flag in ("--print-expected", "--status-hash"):
        proc = subprocess.run(
            [sys.executable, "-m", "control.firewall", flag],
            cwd=REPO,
            env=with_sim_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{flag}: {proc.stderr}"
        if flag == "--status-hash":
            host_hash = proc.stdout.strip()
        if flag == "--print-expected":
            host_expected = proc.stdout.strip()

    proc = _sim_fw_cmd("remove", sim_env, sim_dir, path_extra)
    assert proc.returncode == 0, proc.stderr

    container_root = tmp_path / "container"
    for name in ("run/secrets/tls.crt", "run/secrets/tls.key"):
        p = container_root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("pem", encoding="utf-8")
    (container_root / "run/goblin-fw").mkdir(parents=True, exist_ok=True)
    file_env = _env_from_file(sim_env)
    container_env = {
        **file_env,
        **COMPOSE_CONTROL_ENV,
        "GOBLIN_ENV_FILE": str(sim_env),
        "GOBLIN_HOME": str(REPO),
        "GOBLIN_TLS_CERT": str(container_root / "run/secrets/tls.crt"),
        "GOBLIN_TLS_KEY": str(container_root / "run/secrets/tls.key"),
        "GOBLIN_TLS_CA": str(container_root / "run/secrets/tls.crt"),
        "GOBLIN_FIREWALL_HOST_DIR": str(container_root / "run/goblin-fw"),
        "GOBLIN_FIREWALL_STATUS_PATH": str(container_root / "run/goblin-fw/firewall.status"),
        "PYTHONPATH": str(REPO),
    }
    ctl_hash = ""
    ctl_expected = ""
    for flag in ("--print-expected", "--status-hash"):
        proc = subprocess.run(
            [sys.executable, "-m", "control.firewall", flag],
            cwd=REPO,
            env=container_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"container {flag}: {proc.stderr}"
        if flag == "--status-hash":
            ctl_hash = proc.stdout.strip()
        if flag == "--print-expected":
            ctl_expected = proc.stdout.strip()
    assert host_hash == ctl_hash
    assert host_expected == ctl_expected

    proc = subprocess.run(
        [sys.executable, "-c", "from control.settings import load_settings; load_settings()"],
        cwd=REPO,
        env=container_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert container_env["GOBLIN_IN_CONTAINER"] == "1"


def test_host_firewall_verify_requires_status_dir(tmp_path: Path) -> None:
    _, sim_env = _write_sim_env(tmp_path)
    path_extra = _fake_path(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-m", "control.firewall", "--verify"],
        cwd=REPO,
        env={
            **os.environ,
            **path_extra,
            **_env_from_file(sim_env),
            "GOBLIN_ENV_FILE": str(sim_env),
            "GOBLIN_APPLIANCE": "1",
            "PYTHONPATH": str(REPO),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "GOBLIN_FIREWALL_HOST_DIR" in proc.stderr + proc.stdout