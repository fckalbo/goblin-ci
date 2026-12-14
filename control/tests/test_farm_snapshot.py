from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from control.farm_snapshot import scrub_farm_sessions, snapshot_farm_sessions


def test_snapshot_requires_tls_ca(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "GOBLIN_OPERATOR_TOKEN=operator-token-16chars\nGOBLIN_PUBLIC_PORT=443\n",
        encoding="utf-8",
    )
    out = tmp_path / "snap.json"
    result = snapshot_farm_sessions(
        env_file=env,
        data_ip="127.0.0.1",
        out_path=out,
        repo_root=tmp_path,
    )
    assert result["ok"] is False
    assert "TLS" in result["error"]


def test_scrub_refuses_when_snapshot_not_ok(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({"ok": False, "error": "snapshot failed", "ids": []}), encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("GOBLIN_OPERATOR_TOKEN=operator-token-16chars\n", encoding="utf-8")
    result = scrub_farm_sessions(
        env_file=env,
        data_ip="203.0.113.10",
        snapshot_path=snap,
        repo_root=tmp_path,
    )
    assert result["scrubbed"] is False
    assert result["ok"] is False


def test_snapshot_parses_sessions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ca = tmp_path / "ca.crt"
    ca.write_text("dummy", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(
        "\n".join(
            [
                "GOBLIN_OPERATOR_TOKEN=operator-token-16chars",
                f"GOBLIN_TLS_CA={ca}",
                "GOBLIN_PUBLIC_PORT=4443",
            ]
        ),
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sessions" and request.method == "GET":
            return httpx.Response(200, json={"sessions": [{"id": "gbl_aaa"}, {"id": "gbl_bbb"}]})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://203.0.113.10:4443")

    def fake_farm_client(_env: dict[str, str], _ip: str, _root: Path) -> tuple[httpx.Client, str]:
        return client, "https://203.0.113.10:4443"

    monkeypatch.setattr("control.farm_snapshot._farm_client", fake_farm_client)
    out = tmp_path / "out.json"
    result = snapshot_farm_sessions(
        env_file=env,
        data_ip="203.0.113.10",
        out_path=out,
        repo_root=tmp_path,
    )
    assert result["ok"] is True
    assert result["ids"] == ["gbl_aaa", "gbl_bbb"]
    client.close()