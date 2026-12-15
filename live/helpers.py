"""Shared helpers for live tests. Never log tokens or session passwords."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

_REPO = Path(__file__).resolve().parents[1]
DOC_CAP_ADD = frozenset({"CHOWN", "SETUID", "SETGID", "FOWNER", "DAC_OVERRIDE"})
MULTIUSER_PREFIX = "NEKO_MEMBER_MULTIUSER_"
V2_KEYS = frozenset({"NEKO_ICELITE", "NEKO_NAT1TO1", "NEKO_UDPMUX", "NEKO_PASSWORD", "NEKO_PASSWORD_ADMIN"})

_REDACT_KEYS = frozenset(
    {
        "token",
        "password",
        "session_password",
        "credential",
        "credentials",
        "authorization",
        "secret",
        "api_key",
        "apikey",
    }
)


def redact_sensitive(value: Any) -> Any:
    """Return a deep copy with token/password-like fields replaced (safe for assertion messages)."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in _REDACT_KEYS or str(key).lower().endswith("_token"):
                out[key] = "<redacted>"
            else:
                out[key] = redact_sensitive(item)
        return out
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_sensitive(item) for item in value)
    return value


def httpx_response_for_assert(response: httpx.Response) -> str:
    """Redacted summary of an httpx response for use in assertion messages."""
    try:
        body = redact_sensitive(response.json())
        return json.dumps(body, separators=(",", ":"))
    except Exception:
        return f"<http {response.status_code} non-json body len={len(response.content)}>"


def assert_http_status(response: httpx.Response, expected: int) -> None:
    assert response.status_code == expected, httpx_response_for_assert(response)


def wait_control_ready(client: httpx.Client, *, timeout: float = 90.0) -> None:
    """Poll GET /v1/overview until control answers 200 (connection errors and 5xx = not ready)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = client.get("/v1/overview")
        except (httpx.ConnectError, httpx.NetworkError, httpx.ReadTimeout, httpx.WriteTimeout):
            time.sleep(0.5)
            continue
        if response.status_code >= 500:
            time.sleep(0.5)
            continue
        if response.status_code == 200:
            return
        time.sleep(0.5)
    raise TimeoutError(f"control not ready within {timeout}s")


@dataclass(frozen=True)
class LiveConfig:
    base_url: str
    hop_base_url: str
    operator_token: str
    hop_token: str
    bind_ip: str
    blocked: list[tuple[str, int]]
    control_log: Path | None
    catalog_path: Path
    session_network: str
    session_subnet: str
    reaper_seconds: int
    proxy_enabled: bool
    tls_ca: Path | None


def _truthy(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def load_config() -> LiveConfig:
    bind = (os.environ.get("GOBLIN_BIND_IP") or "").strip()
    http_port = (os.environ.get("GOBLIN_HTTP_PORT") or "8088").strip()
    hop_base = f"http://{bind}:{http_port}"
    proxy_enabled = _truthy("GOBLIN_PROXY_ENABLED")
    base = (os.environ.get("GOBLIN_BASE_URL") or "").strip().rstrip("/")
    if not base:
        if proxy_enabled and bind:
            https_port = int((os.environ.get("GOBLIN_HTTPS_PORT") or "443").strip())
            if https_port == 443:
                base = f"https://{bind}"
            else:
                base = f"https://{bind}:{https_port}"
        elif bind:
            base = hop_base
    blocked_raw = (os.environ.get("GOBLIN_LIVE_BLOCKED") or "").strip()
    blocked: list[tuple[str, int]] = []
    for part in blocked_raw.split(","):
        part = part.strip()
        if not part:
            continue
        host, _, port_s = part.partition(":")
        if port_s:
            blocked.append((host.strip(), int(port_s)))
    log_path = (os.environ.get("GOBLIN_CONTROL_LOG") or "").strip()
    ca_raw = (os.environ.get("GOBLIN_TLS_CA") or "").strip()
    tls_ca = Path(ca_raw) if ca_raw else (_REPO / "deploy" / "ca.crt")
    return LiveConfig(
        base_url=base,
        hop_base_url=hop_base,
        operator_token=(os.environ.get("GOBLIN_OPERATOR_TOKEN") or "").strip(),
        hop_token=(os.environ.get("GOBLIN_HOP_TOKEN") or "").strip(),
        bind_ip=bind,
        blocked=blocked,
        control_log=Path(log_path) if log_path else None,
        catalog_path=Path(os.environ.get("GOBLIN_CATALOG_PATH") or _REPO / "catalog" / "images.json"),
        session_network=(os.environ.get("GOBLIN_SESSION_NETWORK") or "goblin-sessions").strip(),
        session_subnet=(os.environ.get("GOBLIN_SESSION_SUBNET") or "172.30.0.0/24").strip(),
        reaper_seconds=int(os.environ.get("GOBLIN_REAPER_SECONDS") or "5"),
        proxy_enabled=proxy_enabled,
        tls_ca=tls_ca if tls_ca.is_file() else None,
    )


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def api(
    cfg: LiveConfig,
    *,
    token: str | None = None,
    timeout: float = 60.0,
    base_url: str | None = None,
) -> httpx.Client:
    headers = auth_header(token) if token else {}
    url = (base_url or cfg.base_url).rstrip("/")
    verify: bool | str = True
    if cfg.proxy_enabled and url.startswith("https://"):
        if cfg.tls_ca:
            verify = str(cfg.tls_ca)
        else:
            raise RuntimeError("GOBLIN_TLS_CA or deploy/ca.crt required when GOBLIN_PROXY_ENABLED=true")
    return httpx.Client(base_url=url, headers=headers, timeout=timeout, verify=verify)


def docker_client():
    import docker

    return docker.from_env()


def firefox_catalog(cfg: LiveConfig) -> dict[str, Any]:
    data = json.loads(cfg.catalog_path.read_text(encoding="utf-8"))
    for img in data.get("images") or []:
        if img.get("id") == "firefox":
            return img
    raise RuntimeError("firefox missing from catalog")


def firefox_pull_ref(cfg: LiveConfig) -> str:
    from control.catalog import image_pull_ref

    return image_pull_ref(firefox_catalog(cfg))


def create_session(
    client: httpx.Client,
    *,
    image_id: str = "firefox",
    url: str | None = None,
    ttl_minutes: int = 30,
    retry_503_once: bool = False,
) -> httpx.Response:
    body: dict[str, Any] = {"image_id": image_id, "ttl_minutes": ttl_minutes}
    if url is not None:
        body["url"] = url
    response = client.post("/v1/sessions", json=body)
    if retry_503_once and response.status_code == 503:
        time.sleep(5.0)
        response = client.post("/v1/sessions", json=body)
    return response


def wait_running(client: httpx.Client, session_id: str, timeout: float = 120.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = client.get("/v1/sessions")
        except (httpx.ConnectError, httpx.NetworkError, httpx.ReadTimeout, httpx.WriteTimeout):
            time.sleep(1.0)
            continue
        if r.status_code >= 500:
            time.sleep(1.0)
            continue
        r.raise_for_status()
        for row in r.json().get("sessions") or []:
            if row.get("id") == session_id and row.get("status") == "running":
                return row
        time.sleep(1.0)
    raise TimeoutError(f"session {session_id} not running within {timeout}s")


def delete_session(client: httpx.Client, session_id: str) -> None:
    client.delete(f"/v1/sessions/{session_id}")


def container_for_session(session_id: str):
    client = docker_client()
    name = f"goblin-{session_id}"
    try:
        return client.containers.get(name)
    except Exception:
        filters = {"label": f"goblin.session={session_id}"}
        found = client.containers.list(all=True, filters=filters)
        if not found:
            raise
        return found[0]


def inspect_session_container(session_id: str) -> dict[str, Any]:
    c = container_for_session(session_id)
    c.reload()
    return c.attrs


def exec_python(container, code: str, timeout: int = 30) -> tuple[int, str]:
    cmd = ["python3", "-c", code]
    res = container.exec_run(cmd, demux=True)
    out_b, err_b = res.output if isinstance(res.output, tuple) else (res.output, b"")
    text = ((out_b or b"") + (err_b or b"")).decode("utf-8", errors="replace")
    return int(res.exit_code), text


def tcp_probe_from_container(container, host: str, port: int, timeout: float = 4.0) -> bool:
    code = f"""
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout({timeout})
try:
    s.connect(("{host}", {int(port)}))
    s.close()
    print("open")
except OSError as e:
    print(f"closed:{{e}}")
"""
    _rc, out = exec_python(container, code)
    return "open" in out


def tcp_probe_detail(container, host: str, port: int, timeout: float = 4.0) -> str:
    """Like tcp_probe_from_container but returns the probe line ("open" / "closed:<err>" / "" if it never ran)."""
    code = f"""
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout({timeout})
try:
    s.connect(("{host}", {int(port)}))
    s.close()
    print("open")
except OSError as e:
    print(f"closed:{{e}}")
"""
    _rc, out = exec_python(container, code)
    lines = [ln.strip() for ln in str(out).splitlines() if ln.strip().startswith(("open", "closed:"))]
    return lines[-1] if lines else ""


def wait_firefox_window_title(container, substring: str, *, timeout: float = 40.0) -> str:
    """Poll Firefox window title via xdotool (DISPLAY :99.0)."""
    deadline = time.time() + timeout
    needle = substring.lower()
    name = getattr(container, "name", None) or str(container.id)
    while time.time() < deadline:
        proc = subprocess.run(
            [
                "docker",
                "exec",
                "-u",
                "neko",
                "-e",
                "DISPLAY=:99.0",
                name,
                "xdotool",
                "search",
                "--onlyvisible",
                "--name",
                ".",
                "getwindowname",
                "%@",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0 and needle in (proc.stdout or "").lower():
            return proc.stdout.strip()
        time.sleep(2.0)
    raise TimeoutError(f"no Firefox window title containing {substring!r} within {timeout}s")


def neko_http_verify(cfg: LiveConfig) -> bool | str:
    if cfg.proxy_enabled:
        if not cfg.tls_ca:
            raise RuntimeError("GOBLIN_TLS_CA required for proxy-mode Neko tests")
        return str(cfg.tls_ca)
    return False


def session_member_password(session_id: str) -> str:
    c = container_for_session(session_id)
    env = {e.split("=", 1)[0]: e.split("=", 1)[1] for e in (c.attrs.get("Config", {}).get("Env") or []) if "=" in e}
    raw = env.get("NEKO_MEMBER_OBJECT_USERS") or ""
    if not raw:
        raise RuntimeError(f"NEKO_MEMBER_OBJECT_USERS missing on session {session_id}")
    users = json.loads(raw)
    for row in users:
        if row.get("username") == "user" and row.get("password"):
            return str(row["password"])
    raise RuntimeError(f"member user password not found on session {session_id}")


def exchange_ticket_cookies(operator: httpx.Client, session_id: str, cfg: LiveConfig) -> httpx.Cookies:
    """Issue a connect ticket and return gate + Neko session cookies after redirect."""
    tr = operator.post(f"/v1/sessions/{session_id}/ticket")
    assert_http_status(tr, 201)
    ticket = tr.json().get("connect_url") or ""
    assert ticket
    verify = neko_http_verify(cfg)
    with httpx.Client(verify=verify, timeout=60.0, follow_redirects=True) as client:
        r = client.get(ticket)
        assert r.status_code == 200, httpx_response_for_assert(r)
        return client.cookies


def wait_neko_ticket(connect_url: str, cfg: LiveConfig, timeout: float = 120.0) -> None:
    """Follow ticket URL through Caddy; gate cookie must allow Neko UI."""
    deadline = time.time() + timeout
    verify = neko_http_verify(cfg)
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=15.0, verify=verify, follow_redirects=True) as c:
                r = c.get(connect_url)
            if r.status_code == 200 and "neko" in (r.text or "").lower():
                return
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(2.0)
    raise TimeoutError(f"neko not ready via ticket URL")


def wait_neko_login(neko_base: str, password: str, timeout: float = 120.0, *, verify: bool | str = False) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with httpx.Client(base_url=neko_base, timeout=10.0, verify=verify) as c:
                r = c.post("/api/login", json={"username": "user", "password": password})
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(2.0)
    raise TimeoutError(f"neko login not ready at {neko_base}")


def neko_base_url(connect_url: str) -> str:
    p = urlparse(connect_url)
    path = (p.path or "/").split("?", 1)[0]
    if "/s/" in path:
        if not path.endswith("/"):
            path = f"{path}/"
        return f"{p.scheme}://{p.netloc}{path}"
    return f"{p.scheme}://{p.netloc}"


def bridge_gateway_ip(network_name: str) -> str:
    from control.network import network_get_exact

    client = docker_client()
    net = network_get_exact(client, network_name)
    if net is None:
        raise RuntimeError(f"network {network_name} missing")
    configs = (net.attrs.get("IPAM") or {}).get("Config") or []
    if configs:
        gw = (configs[0] or {}).get("Gateway")
        if gw:
            return str(gw)
    # Docker bridge gateway is typically first host in subnet
    import ipaddress

    subnet = (os.environ.get("GOBLIN_SESSION_SUBNET") or "172.30.0.0/24").strip()
    net = ipaddress.ip_network(subnet, strict=False)
    return str(net.network_address + 1)


def default_bridge_gateway() -> str:
    try:
        out = subprocess.check_output(["ip", "-4", "addr", "show", "docker0"], text=True, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "172.17.0.1"
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("inet "):
            return line.split()[1].split("/")[0]
    return "172.17.0.1"


def cgroup_memory_peak(container_id: str) -> tuple[int, int]:
    """Return (memory.peak bytes, oom_kill count) from cgroup v2 or v1."""
    client = docker_client()
    c = client.containers.get(container_id)
    pid = c.attrs.get("State", {}).get("Pid")
    if not pid:
        return 0, 0
    cgroup_path = Path(f"/proc/{pid}/cgroup")
    if not cgroup_path.is_file():
        return 0, 0
    peak = 0
    oom = 0
    for line in cgroup_path.read_text(encoding="utf-8").splitlines():
        if "memory" in line or line.startswith("0::"):
            rel = line.split(":", 2)[-1].strip()
            base = Path("/sys/fs/cgroup")
            mem_dir = base / rel.lstrip("/") if rel.startswith("/") else base / rel
            if not mem_dir.is_dir():
                continue
            peak_f = mem_dir / "memory.peak"
            events_f = mem_dir / "memory.events"
            if peak_f.is_file():
                try:
                    peak = max(peak, int(peak_f.read_text().strip()))
                except ValueError:
                    pass
            if events_f.is_file():
                for ev_line in events_f.read_text(encoding="utf-8").splitlines():
                    if ev_line.startswith("oom_kill "):
                        oom = max(oom, int(ev_line.split()[1]))
    return peak, oom


def read_control_log(cfg: LiveConfig) -> str:
    if cfg.control_log and cfg.control_log.is_file():
        return cfg.control_log.read_text(encoding="utf-8", errors="replace")
    try:
        out = subprocess.check_output(
            ["journalctl", "-u", "goblin-control", "--no-pager", "-n", "500"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return out
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def resolve_check(container) -> bool:
    code = """
import socket
try:
    socket.getaddrinfo("example.com", 443)
    print("ok")
except OSError as e:
    print(f"fail:{e}")
"""
    _, out = exec_python(container, code)
    return "ok" in out