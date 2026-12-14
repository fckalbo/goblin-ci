from __future__ import annotations

from control import db
from control.docker_runner import ContainerSpec
from control.appliance import owner_hash, owner_pepper
from control.owner import reuse_running_session
from control.session_restore import reconcile_live_sessions, reserved_http_ports
from control.tests.conftest import BIND, FakeRunner, _settings, _seed_catalog_images


def _spec(sid: str, *, instance_id: str, http: int) -> ContainerSpec:
    return ContainerSpec(
        session_id=sid,
        image_ref="ghcr.io/m1k1o/neko/firefox@sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3",
        image_id="firefox",
        bind_ip=BIND,
        http_port=http,
        udp_port=http - 9000 + 52000,
        session_password="pw",
        shm_size=512 * 1024 * 1024,
        network="goblin-sessions",
        mem_limit_mib=1536,
        cpus=1.5,
        pids_limit=1024,
        labels={
            "goblin.session": sid,
            "goblin.instance": instance_id,
            "goblin.image_id": "firefox",
        },
    )


def test_reserved_http_ports_includes_live_container(tmp_path) -> None:
    settings = _settings(tmp_path)
    store = db.connect(settings.goblin_db_path)
    runner = _seed_catalog_images(FakeRunner(instance_id="inst-a"))
    spec = _spec("gbl_portscan000001", instance_id="inst-a", http=9011)
    cid = runner.start(spec)
    ports = reserved_http_ports(store, runner, instance_id="inst-a")
    assert 9011 in ports
    assert cid in runner.started


def test_reconcile_revives_dead_row_for_live_container(tmp_path, monkeypatch) -> None:
    settings = _settings(tmp_path, goblin_appliance=True, goblin_owner_key="a" * 32)
    store = db.connect(settings.goblin_db_path)
    runner = _seed_catalog_images(FakeRunner(instance_id="inst-a"))
    sid = "gbl_reconcile00001"
    cid = runner.start(_spec(sid, instance_id="inst-a", http=9020))
    owner = "reuse-after-restart"
    owner_digest = owner_hash(owner, key=owner_pepper(settings))
    db.insert_session(
        store,
        {
            "id": sid,
            "image_id": "firefox",
            "connect_url": "https://x/s/",
            "status": "dead",
            "off_path": False,
            "policy_json": "{}",
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2026-01-01T00:30:00Z",
            "container_id": cid,
            "http_port": 9020,
            "udp_port": 52220,
            "owner_hash": owner_digest[:64],
        },
    )
    n = reconcile_live_sessions(store, runner, instance_id="inst-a")
    assert n >= 1
    row = db.get_session(store, sid)
    assert row and row["status"] == "running"
    assert row.get("container_id") == cid

    from control.tickets import TicketStore

    tickets = TicketStore(store, pepper=settings.ticket_pepper, ttl_seconds=120)
    reused = reuse_running_session(
        settings=settings,
        store=store,
        tickets=tickets,
        owner=owner,
        connect_builder=lambda *_a, **_kw: "https://x/",
    )
    assert reused is not None
    assert reused.get("id") == sid
    assert reused.get("reused") is True