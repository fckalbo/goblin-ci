from __future__ import annotations

import stat
import threading
import time
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from control.control_socket import assert_control_socket_mode, bind_control_socket


def _dummy_app() -> Starlette:
    async def home(_request):
        return PlainTextResponse("ok")

    return Starlette(routes=[Route("/", home)])


def test_unix_socket_stays_660_when_uvicorn_uses_fd(tmp_path: Path) -> None:
    socket_path = tmp_path / "control.sock"
    sock = bind_control_socket(socket_path)

    def _run() -> None:
        config = uvicorn.Config(_dummy_app(), fd=sock.fileno(), access_log=False, log_level="error")
        uvicorn.Server(config).run()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    try:
        for _ in range(50):
            assert_control_socket_mode(socket_path)
            mode = stat.S_IMODE(socket_path.stat().st_mode)
            if mode == 0o660:
                break
            time.sleep(0.05)
        assert stat.S_IMODE(socket_path.stat().st_mode) == 0o660
    finally:
        sock.close()
        t.join(timeout=2.0)