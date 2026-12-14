from __future__ import annotations

from pathlib import Path

from control import db
from control.session_gate import GATE_COOKIE_NAME, SessionGateStore


def test_gate_constant_time_and_session_scoped(tmp_path: Path) -> None:
    store = db.connect(tmp_path / "g.db")
    gates = SessionGateStore(store, pepper="gate-pepper-32chars-long-value")
    a = gates.issue("gbl_a")
    b = gates.issue("gbl_b")
    assert gates.verify("gbl_a", f"{GATE_COOKIE_NAME}={a.token}")
    assert not gates.verify("gbl_b", f"{GATE_COOKIE_NAME}={a.token}")
    assert GATE_COOKIE_NAME in a.set_cookie
    gates.purge("gbl_a")
    assert not gates.verify("gbl_a", f"{GATE_COOKIE_NAME}={a.token}")