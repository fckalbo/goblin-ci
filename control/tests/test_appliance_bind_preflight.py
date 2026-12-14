from __future__ import annotations

import os
import stat
from pathlib import Path
from unittest.mock import patch

import pytest

from control.appliance_bind_preflight import (
    BindViolation,
    _dac_override_active,
    _fake_stat,
    check_access_from_stat,
    check_bind_access,
    check_compose_config,
)

def test_owner_match_read() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o644, uid=10001, gid=10001)
    assert (
        check_access_from_stat(st, uid=10001, primary_gid=10001, read_only=True) is None
    )


def test_group_match_via_group_add() -> None:
    # docker.sock pattern: uid 10002, primary 10010, supplementary docker gid 1000, mode 0660.
    st = _fake_stat(mode=stat.S_IFSOCK | 0o660, uid=0, gid=1000)
    assert (
        check_access_from_stat(
            st,
            uid=10002,
            primary_gid=10010,
            extra_gids=(1000,),
            read_only=False,
        )
        is None
    )


def test_other_bits_only() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o644, uid=0, gid=0)
    assert (
        check_access_from_stat(st, uid=65534, primary_gid=65534, read_only=True) is None
    )


def test_deny_reports_missing_bit() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o600, uid=0, gid=0)
    err = check_access_from_stat(st, uid=10001, primary_gid=10001, read_only=True)
    assert err is not None
    assert "missing read" in err
    assert "via other" in err


def test_write_needed_on_rw_mount() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o444, uid=10001, gid=10001)
    assert (
        check_access_from_stat(st, uid=10001, primary_gid=10001, read_only=True) is None
    )
    err = check_access_from_stat(st, uid=10001, primary_gid=10001, read_only=False)
    assert err is not None
    assert "missing write" in err


def test_goblin01_mount_table_passes_under_mode_rules() -> None:
    mounts = [
        (_fake_stat(mode=stat.S_IFDIR | 0o775, uid=1000, gid=1001), 10001, 10001, (), True),
        (_fake_stat(mode=stat.S_IFREG | 0o644, uid=10001, gid=10001), 10001, 10001, (), True),
        (_fake_stat(mode=stat.S_IFREG | 0o640, uid=10001, gid=10001), 10001, 10001, (), True),
        (_fake_stat(mode=stat.S_IFREG | 0o440, uid=0, gid=10001), 65534, 65534, (10001,), True),
        (_fake_stat(mode=stat.S_IFREG | 0o775, uid=1000, gid=1001), 65534, 65534, (), True),
        (_fake_stat(mode=stat.S_IFSOCK | 0o660, uid=0, gid=1000), 10002, 10010, (1000,), False),
    ]
    for st, uid, gid, extra, ro in mounts:
        assert check_access_from_stat(st, uid=uid, primary_gid=gid, extra_gids=extra, read_only=ro) is None


def test_compose_config_fake_mount_table(tmp_path: Path) -> None:
    good = tmp_path / "good.crt"
    good.write_text("x", encoding="utf-8")
    bad = tmp_path / "bad.key"
    bad.write_text("y", encoding="utf-8")

    config = {
        "services": {
            "goblin-control": {
                "user": "10001:10001",
                "volumes": [
                    f"{good}:/run/secrets/tls.crt:ro",
                    f"{bad}:/run/secrets/tls.key:ro",
                ],
            }
        }
    }

    def stat_side_effect(self: Path) -> os.stat_result:
        if self == good:
            return _fake_stat(mode=stat.S_IFREG | 0o644, uid=10001, gid=10001)
        if self == bad:
            return _fake_stat(mode=stat.S_IFREG | 0o600, uid=0, gid=0)
        raise OSError("missing")

    with patch.object(Path, "exists", return_value=True), patch.object(Path, "stat", stat_side_effect):
        violations = check_compose_config(config)

    assert len(violations) == 1
    assert violations[0].source == str(bad)
    assert violations[0].service == "goblin-control"
    assert "missing read" in violations[0].detail
    assert isinstance(violations[0], BindViolation)


def test_root_dac_override_ignores_mode_bits() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o600, uid=0, gid=0)
    assert (
        check_access_from_stat(
            st, uid=0, primary_gid=0, read_only=True, dac_override=True
        )
        is None
    )


def test_root_cap_drop_all_still_checks_mode() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o640, uid=10001, gid=10001)
    err = check_access_from_stat(st, uid=0, primary_gid=0, read_only=True, dac_override=False)
    assert err is not None
    assert "missing read" in err
    assert not _dac_override_active(0, {"cap_drop": ["ALL"]})
    assert _dac_override_active(0, {})


def test_proxy_tls_key_via_control_group() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o640, uid=10001, gid=10001)
    assert (
        check_access_from_stat(
            st,
            uid=10003,
            primary_gid=10003,
            extra_gids=(10001,),
            read_only=True,
        )
        is None
    )


def test_turn_secret_shared_group_for_render_and_coturn() -> None:
    st = _fake_stat(mode=stat.S_IFREG | 0o440, uid=0, gid=10001)
    assert (
        check_access_from_stat(st, uid=10001, primary_gid=10001, read_only=True) is None
    )
    assert (
        check_access_from_stat(
            st,
            uid=65534,
            primary_gid=65534,
            extra_gids=(10001,),
            read_only=True,
        )
        is None
    )
    err = check_access_from_stat(st, uid=65534, primary_gid=65534, read_only=True)
    assert err is not None
    assert "missing read" in err


def test_compose_turn_render_and_coturn_turn_secret(tmp_path: Path) -> None:
    turn = tmp_path / "turn.secret"
    turn.write_text("x", encoding="utf-8")
    st = _fake_stat(mode=stat.S_IFREG | 0o440, uid=0, gid=10001)
    config = {
        "services": {
            "goblin-turn-render": {
                "user": "10001:10001",
                "cap_drop": ["ALL"],
                "volumes": [f"{turn}:/run/secrets/turn.secret:ro"],
            },
            "goblin-turn": {
                "user": "65534:65534",
                "group_add": ["10001"],
                "cap_drop": ["ALL"],
                "volumes": [f"{turn}:/run/secrets/turn.secret:ro"],
            },
        }
    }

    def stat_turn(self: Path) -> os.stat_result:
        if self == turn:
            return st
        raise OSError("missing")

    with patch.object(Path, "exists", return_value=True), patch.object(Path, "stat", stat_turn):
        assert check_compose_config(config) == []


def test_compose_turn_render_image_user_without_compose_user(tmp_path: Path) -> None:
    """Regression: image USER 10001:10001 must win over uid-only (gid 0 false positive)."""
    turn = tmp_path / "turn.secret"
    turn.write_text("x", encoding="utf-8")
    st = _fake_stat(mode=stat.S_IFREG | 0o440, uid=0, gid=10001)
    config = {
        "services": {
            "goblin-turn-render": {
                "image": "goblin-control:local",
                "cap_drop": ["ALL"],
                "volumes": [f"{turn}:/run/secrets/turn.secret:ro"],
            },
        }
    }

    def stat_turn(self: Path) -> os.stat_result:
        if self == turn:
            return st
        raise OSError("missing")

    def cfg(image: str) -> str:
        assert image == "goblin-control:local"
        return "10001:10001"

    def id_as(image: str, user_spec: str | None) -> tuple[int, int, tuple[int, ...]]:
        assert image == "goblin-control:local"
        assert user_spec == "10001:10001"
        return 10001, 10001, (10001,)

    with (
        patch.object(Path, "exists", return_value=True),
        patch.object(Path, "stat", stat_turn),
    ):
        assert check_compose_config(config, image_config_user=cfg, image_id_as=id_as) == []


def test_compose_root_proxy_before_hardening() -> None:
    key = "/SIM/secrets/goblin_tls.key"
    config = {
        "services": {
            "goblin-proxy": {
                "volumes": [f"{key}:/etc/goblin/tls.key:ro"],
            }
        }
    }
    st = _fake_stat(mode=stat.S_IFREG | 0o640, uid=10001, gid=10001)

    def stat_key(self: Path) -> os.stat_result:
        if str(self) == key:
            return st
        raise OSError("missing")

    with patch.object(Path, "exists", return_value=True), patch.object(Path, "stat", stat_key):
        assert check_compose_config(config) == []

    hardened = {
        "services": {
            "goblin-proxy": {
                "user": "10003:10003",
                "group_add": ["10001"],
                "cap_drop": ["ALL"],
                "volumes": [f"{key}:/etc/goblin/tls.key:ro"],
            }
        }
    }
    with patch.object(Path, "exists", return_value=True), patch.object(Path, "stat", stat_key):
        assert check_compose_config(hardened) == []


def test_live_docker_sock_when_present() -> None:
    sock = Path("/var/run/docker.sock")
    if not sock.is_socket():
        pytest.skip("docker.sock not present")
    st = sock.stat()
    gid = int(st.st_gid)
    assert (
        check_bind_access(
            str(sock),
            uid=10002,
            primary_gid=10010,
            extra_gids=(gid,),
            read_only=False,
        )
        is None
        or (st.st_mode & 0o077) != 0
    )