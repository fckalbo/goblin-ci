"""Live TURN auth: coturn --use-auth-secret accepts control-minted credentials."""

from __future__ import annotations

import os
import re
import time

import pytest

from control.turn import mint_turn_credential, turn_credential, turn_username
from control.turn_uclient import auth_accepted, auth_rejected, peer_denied, run_turnutils_uclient
from live.helpers import redact_sensitive

pytestmark = pytest.mark.live

_CONTAINER = "goblin-turn"
_TURN_CONTAINER_REQUIRED = "TURN is configured but the coturn container is not running"


def _turn_configured() -> tuple[str, str]:
    secret = (os.environ.get("GOBLIN_TURN_SECRET") or "").strip()
    bind_ip = (os.environ.get("GOBLIN_BIND_IP") or "").strip()
    url = (os.environ.get("GOBLIN_TURN_URL") or "").strip()
    if not url or not secret or len(secret) < 16 or not bind_ip:
        pytest.skip("GOBLIN_TURN_URL / GOBLIN_TURN_SECRET / GOBLIN_BIND_IP not configured")
    return secret, bind_ip


def _require_turn_container() -> None:
    import subprocess

    try:
        subprocess.run(["docker", "inspect", _CONTAINER], capture_output=True, check=True, timeout=10)
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        pytest.fail(_TURN_CONTAINER_REQUIRED)


def _redact_uclient(out: str) -> str:
    return re.sub(r"-w\s+\S+", "-w <redacted>", redact_sensitive(out))


def test_turn_accepts_minted_credential() -> None:
    secret, bind_ip = _turn_configured()
    _require_turn_container()

    username, credential = mint_turn_credential(
        secret,
        "live_turn_test",
        ttl_seconds=600,
        now=int(time.time()),
    )

    wrong = run_turnutils_uclient(
        container=_CONTAINER,
        host=bind_ip,
        username=username,
        password="not-the-hmac-credential",
        port=3478,
    )
    assert auth_rejected(wrong.output), _redact_uclient(wrong.output)

    good = run_turnutils_uclient(
        container=_CONTAINER,
        host=bind_ip,
        username=username,
        password=credential,
        port=3478,
    )
    assert auth_accepted(good.output), _redact_uclient(good.output)

    expired_user = turn_username(int(time.time()) - 3600, "live_turn_expired")
    expired_cred = turn_credential(secret, expired_user)
    expired = run_turnutils_uclient(
        container=_CONTAINER,
        host=bind_ip,
        username=expired_user,
        password=expired_cred,
        port=3478,
    )
    assert auth_rejected(expired.output), _redact_uclient(expired.output)

    denied_peer = (os.environ.get("GOBLIN_TURN_DENIED_PEER_TEST") or "192.168.122.78").strip()
    if denied_peer in {"192.168.122.78", "192.168.122.79"}:
        denied = run_turnutils_uclient(
            container=_CONTAINER,
            host=bind_ip,
            username=username,
            password=credential,
            port=3478,
            peer=denied_peer,
            client_to_client=False,
        )
        assert peer_denied(denied.output), _redact_uclient(denied.output)