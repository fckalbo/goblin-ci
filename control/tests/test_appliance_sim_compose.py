from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FRAGMENT = REPO / "deploy" / "appliance" / "goblin.compose.yml"


def _services_section(text: str) -> str:
    match = re.search(r"(?ms)^services:\n(.*?)^networks:", text)
    assert match, "fragment must declare services: and networks:"
    return match.group(1)


def test_fragment_every_service_has_explicit_user() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    section = _services_section(text)
    names = [m.group(1) for m in re.finditer(r"(?m)^  (goblin-[a-z-]+):\n", section)]
    assert names, "expected goblin-* services in fragment"
    for name in names:
        block = _service_block(section, name)
        assert re.search(r"(?m)^    user:", block), f"{name} missing user:"


def test_fragment_mount_contract() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    assert "goblin-runner-sock:" in text
    assert "goblin-control-sock:" in text
    assert "GOBLIN_FIREWALL_HOST_DIR_HOST" in text
    assert "/run/goblin/appliance.env" not in text
    assert "GOBLIN_TLS_CERT_HOST" in text
    assert "/run/goblin-fw" in text
    assert "goblin-runner:" in text and 'network_mode: "none"' in text
    assert "/var/run/docker.sock" in text
    proxy_idx = text.index("  goblin-proxy:\n    image:")
    turn_idx = text.index("  goblin-turn:\n")
    proxy_section = text[proxy_idx:turn_idx]
    assert "goblin-control-sock" in proxy_section
    assert "goblin-runner-sock" not in proxy_section


def _service_block(text: str, name: str) -> str:
    starts = list(re.finditer(r"(?m)^  (goblin-[a-z-]+):\n", text))
    for i, match in enumerate(starts):
        if match.group(1) == name:
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            return text[match.start() : end]
    raise AssertionError(f"missing service {name}")


def test_fragment_cap_drop_and_no_new_privileges() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    for name in ("goblin-control", "goblin-runner", "goblin-proxy", "goblin-turn"):
        block = _service_block(text, name)
        assert "cap_drop:" in block, name
        assert "- ALL" in block, name
        assert "no-new-privileges:true" in block, name


_NET_BIND_FILE_CAP_SERVICES = {
    "goblin-proxy": "Caddy /usr/bin/caddy file cap_net_bind_service",
    "goblin-turn": "coturn /usr/bin/turnserver file cap_net_bind_service",
}


def test_fragment_net_bind_service_file_cap_rule() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    for name, reason in _NET_BIND_FILE_CAP_SERVICES.items():
        block = _service_block(text, name)
        has_cap_add = "cap_add:" in block and "NET_BIND_SERVICE" in block
        stripped_image = "setcap -r" in block and "build:" in block
        assert has_cap_add or stripped_image, (
            f"{name} must cap_add NET_BIND_SERVICE or strip file caps via local build ({reason})"
        )


def test_fragment_proxy_non_root_with_control_group() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    block = _service_block(text, "goblin-proxy")
    assert "GOBLIN_PROXY_UID" in block
    assert "group_add:" in block
    assert "GOBLIN_CONTROL_UID" in block
    assert "tmpfs:" in block and "uid=${GOBLIN_PROXY_UID" in block


def test_fragment_proxy_dual_network() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    block = _service_block(text, "goblin-proxy")
    assert "goblin-sessions:" in block
    assert "GOBLIN_PROXY_IP" in block
    assert "goblin-hop:" in block
    assert "GOBLIN_HOP_PROXY_IP" in block


def test_fragment_turn_rendered_by_control_image() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    assert "goblin-turn-render:" in text
    block = _service_block(text, "goblin-turn-render")
    assert "GOBLIN_CONTROL_IMAGE" in block
    assert "control.turn" in block
    assert "GOBLIN_TURN_RENDER_CONTAINER" in block
    turn = _service_block(text, "goblin-turn")
    assert "turn-entrypoint.sh" not in turn
    assert "goblin-turn-config" in turn
    assert "GOBLIN_CONTROL_UID" in turn and "group_add:" in turn


def test_fragment_volume_init_chowns_turn_config() -> None:
    text = FRAGMENT.read_text(encoding="utf-8")
    block = _service_block(text, "goblin-volume-init")
    assert "GOBLIN_VOLUME_INIT_CONTAINER" in block
    assert "goblin-turn-config" in block
    assert "/turn-out" in block
    assert "goblin-start-url-overlays" in block
    assert "/overlay-out" in block
    assert "chown 10001:10001" in block and "/turn-out" in block


def test_sim_runs_filecap_preflight() -> None:
    sim = (REPO / "scripts" / "appliance-sim.sh").read_text(encoding="utf-8")
    assert "appliance_filecap_preflight" in sim
    assert "run_filecap_preflight" in sim


def test_sim_builds_appliance_images_sequentially() -> None:
    sim = (REPO / "scripts" / "appliance-sim.sh").read_text(encoding="utf-8")
    assert "compose build goblin-control" in sim
    assert "compose build goblin-runner" in sim
    assert "compose build goblin-control goblin-runner" not in sim


def test_sim_overlay_pattern_firewall_host_dir() -> None:
    sim = (REPO / "scripts" / "appliance-sim-write-env.sh").read_text(encoding="utf-8")
    assert "GOBLIN_FIREWALL_HOST_DIR_HOST=$SIM_DIR/fw" in sim
    assert "GOBLIN_TLS_CERT_HOST=" in sim
    overlay = (REPO / "scripts" / "appliance-sim.sh").read_text(encoding="utf-8")
    assert "wait_stack_ready" in overlay
    assert "goblin-runner-sock:" in overlay
    vol_block = overlay.split("volumes:")[-1]
    assert "goblin-runner-sock:" in vol_block
    assert not re.search(r"^\s+goblin-run:\s*$", vol_block, re.MULTILINE)