from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from control.appliance_sim_logs import capture_compose_project_logs, compose_ps_rows


def test_compose_ps_rows_uses_docker_compose(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(cmd))
        class P:
            returncode = 0
            stdout = '{"Name":"goblin-sim-proxy","State":"running","ExitCode":0}\n'
            stderr = ""

        return P()

    env = tmp_path / "sim.env"
    env.write_text("COMPOSE_PROJECT_NAME=goblin-sim\n", encoding="utf-8")
    with patch("control.appliance_sim_logs.subprocess.run", fake_run):
        rows = compose_ps_rows([str(tmp_path / "a.yml"), str(tmp_path / "b.yml")], str(env), "goblin-sim")
    assert len(rows) == 1
    assert calls
    assert calls[0][:3] == ["docker", "compose", "-p"]


def test_capture_compose_writes_log_files(tmp_path: Path) -> None:
    dest = tmp_path / "out"
    rows = [{"Name": "goblin-sim-control", "State": "running", "ExitCode": 0}]

    def fake_ps(*_a, **_k):
        return rows

    with (
        patch("control.appliance_sim_logs.compose_ps_rows", fake_ps),
        patch("control.appliance_sim_logs.save_container_logs") as slog,
        patch("control.appliance_sim_logs.save_container_inspect") as sins,
    ):
        capture_compose_project_logs(dest, ["a.yml"], str(tmp_path / "x.env"), "proj")
    assert slog.call_count == 1
    assert sins.call_count == 1