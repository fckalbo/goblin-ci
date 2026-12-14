"""Neko container capture at failure time."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .diagnostics import _redact, run_cmd


def _section(title: str, body: str) -> str:
    return f"=== {title} ===\n{body.strip() or '(empty)'}"


def _inspect_container_state(client: Any | None, container_id: str | None) -> str:
    if not client or not container_id:
        return "container missing (no id)"
    try:
        box = client.containers.get(container_id)
        box.reload()
    except Exception as exc:
        return f"container missing or gone: {exc}"
    attrs = box.attrs
    state = attrs.get("State") or {}
    picked = {
        "Status": state.get("Status"),
        "Running": state.get("Running"),
        "ExitCode": state.get("ExitCode"),
        "OOMKilled": state.get("OOMKilled"),
        "Error": state.get("Error"),
        "StartedAt": state.get("StartedAt"),
        "FinishedAt": state.get("FinishedAt"),
        "RestartCount": (attrs.get("RestartCount")),
    }
    nets = (attrs.get("NetworkSettings") or {}).get("Networks") or {}
    summary = {
        "Id": attrs.get("Id"),
        "Name": attrs.get("Name"),
        "State": picked,
        "Networks": nets,
    }
    return _redact(json.dumps(summary, indent=2, sort_keys=True))


def _container_logs(client: Any | None, container_id: str | None, *, tail: int = 80) -> str:
    if not client or not container_id:
        return "container missing (no id)"
    try:
        box = client.containers.get(container_id)
        raw = box.logs(tail=tail, timestamps=True)
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        return _redact(text)
    except Exception as exc:
        return f"logs unavailable: {exc}"


def farm_audit_path_from_env() -> Path | None:
    raw = (os.environ.get("GOBLIN_FARM_AUDIT") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_file() else None


def grep_farm_audit_for_session(
    session_id: str,
    *,
    audit_path: Path | str | None = None,
) -> str:
    """Scan farm JSONL audit for lines mentioning ``session_id`` (optional on shared VM)."""
    sid = (session_id or "").strip()
    if not sid:
        return "(no session id for audit grep)"
    path: Path | None
    if audit_path is not None:
        path = Path(audit_path)
    else:
        path = farm_audit_path_from_env()
    if path is None:
        return "(GOBLIN_FARM_AUDIT not set or file missing — set to farm audit JSONL on goblin-01)"
    if not path.is_file():
        return f"(audit path not a file: {path})"
    matches: list[str] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if sid in line:
                    matches.append(_redact(line.strip()))
    except OSError as exc:
        return f"audit read error: {exc}"
    if not matches:
        return f"(no lines containing {sid!r} in {path})"
    return "\n".join(matches[-30:])


def _container_missing(client: Any | None, container_id: str | None) -> bool:
    if not client or not container_id:
        return True
    try:
        client.containers.get(container_id).reload()
        return False
    except Exception:
        return True


def docker_events_for_container(
    container_id: str,
    *,
    since_unix: float | None,
    timeout_s: float = 12.0,
) -> str:
    if not container_id:
        return "no container id"
    short = container_id[:12]
    since = (
        datetime.fromtimestamp(since_unix, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        if since_unix
        else "10m"
    )
    until = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    proc = run_cmd(
        [
            "docker",
            "events",
            "--since",
            since,
            "--until",
            until,
            f"--filter=container={short}",
            "--format",
            "{{.Time}} {{.Action}} {{.Type}}",
        ]
    )
    out = (proc.stdout or proc.stderr or "").strip()
    if not out:
        return f"(no events since {since}; rc={proc.returncode})"
    return _redact(out)


def capture_neko_container_bundle(
    *,
    docker_client: Any | None,
    container_id: str | None,
    session_id: str | None = None,
    since_unix: float | None = None,
    farm_audit_path: Path | str | None = None,
) -> str:
    title = session_id or container_id or "unknown"
    inspect = _inspect_container_state(docker_client, container_id)
    missing = _container_missing(docker_client, container_id) or "missing" in inspect.lower()
    chunks = [
        _section(f"neko container state ({title})", inspect),
        _section(f"neko container logs tail 80 ({title})", _container_logs(docker_client, container_id)),
        _section(
            f"docker events container={container_id[:12] if container_id else '?'}",
            docker_events_for_container(container_id or "", since_unix=since_unix),
        ),
    ]
    if session_id and missing:
        chunks.append(
            _section(
                f"farm audit grep session_id={session_id}",
                grep_farm_audit_for_session(session_id, audit_path=farm_audit_path),
            )
        )
    return "\n\n".join(chunks)