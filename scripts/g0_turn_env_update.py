#!/usr/bin/env python3
"""Update .env for TLS + TURN (no stdout; safe for shell)."""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path


def update_env(
    env_path: Path,
    *,
    host: str,
    remote: str,
) -> None:
    vals: dict[str, str] = {}
    order: list[str] = []
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            if k not in vals:
                order.append(k)
            vals[k] = v
    vals["GOBLIN_HTTPS_PORT"] = "8443"
    vals["GOBLIN_TLS_CERT"] = str(Path(remote) / "certs" / "tls.crt")
    vals["GOBLIN_TLS_KEY"] = str(Path(remote) / "certs" / "tls.key")
    vals["GOBLIN_TLS_CA"] = str(Path(remote) / "certs" / "ca.crt")
    vals["GOBLIN_TURN_URL"] = f"turn:{host}:3478"
    if not vals.get("GOBLIN_TURN_SECRET") or len(vals.get("GOBLIN_TURN_SECRET", "")) < 16:
        vals["GOBLIN_TURN_SECRET"] = secrets.token_hex(24)
    for key in (
        "GOBLIN_HTTPS_PORT",
        "GOBLIN_TLS_CERT",
        "GOBLIN_TLS_KEY",
        "GOBLIN_TLS_CA",
        "GOBLIN_TURN_URL",
        "GOBLIN_TURN_SECRET",
    ):
        if key not in order:
            order.append(key)
    order = [k for k in order if k not in ("GOBLIN_TURN_USER", "GOBLIN_TURN_PASS")]
    vals.pop("GOBLIN_TURN_USER", None)
    vals.pop("GOBLIN_TURN_PASS", None)
    env_path.write_text("".join(f"{k}={vals[k]}\n" for k in order if k in vals), encoding="utf-8")
    env_path.chmod(0o600)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--host", required=True)
    parser.add_argument("--remote", required=True)
    args = parser.parse_args()
    update_env(args.env, host=args.host.strip(), remote=args.remote.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())