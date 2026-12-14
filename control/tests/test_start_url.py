from __future__ import annotations

import json
from pathlib import Path

import pytest

from control.start_url import (
    BRAVE_POLICY_CONTAINER,
    CHROME_POLICY_CONTAINER,
    FIREFOX_POLICY_CONTAINER,
    merge_start_url_policy,
    prepare_policy_bind,
    policy_bind_spec,
)


@pytest.fixture()
def cache(tmp_path: Path) -> Path:
    return tmp_path / "overlays"


def test_firefox_homepage_merge() -> None:
    base = {"policies": {"DisablePrivateBrowsing": True}}
    out = merge_start_url_policy(base, "https://example.com/path", firefox_wrap=True)
    hp = out["policies"]["Homepage"]
    assert hp["URL"] == "https://example.com/path"
    assert hp["StartPage"] == "homepage"
    assert hp["Locked"] is True
    assert out["policies"]["DisablePrivateBrowsing"] is True


def test_chromium_homepage_merge() -> None:
    base = {"SyncDisabled": True}
    out = merge_start_url_policy(base, "https://example.com", firefox_wrap=False)
    assert out["HomepageLocation"] == "https://example.com"
    assert out["RestoreOnStartup"] == 4
    assert out["RestoreOnStartupURLs"] == ["https://example.com"]


def test_prepare_policy_bind_firefox(cache: Path) -> None:
    ref = "ghcr.io/m1k1o/neko/firefox@sha256:" + "a" * 64

    def reader(_ref: str, path: str) -> bytes:
        assert path == FIREFOX_POLICY_CONTAINER
        return json.dumps({"policies": {}}).encode()

    bind = prepare_policy_bind(
        session_id="gbl_aabbccdd11223344",
        image_id="firefox",
        image_ref=ref,
        url="https://example.com",
        cache_root=cache,
        reader=reader,
    )
    assert bind is not None
    assert bind.container_path == FIREFOX_POLICY_CONTAINER
    doc = json.loads(bind.host_path.read_text(encoding="utf-8"))
    assert doc["policies"]["Homepage"]["URL"] == "https://example.com"
    assert policy_bind_spec(bind).endswith(f":{FIREFOX_POLICY_CONTAINER}:ro")


@pytest.mark.parametrize(
    ("image_id", "container_path"),
    [
        ("brave", BRAVE_POLICY_CONTAINER),
        ("chrome", CHROME_POLICY_CONTAINER),
    ],
)
def test_prepare_policy_bind_chromium(cache: Path, image_id: str, container_path: str) -> None:
    ref = f"ghcr.io/m1k1o/neko/{image_id}@sha256:" + "b" * 64

    def reader(_ref: str, path: str) -> bytes:
        assert path == container_path
        return b"{}"

    bind = prepare_policy_bind(
        session_id="gbl_ccddeeff11223344",
        image_id=image_id,
        image_ref=ref,
        url="https://news.ycombinator.com",
        cache_root=cache,
        reader=reader,
    )
    assert bind is not None
    doc = json.loads(bind.host_path.read_text(encoding="utf-8"))
    assert doc["HomepageLocation"] == "https://news.ycombinator.com"