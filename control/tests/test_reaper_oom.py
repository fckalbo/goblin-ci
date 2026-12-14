from __future__ import annotations

from pathlib import Path

from control import db
from control.docker_runner import FakeRunner, OomSnapshot
from control.reaper import reap_once


class OomRunner(FakeRunner):
    def __init__(self, snap: OomSnapshot) -> None:
        super().__init__()
        self._snap = snap

    def oom_snapshot(self, container_id: str) -> OomSnapshot:
        return self._snap

    def alive(self, container_id: str) -> bool:
        return True


def test_reaper_audits_oom_once(tmp_path: Path) -> None:
    database = db.connect(tmp_path / "s.db")
    audit = tmp_path / "audit.jsonl"
    runner = OomRunner(OomSnapshot(oom_killed=False, oom_kill_count=2))
    db.insert_session(
        database,
        {
            "id": "gbl_oom1",
            "image_id": "firefox",
            "connect_url": "http://x/",
            "status": "running",
            "off_path": False,
            "policy_json": "{}",
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2099-01-01T00:00:00Z",
            "container_id": "fake-1",
        },
    )
    reap_once(database, runner, instance_id=runner._instance_id, audit_path=audit)
    row = db.get_session(database, "gbl_oom1")
    assert row is not None
    assert int(row.get("oom_events") or 0) == 2
    text = audit.read_text(encoding="utf-8")
    assert "session.oom" in text
    reap_once(database, runner, instance_id=runner._instance_id, audit_path=audit)
    assert audit.read_text(encoding="utf-8").count("session.oom") == 1