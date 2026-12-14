from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

from control.proxy import ProxySyncResult
from control.runner_client import RunnerClient


def test_proxy_exec_failure_detail_in_stderr(tmp_path: Path) -> None:
    path = tmp_path / "runner.sock"
    path.parent.mkdir(parents=True, exist_ok=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(4)

    def loop() -> None:
        while True:
            conn, _ = srv.accept()
            _ = conn.recv(65536)
            conn.sendall(
                (
                    json.dumps(
                        {
                            "ok": False,
                            "error": "proxy_failed",
                            "detail": "fmt: syntax error",
                            "stderr": "fmt: syntax error",
                        }
                    )
                    + "\n"
                ).encode()
            )
            conn.close()

    threading.Thread(target=loop, daemon=True).start()
    client = RunnerClient(path)
    result = client.proxy_exec("fmt")
    assert result.ok is False
    assert "syntax error" in result.stderr