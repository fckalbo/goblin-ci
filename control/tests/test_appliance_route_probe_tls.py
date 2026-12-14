from __future__ import annotations

import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

from control.proxy import probe_session_route_status

PUBLIC_NAME = "goblin-route-probe.test"


class _Gate401Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/s/"):
            self.send_response(401)
        else:
            self.send_response(404)
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        return


def _tls_material(tmp_path: Path) -> tuple[Path, Path]:
    key = tmp_path / "probe.key"
    cert = tmp_path / "probe.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            f"/CN={PUBLIC_NAME}",
            "-addext",
            f"subjectAltName=DNS:{PUBLIC_NAME}",
            "-days",
            "1",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return cert, key


def test_probe_session_route_status_uses_client_sni(tmp_path: Path) -> None:
    cert, key = _tls_material(tmp_path)
    httpd = HTTPServer(("127.0.0.1", 0), _Gate401Handler)
    port = int(httpd.server_address[1])
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)

    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        settings = SimpleNamespace(
            goblin_appliance=True,
            goblin_proxy_enabled=True,
            goblin_proxy_ip="127.0.0.1",
            goblin_hop_proxy_ip="127.0.0.1",
            goblin_public_ip=PUBLIC_NAME,
            goblin_bind_ip=PUBLIC_NAME,
            goblin_public_port=port,
            public_https_port=port,
            public_bind_ip=PUBLIC_NAME,
            goblin_tls_ca=cert,
            connect_url_for=lambda sid, **_kw: f"https://{PUBLIC_NAME}:{port}/s/{sid}/",
        )
        code, err = probe_session_route_status(settings, "gbl_tlsprobe01")
        assert err is None, err
        assert code == 401
    finally:
        httpd.shutdown()
        thread.join(timeout=2.0)