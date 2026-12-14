from __future__ import annotations

from pathlib import Path

from control.infrastructure import caddy_image


def test_caddy_image_from_catalog() -> None:
    root = Path(__file__).resolve().parents[2]
    ref = caddy_image(root / "catalog" / "images.json")
    assert "2.10.2-alpine" in ref
    assert "@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d" in ref