from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

from control.runner_client import RunnerClient


def _slow_json_server(sock_path: Path, *, delay_s: float, payload: dict) -> None:
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if sock_path.exists():
        sock_path.unlink()

    def _serve() -> None:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(1)
        conn, _addr = srv.accept()
        time.sleep(delay_s)
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        conn.sendall(line)
        conn.close()
        srv.close()

    threading.Thread(target=_serve, daemon=True).start()
    for _ in range(50):
        if sock_path.is_socket():
            break
        time.sleep(0.05)


def test_runner_client_reads_large_slow_reply(tmp_path: Path) -> None:
    sock = tmp_path / "slow.sock"
    big = "x" * 500_000
    payload = {"ok": True, "container_id": "cid-big", "pad": big}
    _slow_json_server(sock, delay_s=0.3, payload=payload)
    client = RunnerClient(sock)
    out = client._call({"verb": "health"})
    assert out.get("ok") is True
    assert out.get("container_id") == "cid-big"
    assert len(str(out.get("pad") or "")) == len(big)


def test_runner_client_empty_reply_is_runner_no_reply(tmp_path: Path) -> None:
    sock = tmp_path / "empty.sock"
    sock.parent.mkdir(parents=True, exist_ok=True)
    if sock.exists():
        sock.unlink()

    def _serve() -> None:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock))
        srv.listen(1)
        conn, _ = srv.accept()
        conn.close()
        srv.close()

    threading.Thread(target=_serve, daemon=True).start()
    for _ in range(50):
        if sock.is_socket():
            break
        time.sleep(0.05)
    client = RunnerClient(sock)
    try:
        client._call({"verb": "health"})
        raised = False
    except RuntimeError as exc:
        raised = True
        assert "runner_no_reply" in str(exc)
    assert raised