from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_control_dockerfile_volume_ownership() -> None:
    text = (REPO / "deploy/appliance/Dockerfile.control").read_text(encoding="utf-8")
    assert "10001" in text and "/app/deploy/routes" in text and "/run/goblin-proxy" in text


def test_runner_dockerfile_socket_dir() -> None:
    text = (REPO / "deploy/appliance/Dockerfile.runner").read_text(encoding="utf-8")
    assert "10002:10010" in text and "/run/goblin" in text and "2770" in text


def test_runner_dockerfile_private_state_dir() -> None:
    text = (REPO / "deploy/appliance/Dockerfile.runner").read_text(encoding="utf-8")
    assert "GOBLIN_RUNNER_STATE_DIR=/var/lib/goblin-runner" in text
    assert "/var/lib/goblin-runner" in text
    assert "0700" in text
    assert "10002:10002" in text


def test_compose_runner_no_full_state_mount() -> None:
    text = (REPO / "deploy/appliance/goblin.compose.yml").read_text(encoding="utf-8")
    start = text.index("\n  goblin-runner:\n    image:")
    end = text.index("\n  goblin-proxy:\n    image:")
    run = text[start:end]
    assert "goblin-state:/data" not in run
    assert "goblin-start-url-overlays" in run
    assert "goblin-runner-state:/var/lib/goblin-runner" in run


def test_compose_only_runner_mounts_runner_state_volume() -> None:
    text = (REPO / "deploy/appliance/goblin.compose.yml").read_text(encoding="utf-8")
    runner = text.split("\n  goblin-runner:")[1].split("\n  goblin-proxy:")[0]
    assert "goblin-runner-state" in runner
    for marker in (
        "\n  goblin-control:",
        "\n  goblin-proxy:",
        "\n  goblin-turn:",
        "\n  goblin-turn-render:",
        "\n  goblin-volume-init:",
    ):
        start = text.index(marker)
        nxt = text.find("\n  goblin-", start + 8)
        block = text[start:nxt] if nxt > 0 else text[start : start + 1200]
        assert "goblin-runner-state" not in block, marker