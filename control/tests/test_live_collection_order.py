from __future__ import annotations

from live.conftest import reorder_destructive_last


class _StubItem:
    def __init__(self, nodeid: str, *, destructive: bool) -> None:
        self.nodeid = nodeid
        self._destructive = destructive

    def get_closest_marker(self, name: str):
        if name == "destructive" and self._destructive:
            return object()
        return None


def test_destructive_tests_run_last() -> None:
    items = [
        _StubItem("live/test_destructive.py::a", destructive=True),
        _StubItem("live/test_isolation.py::b", destructive=False),
        _StubItem("live/test_api_auth.py::c", destructive=False),
    ]
    reorder_destructive_last(items)  # type: ignore[arg-type]
    assert items[-1].nodeid.startswith("live/test_destructive")
    assert items[0].nodeid.startswith("live/test_isolation") or items[0].nodeid.startswith(
        "live/test_api_auth"
    )