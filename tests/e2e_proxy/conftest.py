"""Session-scoped e2e run id, stale purge, and failure diagnostics."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from tests.e2e_proxy.diagnostics import attach_failure_diagnostics
from tests.e2e_proxy.docker_neko import docker_available
from tests.e2e_proxy.e2e_context import e2e_instance_id, new_e2e_run_id, set_e2e_run_id
from tests.e2e_proxy.teardown import purge_leftover_e2e_labeled

logger = logging.getLogger(__name__)


@pytest.fixture(scope="session")
def e2e_run_id() -> str:
    rid = new_e2e_run_id()
    set_e2e_run_id(rid)
    iid = e2e_instance_id()
    os.environ["GOBLIN_INSTANCE_ID"] = iid
    logger.info("e2e run id=%s instance_id=%s", rid, iid)
    return rid


@pytest.fixture(scope="session")
def e2e_instance(e2e_run_id: str) -> str:
    del e2e_run_id
    return e2e_instance_id()


@pytest.fixture(scope="session", autouse=True)
def _e2e_purge_before_session(e2e_run_id: str) -> None:
    del e2e_run_id
    if not docker_available():
        return
    import docker

    client = docker.from_env()
    removed = purge_leftover_e2e_labeled(client)
    if removed:
        logger.warning("e2e pre-session purge: %s", removed)


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" or not rep.failed:
        return
    if "e2e_proxy" not in getattr(item, "keywords", {}):
        return
    ctx = item.funcargs.get("e2e_failure_ctx")
    if not isinstance(ctx, dict):
        return
    try:
        extra = ctx.get("diag_snapshot")
        if not extra:
            extra = attach_failure_diagnostics(ctx)
        if extra:
            rep.sections.append(("e2e proxy diagnostics (redacted)", extra))
    except Exception as exc:
        rep.sections.append(("e2e proxy diagnostics", f"collect failed: {exc}"))


@pytest.fixture
def e2e_failure_ctx() -> dict:
    """Tests populate paths and docker handles for failure bundles."""
    return {
        "caddyfile": None,
        "routes_file": None,
        "network_name": None,
        "bridge_dev": None,
        "control_socket": None,
        "control_unix_thread": None,
        "control_tcp_thread": None,
        "control_started_at_monotonic": None,
        "control_startup_notes": [],
        "control_last_probe": None,
        "caddy_pid": None,
        "container_ids": [],
        "docker_client": None,
        "diag_snapshot": None,
        "target_ip": None,
        "health_url": None,
        "subnet": None,
        "connectivity_capture": None,
        "container_capture": None,
        "session_id": None,
        "focus_container_id": None,
        "test_started_at": None,
        "control_log_buffer": None,
    }