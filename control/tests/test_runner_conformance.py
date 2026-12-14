from __future__ import annotations

import inspect

from control.docker_runner import DockerRunner, FakeRunner
from control.microvm import MicroVMRunner
from control.runner_client import RunnerClient


def _public_methods(cls: type) -> dict[str, inspect.Signature]:
    out: dict[str, inspect.Signature] = {}
    for name, member in inspect.getmembers(cls):
        if name.startswith("_"):
            continue
        if not callable(member) or isinstance(cls.__dict__.get(name), property):
            continue
        out[name] = inspect.signature(member)
    return out


_RUNNER_CORE = frozenset(
    {
        "start",
        "stop",
        "alive",
        "image_status",
        "pull",
        "list_session_containers",
        "read_image_file",
        "oom_snapshot",
        "neko_http_base",
    }
)


def test_runner_client_matches_session_runner_surface() -> None:
    docker_sigs = {n: _public_methods(DockerRunner)[n] for n in _RUNNER_CORE}
    client_sigs = {n: _public_methods(RunnerClient)[n] for n in _RUNNER_CORE}
    assert client_sigs == docker_sigs


def test_microvm_runner_matches_list_sessions_signature() -> None:
    assert (
        inspect.signature(MicroVMRunner.list_session_containers)
        == inspect.signature(DockerRunner.list_session_containers)
    )