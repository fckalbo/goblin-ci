from __future__ import annotations

from control.appliance_filecap_preflight import (
    bounding_cap_set,
    check_compose_config,
    check_service_filecaps,
    file_caps_on_path,
    linux_cap_token_to_docker,
    parse_getcap_output,
)


def test_parse_getcap_net_bind() -> None:
    caps = parse_getcap_output("/usr/bin/turnserver = cap_net_bind_service=ep\n")
    assert caps == frozenset({"NET_BIND_SERVICE"})


def test_linux_cap_token_to_docker() -> None:
    assert linux_cap_token_to_docker("cap_net_bind_service") == "NET_BIND_SERVICE"


def test_bounding_cap_drop_all_empty_add() -> None:
    assert bounding_cap_set({"cap_drop": ["ALL"], "cap_add": []}) == frozenset()


def test_turn_missing_cap_add_flags() -> None:
    cfg = {
        "services": {
            "goblin-turn": {
                "image": "coturn/coturn:4.6.2",
                "cap_drop": ["ALL"],
                "command": ["turnserver", "-c", "/etc/coturn/turnserver.conf"],
            }
        }
    }

    def caps(_image: str, path: str) -> frozenset[str]:
        if path == "/usr/bin/turnserver":
            return frozenset({"NET_BIND_SERVICE"})
        return frozenset()

    violations = check_compose_config(cfg, file_caps_on_path_fn=caps, image_config_fn=lambda _i: {})
    assert len(violations) == 1
    assert "NET_BIND_SERVICE" in violations[0].detail
    assert "126" in violations[0].detail


def test_turn_with_cap_add_passes() -> None:
    svc = {
        "image": "coturn/coturn:4.6.2",
        "cap_drop": ["ALL"],
        "cap_add": ["NET_BIND_SERVICE"],
        "command": ["turnserver", "-n"],
    }

    def caps(_image: str, path: str) -> frozenset[str]:
        if path == "/usr/bin/turnserver":
            return frozenset({"NET_BIND_SERVICE"})
        return frozenset()

    assert (
        check_service_filecaps(
            "goblin-turn", svc, file_caps_on_path_fn=caps, image_config_fn=lambda _i: {}
        )
        == []
    )


def test_python_service_skips_probes() -> None:
    svc = {
        "image": "goblin-control:local",
        "cap_drop": ["ALL"],
        "command": ["python", "-m", "control.turn"],
    }
    called: list[str] = []

    def caps(image: str, path: str) -> frozenset[str]:
        called.append(path)
        return frozenset()

    assert (
        check_service_filecaps(
            "goblin-turn-render", svc, file_caps_on_path_fn=caps, image_config_fn=lambda _i: {}
        )
        == []
    )
    assert called == []


def test_file_caps_on_path_uses_extract_and_host_getcap() -> None:
    seen: list[tuple[str, str]] = []

    def extract(image: str, path: str) -> bytes | None:
        seen.append((image, path))
        return b"\x7fELF"

    def getcap(path: str) -> str:
        assert path
        return f"{path} = cap_net_bind_service=ep"

    caps = file_caps_on_path("img:local", "/usr/bin/caddy", extract_binary=extract, host_getcap=getcap)
    assert caps == frozenset({"NET_BIND_SERVICE"})
    assert seen == [("img:local", "/usr/bin/caddy")]