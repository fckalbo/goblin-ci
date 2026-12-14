from __future__ import annotations

from live.helpers import httpx_response_for_assert, redact_sensitive


def test_redact_sensitive_nested_tokens() -> None:
    raw = {
        "id": "user",
        "token": "neko-secret-token-value",
        "profile": {"is_admin": False, "session_password": "pw"},
        "users": [{"password": "x"}],
    }
    out = redact_sensitive(raw)
    assert out["token"] == "<redacted>"
    assert out["profile"]["session_password"] == "<redacted>"
    assert out["users"][0]["password"] == "<redacted>"
    assert out["id"] == "user"


def test_httpx_response_for_assert_redacts_json() -> None:
    class _Resp:
        status_code = 200

        @staticmethod
        def json() -> dict[str, str]:
            return {"token": "abc", "id": "gbl_1"}

    summary = httpx_response_for_assert(_Resp())  # type: ignore[arg-type]
    assert "<redacted>" in summary
    assert "abc" not in summary