"""Unit checks for e2e runner upstream resolution (no Docker)."""

from __future__ import annotations

from tests.e2e_proxy.docker_neko import E2E_DEFAULT_NETWORK, E2eDockerRunner


def test_caddy_upstream_uses_container_ip_not_loopback(monkeypatch) -> None:
    runner = E2eDockerRunner()
    runner._cid_by_session["gbl_test01"] = "cid-1"
    monkeypatch.setattr(
        runner,
        "neko_http_base",
        lambda _cid, sid, _net: f"http://172.30.0.17:8080/s/{sid}/",
    )
    assert runner.caddy_upstream("gbl_test01", E2E_DEFAULT_NETWORK) == "172.30.0.17:8080"
    assert "127.0.0.1" not in runner.session_http_base("gbl_test01", E2E_DEFAULT_NETWORK)