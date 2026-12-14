from __future__ import annotations

import subprocess
from pathlib import Path

from control.proxy import ProxySyncResult, build_caddy_reload_argv


def caddy_validate(caddy_bin: Path, caddyfile: Path) -> ProxySyncResult:
    proc = subprocess.run(
        [str(caddy_bin), "validate", "--config", str(caddyfile)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    err = (proc.stderr or proc.stdout or "").strip()
    return ProxySyncResult(ok=proc.returncode == 0, stderr=err)


def caddy_reload(caddy_bin: Path, caddyfile: Path, admin_socket: Path) -> ProxySyncResult:
    argv = build_caddy_reload_argv(
        caddy_executable_prefix=[str(caddy_bin)],
        config_path=str(caddyfile),
        admin_socket=str(admin_socket),
    )
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    err = (proc.stderr or proc.stdout or "").strip()
    return ProxySyncResult(ok=proc.returncode == 0, stderr=err)


def caddy_fmt_routes(caddy_bin: Path, routes_file: Path) -> ProxySyncResult:
    proc = subprocess.run(
        [str(caddy_bin), "fmt", "--overwrite", str(routes_file)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    err = (proc.stderr or proc.stdout or "").strip()
    return ProxySyncResult(ok=proc.returncode == 0, stderr=err)


def start_caddy_process(caddy_bin: Path, caddyfile: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [str(caddy_bin), "run", "--config", str(caddyfile), "--environ", "off"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )