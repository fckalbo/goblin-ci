"""Per-pytest-session e2e harness label (goblin.e2e=<run id>)."""

from __future__ import annotations

import secrets

E2E_LABEL_KEY = "goblin.e2e"

_run_id: str = ""


def new_e2e_run_id() -> str:
    return secrets.token_hex(8)


def set_e2e_run_id(run_id: str) -> None:
    global _run_id
    _run_id = (run_id or "").strip()


def get_e2e_run_id() -> str:
    return _run_id


def e2e_labels() -> dict[str, str]:
    rid = get_e2e_run_id()
    if not rid:
        return {}
    return {E2E_LABEL_KEY: rid}


def e2e_instance_id() -> str:
    """Distinct from the farm control so instance-scoped reaper leaves harness Neko alone."""
    rid = get_e2e_run_id()
    if not rid:
        return ""
    return f"e2e-{rid}"