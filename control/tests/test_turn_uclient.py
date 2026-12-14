from __future__ import annotations

from control.turn_uclient import auth_accepted, auth_rejected, peer_denied

GOOD = """
clnet_allocate: rtv=42
clnet_allocate: rtv=99
channel bind: error 403 (Forbidden IP)
"""

BAD = """
ERROR: Cannot complete Allocation
"""

EXPIRED = "clnet_allocate: rtv=0\nERROR: Cannot complete Allocation\n"

DENIED_PEER = """
clnet_allocate: rtv=120
403 (Forbidden IP)
"""


def test_auth_accepted_with_channel_bind_403() -> None:
    assert auth_accepted(GOOD)
    assert not auth_rejected(GOOD)


def test_auth_rejected_wrong() -> None:
    assert auth_rejected(BAD)
    assert not auth_accepted(BAD)


def test_auth_rejected_expired() -> None:
    assert auth_rejected(EXPIRED)
    assert not auth_accepted(EXPIRED)


def test_peer_denied_forbidden_ip() -> None:
    assert peer_denied(DENIED_PEER)
    assert peer_denied(GOOD)


def test_auth_accepted_requires_nonzero_rtv() -> None:
    assert not auth_accepted("clnet_allocate: rtv=0\nno error\n")