#!/usr/bin/env bash
# Run the e2e proxy pytest suite N times; assert no goblin.e2e-labelled Docker objects remain.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

usage() {
  echo "usage: $0 <positive-int> [--keep-logs DIR]" >&2
  exit 2
}

N=""
KEEP_LOGS=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep-logs)
      [[ $# -ge 2 ]] || usage
      KEEP_LOGS=$2
      shift 2
      ;;
    *)
      if [[ -z "$N" ]]; then
        N=$1
        shift
      else
        usage
      fi
      ;;
  esac
done

[[ -n "$N" && "$N" =~ ^[0-9]+$ && "$N" -ge 1 ]] || usage

if [[ -z "$KEEP_LOGS" ]]; then
  KEEP_LOGS="$(mktemp -d)"
fi
mkdir -p "$KEEP_LOGS"

PY="${PY:-python3}"
if command -v python >/dev/null 2>&1; then
  PY=python
fi

passed=0
failed=0
tmp_log="$(mktemp)"
trap 'rm -f "$tmp_log"' EXIT

for i in $(seq 1 "$N"); do
  if "$PY" -m pytest -q tests/e2e_proxy -m e2e_proxy >"$tmp_log" 2>&1; then
    echo "run ${i}/${N}: pass"
    passed=$((passed + 1))
  else
    cp "$tmp_log" "${KEEP_LOGS}/run-${i}.log"
    reason="$(
      grep -E '^(FAILED|ERROR|E |TimeoutError|AssertionError)' "$tmp_log" | tail -1 ||
        tail -1 "$tmp_log"
    )"
    reason="${reason:-pytest failed}"
    if [[ ${#reason} -gt 120 ]]; then
      reason="${reason:0:117}..."
    fi
    echo "run ${i}/${N}: fail (${reason})"
    failed=$((failed + 1))
  fi
done

echo "passed ${passed}/${N}"

leak_rc=0
set +e
"$PY" <<'PY'
import sys

try:
    import docker
except ImportError:
    print("docker SDK missing; skip leak check", file=sys.stderr)
    sys.exit(0)

client = docker.from_env()
left_c = client.containers.list(all=True, filters={"label": "goblin.e2e"})
left_n = client.networks.list(filters={"label": "goblin.e2e"})
if left_c or left_n:
    names = [c.name for c in left_c] + [(n.attrs.get("Name") or "") for n in left_n]
    names = [n for n in names if n]
    print("e2e leak after loop:", ", ".join(names), file=sys.stderr)
    sys.exit(1)
print("e2e loop ok: no goblin.e2e-labelled containers or networks")
PY
leak_rc=$?
set -e

echo "e2e loop failure logs: ${KEEP_LOGS}"

if [[ "$failed" -gt 0 ]] || [[ "$leak_rc" -ne 0 ]]; then
  exit 1
fi