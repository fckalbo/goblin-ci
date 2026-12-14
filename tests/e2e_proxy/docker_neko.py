"""E2e Docker runner: same Neko reachability as production (container IP on session network)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import urlparse

from control.docker_runner import ContainerSpec, DockerRunner

from .e2e_context import e2e_labels

E2E_DEFAULT_NETWORK = "goblin-e2e-sessions"


class E2eDockerRunner(DockerRunner):
    """Does not publish Neko on loopback — host firewall rules mirror production."""

    def __init__(self) -> None:
        super().__init__()
        self._cid_by_session: dict[str, str] = {}

    def start(self, spec: ContainerSpec) -> str:
        merged = {**spec.labels, **e2e_labels(), "goblin.e2e.role": "neko"}
        tagged = replace(spec, labels=merged)
        cid = super().start(tagged)
        self._cid_by_session[spec.session_id] = cid
        return cid

    def stop(self, container_id: str) -> None:
        sid = self._session_id_for_cid(container_id)
        if sid:
            self._cid_by_session.pop(sid, None)
        super().stop(container_id)

    def _session_id_for_cid(self, container_id: str) -> str | None:
        for sid, cid in self._cid_by_session.items():
            if cid == container_id:
                return sid
        return None

    def container_id_for(self, session_id: str) -> str | None:
        return self._cid_by_session.get(session_id)

    def stop_all_sessions(self) -> None:
        for cid in list(self._cid_by_session.values()):
            self.stop(cid)
        self._cid_by_session.clear()

    def session_http_base(self, session_id: str, network: str = E2E_DEFAULT_NETWORK) -> str:
        cid = self.container_id_for(session_id)
        if not cid:
            raise RuntimeError(f"no container for session {session_id}")
        return self.neko_http_base(cid, session_id, network)

    def caddy_upstream(self, session_id: str, network: str = E2E_DEFAULT_NETWORK) -> str:
        parsed = urlparse(self.session_http_base(session_id, network))
        host = parsed.hostname or ""
        port = parsed.port or 8080
        if not host:
            raise RuntimeError(f"no upstream host for session {session_id}")
        return f"{host}:{port}"

    def image_status(self, ref: str) -> dict[str, Any]:
        status = super().image_status(ref)
        if status.get("pulled"):
            return status
        try:
            client = self._client_obj()
            client.images.get(ref)
            return {"digest": ref.split("@", 1)[-1] if "@" in ref else None, "pulled": True}
        except Exception:
            return status

    def pull(self, ref: str) -> dict[str, Any]:
        client = self._client_obj()
        client.images.pull(ref)
        return {"digest": ref.split("@", 1)[-1] if "@" in ref else None, "pulled": True}


def docker_available() -> bool:
    try:
        import docker

        docker.from_env().ping()
        return True
    except Exception:
        return False