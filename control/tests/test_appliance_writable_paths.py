from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_control_writes_under_declared_mounts() -> None:
    text = (REPO / "deploy/appliance/Dockerfile.control").read_text(encoding="utf-8")
    compose = (REPO / "deploy/appliance/goblin.compose.yml").read_text(encoding="utf-8")
    assert "GOBLIN_AUDIT_PATH=/data/audit.jsonl" in text
    assert "GOBLIN_DB_PATH=/data/sessions.db" in text
    ctrl = compose.split("  goblin-control:")[1].split("  goblin-runner:")[0]
    for mount in ("/data", "/app/deploy/routes", "/run/goblin", "/run/goblin-proxy", "/run/goblin-fw"):
        assert mount in ctrl or "goblin-state" in ctrl