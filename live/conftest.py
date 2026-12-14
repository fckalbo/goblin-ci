"""Live suite fixtures. Requires GOBLIN_LIVE=1 and Docker + control on the host."""

from __future__ import annotations

import os
import time
from collections.abc import Generator
from typing import Any

import pytest

from live.helpers import (
    LiveConfig,
    api,
    assert_http_status,
    create_session,
    delete_session,
    load_config,
    session_member_password,
    wait_control_ready,
    wait_neko_login,
    wait_neko_ticket,
    wait_running,
)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: live integration (GOBLIN_LIVE=1)")
    config.addinivalue_line("markers", "destructive: needs GOBLIN_LIVE_DESTRUCTIVE=1")


def reorder_destructive_last(items: list[pytest.Item]) -> None:
    destructive = [item for item in items if item.get_closest_marker("destructive")]
    regular = [item for item in items if not item.get_closest_marker("destructive")]
    items[:] = regular + destructive


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reorder_destructive_last(items)
    if os.environ.get("GOBLIN_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="set GOBLIN_LIVE=1 to run live tests")
    for item in items:
        item.add_marker(skip)


@pytest.fixture(scope="session")
def live_cfg() -> LiveConfig:
    if os.environ.get("GOBLIN_LIVE") != "1":
        pytest.skip("GOBLIN_LIVE=1 not set")
    cfg = load_config()
    if not cfg.operator_token:
        pytest.skip("GOBLIN_OPERATOR_TOKEN not set")
    return cfg


@pytest.fixture(scope="session")
def operator(live_cfg: LiveConfig):
    with api(live_cfg, token=live_cfg.operator_token) as client:
        wait_control_ready(client, timeout=90.0)
        yield client


@pytest.fixture(scope="session")
def hop_client(live_cfg: LiveConfig):
    if not live_cfg.hop_token:
        pytest.skip("GOBLIN_HOP_TOKEN not set")
    with api(live_cfg, token=live_cfg.hop_token, base_url=live_cfg.hop_base_url) as client:
        wait_control_ready(client, timeout=90.0)
        yield client


@pytest.fixture()
def session_tracker() -> list[str]:
    return []


@pytest.fixture()
def firefox_session(operator, live_cfg: LiveConfig, session_tracker: list[str]) -> dict[str, Any]:
    r = create_session(operator, url="https://example.com")
    assert_http_status(r, 201)
    body = r.json()
    sid = body["id"]
    session_tracker.append(sid)
    row = wait_running(operator, sid)
    connect = row.get("connect_url") or body.get("connect_url")
    assert connect
    password = body.get("session_password")
    if live_cfg.proxy_enabled:
        tr = operator.post(f"/v1/sessions/{sid}/ticket")
        assert_http_status(tr, 201)
        connect = tr.json().get("connect_url") or connect
        wait_neko_ticket(connect, live_cfg)
        password = session_member_password(sid)
    else:
        assert password
        wait_neko_login(connect.rstrip("/"), password, verify=False)
    return {**body, "connect_url": connect, "session_password": password, "id": sid}


@pytest.fixture(autouse=True)
def cleanup_sessions(operator, session_tracker: list[str]) -> Generator[None, None, None]:
    yield
    for sid in list(session_tracker):
        try:
            delete_session(operator, sid)
        except Exception:
            pass
        session_tracker.remove(sid)


@pytest.fixture()
def destructive_allowed() -> None:
    if os.environ.get("GOBLIN_LIVE_DESTRUCTIVE") != "1":
        pytest.skip("GOBLIN_LIVE_DESTRUCTIVE=1 required")


def wait_audit(
    operator,
    action: str,
    *,
    reason: str | None = None,
    session_id: str | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    import httpx

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = operator.get("/v1/audit", params={"limit": 200})
        except (httpx.ConnectError, httpx.NetworkError, httpx.ReadTimeout, httpx.WriteTimeout):
            time.sleep(1.0)
            continue
        if r.status_code >= 500:
            time.sleep(1.0)
            continue
        if r.status_code == 200:
            for entry in reversed(r.json().get("entries") or []):
                if entry.get("action") != action:
                    continue
                if reason is not None and entry.get("reason") != reason:
                    continue
                if session_id is not None and entry.get("session_id") != session_id:
                    continue
                return entry
        time.sleep(1.0)
    raise TimeoutError(f"audit {action} reason={reason!r} session_id={session_id!r} not seen")