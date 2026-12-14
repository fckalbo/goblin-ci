"""Capacity, lifecycle, logs, and memory live checks."""

from __future__ import annotations

import concurrent.futures
import os
import time
import pytest

from live.conftest import wait_audit
from control.catalog import image_pull_ref as catalog_pull_ref
from live.helpers import (
    cgroup_memory_peak,
    container_for_session,
    create_session,
    docker_client,
    firefox_catalog,
    httpx_response_for_assert,
    inspect_session_container,
    read_control_log,
    wait_running,
)

pytestmark = pytest.mark.live


def test_fill_firefox_until_refused_then_delete_all(operator, live_cfg, session_tracker) -> None:
    admitted: list[str] = []
    refusal = None
    for _ in range(64):
        r = create_session(operator, url="https://example.com")
        if r.status_code == 201:
            sid = r.json()["id"]
            admitted.append(sid)
            session_tracker.append(sid)
            continue
        if r.status_code == 429:
            refusal = r.json().get("detail", r.json())
            break
        pytest.fail(f"unexpected status {r.status_code}: {httpx_response_for_assert(r)}")
    assert refusal is not None
    detail = refusal.get("detail")
    if isinstance(detail, dict):
        reason = detail.get("reason")
    else:
        reason = refusal.get("reason")
    assert reason in {"ram", "cpu", "max_sessions"}
    ov = operator.get("/v1/overview").json()
    reserved = int(ov.get("ram_reserved_mib") or 0)
    import os

    limit = int(os.environ.get("GOBLIN_FIREFOX_LIMIT_MIB") or "2560")
    assert reserved >= len(admitted) * limit
    for sid in admitted:
        operator.delete(f"/v1/sessions/{sid}")
    deadline = time.time() + 60
    while time.time() < deadline:
        if operator.get("/v1/overview").json().get("active", 1) == 0:
            break
        time.sleep(1.0)
    assert operator.get("/v1/overview").json().get("active") == 0
    for sid in admitted:
        session_tracker.remove(sid)


def test_parallel_creates_unique_ports_within_seats_left(operator, session_tracker) -> None:
    from urllib.parse import urlparse

    ov = operator.get("/v1/overview").json()
    seats = int((ov.get("seats_left") or {}).get("firefox") or 0)
    if seats < 1:
        pytest.skip(f"no firefox seats reported (seats_left={seats})")
    n = seats

    def work() -> tuple[int, dict | None]:
        r = create_session(operator)
        if r.status_code == 201:
            return 201, r.json()
        return r.status_code, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=n) as pool:
        outcomes = list(pool.map(lambda _: work(), range(n)))
    created = [body for code, body in outcomes if code == 201 and body]
    for body in created:
        session_tracker.append(body["id"])
    assert len(created) <= seats
    from live.helpers import load_config

    proxy_on = load_config().proxy_enabled
    if not proxy_on:
        http_ports = {urlparse(b["connect_url"]).port for b in created if b.get("connect_url")}
        assert len(http_ports) == len(created)
    udp_ports: set[int] = set()
    for body in created:
        bindings = (
            inspect_session_container(body["id"]).get("HostConfig", {}).get("PortBindings") or {}
        )
        for key, vals in bindings.items():
            if "/udp" in key and vals:
                udp_ports.add(int(vals[0]["HostPort"]))
    assert len(udp_ports) == len(created)


def test_delete_removes_container_within_20s_idempotent(operator, session_tracker) -> None:
    r = create_session(operator)
    assert r.status_code == 201
    sid = r.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    cid = inspect_session_container(sid).get("Id")
    operator.delete(f"/v1/sessions/{sid}")
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            docker_client().containers.get(cid)
            time.sleep(0.5)
        except Exception:
            break
    else:
        pytest.fail("container still present after delete")
    r2 = operator.delete(f"/v1/sessions/{sid}")
    assert r2.status_code == 200
    assert r2.json().get("status") == "dead"
    session_tracker.remove(sid)


def test_orphan_container_reaped_with_audit(operator, live_cfg) -> None:
    img = firefox_catalog(live_cfg)
    ref = catalog_pull_ref(img)
    client = docker_client()
    from control.sim_lab import ORPHAN_TEST_CONTAINER_NAME, orphan_test_container_labels

    name = ORPHAN_TEST_CONTAINER_NAME
    foreign_name = f"{name}-foreign"
    farm_inst = (os.environ.get("GOBLIN_INSTANCE_ID") or "").strip()
    if not farm_inst:
        pytest.skip("GOBLIN_INSTANCE_ID required for labelled orphan test")
    labelled = None
    foreign = None

    def _cleanup() -> None:
        for obj in (labelled, foreign):
            if obj is None:
                continue
            try:
                obj.remove(force=True)
            except Exception:
                pass
        for cname in (name, foreign_name):
            try:
                client.containers.get(cname).remove(force=True)
            except Exception:
                pass

    try:
        for cname in (name, foreign_name):
            try:
                client.containers.get(cname).remove(force=True)
            except Exception:
                pass
        labelled = client.containers.run(
            ref,
            detach=True,
            name=name,
            labels=orphan_test_container_labels(instance_id=farm_inst),
            network=live_cfg.session_network,
            environment={"NEKO_MEMBER_PROVIDER": "object"},
        )
        foreign = client.containers.run(
            ref,
            detach=True,
            name=foreign_name,
            labels={"goblin.session": "gbl_orphan_foreign"},
            network=live_cfg.session_network,
            environment={"NEKO_MEMBER_PROVIDER": "object"},
        )
        wait_s = 3 * max(2, live_cfg.reaper_seconds) + 2
        time.sleep(wait_s)
        assert not [
            c
            for c in client.containers.list(all=True, filters={"label": "goblin.session=gbl_orphan_test"})
            if c.status == "running"
        ]
        entry = wait_audit(operator, "session.destroy", reason="orphan", timeout=wait_s + 30)
        assert entry.get("reason") == "orphan"
        foreign.reload()
        assert foreign.status == "running"
    finally:
        _cleanup()


def test_docker_kill_session_becomes_dead_crash_in_audit(operator, session_tracker) -> None:
    r = create_session(operator)
    assert r.status_code == 201
    sid = r.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    container_for_session(sid).kill()
    deadline = time.time() + 90
    while time.time() < deadline:
        row = next((s for s in operator.get("/v1/sessions", params={"include_dead": True}).json().get("sessions") or [] if s["id"] == sid), None)
        if row and row.get("status") == "dead":
            break
        time.sleep(1.0)
    else:
        pytest.fail("session not dead after kill")
    wait_audit(operator, "session.destroy", reason="crash", timeout=60)
    session_tracker.remove(sid)


def test_control_log_has_no_traceback_or_interface_error(live_cfg, operator) -> None:
    _ = operator
    text = read_control_log(live_cfg).lower()
    if not text:
        pytest.skip("no control log available")
    for bad in ("traceback", "interfaceerror", "indexerror"):
        assert bad not in text, f"found {bad!r} in control log"


def test_session_cgroup_memory_no_oom_kill(operator, session_tracker) -> None:
    r = create_session(operator)
    assert r.status_code == 201
    sid = r.json()["id"]
    session_tracker.append(sid)
    wait_running(operator, sid)
    cid = inspect_session_container(sid)["Id"]
    peak, oom = cgroup_memory_peak(cid)
    if peak == 0 and oom == 0:
        pytest.skip("cgroup memory stats unavailable on this host")
    assert oom == 0, f"oom_kill={oom} peak={peak}"