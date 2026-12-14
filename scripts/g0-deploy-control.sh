#!/usr/bin/env bash
# Deploy Goblin control onto goblin-01 from a named git ref (git archive). Never .78 / .79 / 0.0.0.0.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/swg-vm-ed25519}"
HOST="${GOBLIN_IP:-192.168.122.80}"
USER="${GOBLIN_SSH_USER:-goblin}"
REMOTE="${GOBLIN_REMOTE_DIR:-/home/goblin/goblin}"
REF="${GOBLIN_REF:-origin/main}"

if [[ "$HOST" == "192.168.122.78" || "$HOST" == "192.168.122.79" || "$HOST" == "0.0.0.0" ]]; then
  echo "refusing bind/deploy IP $HOST" >&2
  exit 1
fi

if ! git -C "$ROOT" rev-parse --verify "$REF" >/dev/null 2>&1; then
  echo "unknown git ref: $REF" >&2
  exit 1
fi

COMMIT="$(git -C "$ROOT" rev-parse "$REF")"
COMMIT_SHORT="$(git -C "$ROOT" rev-parse --short "$REF")"
echo "deploying $REF ($COMMIT_SHORT) to ${USER}@${HOST}:${REMOTE}"

SSH=(ssh -i "$SSH_KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$USER@$HOST")

"${SSH[@]}" "mkdir -p '$REMOTE'"
git -C "$ROOT" archive "$COMMIT" | "${SSH[@]}" "tar -x -C '$REMOTE'"
"${SSH[@]}" "printf '%s\n' '$COMMIT' > '$REMOTE/VERSION'"

"${SSH[@]}" bash -s <<REMOTE
set -euo pipefail
cd "$REMOTE"
python3 -m venv .venv
.venv/bin/pip install -q -U pip
.venv/bin/pip install -q -r requirements.txt
python3 - <<'PY'
from pathlib import Path
import secrets
p = Path(".env")
vals = {}
order = []
if p.exists():
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k not in vals:
            order.append(k)
        vals[k] = v
if "GOBLIN_BIND_IP" not in vals:
    vals["GOBLIN_BIND_IP"] = "$HOST"
    order.append("GOBLIN_BIND_IP")
if "GOBLIN_OPERATOR_TOKEN" not in vals:
    vals["GOBLIN_OPERATOR_TOKEN"] = secrets.token_hex(24)
    order.append("GOBLIN_OPERATOR_TOKEN")
if "GOBLIN_MAX_SESSIONS" not in vals:
    vals["GOBLIN_MAX_SESSIONS"] = "10"
    order.append("GOBLIN_MAX_SESSIONS")
vals["GOBLIN_ENABLE_TOR"] = "false"
if "GOBLIN_ENABLE_TOR" not in order:
    order.append("GOBLIN_ENABLE_TOR")
vals.setdefault("GOBLIN_HTTP_PORT", "8088")
if "GOBLIN_HTTP_PORT" not in order:
    order.append("GOBLIN_HTTP_PORT")
vals.setdefault("GOBLIN_SANDBOX", "docker")
if "GOBLIN_SANDBOX" not in order:
    order.append("GOBLIN_SANDBOX")
if not vals.get("GOBLIN_HOP_TOKEN"):
    vals["GOBLIN_HOP_TOKEN"] = secrets.token_hex(24)
if "GOBLIN_HOP_TOKEN" not in order:
    order.append("GOBLIN_HOP_TOKEN")
p.write_text("".join(f"{k}={vals[k]}\n" for k in order if k in vals), encoding="utf-8")
p.chmod(0o600)
PY
sudo tee /etc/systemd/system/goblin-control.service >/dev/null <<'UNIT'
[Unit]
Description=Goblin control plane
After=docker.service network-online.target
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
User=goblin
Group=docker
WorkingDirectory=/home/goblin/goblin
EnvironmentFile=/home/goblin/goblin/.env
ExecStart=/home/goblin/goblin/.venv/bin/python -m control
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now goblin-control.service
sudo systemctl restart goblin-control.service
REMOTE

echo "control on http://${HOST}:8088/  deployed commit ${COMMIT_SHORT} (see ${REMOTE}/VERSION)"
echo "TLS/TURN: scripts/g0-enable-tls-turn.sh → https://${HOST}:8443/ (hop HTTP stays :8088)"
echo "Amastan .78/.79 must stay unchanged."