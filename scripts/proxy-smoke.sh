#!/usr/bin/env bash
# Quick proxy-path smoke after migration (before verify-live).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

BIND="${GOBLIN_BIND_IP:-}"
TOK="${GOBLIN_OPERATOR_TOKEN:-}"
CA="${GOBLIN_TLS_CA:-$ROOT/deploy/ca.crt}"
HP="${GOBLIN_HTTPS_PORT:-443}"

if [[ -z "$BIND" || -z "$TOK" ]]; then
  echo "FAIL env (GOBLIN_BIND_IP and GOBLIN_OPERATOR_TOKEN required)" >&2
  exit 1
fi
if [[ ! -f "$CA" ]]; then
  echo "FAIL env (CA not found: $CA)" >&2
  exit 1
fi

if [[ "$HP" == "443" ]]; then
  BASE="https://${BIND}"
else
  BASE="https://${BIND}:${HP}"
fi

PYTHON="${ROOT}/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

"$PYTHON" - "$BASE" "$CA" "$TOK" <<'PY'
from __future__ import annotations

import re
import sys
import time

import httpx

base, ca, tok = sys.argv[1:4]
headers = {"Authorization": f"Bearer {tok}"}
verify = ca
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if ok:
        print(f"PASS {name}" + (f" ({detail})" if detail else ""))
    else:
        line = f"FAIL {name}" + (f" ({detail})" if detail else "")
        print(line, file=sys.stderr)
        failures.append(line)


with httpx.Client(base_url=base, verify=verify, timeout=60.0, headers=headers) as client:
    r = client.get("/v1/overview")
    check("operator overview", r.status_code == 200, str(r.status_code))

    r = client.post("/v1/sessions", json={"image_id": "firefox", "ttl_minutes": 10})
    check("create session", r.status_code == 201, str(r.status_code))
    body = r.json()
    sid = body["id"]

    deadline = time.time() + 120
    while time.time() < deadline:
        rows = client.get("/v1/sessions").json().get("sessions") or []
        if any(x.get("id") == sid and x.get("status") == "running" for x in rows):
            break
        time.sleep(2)
    else:
        check("session running", False, "timeout")

    tr = client.post(f"/v1/sessions/{sid}/ticket")
    check("ticket issue", tr.status_code == 201, str(tr.status_code))
    ticket_url = tr.json()["connect_url"]

    path = re.search(r"(/s/[^/?]+/)", ticket_url)
    session_path = path.group(1) if path else f"/s/{sid}/"

    with httpx.Client(verify=verify, timeout=60.0, follow_redirects=False) as plain:
        r = plain.get(ticket_url)
    check("ticket redirect", r.status_code == 302, str(r.status_code))
    cookies = r.headers.get_list("set-cookie")
    cookie_text = " ".join(cookies)
    check("ticket sets goblin_gate", "goblin_gate=" in cookie_text)
    check("ticket sets NEKO_SESSION", "NEKO_SESSION=" in cookie_text)
    check(
        "cookie paths scoped",
        sum(1 for c in cookies if f"Path={session_path}" in c) >= 2,
        session_path,
    )

    jar = httpx.Cookies()
    for c in cookies:
        parts = c.split(";", 1)[0]
        if "=" in parts:
            k, v = parts.split("=", 1)
            jar.set(k.strip(), v.strip())

    with httpx.Client(base_url=base, verify=verify, cookies=jar, timeout=60.0) as neko:
        r = neko.get(session_path)
        html_ok = r.status_code == 200 and (
            "n.eko" in r.text.lower() or "<title>" in r.text.lower()
        )
        check("session html", html_ok, str(r.status_code))
        who = neko.get(session_path + "api/whoami")
        check("whoami with gate+session", who.status_code == 200, str(who.status_code))

    ws_url = base.replace("https://", "wss://") + session_path + "api/ws"
    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    try:
        import websocket

        ws = websocket.create_connection(
            ws_url,
            header=[f"Cookie: {cookie_header}"],
            sslopt={"ca_certs": verify},
            timeout=30,
        )
        ws.recv()
        ws.close()
        check("websocket upgrade with cookies", True)
    except Exception as exc:
        check("websocket upgrade with cookies", False, str(exc))

    no_cookie_url = base.replace("https://", "wss://") + session_path + "ws"
    try:
        import websocket

        websocket.create_connection(
            no_cookie_url,
            sslopt={"ca_certs": verify},
            timeout=15,
        )
        check("websocket without cookies denied", False, "connected unexpectedly")
    except Exception as exc:
        msg = str(exc)
        check("websocket without cookies denied", "401" in msg, msg[:80])

    with httpx.Client(verify=verify, timeout=15.0, follow_redirects=False) as plain:
        again = plain.get(ticket_url)
    check("reuse ticket refused", again.status_code == 403, str(again.status_code))

    with httpx.Client(base_url=base, verify=verify, timeout=15.0) as anon:
        check("no cookie 401", anon.get(session_path).status_code == 401, str(anon.get(session_path).status_code))
        bad = httpx.Cookies()
        bad.set("goblin_gate", "not-valid")
        anon.cookies = bad
        check("bad cookie 401", anon.get(session_path).status_code == 401, str(anon.get(session_path).status_code))

    client.delete(f"/v1/sessions/{sid}")
    deadline = time.time() + 15
    ok404 = False
    while time.time() < deadline:
        code = httpx.get(f"{base}{session_path}", verify=verify, timeout=10.0).status_code
        if code == 404:
            ok404 = True
            break
        time.sleep(1)
    check("404 after delete", ok404, "timeout" if not ok404 else "")

if failures:
    sys.exit(1)
PY