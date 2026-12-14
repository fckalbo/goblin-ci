from __future__ import annotations

import json
from pathlib import Path

from control.start_url import (
    BASE_POLICY_FILE,
    discard_session_overlay,
    prepare_policy_bind,
    session_overlay_path,
    sweep_orphan_session_overlays,
)


def test_discard_removes_session_overlay_keeps_base(tmp_path: Path) -> None:
    cache = tmp_path / "overlays"
    digest = "a" * 64
    ref = f"ghcr.io/m1k1o/neko/firefox@sha256:{digest}"

    def reader(_ref: str, _path: str) -> bytes:
        return json.dumps({"policies": {}}).encode()

    sid = "gbl_aabbccdd11223344"
    bind = prepare_policy_bind(
        session_id=sid,
        image_id="firefox",
        image_ref=ref,
        url="https://example.com",
        cache_root=cache,
        reader=reader,
    )
    assert bind is not None
    session_path = session_overlay_path(cache, digest, "firefox", sid)
    base_path = cache / digest / "firefox" / BASE_POLICY_FILE
    assert session_path.is_file()
    assert base_path.is_file()
    assert discard_session_overlay(cache, digest=digest, image_id="firefox", session_id=sid)
    assert not session_path.is_file()
    assert base_path.is_file()


def test_sweep_orphans_keeps_active(tmp_path: Path) -> None:
    cache = tmp_path / "overlays"
    digest = "b" * 64
    active = "gbl_1111111111111111"
    orphan = "gbl_2222222222222222"
    for sid in (active, orphan):
        p = session_overlay_path(cache, digest, "firefox", sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
    removed = sweep_orphan_session_overlays(cache, {active})
    assert removed == 1
    assert session_overlay_path(cache, digest, "firefox", active).is_file()
    assert not session_overlay_path(cache, digest, "firefox", orphan).is_file()