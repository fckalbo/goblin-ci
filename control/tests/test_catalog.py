from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.catalog import CatalogError, image_pull_ref, load_catalog, public_images, resolve_image
from control.docker_runner import FakeRunner
from control.tests.conftest import TOKEN, _settings


def test_image_pull_ref_with_digest() -> None:
    img = {"repo": "ghcr.io/m1k1o/neko/firefox", "digest": "sha256:" + "a" * 64}
    assert image_pull_ref(img) == f"ghcr.io/m1k1o/neko/firefox@sha256:{'a' * 64}"


def test_load_catalog_rejects_bad_digest(tmp_path: Path) -> None:
    cat = tmp_path / "bad.json"
    cat.write_text(
        json.dumps(
            {
                "images": [{"id": "firefox", "repo": "ghcr.io/m1k1o/neko/firefox", "digest": "not-a-digest"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(CatalogError):
        load_catalog(cat)


def test_unpinned_image_422(tmp_path: Path) -> None:
    cat = tmp_path / "unpinned.json"
    cat.write_text(
        json.dumps(
            {
                "version": 2,
                "default_image_id": "firefox",
                "images": [
                    {
                        "id": "firefox",
                        "repo": "ghcr.io/m1k1o/neko/firefox",
                        "ref": "ghcr.io/m1k1o/neko/firefox:latest",
                        "digest": None,
                        "shm_size": "2gb",
                        "ram_class": "firefox",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    settings = _settings(tmp_path, goblin_catalog_path=cat, goblin_db_path=tmp_path / "u.db")
    app = create_app(settings=settings, runner=FakeRunner())
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 422
    assert r.json()["detail"] == "image is not pinned"


def test_unpinned_excluded_from_images_list(tmp_path: Path) -> None:
    cat = tmp_path / "unpinned.json"
    cat.write_text(
        json.dumps(
            {
                "images": [
                    {
                        "id": "firefox",
                        "repo": "ghcr.io/m1k1o/neko/firefox",
                        "digest": None,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    catalog = load_catalog(cat)
    assert public_images(catalog, require_digest=True) == []


def test_resolve_image_requires_pin(tmp_path: Path) -> None:
    cat = tmp_path / "u.json"
    cat.write_text(
        json.dumps({"images": [{"id": "firefox", "repo": "ghcr.io/x", "digest": None}]}),
        encoding="utf-8",
    )
    catalog = load_catalog(cat)
    with pytest.raises(CatalogError, match="not pinned"):
        resolve_image(catalog, "firefox", require_digest=True)