#!/usr/bin/env bash
# Resolve linux/amd64 manifest-list digests for catalog images (no Docker required).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CATALOG="${ROOT}/catalog/images.json"
WRITE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --write) WRITE=1; shift ;;
    -h|--help)
      echo "Usage: $(basename "$0") [--write]" >&2
      exit 0
      ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

registry_digest_ghcr() {
  local repo_path="$1"
  local ref="${2:-latest}"
  local token
  token="$(curl -fsSL "https://ghcr.io/token?scope=repository:${repo_path}:pull" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
  curl -fsSI \
    -H "Authorization: Bearer ${token}" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json' \
    "https://ghcr.io/v2/${repo_path}/manifests/${ref}" \
    | awk -F': ' '/^docker-content-digest:/ {print $2; exit}' | tr -d '\r'
}

registry_digest_docker_hub() {
  local repo_path="$1"
  local ref="${2:-latest}"
  local token
  token="$(curl -fsSL "https://auth.docker.io/token?service=registry.docker.io&scope=repository:${repo_path}:pull" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
  curl -fsSI \
    -H "Authorization: Bearer ${token}" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json' \
    "https://registry-1.docker.io/v2/${repo_path}/manifests/${ref}" \
    | awk -F': ' '/^docker-content-digest:/ {print $2; exit}' | tr -d '\r'
}

DIGEST_LINES=""
mapfile -t ROWS < <(python3 - "$CATALOG" <<'PY'
import json
import sys
from pathlib import Path

raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for img in raw.get("images") or []:
    iid = img.get("id", "")
    repo = (img.get("repo") or "").strip()
    if not repo:
        ref = (img.get("ref") or "").strip()
        repo = ref.split(":")[0] if ref else ""
    repo_path = repo.removeprefix("ghcr.io/")
    print(f"{iid}\t{repo}\t{repo_path}\tghcr")
infra = raw.get("infrastructure") or {}
for name, item in sorted(infra.items()):
    if not isinstance(item, dict):
        continue
    repo = (item.get("repo") or "").strip()
    tag = (item.get("tag") or "latest").strip()
    repo_path = repo.removeprefix("docker.io/")
    if "/" not in repo_path:
        repo_path = f"library/{repo_path}"
    print(f"infrastructure:{name}\t{repo}\t{repo_path}\t{tag}\tdocker")
PY
)

for row in "${ROWS[@]}"; do
  IFS=$'\t' read -r iid _repo repo_path ref_or_kind extra <<<"$row"
  digest="null"
  if [[ "${extra:-ghcr}" == "docker" ]]; then
    tag="${ref_or_kind}"
    if digest_val="$(registry_digest_docker_hub "$repo_path" "$tag")"; then
      digest="$digest_val"
    fi
  elif [[ -n "$repo_path" ]]; then
    if digest_val="$(registry_digest_ghcr "$repo_path" latest)"; then
      digest="$digest_val"
    fi
  fi
  echo "$iid $digest"
  printf -v DIGEST_LINES '%s%s %s\n' "$DIGEST_LINES" "$iid" "$digest"
done

if [[ "$WRITE" -eq 1 ]]; then
  export GOBLIN_DIGEST_ROWS="$DIGEST_LINES"
  python3 - "$CATALOG" <<'PY'
import json
import os
import sys
from pathlib import Path

catalog_path = Path(sys.argv[1])
raw = json.loads(catalog_path.read_text(encoding="utf-8"))
updates: dict[str, str] = {}
for part in os.environ.get("GOBLIN_DIGEST_ROWS", "").splitlines():
    part = part.strip()
    if not part:
        continue
    iid, digest = part.split(" ", 1)
    if digest and digest != "null":
        updates[iid] = digest

for img in raw.get("images") or []:
    iid = img.get("id", "")
    d = updates.get(iid)
    if d:
        img["digest"] = d
    if not img.get("repo"):
        ref = (img.get("ref") or "").strip()
        if ref:
            img["repo"] = ref.split(":")[0]

infra = raw.setdefault("infrastructure", {})
for name, item in list(infra.items()):
    if not isinstance(item, dict):
        continue
    key = f"infrastructure:{name}"
    d = updates.get(key)
    if d:
        item["digest"] = d

raw["version"] = 2
catalog_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
PY
fi