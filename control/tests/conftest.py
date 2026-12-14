from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.catalog import image_pull_ref
from control.docker_runner import FakeRunner
from control.settings import Settings

TOKEN = "test-operator-token-32chars"
HOP = "test-hop-token-32charactersx"
BIND = "203.0.113.10"
CATALOG = Path(__file__).resolve().parents[2] / "catalog" / "images.json"


def _seed_catalog_images(runner: FakeRunner) -> FakeRunner:
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    for img in data.get("images") or []:
        ref = image_pull_ref(img)
        if ref:
            runner.local_images[ref] = "sha256:fake-seed"
    return runner


@pytest.fixture()
def runner() -> FakeRunner:
    return _seed_catalog_images(FakeRunner())


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    kw: dict[str, object] = dict(
        goblin_bind_ip=BIND,
        goblin_operator_token=TOKEN,
        goblin_hop_token=HOP,
        goblin_max_sessions=100,
        goblin_catalog_path=CATALOG,
        goblin_db_path=tmp_path / "sessions.db",
        goblin_in_container=False,
        goblin_ram_reserve_mib=1024,
        goblin_firefox_limit_mib=1536,
        goblin_chromium_limit_mib=2560,
        goblin_require_session_firewall=False,
        goblin_reaper_seconds=60,
        goblin_enable_tor=False,
        goblin_sandbox="docker",
        goblin_audit_path=tmp_path / "audit.jsonl",
        goblin_state_dir=tmp_path / "var",
        goblin_firewall_host_dir=tmp_path / "fw",
    )
    kw.update(overrides)
    if kw.get("goblin_appliance"):
        kw.setdefault("goblin_docker_gid", 1000)
        kw.setdefault("goblin_session_subnet", "172.30.0.0/24")
        kw.setdefault("goblin_session_ip_range", "172.30.0.128/25")
        kw.setdefault("goblin_proxy_ip", "172.30.0.2")
        kw.setdefault("goblin_control_sessions_ip", "172.30.0.3")
        kw.setdefault("goblin_hop_control_ip", "172.31.1.2")
        kw.setdefault("goblin_hop_subnet", "172.31.1.0/28")
        kw.setdefault("goblin_hop_proxy_ip", "172.31.1.3")
        kw.setdefault("goblin_owner_key", "o" * 32)
    return Settings(**kw)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _clear_host_goblin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("GOBLIN_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return _settings(tmp_path)


@pytest.fixture()
def tor_settings(tmp_path: Path) -> Settings:
    return _settings(tmp_path, goblin_enable_tor=True, goblin_db_path=tmp_path / "tor.db")


@pytest.fixture()
def cap10_settings(tmp_path: Path) -> Settings:
    return _settings(tmp_path, goblin_max_sessions=10, goblin_db_path=tmp_path / "cap10.db")


@pytest.fixture()
def client(settings: Settings, runner: FakeRunner) -> TestClient:
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        yield tc


@pytest.fixture()
def hop_client(settings: Settings, runner: FakeRunner) -> TestClient:
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {HOP}"
        yield tc


@pytest.fixture()
def tor_client(tor_settings: Settings, runner: FakeRunner) -> TestClient:
    app = create_app(settings=tor_settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        yield tc


@pytest.fixture(autouse=True)
def _sim_log_root_under_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOBLIN_SIM_LOG_ROOT", str(tmp_path / "appliance-sim-logs"))


_APPLIANCE_ADMISSION_MODULES = frozenset(
    {
        "test_appliance_owner_advanced",
        "test_appliance_runner_integration",
        "test_start_url_appliance",
    }
)


@pytest.fixture(autouse=True)
def _hermetic_host_capacity_for_appliance_admission(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = request.module.__name__.split(".")[-1]
    if not (
        mod.startswith("test_appliance")
        or mod in _APPLIANCE_ADMISSION_MODULES
    ):
        return
    monkeypatch.setattr("control.app.mem_total_mib", lambda proc="/proc": 65536)
    monkeypatch.setattr("control.app.mem_available_mib", lambda proc="/proc": 52000)
    monkeypatch.setattr("control.app.cpu_count", lambda: 8)


@pytest.fixture(autouse=True)
def _stub_proxy_route_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests have no Caddy; treat route confirmation as succeeded."""
    monkeypatch.setattr(
        "control.app.confirm_running_session_routes",
        lambda *_args, **_kwargs: (True, ""),
    )
