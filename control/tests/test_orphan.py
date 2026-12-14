from __future__ import annotations

from datetime import datetime, timezone

from control import db
from control.docker_runner import ContainerSpec, FakeRunner
from control.reaper import reap_once
from control.tests.conftest import BIND, _settings


def test_orphan_container_stopped(settings, tmp_path) -> None:
    conn = db.connect(settings.goblin_db_path)
    from control.tests.conftest import _seed_catalog_images

    runner = FakeRunner()
    runner.local_images["ghcr.io/m1k1o/neko/firefox@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"] = "sha256:fake-orphan"
    spec = ContainerSpec(
        session_id="gbl_orphan00001",
        image_ref="ghcr.io/m1k1o/neko/firefox@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        image_id="firefox",
        bind_ip=BIND,
        http_port=9005,
        udp_port=52005,
        session_password="pw",
        shm_size=512 * 1024 * 1024,
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        labels={"goblin.session": "gbl_orphan00001", "goblin.instance": runner._instance_id},
    )
    cid = runner.start(spec)
    n = reap_once(conn, runner, instance_id=runner._instance_id, audit_path=settings.goblin_audit_path)
    assert n >= 1
    assert cid not in runner.started