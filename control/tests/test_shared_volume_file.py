from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from control.proxy import atomic_write_routes


def test_atomic_write_routes_mode_and_group_match_setgid_dir(tmp_path: Path) -> None:
    routes = tmp_path / "routes"
    routes.mkdir()
    os.chown(routes, os.getuid(), os.getgid())
    os.chmod(routes, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_ISGID)

    atomic_write_routes(routes, "handle /test { respond 200 }", filename="goblin-sessions.caddy")
    target = routes / "goblin-sessions.caddy"
    st = target.stat()
    assert oct(stat.S_IMODE(st.st_mode)) == "0o640"
    assert st.st_gid == routes.stat().st_gid