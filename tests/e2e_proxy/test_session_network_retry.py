"""Subnet create retry on pool overlap (offline)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from tests.e2e_proxy.session_network import _overlap_error, create_ephemeral_session_network


def test_overlap_error_detector() -> None:
    assert _overlap_error(RuntimeError("Pool overlaps with other one"))
    assert not _overlap_error(RuntimeError("something else"))


def test_create_retries_on_overlap() -> None:
    client = MagicMock()
    ok = MagicMock(ok=True)
    with patch(
        "tests.e2e_proxy.session_network.ensure_session_network",
        side_effect=[RuntimeError("Pool overlaps"), ok],
    ) as ens:
        with patch("tests.e2e_proxy.session_network.pick_free_session_subnet", return_value="172.31.80.0/28"):
            net = create_ephemeral_session_network(client)
    assert ens.call_count == 2
    assert net.subnet == "172.31.80.0/28"