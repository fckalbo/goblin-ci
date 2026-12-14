from __future__ import annotations

from control.appliance_identity import (
    ServiceIdentity,
    resolve_compose_user_numeric,
    resolve_service_identity,
)


def test_compose_user_numeric_forms() -> None:
    assert resolve_compose_user_numeric("10001") == (10001, 10001)
    assert resolve_compose_user_numeric("10001:10001") == (10001, 10001)
    assert resolve_compose_user_numeric(" 65534:65534 ") == (65534, 65534)
    assert resolve_compose_user_numeric("goblin") is None


def test_resolve_compose_uid_only() -> None:
    def cfg(_: str) -> str:
        raise AssertionError("should not inspect image")

    def id_as(_: str, user_spec: str | None) -> tuple[int, int, tuple[int, ...]]:
        raise AssertionError(f"unexpected id call {user_spec}")

    ident = resolve_service_identity(
        {"image": "goblin-control:local", "user": "10001"},
        image_config_user=cfg,
        image_id_as=id_as,
    )
    assert ident == ServiceIdentity(uid=10001, primary_gid=10001, supplementary_gids=())


def test_resolve_compose_uid_gid_with_group_add() -> None:
    ident = resolve_service_identity(
        {
            "image": "coturn",
            "user": "65534:65534",
            "group_add": ["10001"],
        },
        image_config_user=lambda _: "",
        image_id_as=lambda *_: (0, 0, ()),
    )
    assert ident.uid == 65534
    assert ident.primary_gid == 65534
    assert ident.supplementary_gids == (10001,)


def test_resolve_image_config_user_numeric() -> None:
    def cfg(image: str) -> str:
        assert image == "goblin-control:local"
        return "10001:10001"

    def id_as(image: str, user_spec: str | None) -> tuple[int, int, tuple[int, ...]]:
        assert image == "goblin-control:local"
        assert user_spec == "10001:10001"
        return 10001, 10001, (10001, 10010)

    ident = resolve_service_identity(
        {"image": "goblin-control:local", "volumes": ["/x:/y"]},
        image_config_user=cfg,
        image_id_as=id_as,
    )
    assert ident.uid == 10001
    assert ident.primary_gid == 10001
    assert ident.supplementary_gids == (10010,)


def test_resolve_image_config_user_name() -> None:
    def cfg(_: str) -> str:
        return "goblin"

    def id_as(_: str, user_spec: str | None) -> tuple[int, int, tuple[int, ...]]:
        assert user_spec == "goblin"
        return 10001, 10001, (10010,)

    ident = resolve_service_identity(
        {"image": "goblin-control:local"},
        image_config_user=cfg,
        image_id_as=id_as,
    )
    assert ident.primary_gid == 10001
    assert 10010 in ident.supplementary_gids


def test_resolve_empty_compose_user_uses_image_default() -> None:
    def cfg(_: str) -> str:
        return ""

    def id_as(_: str, user_spec: str | None) -> tuple[int, int, tuple[int, ...]]:
        assert user_spec is None
        return 10001, 10001, (10001,)

    ident = resolve_service_identity(
        {"image": "goblin-control:local"},
        image_config_user=cfg,
        image_id_as=id_as,
    )
    assert ident == ServiceIdentity(uid=10001, primary_gid=10001, supplementary_gids=())


def test_resolve_root_explicit_zero_user() -> None:
    def id_as(*_: object) -> tuple[int, int, tuple[int, ...]]:
        raise AssertionError("numeric compose user should not call id")

    ident = resolve_service_identity(
        {"image": "goblin-control:local", "user": "0:0"},
        image_config_user=lambda _: "10001:10001",
        image_id_as=id_as,
    )
    assert ident == ServiceIdentity(uid=0, primary_gid=0, supplementary_gids=())