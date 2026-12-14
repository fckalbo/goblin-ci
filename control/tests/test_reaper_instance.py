from __future__ import annotations

from control import db
from control.docker_runner import ContainerSpec
from control.reaper import reap_once
from control.tests.conftest import BIND, _settings, _seed_catalog_images
from control.tests.conftest import FakeRunner


def _firefox_spec(session_id: str, *, instance_id: str | None) -> ContainerSpec:
    labels = {"goblin.session": session_id}
    if instance_id:
        labels["goblin.instance"] = instance_id
    return ContainerSpec(
        session_id=session_id,
        image_ref="ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3",
        image_id="firefox",
        bind_ip=BIND,
        http_port=9001,
        udp_port=52001,
        session_password="pw",
        shm_size=512 * 1024 * 1024,
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        labels=labels,
    )


def test_two_instances_do_not_reap_each_other(tmp_path) -> None:
    settings = _settings(tmp_path)
    conn = db.connect(settings.goblin_db_path)
    a = _seed_catalog_images(FakeRunner(instance_id="instance-a"))
    b = _seed_catalog_images(FakeRunner(instance_id="instance-b"))
    spec_b = _firefox_spec("gbl_foreign00000001", instance_id="instance-b")
    b.add_foreign_session(spec_b)
    n = reap_once(conn, a, instance_id="instance-a", audit_path=settings.goblin_audit_path)
    assert n == 0
    assert b.foreign


def test_foreign_unlabelled_left_alone(tmp_path) -> None:
    settings = _settings(tmp_path)
    conn = db.connect(settings.goblin_db_path)
    runner = _seed_catalog_images(FakeRunner(instance_id="mine"))
    spec = _firefox_spec("gbl_foreign00000002", instance_id=None)
    runner.add_foreign_session(spec)
    n = reap_once(conn, runner, instance_id="mine", audit_path=settings.goblin_audit_path)
    assert n == 0
    assert runner.foreign


def test_unlabelled_in_db_adopted_and_reaped(tmp_path) -> None:
    settings = _settings(tmp_path)
    conn = db.connect(settings.goblin_db_path)
    runner = _seed_catalog_images(FakeRunner(instance_id="mine"))
    sid = "gbl_legacy00000001"
    spec = _firefox_spec(sid, instance_id=None)
    cid = runner.start(spec)
    db.insert_session(
        conn,
        {
            "id": sid,
            "image_id": "firefox",
            "connect_url": "http://x",
            "status": "dead",
            "off_path": False,
            "policy_json": "{}",
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2026-01-01T00:30:00Z",
            "container_id": cid,
        },
    )
    n = reap_once(conn, runner, instance_id="mine", audit_path=settings.goblin_audit_path)
    assert n >= 1
    assert cid not in runner.started