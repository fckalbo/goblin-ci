#!/usr/bin/env bash
# Measure cgroup memory for a catalog browser image (goblin-01). Same caps/network/shm as control.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ -f .env ]]; then
  # shellcheck disable=SC1091
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <image_id> [--limits \"2048 2560 3072 4096\"] [--runs 2] [--urls url1,url2,...] [--force]" >&2
  exit 64
fi

IMAGE_ID="$1"
shift

exec python3 -m live.measure_memory "$IMAGE_ID" "$@"