from __future__ import annotations

from pathlib import Path

from control.writable_probe import assert_writable_directories


def test_writable_probe_succeeds_on_tmp(tmp_path: Path) -> None:
    d = tmp_path / "writable"
    assert_writable_directories([d])


def test_writable_probe_fails_on_file(tmp_path: Path, caplog) -> None:
    f = tmp_path / "not-a-dir"
    f.write_text("x", encoding="utf-8")
    try:
        assert_writable_directories([f])
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("expected SystemExit")