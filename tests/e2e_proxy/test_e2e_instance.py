"""E2e harness instance id (isolated from farm reaper)."""

from __future__ import annotations

import pytest

from control.instance_id import INSTANCE_LABEL

from tests.e2e_proxy import e2e_context
from tests.e2e_proxy.e2e_context import e2e_instance_id


def test_e2e_instance_id_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(e2e_context, "_run_id", "deadbeef")
    assert e2e_instance_id() == "e2e-deadbeef"
    assert INSTANCE_LABEL == "goblin.instance"