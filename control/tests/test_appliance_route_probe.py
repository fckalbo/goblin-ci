from __future__ import annotations

from control.proxy import proxy_route_probe_url, proxy_route_public_host_header


def test_appliance_probe_targets_proxy_ip_not_public() -> None:
    from types import SimpleNamespace

    settings = SimpleNamespace(
        goblin_appliance=True,
        goblin_proxy_enabled=True,
        goblin_proxy_ip="172.31.60.2",
        goblin_hop_proxy_ip="172.31.61.11",
        goblin_public_ip="203.0.113.50",
        goblin_bind_ip="203.0.113.50",
        goblin_public_port=4443,
        public_https_port=4443,
        public_bind_ip="203.0.113.50",
        connect_url_for=lambda sid, **_kw: f"https://203.0.113.50:4443/s/{sid}/",
    )
    url = proxy_route_probe_url(settings, "gbl_deadbeef01")
    assert url == "https://172.31.61.11:4443/s/gbl_deadbeef01/"
    assert "172.31.60.2" not in url
    assert "203.0.113.50" not in url.split("//", 1)[1].split("/")[0]
    assert proxy_route_public_host_header(settings) == "203.0.113.50:4443"