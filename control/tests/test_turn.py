from __future__ import annotations

import base64
import hashlib
import hmac

from control.turn import mint_turn_credential, turn_credential, turn_username


def test_turn_username_format() -> None:
    assert turn_username(1700000000, "gbl_abc") == "1700000000:gbl_abc"


def test_turn_credential_matches_coturn_hmac() -> None:
    secret = "unit-test-turn-secret-16"
    user = "9999999999:gbl_deadbeef"
    cred = turn_credential(secret, user)
    expected = base64.b64encode(hmac.new(secret.encode(), user.encode(), hashlib.sha1).digest()).decode()
    assert cred == expected


def test_mint_includes_grace() -> None:
    secret = "x" * 16
    user, cred = mint_turn_credential(secret, "gbl_1", ttl_seconds=600, grace_seconds=300, now=1_700_000_000)
    assert user == f"{1_700_000_000 + 600 + 300}:gbl_1"
    assert turn_credential(secret, user) == cred