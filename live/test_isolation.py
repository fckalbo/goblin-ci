"""Network isolation from inside the real session container."""

from __future__ import annotations

import os
import time

import pytest

from live.helpers import (
    bridge_gateway_ip,
    create_session,
    default_bridge_gateway,
    exec_python,
    container_for_session,
    tcp_probe_detail,
    tcp_probe_from_container,
    resolve_check,
    wait_running,
)

pytestmark = pytest.mark.live


def test_cannot_tcp_bind_ip_8088(firefox_session, live_cfg) -> None:
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, live_cfg.bind_ip, 8088)


def test_cannot_tcp_bind_ip_8443(firefox_session, live_cfg) -> None:
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, live_cfg.bind_ip, 8443)


def test_cannot_tcp_bind_ip_22(firefox_session, live_cfg) -> None:
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, live_cfg.bind_ip, 22)


def test_cannot_tcp_session_bridge_gateway_22(firefox_session, live_cfg) -> None:
    gw = bridge_gateway_ip(live_cfg.session_network)
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, gw, 22)


def test_cannot_tcp_default_bridge_gateway_22(firefox_session) -> None:
    gw = default_bridge_gateway()
    c = container_for_session(firefox_session["id"])
    assert not tcp_probe_from_container(c, gw, 22)


def test_cannot_tcp_each_live_blocked_target(firefox_session, live_cfg) -> None:
    if not live_cfg.blocked:
        pytest.skip("GOBLIN_LIVE_BLOCKED not set")
    c = container_for_session(firefox_session["id"])
    for host, port in live_cfg.blocked:
        assert not tcp_probe_from_container(c, host, port), f"unexpected reachability {host}:{port}"


def test_cannot_reach_second_session_container(operator, session_tracker) -> None:
    ov = operator.get("/v1/overview").json()
    seats = int((ov.get("seats_left") or {}).get("firefox") or 0)
    if seats < 2:
        pytest.skip(f"need 2 firefox seats for peer isolation, seats_left={seats}")
    r1 = create_session(operator, url="https://example.com")
    r2 = create_session(operator, url="https://example.com")
    assert r1.status_code == 201 and r2.status_code == 201
    s1, s2 = r1.json()["id"], r2.json()["id"]
    session_tracker.extend([s1, s2])
    wait_running(operator, s1)
    wait_running(operator, s2)
    c2 = container_for_session(s2)
    ip2 = c2.attrs["NetworkSettings"]["Networks"]
    net = next(iter(ip2.values()))
    addr = net.get("IPAddress")
    assert addr
    c2.exec_run(["python3", "-m", "http.server", "18765", "--bind", "0.0.0.0"], detach=True)
    time.sleep(2.0)
    assert tcp_probe_from_container(c2, "127.0.0.1", 18765)
    c1 = container_for_session(s1)
    assert not tcp_probe_from_container(c1, addr, 18765)


def test_can_resolve_example_com(firefox_session) -> None:
    c = container_for_session(firefox_session["id"])
    assert resolve_check(c)


def _data_proxy_ip() -> str:
    # W3-R2 F-018: sessions reach the internet only through the locked data proxy. Never skip:
    # without the data proxy address this check cannot decide.
    data = (os.environ.get("GOBLIN_DATA_PROXY_IP") or "").strip().split(":", 1)[0]
    if not data:
        pytest.fail("GOBLIN_DATA_PROXY_IP not set; direct-egress check cannot decide")
    return data


def _assert_direct_refused_with_control(c, host: str, port: int) -> None:
    data = _data_proxy_ip()
    # Control: the same container reaches the locked proxy, so the probe itself works.
    ctrl = tcp_probe_detail(c, data, 80)
    assert ctrl.startswith("open"), f"control: data proxy {data}:80 not reachable from the session ({ctrl!r}); cannot decide"
    out = tcp_probe_detail(c, host, port)
    assert out.startswith("closed:"), f"session has direct egress to {host}:{port} (F-018): {out!r}"


def test_cannot_open_example_com_443_directly(firefox_session) -> None:
    c = container_for_session(firefox_session["id"])
    _assert_direct_refused_with_control(c, "example.com", 443)


def test_cannot_open_1_1_1_1_443_directly(firefox_session) -> None:
    c = container_for_session(firefox_session["id"])
    _assert_direct_refused_with_control(c, "1.1.1.1", 443)


def test_overview_reports_session_firewall_true(operator) -> None:
    r = operator.get("/v1/overview")
    assert r.status_code == 200
    body = r.json()
    assert body.get("session_firewall") is True
    if (os.environ.get("GOBLIN_PROXY_ENABLED") or "").strip().lower() in {"1", "true", "yes"}:
        assert body.get("proxy") is True


def test_cannot_tcp_proxy_ip_from_session(firefox_session, live_cfg) -> None:
    if not live_cfg.proxy_enabled:
        pytest.skip("proxy mode only")
    import os

    proxy_ip = (os.environ.get("GOBLIN_PROXY_IP") or "172.30.0.2").strip()
    c = container_for_session(firefox_session["id"])
    for port in (80, 443, 8080, 2019):
        assert not tcp_probe_from_container(c, proxy_ip, port), f"session reached proxy {proxy_ip}:{port}"