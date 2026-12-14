"""Unit checks for e2e Caddy/control readiness probes (no Docker)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.e2e_proxy.proxy_health import (
    CADDY_SESSION_PROBE_PATH,
    probe_caddy_https_session_miss,
    probe_control_unix,
)


def test_probe_caddy_https_expects_404_on_unknown_session() -> None:
    response = MagicMock(status_code=404)
    with patch("tests.e2e_proxy.proxy_health.httpx.get", return_value=response) as get:
        ok, msg = probe_caddy_https_session_miss("https://127.0.0.1:8443", verify="ca.pem")
    assert ok is True
    get.assert_called_once()
    assert CADDY_SESSION_PROBE_PATH in str(get.call_args[0][0])


def test_probe_control_unix_accepts_verify_401() -> None:
    client = MagicMock()
    client.get.side_effect = [
        MagicMock(status_code=404),
        MagicMock(status_code=401),
    ]
    sock = Path("/tmp/goblin.sock")
    with (
        patch.object(Path, "is_socket", return_value=True),
        patch("tests.e2e_proxy.proxy_health._httpx_uds_client", return_value=client),
        patch.object(client, "__enter__", return_value=client),
        patch.object(client, "__exit__", return_value=None),
    ):
        ok, msg = probe_control_unix(sock)
    assert ok is True
    assert "verify" in msg


def test_probe_control_unix_socket_missing() -> None:
    ok, msg = probe_control_unix(Path("/tmp/goblin-missing.sock"))
    assert ok is False
    assert "missing" in msg