from __future__ import annotations

import re
from pathlib import Path

from control.settings import Settings

REPO = Path(__file__).resolve().parents[2]
SIM_ENV_SH = REPO / "scripts" / "appliance-sim-write-env.sh"

# Host-only: compose volume bind sources / host paths; never mapped Settings fields.
HOST_ONLY_KEYS = frozenset(
    {
        "COMPOSE_PROJECT_NAME",
        "GOBLIN_ENV_FILE",
        "GOBLIN_TLS_CERT_HOST",
        "GOBLIN_TLS_KEY_HOST",
        "GOBLIN_TLS_CA_HOST",
        "GOBLIN_TURN_SECRET_FILE_HOST",
        "GOBLIN_FIREWALL_HOST_DIR_HOST",
    }
)

# Container-only in generated sim.env (must not appear as volume bind ${VAR} in compose).
CONTAINER_ONLY_KEYS = frozenset(
    {
        "GOBLIN_TLS_CERT",
        "GOBLIN_TLS_KEY",
        "GOBLIN_TLS_CA",
        "GOBLIN_TURN_SECRET_FILE",
    }
)

def _sim_env_assignments() -> set[str]:
    text = SIM_ENV_SH.read_text(encoding="utf-8")
    block = text.split('cat >"$SIM_ENV" <<EOF', 1)[1].split("EOF", 1)[0]
    keys: set[str] = set()
    for line in block.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]+)=", line)
        if m:
            keys.add(m.group(1))
    return keys


def test_host_only_keys_not_settings_fields() -> None:
    for key in HOST_ONLY_KEYS:
        normalized = key.lower()
        assert normalized not in Settings.model_fields, key


def test_sim_env_host_and_container_keys_disjoint() -> None:
    keys = _sim_env_assignments()
    assert HOST_ONLY_KEYS <= keys
    assert CONTAINER_ONLY_KEYS <= keys
    assert not (HOST_ONLY_KEYS & CONTAINER_ONLY_KEYS)


def test_compose_binds_use_host_only_vars() -> None:
    compose = (REPO / "deploy" / "appliance" / "goblin.compose.yml").read_text(encoding="utf-8")
    for key in CONTAINER_ONLY_KEYS:
        assert not re.search(rf"\${{{re.escape(key)}(:|\}})", compose), (
            f"compose must not interpolate bind/volume source {key}"
        )
    for key in ("GOBLIN_TLS_CERT_HOST", "GOBLIN_TLS_KEY_HOST", "GOBLIN_TURN_SECRET_FILE_HOST"):
        assert key in compose