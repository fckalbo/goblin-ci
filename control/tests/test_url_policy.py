from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import TOKEN, _settings


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost/foo",
        "http://127.0.0.1/",
        "https://192.168.1.1/",
        "https://[::1]/",
        "https://10.0.0.1/",
        "https://169.254.1.1/",
        "https://100.64.0.1/",
    ],
)
def test_create_rejects_private_start_url(tmp_path, url: str) -> None:
    from control.docker_runner import FakeRunner

    runner = FakeRunner()
    settings = _settings(tmp_path)
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"url": url})
    assert r.status_code == 422


def test_create_allows_hostname(tmp_path) -> None:
    from control.docker_runner import FakeRunner
    from control.tests.conftest import _seed_catalog_images

    runner = _seed_catalog_images(FakeRunner())
    settings = _settings(tmp_path)
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"url": "https://example.com/"})
    assert r.status_code == 201, r.text