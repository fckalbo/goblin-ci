from __future__ import annotations

import json

from control.neko_policy import SESSION_USERNAME, member_env


def test_member_env_object_provider_one_user() -> None:
    env = member_env(SESSION_USERNAME, "secret-pass", {"clipboard": False, "upload": False, "download": False, "mic": False})
    assert env["NEKO_MEMBER_PROVIDER"] == "object"
    users = json.loads(env["NEKO_MEMBER_OBJECT_USERS"])
    assert len(users) == 1
    assert users[0]["username"] == SESSION_USERNAME
    assert users[0]["password"] == "secret-pass"
    profile = users[0]["profile"]
    assert profile["is_admin"] is False
    assert profile["can_host"] is True
    assert profile["can_access_clipboard"] is False
    assert profile["can_share_media"] is False
    assert env["NEKO_CAPTURE_MICROPHONE_ENABLED"] == "false"
    assert env["NEKO_DESKTOP_UPLOAD_DROP"] == "false"
    assert env["NEKO_PLUGINS_ENABLED"] == "false"
    assert env["NEKO_DESKTOP_FILE_CHOOSER_DIALOG"] == "false"
    for key in env:
        assert not key.startswith("NEKO_MEMBER_MULTIUSER_")
        assert key not in {"NEKO_PASSWORD", "NEKO_PASSWORD_ADMIN", "NEKO_ICELITE", "NEKO_NAT1TO1", "NEKO_UDPMUX"}


def test_clipboard_policy_flips_profile_only() -> None:
    off = member_env(SESSION_USERNAME, "x", {"clipboard": False})
    on = member_env(SESSION_USERNAME, "x", {"clipboard": True})
    p_off = json.loads(off["NEKO_MEMBER_OBJECT_USERS"])[0]["profile"]
    p_on = json.loads(on["NEKO_MEMBER_OBJECT_USERS"])[0]["profile"]
    assert p_off["can_access_clipboard"] is False
    assert p_on["can_access_clipboard"] is True
    assert p_off["can_share_media"] == p_on["can_share_media"]
    assert off["NEKO_DESKTOP_UPLOAD_DROP"] == on["NEKO_DESKTOP_UPLOAD_DROP"]