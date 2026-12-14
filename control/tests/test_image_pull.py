from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from control import db
from control.app import create_app
from control.docker_runner import FakeRunner
from control.tests.conftest import TOKEN, _settings


def test_create_409_when_image_not_pulled(tmp_path) -> None:
    runner = FakeRunner()
    settings = _settings(tmp_path)
    app = create_app(settings=settings, runner=runner)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 409
    assert r.json()["detail"] == "image not pulled"


def test_create_503_when_row_no_longer_pending(tmp_path) -> None:
    settings = _settings(tmp_path)
    base = FakeRunner()
    from control.tests.conftest import _seed_catalog_images

    runner = _seed_catalog_images(base)

    class FlipRunner(FakeRunner):
        def start(self, spec):  # type: ignore[no-untyped-def]
            database = db.connect(settings.goblin_db_path)
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.set_status(database, spec.session_id, "dead", destroyed_at=stamp)
            return super().start(spec)

    flip = FlipRunner()
    flip.local_images = dict(runner.local_images)
    app = create_app(settings=settings, runner=flip)
    with TestClient(app) as tc:
        tc.headers["Authorization"] = f"Bearer {TOKEN}"
        r = tc.post("/v1/sessions", json={"image_id": "firefox"})
    assert r.status_code == 503
    assert len(flip.stopped) == 1