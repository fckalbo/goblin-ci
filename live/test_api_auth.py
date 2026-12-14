"""API and auth live checks."""

from __future__ import annotations

import os

import pytest

from live.helpers import LiveConfig, api, assert_http_status, create_session

pytestmark = pytest.mark.live


def test_no_token_returns_401(live_cfg: LiveConfig) -> None:
    with api(live_cfg, token=None) as client:
        client.headers.pop("Authorization", None)
        assert client.get("/v1/images").status_code == 401


def test_wrong_token_returns_401(live_cfg: LiveConfig) -> None:
    with api(live_cfg, token="not-the-operator-token-xxxxx") as client:
        assert client.get("/v1/images").status_code == 401


def test_hop_token_forbidden_on_audit(hop_client) -> None:
    assert hop_client.get("/v1/audit").status_code == 403


def test_hop_token_forbidden_on_sandbox(hop_client) -> None:
    assert hop_client.get("/v1/sandbox").status_code == 403


def test_hop_token_forbidden_on_image_pull(hop_client) -> None:
    assert hop_client.post("/v1/images/firefox/pull").status_code == 403


def test_hop_token_can_list_images_create_list_delete(hop_client, session_tracker: list[str]) -> None:
    assert hop_client.get("/v1/images").status_code == 200
    r = create_session(hop_client)
    assert_http_status(r, 201)
    sid = r.json()["id"]
    session_tracker.append(sid)
    assert hop_client.get("/v1/sessions").status_code == 200
    assert hop_client.delete(f"/v1/sessions/{sid}").status_code == 200
    session_tracker.remove(sid)


def test_hop_images_never_include_tor_browser(hop_client) -> None:
    r = hop_client.get("/v1/images")
    assert r.status_code == 200
    hop_ids = {i["id"] for i in r.json().get("images") or []}
    assert "tor-browser" not in hop_ids


def test_hop_cannot_create_tor_browser_session(hop_client) -> None:
    r = hop_client.post("/v1/sessions", json={"image_id": "tor-browser"})
    assert r.status_code == 422


def test_hop_never_sees_tor_browser_even_when_tor_enabled(live_cfg: LiveConfig, operator) -> None:
    if os.environ.get("GOBLIN_ENABLE_TOR", "").lower() not in {"1", "true", "yes"}:
        pytest.skip("control not started with GOBLIN_ENABLE_TOR=true")
    if not live_cfg.hop_token:
        pytest.skip("GOBLIN_HOP_TOKEN not set")
    op = operator.get("/v1/images")
    assert op.status_code == 200
    op_ids = {i["id"] for i in op.json().get("images") or []}
    assert "tor-browser" in op_ids
    with api(live_cfg, token=live_cfg.hop_token) as hop:
        r = hop.get("/v1/images")
    assert r.status_code == 200
    hop_ids = {i["id"] for i in r.json().get("images") or []}
    assert "tor-browser" not in hop_ids


def test_unknown_image_id_returns_422(operator) -> None:
    r = operator.post("/v1/sessions", json={"image_id": "not-a-real-browser"})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",
        "http://192.168.1.1",
        "http://[::1]",
        "http://localhost",
    ],
)
def test_start_url_private_returns_422(operator, url: str) -> None:
    r = operator.post("/v1/sessions", json={"url": url})
    assert r.status_code == 422


def test_start_url_https_example_com_returns_201(operator, session_tracker: list[str]) -> None:
    r = create_session(operator, url="https://example.com")
    assert_http_status(r, 201)
    session_tracker.append(r.json()["id"])


def test_ca_crt_served_without_token_when_configured(live_cfg: LiveConfig) -> None:
    ca = (os.environ.get("GOBLIN_TLS_CA") or "").strip()
    if not ca or not os.path.isfile(ca):
        pytest.skip("GOBLIN_TLS_CA not configured on control host")
    with api(live_cfg, token=None) as client:
        client.headers.pop("Authorization", None)
        r = client.get("/ca.crt")
    assert r.status_code == 200
    assert "BEGIN CERTIFICATE" in r.text or len(r.content) > 100