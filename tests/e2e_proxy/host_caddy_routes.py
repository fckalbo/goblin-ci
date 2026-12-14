from __future__ import annotations

import logging
from pathlib import Path

from control.proxy import FileRouteManager, ProxySyncResult, RouteTable

logger = logging.getLogger(__name__)

from .docker_neko import E2E_DEFAULT_NETWORK
from .local_caddy import caddy_fmt_routes, caddy_reload, caddy_validate


class E2eRouteTable(RouteTable):
    def __init__(
        self,
        *args,
        runner: object | None = None,
        neko_upstream: str = "",
        session_network: str = E2E_DEFAULT_NETWORK,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._runner = runner
        self._neko_upstream = neko_upstream
        self._session_network = session_network

    def caddy_upstream_for(self, session_id: str) -> str:
        if self._runner is not None:
            upstream = getattr(self._runner, "caddy_upstream", None)
            if callable(upstream):
                try:
                    return str(upstream(session_id, self._session_network))
                except Exception as exc:
                    logger.warning(
                        "e2e caddy upstream lookup failed session_id=%s: %s",
                        session_id,
                        exc,
                    )
        if self._neko_upstream:
            return self._neko_upstream
        return super().caddy_upstream_for(session_id)


class HostCaddyRouteManager(FileRouteManager):
    def __init__(
        self,
        table: RouteTable,
        *,
        routes_dir: Path,
        caddy_bin: Path,
        caddyfile: Path,
        admin_socket: Path,
    ) -> None:
        self._caddy = caddy_bin
        self._caddyfile = caddyfile
        self._admin = admin_socket
        super().__init__(
            table,
            routes_dir=routes_dir,
            validate_fn=self._validate,
            reload_fn=self._reload,
            fmt_fn=self._fmt,
        )

    def _validate(self) -> ProxySyncResult:
        return caddy_validate(self._caddy, self._caddyfile)

    def _reload(self) -> ProxySyncResult:
        return caddy_reload(self._caddy, self._caddyfile, self._admin)

    def _fmt(self, routes_file: Path) -> ProxySyncResult:
        return caddy_fmt_routes(self._caddy, routes_file)