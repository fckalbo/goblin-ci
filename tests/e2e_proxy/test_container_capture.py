"""Offline tests for container capture."""

from __future__ import annotations

from subprocess import CompletedProcess
from unittest.mock import MagicMock

from tests.e2e_proxy.container_capture import (
    capture_neko_container_bundle,
    docker_events_for_container,
    grep_farm_audit_for_session,
)
from tests.e2e_proxy.container_ready import bridge_has_slave


def test_capture_container_missing() -> None:
    client = MagicMock()
    client.containers.get.side_effect = Exception("No such container: gone")
    text = capture_neko_container_bundle(docker_client=client, container_id="gone")
    text2 = capture_neko_container_bundle(docker_client=None, container_id=None)
    assert "missing" in text.lower() or "gone" in text.lower()
    assert "missing" in text2.lower()


def test_capture_container_state_fields() -> None:
    client = MagicMock()
    client.containers.get.return_value.reload = lambda: None
    client.containers.get.return_value.attrs = {
        "Id": "abc",
        "Name": "/goblin-gbl_test",
        "RestartCount": 0,
        "State": {
            "Status": "exited",
            "ExitCode": 137,
            "OOMKilled": True,
            "Error": "",
            "StartedAt": "2026-01-01T00:00:00Z",
            "FinishedAt": "2026-01-01T00:00:01Z",
        },
        "NetworkSettings": {"Networks": {"net1": {"IPAddress": "172.31.62.5"}}},
    }
    client.containers.get.return_value.logs.return_value = b"oom\n"
    text = capture_neko_container_bundle(
        docker_client=client,
        container_id="abc123",
        session_id="gbl_test",
        since_unix=1_700_000_000,
    )
    assert "OOMKilled" in text
    assert "ExitCode" in text
    assert "docker events" in text


def test_docker_events_uses_run_cmd(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str]) -> CompletedProcess[str]:
        calls.append(cmd)
        return CompletedProcess(cmd, 0, "2026-01-01T00:00:01 start container", "")

    monkeypatch.setattr("tests.e2e_proxy.container_capture.run_cmd", fake_run)
    out = docker_events_for_container("deadbeef0123", since_unix=1_700_000_000)
    assert "start container" in out
    assert calls and calls[0][0] == "docker"


def test_grep_farm_audit_matches_session(tmp_path) -> None:
    audit = tmp_path / "audit.jsonl"
    audit.write_text(
        '\n'.join(
            [
                '{"action":"session.create","session_id":"gbl_other"}',
                '{"action":"session.destroy","session_id":"gbl_abc123","reason":"orphan","source":"reaper"}',
            ]
        ),
        encoding="utf-8",
    )
    text = grep_farm_audit_for_session("gbl_abc123", audit_path=audit)
    assert "orphan" in text
    assert "reaper" in text
    assert "gbl_other" not in text


def test_capture_includes_farm_audit_when_container_gone(tmp_path) -> None:
    audit = tmp_path / "farm.jsonl"
    audit.write_text(
        '{"action":"session.destroy","session_id":"gbl_dead01","reason":"orphan","source":"reaper"}\n',
        encoding="utf-8",
    )
    client = MagicMock()
    client.containers.get.side_effect = Exception("No such container")
    text = capture_neko_container_bundle(
        docker_client=client,
        container_id="cid1",
        session_id="gbl_dead01",
        farm_audit_path=audit,
    )
    assert "farm audit grep" in text
    assert "orphan" in text


def test_bridge_has_slave(monkeypatch) -> None:
    def fake_run(cmd: list[str]) -> CompletedProcess[str]:
        return CompletedProcess(cmd, 0, "veth1: state UP master gbl-e2e-aa", "")

    monkeypatch.setattr("tests.e2e_proxy.container_ready.run_cmd", fake_run)
    assert bridge_has_slave("gbl-e2e-aa") is True
    assert bridge_has_slave("other") is False