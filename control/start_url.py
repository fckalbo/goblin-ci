"""Per-session browser start URL via managed policies (no shell, no NEKO_WEBSITE)."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .shared_volume_file import (
    apply_shared_volume_file_metadata,
    finalize_shared_volume_file,
    parent_is_setgid_volume,
)

logger = logging.getLogger(__name__)

DIGEST_RE = re.compile(r"@sha256:([a-f0-9]{64})$", re.IGNORECASE)
BASE_POLICY_FILE = "base-policy.json"
SESSIONS_SUBDIR = "sessions"

# Pinned Neko image paths (m1k1o/neko apps/*/Dockerfile).
FIREFOX_POLICY_CONTAINER = "/usr/lib/firefox/distribution/policies.json"
BRAVE_POLICY_CONTAINER = "/etc/brave/policies/managed/policies.json"
CHROME_POLICY_CONTAINER = "/etc/opt/chrome/policies/managed/policies.json"

_IMAGE_POLICY: dict[str, tuple[str, bool]] = {
    "firefox": (FIREFOX_POLICY_CONTAINER, True),
    "tor-browser": (FIREFOX_POLICY_CONTAINER, True),
    "brave": (BRAVE_POLICY_CONTAINER, False),
    "chrome": (CHROME_POLICY_CONTAINER, False),
}


def image_policy_container_path(image_id: str) -> str | None:
    iid = (image_id or "").strip().lower()
    entry = _IMAGE_POLICY.get(iid)
    return entry[0] if entry else None


class ImageFileReader(Protocol):
    def __call__(self, image_ref: str, path_in_image: str) -> bytes | None: ...


@dataclass(frozen=True)
class PolicyBind:
    host_path: Path
    container_path: str


def digest_from_ref(image_ref: str) -> str | None:
    m = DIGEST_RE.search((image_ref or "").strip())
    return m.group(1).lower() if m else None


def ensure_overlay_dirs(cache_root: Path) -> None:
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_root.chmod(0o700)


def base_policy_path(cache_root: Path, digest: str, image_id: str) -> Path:
    return cache_root / digest / image_id / BASE_POLICY_FILE


def session_overlay_path(cache_root: Path, digest: str, image_id: str, session_id: str) -> Path:
    if re.match(r"^gbl_[a-f0-9]{8,32}$", session_id):
        name = f"{session_id}.json"
    else:
        name = re.sub(r"[^a-zA-Z0-9._-]+", "_", session_id)[:96] + ".json"
    return cache_root / digest / image_id / SESSIONS_SUBDIR / name


def legacy_overlay_path(cache_root: Path, digest: str, image_id: str, session_id: str) -> Path:
    """Pre-H4 path (flat under image_id); removed on discard."""
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", session_id)[:64]
    return cache_root / digest / image_id / f"{safe}-policies.json"


def _firefox_homepage_policies(url: str) -> dict[str, Any]:
    return {
        "Homepage": {
            "URL": url,
            "Locked": True,
            "StartPage": "homepage",
        }
    }


def _merge_firefox_policy(existing: dict[str, Any], url: str) -> dict[str, Any]:
    out = json.loads(json.dumps(existing))
    policies = out.setdefault("policies", {})
    policies.update(_firefox_homepage_policies(url))
    return out


def _merge_chromium_policy(existing: dict[str, Any], url: str) -> dict[str, Any]:
    out = dict(existing)
    out["HomepageLocation"] = url
    out["RestoreOnStartup"] = 4
    out["RestoreOnStartupURLs"] = [url]
    return out


def merge_start_url_policy(existing: dict[str, Any], url: str, *, firefox_wrap: bool) -> dict[str, Any]:
    if firefox_wrap:
        return _merge_firefox_policy(existing, url)
    return _merge_chromium_policy(existing, url)


def default_empty_policy(*, firefox_wrap: bool) -> dict[str, Any]:
    return {"policies": {}} if firefox_wrap else {}


def load_base_policy(
    cache_root: Path,
    digest: str,
    image_id: str,
    image_ref: str,
    container_path: str,
    *,
    firefox_wrap: bool,
    reader: ImageFileReader | None,
) -> dict[str, Any]:
    base_file = base_policy_path(cache_root, digest, image_id)
    if base_file.is_file():
        try:
            loaded = json.loads(base_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except (json.JSONDecodeError, OSError):
            logger.warning("corrupt base policy cache %s", base_file)
    base = default_empty_policy(firefox_wrap=firefox_wrap)
    if reader is not None:
        raw = reader(image_ref, container_path)
        if raw:
            try:
                loaded = json.loads(raw.decode("utf-8"))
                if isinstance(loaded, dict):
                    base = loaded
            except (json.JSONDecodeError, UnicodeDecodeError):
                logger.warning("could not parse base policies from %s", container_path)
    base_file.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(base_file, base)
    return base


def _atomic_write_json(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, indent=2, sort_keys=True) + "\n"
    if parent_is_setgid_volume(path.parent):
        fd, tmp_name = tempfile.mkstemp(prefix=".goblin-overlay-", suffix=".tmp", dir=path.parent)
        try:
            apply_shared_volume_file_metadata(fd, path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    else:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)


def write_session_overlay(path: Path, doc: dict[str, Any]) -> None:
    _atomic_write_json(path, doc)
    if not parent_is_setgid_volume(path.parent):
        path.chmod(0o600)
    else:
        finalize_shared_volume_file(path)


def prepare_policy_bind(
    *,
    session_id: str,
    image_id: str,
    image_ref: str,
    url: str,
    cache_root: Path,
    reader: ImageFileReader | None,
) -> PolicyBind | None:
    """Build overlay JSON on disk; return ro bind mount for the session container."""
    url = (url or "").strip()
    if not url:
        return None
    iid = (image_id or "firefox").strip().lower()
    if iid not in _IMAGE_POLICY:
        logger.warning("start URL ignored for unknown image_id=%s", iid)
        return None
    container_path, firefox_wrap = _IMAGE_POLICY[iid]
    digest = digest_from_ref(image_ref)
    if not digest:
        raise ValueError("start URL requires a digest-pinned image ref")

    ensure_overlay_dirs(cache_root)
    base = load_base_policy(
        cache_root,
        digest,
        iid,
        image_ref,
        container_path,
        firefox_wrap=firefox_wrap,
        reader=reader,
    )
    merged = merge_start_url_policy(base, url, firefox_wrap=firefox_wrap)
    host = session_overlay_path(cache_root, digest, iid, session_id)
    write_session_overlay(host, merged)
    return PolicyBind(host_path=host, container_path=container_path)


def policy_bind_spec(bind: PolicyBind) -> str:
    return f"{bind.host_path}:{bind.container_path}:ro"


def discard_session_overlay(
    cache_root: Path,
    *,
    digest: str,
    image_id: str,
    session_id: str,
) -> bool:
    removed = False
    for path in (
        session_overlay_path(cache_root, digest, image_id, session_id),
        legacy_overlay_path(cache_root, digest, image_id, session_id),
    ):
        if path.is_file():
            path.unlink()
            removed = True
    return removed


def discard_overlay_for_row(
    cache_root: Path,
    catalog: dict[str, Any],
    row: dict[str, Any],
    *,
    enable_tor: bool,
    require_digest: bool,
) -> None:
    from .catalog import CatalogError, image_pull_ref, resolve_image

    target = row.get("target_url")
    if not target:
        return
    try:
        image = resolve_image(
            catalog,
            str(row.get("image_id") or "firefox"),
            enable_tor=enable_tor,
            require_digest=require_digest,
        )
    except CatalogError:
        return
    ref = image_pull_ref(image)
    digest = digest_from_ref(ref or "")
    if not digest:
        return
    discard_session_overlay(
        cache_root,
        digest=digest,
        image_id=str(image["id"]),
        session_id=str(row["id"]),
    )


def sweep_orphan_session_overlays(cache_root: Path, active_session_ids: set[str]) -> int:
    """Remove per-session overlay files for sessions that are not active."""
    if not cache_root.is_dir():
        return 0
    removed = 0
    for path in cache_root.rglob(f"{SESSIONS_SUBDIR}/*.json"):
        sid = path.stem
        if sid not in active_session_ids:
            path.unlink(missing_ok=True)
            removed += 1
    for path in cache_root.rglob("*-policies.json"):
        if path.name == BASE_POLICY_FILE:
            continue
        # legacy: gbl_xxx-policies.json
        sid = path.name.removesuffix("-policies.json")
        if sid not in active_session_ids:
            path.unlink(missing_ok=True)
            removed += 1
    return removed