"""Session container inspect checks."""

from __future__ import annotations

import pytest

from control.catalog import image_pull_ref
from control.neko_policy import SESSION_USERNAME
from live.helpers import (
    DOC_CAP_ADD,
    MULTIUSER_PREFIX,
    V2_KEYS,
    firefox_catalog,
    inspect_session_container,
)

pytestmark = pytest.mark.live


def test_image_reference_is_digest_pinned_equals_catalog(firefox_session, live_cfg) -> None:
    from live.helpers import docker_client

    img = firefox_catalog(live_cfg)
    expected = image_pull_ref(img)
    attrs = inspect_session_container(firefox_session["id"])
    image_id = str(attrs.get("Image") or "")
    dimg = docker_client().images.get(image_id)
    digests = list(dimg.attrs.get("RepoDigests") or [])
    assert digests, "expected RepoDigests on session image"
    assert any(expected in d or img["digest"] in d for d in digests)


def test_not_privileged(firefox_session) -> None:
    attrs = inspect_session_container(firefox_session["id"])
    assert attrs.get("HostConfig", {}).get("Privileged") is False


def test_cap_drop_contains_all(firefox_session) -> None:
    drop = attrs_cap_drop(firefox_session)
    assert "ALL" in drop


def test_cap_add_is_documented_five(firefox_session) -> None:
    add = {c.upper() for c in attrs_cap_add(firefox_session)}
    assert add == {c.upper() for c in DOC_CAP_ADD}


def test_no_new_privileges(firefox_session) -> None:
    opts = inspect_session_container(firefox_session["id"]).get("HostConfig", {}).get("SecurityOpt") or []
    assert any("no-new-privileges" in str(o) for o in opts)


def test_no_tls_key_bind_mount_when_proxy(firefox_session) -> None:
    import os

    proxy = (os.environ.get("GOBLIN_PROXY_ENABLED") or "").strip().lower() in {"1", "true", "yes"}
    if not proxy:
        pytest.skip("proxy disabled")
    binds = inspect_session_container(firefox_session["id"]).get("HostConfig", {}).get("Binds") or []
    joined = " ".join(str(b) for b in binds).lower()
    assert ".key" not in joined


def test_no_docker_sock_bind_mount(firefox_session) -> None:
    binds = inspect_session_container(firefox_session["id"]).get("HostConfig", {}).get("Binds") or []
    joined = " ".join(str(b) for b in binds).lower()
    assert "docker.sock" not in joined


def test_attached_to_goblin_sessions_only(firefox_session, live_cfg) -> None:
    nets = inspect_session_container(firefox_session["id"]).get("NetworkSettings", {}).get("Networks") or {}
    assert set(nets.keys()) == {live_cfg.session_network}


def test_memory_limit_and_swap_equal_configured(firefox_session, live_cfg) -> None:
    import os

    limit_mib = int(os.environ.get("GOBLIN_FIREFOX_LIMIT_MIB") or "2560")
    hc = inspect_session_container(firefox_session["id"]).get("HostConfig", {})
    mem = hc.get("Memory") or 0
    swap = hc.get("MemorySwap")
    assert int(mem) == limit_mib * 1024 * 1024
    assert int(swap) == int(mem)


def test_nano_cpus_and_pids_limit_set(firefox_session) -> None:
    hc = inspect_session_container(firefox_session["id"]).get("HostConfig", {})
    assert int(hc.get("NanoCpus") or 0) > 0
    assert int(hc.get("PidsLimit") or 0) > 0


def test_shm_size_at_most_half_memory_limit(firefox_session) -> None:
    hc = inspect_session_container(firefox_session["id"]).get("HostConfig", {})
    mem = int(hc.get("Memory") or 0)
    shm = int(hc.get("ShmSize") or 0)
    assert shm <= mem // 2 or mem == 0


def test_published_ports_bind_goblin_bind_ip_only(firefox_session, live_cfg) -> None:
    import os

    ports = inspect_session_container(firefox_session["id"]).get("NetworkSettings", {}).get("Ports") or {}
    proxy = (os.environ.get("GOBLIN_PROXY_ENABLED") or "").strip().lower() in {"1", "true", "yes"}
    hosts: set[str] = set()
    for key, bindings in ports.items():
        if proxy and key.endswith("/tcp"):
            assert not bindings, f"proxy mode must not publish {key}"
            continue
        if not bindings:
            continue
        for b in bindings:
            hosts.add(str(b.get("HostIp")))
    if hosts:
        assert hosts == {live_cfg.bind_ip}
        assert "0.0.0.0" not in hosts


def test_env_object_member_provider_no_multiuser_or_v2_vars(firefox_session) -> None:
    env_list = inspect_session_container(firefox_session["id"]).get("Config", {}).get("Env") or []
    env = {k: v for item in env_list for k, _, v in [item.partition("=")]}
    assert env.get("NEKO_MEMBER_PROVIDER") == "object"
    assert SESSION_USERNAME in env.get("NEKO_MEMBER_OBJECT_USERS", "")
    for key in env:
        assert not key.startswith(MULTIUSER_PREFIX)
        assert key not in V2_KEYS


def attrs_cap_drop(session: dict) -> list[str]:
    return inspect_session_container(session["id"]).get("HostConfig", {}).get("CapDrop") or []


def attrs_cap_add(session: dict) -> list[str]:
    return inspect_session_container(session["id"]).get("HostConfig", {}).get("CapAdd") or []