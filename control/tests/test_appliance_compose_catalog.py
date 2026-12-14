from __future__ import annotations

import json
import re
from pathlib import Path

from control.infrastructure import caddy_image, coturn_image

REPO = Path(__file__).resolve().parents[2]
CATALOG = REPO / "catalog" / "images.json"
COMPOSE = REPO / "deploy" / "appliance" / "goblin.compose.yml"

_DIGEST_RE = re.compile(r"sha256:([a-f0-9]{64})\b", re.IGNORECASE)
_SERVICE_SPLIT = re.compile(r"(?m)^  ([a-z][a-z0-9_-]*):\n")


def _service_blocks(text: str) -> dict[str, str]:
    svc = re.search(r"(?m)^services:\n", text)
    assert svc, "missing services:"
    tail = text[svc.end() :]
    net = re.search(r"(?m)^networks:\n", tail)
    section = tail[: net.start()] if net else tail
    matches = list(_SERVICE_SPLIT.finditer(section))
    out: dict[str, str] = {}
    for i, match in enumerate(matches):
        name = match.group(1)
        if name in ("networks", "volumes"):
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        out[name] = text[match.start() : end]
    return out


def _image_default(image_line: str) -> str:
    raw = image_line.strip()
    env_default = re.search(r":-\s*([^}]+)\}", raw)
    if env_default:
        return env_default.group(1).strip().strip("'\"")
    return raw


def _catalog_digests() -> set[str]:
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    digs: set[str] = set()
    for entry in (data.get("infrastructure") or {}).values():
        if isinstance(entry, dict) and entry.get("digest"):
            digs.add(str(entry["digest"]).lower())
    for entry in data.get("images") or []:
        if isinstance(entry, dict) and entry.get("digest"):
            digs.add(str(entry["digest"]).lower())
    return digs


def test_compose_infra_images_match_catalog() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    caddy = caddy_image(CATALOG)
    coturn = coturn_image(CATALOG)
    assert caddy in text
    assert coturn.split("@")[-1] in text
    assert re.search(r"coturn/coturn:4\.6\.2@sha256:[a-f0-9]{64}", text)


def test_fragment_image_refs_local_or_catalog_digest() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    catalog = _catalog_digests()
    for name, block in _service_blocks(text).items():
        if not name.startswith("goblin-"):
            continue
        image_m = re.search(r"^\s+image:\s*(.+)$", block, re.MULTILINE)
        assert image_m is not None, f"{name} missing image:"
        default = _image_default(image_m.group(1))
        digest_hits = _DIGEST_RE.findall(default)
        if digest_hits:
            for hexd in digest_hits:
                assert len(hexd) == 64, f"{name}: digest length != 64"
            full = _DIGEST_RE.search(default)
            assert full is not None
            pinned = f"sha256:{full.group(1).lower()}"
            assert pinned in catalog, f"{name}: {pinned} not in catalog/images.json"
        else:
            assert "build:" in block, f"{name}: non-local image without build"
            assert default.endswith(":local") or "goblin" in default, name