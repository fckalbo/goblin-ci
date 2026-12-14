from __future__ import annotations

import httpx

from control.neko_auth import (
    NekoLoginNoCookieError,
    _rescript_cookie,
    neko_login,
    seconds_until_expiry,
)


def test_seconds_until_expiry() -> None:
    from datetime import datetime, timezone

    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    assert seconds_until_expiry("2026-01-01T12:10:00Z", now=now) == 600


def test_rescript_cookie_max_age() -> None:
    out = _rescript_cookie("NEKO_SESSION=abc; Path=/; HttpOnly; Expires=Wed", "gbl_x", max_age=120)
    assert out.startswith("NEKO_SESSION=abc;")
    assert "Path=/s/gbl_x/" in out
    assert "Secure" in out
    assert "HttpOnly" in out
    assert "SameSite=Strict" in out
    assert "Max-Age=120" in out
    assert "Expires" not in out


def test_neko_login_requires_session_cookie() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"token": "t"})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="http://test/s/gbl_1/")
    try:
        neko_login("gbl_1", "pw", http_base="http://test/s/gbl_1/", client=client)
        raise AssertionError("expected NekoLoginNoCookieError")
    except NekoLoginNoCookieError:
        pass
    finally:
        client.close()


def test_neko_login_accepts_neko_session_cookie() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(
            200,
            json={"token": "t"},
            headers={"set-cookie": "NEKO_SESSION=sekret; Path=/; HttpOnly"},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="http://test/s/gbl_2/")
    try:
        result = neko_login(
            "gbl_2",
            "pw",
            http_base="http://test/s/gbl_2/",
            session_max_age_seconds=99,
            client=client,
        )
    finally:
        client.close()
    assert len(result.cookies) == 1
    assert result.cookies[0].startswith("NEKO_SESSION=sekret;")
    assert "Path=/s/gbl_2/" in result.cookies[0]
    assert "Max-Age=99" in result.cookies[0]


def test_neko_login_retries_connection_reset() -> None:
    login_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_calls
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"status": "ok"})
        login_calls += 1
        if login_calls <= 2:
            raise httpx.ReadError("Connection reset by peer")
        return httpx.Response(
            200,
            json={"token": "t"},
            headers={"set-cookie": "NEKO_SESSION=sekret; Path=/; HttpOnly"},
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="http://test/s/gbl_3/")
    try:
        result = neko_login(
            "gbl_3",
            "pw",
            http_base="http://test/s/gbl_3/",
            startup_timeout=5.0,
            client=client,
        )
    finally:
        client.close()
    assert login_calls == 3
    assert result.cookies[0].startswith("NEKO_SESSION=sekret;")