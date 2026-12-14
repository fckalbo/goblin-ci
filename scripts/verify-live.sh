#!/usr/bin/env bash
# Run the Goblin live pytest suite on the VM (or any host with Docker + control).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

DESTRUCTIVE=0
BLOCKED=""
EXPR=""
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
REPORT_DIR="$ROOT/var"
mkdir -p "$REPORT_DIR"
REPORT="$REPORT_DIR/verify-live-${TIMESTAMP}.txt"
JUNIT="$REPORT_DIR/verify-live-${TIMESTAMP}.xml"

usage() {
  echo "Usage: $0 [--destructive] [--blocked \"ip:port,...\"] [-k expr]" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --destructive) DESTRUCTIVE=1 ;;
    --blocked)
      BLOCKED="${2:-}"
      shift
      ;;
    -k)
      EXPR="${2:-}"
      shift
      ;;
    -h|--help) usage ;;
    *) echo "unknown arg: $1" >&2; usage ;;
  esac
  shift
done

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

BIND_IP="${GOBLIN_BIND_IP:-}"
if [[ -z "$BIND_IP" ]]; then
  echo "GOBLIN_BIND_IP is required" >&2
  exit 1
fi
if [[ "$BIND_IP" == "192.168.122.78" || "$BIND_IP" == "192.168.122.79" || "$BIND_IP" == "0.0.0.0" ]]; then
  echo "refusing GOBLIN_BIND_IP=$BIND_IP" >&2
  exit 1
fi

export GOBLIN_LIVE=1
export GOBLIN_BIND_IP="$BIND_IP"
if [[ "${GOBLIN_PROXY_ENABLED:-}" == "true" || "${GOBLIN_PROXY_ENABLED:-}" == "1" ]]; then
  HP="${GOBLIN_HTTPS_PORT:-443}"
  if [[ "$HP" == "443" ]]; then
    export GOBLIN_BASE_URL="${GOBLIN_BASE_URL:-https://${BIND_IP}}"
  else
    export GOBLIN_BASE_URL="${GOBLIN_BASE_URL:-https://${BIND_IP}:${HP}}"
  fi
  export GOBLIN_TLS_CA="${GOBLIN_TLS_CA:-$ROOT/deploy/ca.crt}"
else
  export GOBLIN_BASE_URL="${GOBLIN_BASE_URL:-http://${BIND_IP}:${GOBLIN_HTTP_PORT:-8088}}"
fi
if [[ -n "$BLOCKED" ]]; then
  export GOBLIN_LIVE_BLOCKED="$BLOCKED"
fi
if [[ "$DESTRUCTIVE" == 1 ]]; then
  export GOBLIN_LIVE_DESTRUCTIVE=1
fi
export GOBLIN_CONTROL_LOG="${GOBLIN_CONTROL_LOG:-$REPORT_DIR/control.log}"

PYTHON="${ROOT}/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

if ! "$PYTHON" -c "import pytest" >/dev/null 2>&1; then
  echo "install deps: pip install -r requirements-dev.txt" >&2
  exit 1
fi

MARKER="live"
if [[ "$DESTRUCTIVE" != 1 ]]; then
  MARKER="live and not destructive"
fi
PY_ARGS=(-m pytest live -m "$MARKER" -v --tb=short "--junitxml=$JUNIT")
if [[ -n "$EXPR" ]]; then
  PY_ARGS+=(-k "$EXPR")
fi

set +e
GOBLIN_LIVE=1 "$PYTHON" "${PY_ARGS[@]}" 2>&1 | tee "$REPORT"
STATUS=${PIPESTATUS[0]}
set -e

echo "report: $REPORT"
echo "junit: $JUNIT"
exit "$STATUS"