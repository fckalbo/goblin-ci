"""Download and cache the official Caddy release binary matching catalog infrastructure.caddy.tag."""

from __future__ import annotations

import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_CACHE_DIR = _REPO / "var" / "caddy"


def _tag_version(catalog_path: Path | None = None) -> str:
    path = catalog_path or _REPO / "catalog" / "images.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    tag = str((raw.get("infrastructure") or {}).get("caddy", {}).get("tag") or "2.10.2-alpine")
    m = re.match(r"^(\d+\.\d+\.\d+)", tag)
    if not m:
        raise ValueError(f"cannot parse Caddy version from tag {tag!r}")
    return m.group(1)


def ensure_caddy_binary(*, catalog_path: Path | None = None) -> Path | None:
    """Return cached caddy binary path, or None if download/checksum verify fails."""
    version = _tag_version(catalog_path)
    dest = _CACHE_DIR / version / "caddy"
    if dest.is_file() and os.access(dest, os.X_OK):
        return dest
    base = f"https://github.com/caddyserver/caddy/releases/download/v{version}"
    archive_name = f"caddy_{version}_linux_amd64.tar.gz"
    checksums_name = f"caddy_{version}_checksums.txt"
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            arc = td_path / archive_name
            sums = td_path / checksums_name
            urllib.request.urlretrieve(f"{base}/{archive_name}", arc)
            urllib.request.urlretrieve(f"{base}/{checksums_name}", sums)
            expected = ""
            for line in sums.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1] == archive_name:
                    expected = parts[0].strip()
                    break
            if not expected:
                return None
            import hashlib

            data = arc.read_bytes()
            digest = hashlib.sha512(data).hexdigest()
            if digest != expected and hashlib.sha256(data).hexdigest() != expected:
                return None
            with tarfile.open(arc, "r:gz") as tf:
                tf.extractall(td_path, filter="data")
            extracted = td_path / "caddy"
            if not extracted.is_file():
                return None
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extracted, dest)
            dest.chmod(0o755)
            return dest
    except OSError:
        return None