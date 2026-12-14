#!/usr/bin/env python3
"""Fail-closed TURN checks after g0-enable-tls-turn starts goblin-turn."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from control.turn import mint_turn_credential, turn_credential, turn_username
from control.turn_uclient import (
    auth_accepted,
    auth_rejected,
    peer_denied,
    run_turnutils_uclient,
    uclient_output_summary,
)


def _teardown(container: str) -> None:
    subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=30)


def _report(check: str, ok: bool, detail: str = "") -> None:
    line = f"TURN_VERIFY\t{check}\t{'ok' if ok else 'fail'}\t{detail}"
    print(line, flush=True)
    print(line, file=sys.stderr, flush=True)


def _logs_tail(container: str, n: int = 80) -> str:
    proc = subprocess.run(
        ["docker", "logs", container],
        capture_output=True,
        text=True,
        timeout=30,
    )
    lines = (proc.stdout or "") + (proc.stderr or "")
    return "\n".join(lines.splitlines()[-n:])


def _report_checks_failed(checks: set[str], detail: str) -> None:
    if "minted" in checks:
        _report("auth_accept_minted", False, detail)
    if "wrong" in checks:
        _report("auth_reject_wrong", False, detail)


def _turn_diagnostics(container: str) -> None:
    ss = subprocess.run(
        ["docker", "exec", container, "sh", "-c", "ss -lunp 2>/dev/null || netstat -lunp 2>/dev/null || true"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    blob = (ss.stdout or "") + (ss.stderr or "")
    for line in blob.splitlines()[-25:]:
        if line.strip():
            print(f"TURN_DIAG\tss\t{line.strip()}", file=sys.stderr, flush=True)
    conf = subprocess.run(
        ["docker", "exec", container, "sh", "-c", "grep -E '^(listening-ip|listening-port|relay-ip|external-ip)' /etc/coturn/turnserver.conf 2>/dev/null || true"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    for line in (conf.stdout or "").splitlines():
        if line.strip():
            print(f"TURN_DIAG\tconf\t{line.strip()}", file=sys.stderr, flush=True)


def _ensure_running(container: str, checks: set[str]) -> bool:
    status = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Status}}", container],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if status.returncode != 0 or status.stdout.strip() != "running":
        detail = f"turn container {container} not running (status={status.stdout.strip()!r})"
        print(detail, file=sys.stderr)
        _report_checks_failed(checks, detail[:200])
        return False
    logs = _logs_tail(container)
    if "Cannot find config file" in logs:
        detail = "coturn log: missing config file"
        print(detail, file=sys.stderr)
        _teardown(container)
        _report_checks_failed(checks, detail)
        return False
    return True


def _check_minted(container: str, host: str, secret: str, port: int) -> int:
    try:
        user, cred = mint_turn_credential(secret, "deploy_verify", ttl_seconds=600, now=int(time.time()))
        good = run_turnutils_uclient(
            container=container,
            host=host,
            username=user,
            password=cred,
            port=port,
        )
        good_ok = auth_accepted(good.output)
        detail = (
            "minted credential accepted"
            if good_ok
            else f"minted credential not accepted; {uclient_output_summary(good)}"
        )
        _report("auth_accept_minted", good_ok, detail.replace("\n", " ")[:400])
        return 0 if good_ok else 1
    except Exception as exc:
        _report("auth_accept_minted", False, f"error: {type(exc).__name__}: {exc}"[:240])
        return 1


def _check_wrong(container: str, host: str, secret: str, port: int) -> int:
    try:
        user, cred = mint_turn_credential(secret, "deploy_verify", ttl_seconds=600, now=int(time.time()))
        _ = cred
        wrong = run_turnutils_uclient(
            container=container,
            host=host,
            username=user,
            password="wrong-secret",
            port=port,
        )
        wrong_ok = auth_rejected(wrong.output)
        detail = (
            "wrong credential refused"
            if wrong_ok
            else f"wrong cred not refused; {uclient_output_summary(wrong)}"
        )
        _report("auth_reject_wrong", wrong_ok, detail.replace("\n", " ")[:400])
        return 0 if wrong_ok else 1
    except Exception as exc:
        _report("auth_reject_wrong", False, f"error: {type(exc).__name__}: {exc}"[:240])
        return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, help="TURN server host as seen by uclient")
    secret_grp = parser.add_mutually_exclusive_group(required=True)
    secret_grp.add_argument("--secret")
    secret_grp.add_argument("--secret-file", type=Path)
    parser.add_argument("--container", default="goblin-turn")
    parser.add_argument("--port", type=int, default=3478)
    parser.add_argument(
        "--client",
        choices=("container", "host"),
        default="container",
        help="container: docker exec turnutils in coturn; host: run turnutils on this machine",
    )
    parser.add_argument("--denied-peer", default="192.168.122.78")
    parser.add_argument(
        "--checks",
        default="minted,wrong,expired,peer",
        help="comma-separated: minted, wrong, expired, peer",
    )
    args = parser.parse_args()
    host = args.host.strip()
    if args.secret_file:
        secret = args.secret_file.read_text(encoding="utf-8").strip()
    else:
        secret = str(args.secret or "").strip()
    container = args.container
    checks = {c.strip().lower() for c in (args.checks or "").split(",") if c.strip()}

    if not _ensure_running(container, checks):
        return 1

    _turn_diagnostics(container)

    port = int(args.port)
    if args.client == "host" and host in ("127.0.0.1", "localhost"):
        print("TURN_DIAG\tclient\thost client with loopback host; use published SWG_DATA_IP", file=sys.stderr)
    rc = 0
    if "minted" in checks:
        rc = max(rc, _check_minted(container, host, secret, port))
    if "wrong" in checks:
        rc = max(rc, _check_wrong(container, host, secret, port))

    if "expired" not in checks and "peer" not in checks:
        return rc

    user, cred = mint_turn_credential(secret, "deploy_verify", ttl_seconds=600, now=int(time.time()))

    if "expired" in checks:
        expired_user = turn_username(int(time.time()) - 3600, "deploy_verify_expired")
        expired_cred = turn_credential(secret, expired_user)
        expired = run_turnutils_uclient(
            container=container, host=host, username=expired_user, password=expired_cred, port=port
        )
        if not auth_rejected(expired.output):
            print("expired REST credential was not rejected", file=sys.stderr)
            rc = max(rc, 1)

    if "peer" in checks:
        denied = run_turnutils_uclient(
            container=container,
            host=host,
            username=user,
            password=cred,
            port=port,
            peer=args.denied_peer,
            client_to_client=False,
        )
        if not peer_denied(denied.output):
            print(f"denied peer {args.denied_peer} was not refused", file=sys.stderr)
            rc = max(rc, 1)

    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"turn verify failed: {exc}", file=sys.stderr)
        _report_checks_failed({"minted", "wrong"}, f"fatal: {exc}")
        sys.exit(1)