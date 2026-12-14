from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deploy/appliance/goblin.compose.yml"
SIM = REPO / "scripts/appliance-sim.sh"
EXAMPLE = REPO / "deploy/appliance/example.env"


def _required_vars(text: str) -> set[str]:
    return set(re.findall(r"\$\{([A-Z0-9_]+):\?", text))


def test_sim_env_covers_compose_required() -> None:
    compose = COMPOSE.read_text(encoding="utf-8")
    required = _required_vars(compose)
    sim = SIM.read_text(encoding="utf-8")
    example = EXAMPLE.read_text(encoding="utf-8")
    combined = sim + "\n" + example
    missing = [v for v in sorted(required) if v not in combined and f"{v}=" not in combined]
    assert not missing, f"sim/example missing compose vars: {missing}"


def test_unified_turn_relay_names() -> None:
    compose = COMPOSE.read_text(encoding="utf-8")
    assert "GOBLIN_TURN_RELAY_PORT_MIN" in compose
    assert "GOBLIN_TURN_RELAY_MIN" not in compose
    assert "GOBLIN_TURN_RELAY_PORT_MIN" in SIM.read_text(encoding="utf-8")