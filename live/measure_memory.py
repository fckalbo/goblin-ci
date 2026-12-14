"""Repeatable session-memory measurement on goblin-01. Invoked by scripts/measure-session-memory.sh."""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from control.catalog import image_pull_ref, load_catalog, resolve_image
from control.docker_runner import ContainerSpec, DockerRunner, build_spec, spec_is_safe

_MEASURE_LABEL = "goblin.measure"
_REMOVED: list[str] = []

_DEFAULT_URLS = [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://www.cnn.com/",
    "https://www.google.com/maps",
    "https://en.wikipedia.org/wiki/List_of_common_misconceptions",
    "https://www.theverge.com/",
]

_OPENER_MARKER = "/tmp/goblin-measure-opener"

_BROWSER_ANCHOR: dict[str, re.Pattern[str]] = {
    "firefox": re.compile(r"(?:^|/)(firefox)(?:\s|$)", re.I),
    "brave": re.compile(r"(?:^|/)(brave|brave-browser)(?:\s|$)", re.I),
    "chrome": re.compile(r"(?:^|/)(google-chrome|chrome)(?:\s|$)", re.I),
}

_BROWSER_DEFAULT_BIN: dict[str, str] = {
    "firefox": "firefox",
    "brave": "brave-browser",
    "chrome": "google-chrome",
}

_XDOTOOL_CLASS: dict[str, str] = {
    "brave": "Brave-browser",
    "chrome": "Google-chrome",
}

_FIREFOX_XDOTOOL_CLASSES = ("firefox", "Navigator")

_FIREFOX_ENV_KEYS = frozenset({"HOME", "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"})

_MIN_URLS_LOADED = 4


def url_title_hint(url: str) -> str:
    low = url.lower()
    if "youtube.com" in low:
        return "YouTube"
    if "cnn.com" in low:
        return "CNN"
    if "google.com/maps" in low:
        return "Maps"
    if "wikipedia.org" in low:
        return "Wikipedia"
    if "theverge.com" in low:
        return "Verge"
    host = low.split("://", 1)[-1].split("/")[0]
    return host.split(".")[0].capitalize()


def parse_limits(raw: str) -> list[int]:
    parts = [p.strip() for p in (raw or "").split() if p.strip()]
    if not parts:
        return [2048, 2560, 3072, 4096]
    return [int(p) for p in parts]


@dataclass(frozen=True)
class ProcLine:
    pid: int
    cmdline: str
    starttime: int


@dataclass(frozen=True)
class OpenerPlan:
    image_id: str
    method: str
    argv: list[str]
    binary: str
    user_data_dir: str | None
    extra_env: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ExecResult:
    returncode: int
    stdout: str
    stderr: str


def is_measurement_noise(proc: ProcLine) -> bool:
    low = proc.cmdline.lower()
    if "pgrep" in low:
        return True
    if "bash" in low and "pgrep" in low:
        return True
    return False


def cmdline_matches_browser(proc: ProcLine, image_id: str) -> bool:
    pat = _BROWSER_ANCHOR.get(image_id)
    if not pat:
        return False
    return bool(pat.search(proc.cmdline.replace("\x00", " ")))


def is_firefox_main_process(proc: ProcLine) -> bool:
    cmd = proc.cmdline.replace("\x00", " ")
    return (
        not is_measurement_noise(proc)
        and cmdline_matches_browser(proc, "firefox")
        and "-contentproc" not in cmd
    )


def is_firefox_content_process(proc: ProcLine) -> bool:
    cmd = proc.cmdline.replace("\x00", " ")
    return (
        not is_measurement_noise(proc)
        and cmdline_matches_browser(proc, "firefox")
        and "-contentproc" in cmd
    )


def firefox_content_process_count(procs: Iterable[ProcLine]) -> int:
    return sum(1 for p in procs if is_firefox_content_process(p))


def browser_main_pid(procs: Iterable[ProcLine], image_id: str) -> int | None:
    if image_id == "firefox":
        candidates = [p for p in procs if is_firefox_main_process(p)]
    else:
        candidates = [
            p for p in procs if not is_measurement_noise(p) and cmdline_matches_browser(p, image_id)
        ]
    if not candidates:
        return None
    oldest = min(candidates, key=lambda p: (p.starttime, p.pid))
    return oldest.pid


def browser_content_process_count(procs: Iterable[ProcLine], image_id: str) -> int:
    if image_id == "firefox":
        return firefox_content_process_count(procs)
    return sum(
        1 for p in procs if not is_measurement_noise(p) and cmdline_matches_browser(p, image_id)
    )


def main_browser_cmdline(procs: Iterable[ProcLine], image_id: str) -> str | None:
    pid = browser_main_pid(procs, image_id)
    if pid is None:
        return None
    for proc in procs:
        if proc.pid == pid:
            return proc.cmdline
    return None


def parse_browser_binary(main_cmdline: str | None, image_id: str) -> str:
    default = _BROWSER_DEFAULT_BIN.get(image_id, image_id)
    if not main_cmdline:
        return default
    first = main_cmdline.strip().split()[0]
    pat = _BROWSER_ANCHOR.get(image_id)
    if pat and pat.search(first):
        return first
    return default


def parse_chromium_profile_flags(cmdline: str) -> tuple[str | None, list[str]]:
    user_data_dir = None
    extra: list[str] = []
    for token in cmdline.split():
        if token.startswith("--user-data-dir="):
            user_data_dir = token.split("=", 1)[1]
            extra.append(token)
        elif token.startswith("--profile-directory="):
            extra.append(token)
    return user_data_dir, extra


def firefox_uses_no_remote(main_cmdline: str | None) -> bool:
    return "--no-remote" in (main_cmdline or "")


def opener_strategy(image_id: str, main_cmdline: str | None) -> str:
    """native_then_xdotool | xdotool_only"""
    if image_id == "firefox" and firefox_uses_no_remote(main_cmdline):
        return "xdotool_only"
    return "native_then_xdotool"


def parse_firefox_profile_flags(cmdline: str) -> list[str]:
    flags: list[str] = []
    tokens = cmdline.split()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in ("-P", "--profile", "-profile") and i + 1 < len(tokens):
            flags.extend([token, tokens[i + 1]])
            i += 2
            continue
        if token.startswith("--profile=") or token == "-no-remote":
            flags.append(token)
        i += 1
    return flags


def firefox_exec_env(environ: dict[str, str]) -> tuple[str, ...]:
    picked: list[str] = []
    for key in sorted(environ):
        if key.startswith("MOZ_") or key in _FIREFOX_ENV_KEYS:
            picked.append(f"{key}={environ[key]}")
    if not any(item.startswith("DISPLAY=") for item in picked):
        picked.append("DISPLAY=:99.0")
    if not any(item.startswith("MOZ_APP_REMOTINGNAME=") for item in picked):
        picked.append("MOZ_APP_REMOTINGNAME=firefox")
    return tuple(picked)


def build_firefox_open_shell(url: str, main_cmdline: str | None) -> tuple[str, str]:
    binary = parse_browser_binary(main_cmdline, "firefox")
    profile_flags = parse_firefox_profile_flags(main_cmdline or "")
    q = shlex.quote(url)
    ff = shlex.quote(binary)
    prof = " ".join(shlex.quote(flag) for flag in profile_flags)
    mid = f"{prof} " if prof else ""
    shell = (
        f"timeout 8 {ff} {mid}-remote 'openurl({q},new-tab)' 2>/dev/null || "
        f"timeout 10 {ff} {mid}--new-tab {q}"
    )
    return shell, binary


def build_chromium_open_shell(url: str, main_cmdline: str | None, image_id: str) -> tuple[str, str, str | None]:
    binary = parse_browser_binary(main_cmdline, image_id)
    user_data_dir, profile_flags = parse_chromium_profile_flags(main_cmdline or "")
    q = shlex.quote(url)
    flags = " ".join(shlex.quote(f) for f in profile_flags)
    mid = f"{flags} " if flags else ""
    shell = f"timeout 10 {shlex.quote(binary)} {mid}{q}"
    return shell, binary, user_data_dir


def build_logged_detached_argv(inner_shell: str, marker: str = _OPENER_MARKER) -> list[str]:
    script = (
        f"nohup bash -c {shlex.quote(inner_shell + f'; echo $? > {marker}.ec')} "
        f">{marker}.out 2>{marker}.err </dev/null &"
    )
    return ["bash", "-c", script]


def build_native_open_plan(
    image_id: str,
    url: str,
    main_cmdline: str | None,
) -> OpenerPlan:
    if image_id == "firefox":
        shell, binary = build_firefox_open_shell(url, main_cmdline)
        return OpenerPlan(
            image_id=image_id,
            method="native",
            argv=build_logged_detached_argv(shell),
            binary=binary,
            user_data_dir=None,
            extra_env=(),
        )
    shell, binary, udd = build_chromium_open_shell(url, main_cmdline, image_id)
    return OpenerPlan(
        image_id=image_id,
        method="native",
        argv=build_logged_detached_argv(shell),
        binary=binary,
        user_data_dir=udd,
        extra_env=(),
    )


def xdotool_class_for(image_id: str) -> str:
    if image_id == "firefox":
        return _FIREFOX_XDOTOOL_CLASSES[0]
    return _XDOTOOL_CLASS.get(image_id, image_id)


def parse_xdotool_window_id(stdout: str) -> str | None:
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    if not lines:
        return None
    wid = lines[-1]
    return wid if wid.isdigit() else None


def build_xdotool_open_plan(image_id: str, url: str) -> OpenerPlan:
    key = "ctrl+l"
    if image_id == "firefox":
        inner = (
            "W=$(xdotool search --onlyvisible --class firefox | tail -1); "
            "test -n \"$W\" && "
            "xdotool windowactivate --sync \"$W\" && "
            "xdotool key --window \"$W\" --clearmodifiers ctrl+l && "
            f"xdotool type --window \"$W\" --delay 20 {shlex.quote(url)} && "
            "xdotool key --window \"$W\" Return"
        )
    else:
        cls = xdotool_class_for(image_id)
        inner = (
            f"xdotool search --onlyvisible --class {cls} windowactivate --sync "
            f"key --clearmodifiers {key} sleep 0.3 type --delay 8 "
            + repr(url)
            + " key Return"
        )
    shell = f"timeout 25 bash -c {shlex.quote(inner)}"
    return OpenerPlan(
        image_id=image_id,
        method="xdotool",
        argv=build_logged_detached_argv(shell),
        binary="xdotool",
        user_data_dir=None,
        extra_env=(),
    )


def browsing_restart_events(
    *,
    browsing_started: bool,
    content_baseline: int,
    prev_pid: int | None,
    pid: int | None,
    content_count: int,
    content_drop_seen: bool,
) -> tuple[int | None, int, bool]:
    """Return (updated_pid, restart_inc, updated_content_drop_seen)."""
    inc = 0
    updated_pid = prev_pid
    if prev_pid is not None and pid is not None and pid != prev_pid:
        inc += 1
        updated_pid = pid
    elif prev_pid is None and pid is not None:
        updated_pid = pid
    drop_seen = content_drop_seen
    if (
        browsing_started
        and content_baseline > 1
        and content_count <= 1
        and not content_drop_seen
    ):
        inc += 1
        drop_seen = True
    return updated_pid, inc, drop_seen


def parse_proc_snapshot(raw: str) -> list[ProcLine]:
    data = json.loads(raw)
    out: list[ProcLine] = []
    for row in data:
        out.append(
            ProcLine(
                pid=int(row["pid"]),
                cmdline=str(row.get("cmdline") or ""),
                starttime=int(row.get("starttime") or 0),
            )
        )
    return out


def markdown_row(result: RunResult, *, invalid: bool) -> str:
    tag = "INVALID" if invalid else "ok"
    return (
        f"| {result.limit_mib} | {result.shm_mib} | {result.startup_peak_mib} "
        f"| {result.browsing_peak_mib} | {result.lifetime_peak_mib} | {result.oom_kill} "
        f"| {result.limit_hits} | {result.browser_restarts} | {result.content_processes} "
        f"| {result.urls_loaded}/{result.urls_total} | {tag} |"
    )


@dataclass
class RunResult:
    limit_mib: int
    shm_mib: int
    startup_peak_mib: int
    browsing_peak_mib: int
    lifetime_peak_mib: int
    oom_kill: int
    limit_hits: int
    browser_restarts: int
    content_processes: int
    urls_loaded: int
    urls_total: int


class ContainerExec:
    """docker exec wrapper; openers always use -d so measurement never blocks."""

    def __init__(
        self,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        *,
        sync_timeout: float = 30.0,
        detached_timeout: float = 15.0,
    ) -> None:
        self._runner = runner or subprocess.run
        self._sync_timeout = sync_timeout
        self._detached_timeout = detached_timeout
        self._opener_summary_logged = False
        self._opener_exit_logged = False

    def run_sync(
        self,
        container: str,
        argv: list[str],
        *,
        user: str = "neko",
        extra_env: Iterable[str] = (),
    ) -> ExecResult:
        cmd = self._docker_cmd(container, argv, user=user, extra_env=extra_env, detached=False)
        proc = self._runner(cmd, capture_output=True, text=True, timeout=self._sync_timeout, check=False)
        return ExecResult(proc.returncode, proc.stdout or "", proc.stderr or "")

    def run_detached(
        self,
        container: str,
        argv: list[str],
        *,
        user: str = "neko",
        extra_env: Iterable[str] = (),
    ) -> ExecResult:
        cmd = self._docker_cmd(container, argv, user=user, extra_env=extra_env, detached=True)
        proc = self._runner(cmd, capture_output=True, text=True, timeout=self._detached_timeout, check=False)
        return ExecResult(proc.returncode, proc.stdout or "", proc.stderr or "")

    @staticmethod
    def _docker_cmd(
        container: str,
        argv: list[str],
        *,
        user: str,
        extra_env: Iterable[str],
        detached: bool,
    ) -> list[str]:
        cmd = ["docker", "exec"]
        if detached:
            cmd.append("-d")
        cmd.extend(["-u", user])
        for item in ("DISPLAY=:99.0", *extra_env):
            cmd.extend(["-e", item])
        cmd.extend([container, *argv])
        return cmd

    def log_opener_plan_once(self, plan: OpenerPlan, *, detached_rc: int, detached_err: str) -> None:
        if self._opener_summary_logged:
            return
        self._opener_summary_logged = True
        err = detached_err.strip()
        extra = f" docker_rc={detached_rc}" + (f" docker_err={err[:200]!r}" if err else "")
        print(
            f"measure: opener image={plan.image_id} method={plan.method} "
            f"binary={plan.binary!r} user_data_dir={plan.user_data_dir!r}{extra}",
            file=sys.stderr,
        )

    def log_opener_exit_once(self, container: str) -> None:
        if self._opener_exit_logged:
            return
        self._opener_exit_logged = True
        script = (
            f"ec=$(cat {_OPENER_MARKER}.ec 2>/dev/null || echo missing); "
            f"err=$(head -c 400 {_OPENER_MARKER}.err 2>/dev/null || true); "
            'echo "ec=$ec"; echo "err=$err"'
        )
        res = self.run_sync(container, ["bash", "-c", script], user="root", extra_env=())
        text = (res.stdout or "").strip()
        print(f"measure: opener exit once: {text[:600]}", file=sys.stderr)

    def read_pid_environ(self, container: str, pid: int) -> dict[str, str]:
        script = f"""
import json
data = {{}}
try:
    raw = open('/proc/{int(pid)}/environ', 'rb').read().split(b'\\0')
    for item in raw:
        if b'=' not in item:
            continue
        key, value = item.split(b'=', 1)
        data[key.decode()] = value.decode('utf-8', 'replace')
except OSError:
    pass
print(json.dumps(data))
"""
        res = self.run_sync(container, ["python3", "-c", script], user="root")
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        try:
            loaded = json.loads(res.stdout)
            return loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError:
            return {}

    def open_url_native(self, container: str, image_id: str, url: str, procs: list[ProcLine]) -> OpenerPlan:
        main = main_browser_cmdline(procs, image_id)
        if image_id == "firefox" and firefox_uses_no_remote(main):
            raise RuntimeError("native firefox opener forbidden when main process uses --no-remote")
        extra_env: Iterable[str] = ()
        if image_id == "firefox":
            main_pid = browser_main_pid(procs, image_id)
            env = self.read_pid_environ(container, main_pid) if main_pid else {}
            extra_env = firefox_exec_env(env)
            if main and not self._opener_summary_logged:
                print(f"measure: firefox main_cmdline={main[:220]!r}", file=sys.stderr)
        plan = build_native_open_plan(image_id, url, main)
        merged = tuple({*plan.extra_env, *extra_env})
        res = self.run_detached(container, plan.argv, extra_env=merged)
        self.log_opener_plan_once(plan, detached_rc=res.returncode, detached_err=res.stderr)
        return plan

    def open_url_xdotool(self, container: str, image_id: str, url: str) -> OpenerPlan:
        plan = build_xdotool_open_plan(image_id, url)
        res = self.run_detached(container, plan.argv, extra_env=plan.extra_env)
        self.log_opener_plan_once(plan, detached_rc=res.returncode, detached_err=res.stderr)
        return plan

    def firefox_browser_window_id(self, container: str) -> str | None:
        res = self.run_sync(
            container,
            ["bash", "-c", "xdotool search --onlyvisible --class firefox | tail -1"],
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()
            if err:
                print(f"measure: firefox window search rc={res.returncode} err={err[:200]!r}", file=sys.stderr)
            return None
        return parse_xdotool_window_id(res.stdout)

    def open_url_firefox_xdotool(self, container: str, url: str) -> int:
        """Stepwise xdotool (ctrl+l in current tab); separate exec calls like goblin-01 manual test."""
        plan = OpenerPlan(
            image_id="firefox",
            method="xdotool",
            argv=[],
            binary="xdotool",
            user_data_dir=None,
        )
        if not self._opener_summary_logged:
            self._opener_summary_logged = True
            print("measure: opener image=firefox method=xdotool stepwise ctrl+l", file=sys.stderr)

        wid = self.firefox_browser_window_id(container)
        if not wid:
            print("measure: firefox xdotool no visible --class firefox window", file=sys.stderr)
            return 1

        steps: list[tuple[str, list[str]]] = [
            ("activate", ["xdotool", "windowactivate", "--sync", wid]),
            ("ctrl+l", ["xdotool", "key", "--window", wid, "--clearmodifiers", "ctrl+l"]),
            ("type", ["xdotool", "type", "--window", wid, "--delay", "20", url]),
            ("return", ["xdotool", "key", "--window", wid, "Return"]),
        ]
        last_rc = 0
        for name, argv in steps:
            res = self.run_sync(container, argv)
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip()
                print(
                    f"measure: firefox xdotool step={name} window={wid} rc={res.returncode} err={err[:200]!r}",
                    file=sys.stderr,
                )
                last_rc = res.returncode
                return last_rc
        _ = plan
        return last_rc

    def open_url_xdotool_sync(self, container: str, image_id: str, url: str) -> tuple[OpenerPlan, int]:
        if image_id == "firefox":
            rc = self.open_url_firefox_xdotool(container, url)
            plan = build_xdotool_open_plan(image_id, url)
            return plan, rc
        plan = build_xdotool_open_plan(image_id, url)
        res = self.run_sync(container, plan.argv, extra_env=plan.extra_env)
        return plan, res.returncode

    def window_titles(self, container: str, *, browser_class: str | None = None) -> str:
        if browser_class in _FIREFOX_XDOTOOL_CLASSES:
            wid = self.firefox_browser_window_id(container)
            if wid:
                proc = self.run_sync(container, ["xdotool", "getwindowname", wid])
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip()
        classes = (
            list(_FIREFOX_XDOTOOL_CLASSES)
            if browser_class in _FIREFOX_XDOTOOL_CLASSES
            else ([browser_class] if browser_class else [])
        )
        for cls in classes:
            if cls == "firefox":
                continue
            proc = self.run_sync(
                container,
                [
                    "xdotool",
                    "search",
                    "--onlyvisible",
                    "--class",
                    cls,
                    "getwindowname",
                    "%@",
                ],
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        proc = self.run_sync(
            container,
            ["xdotool", "search", "--onlyvisible", "--name", ".", "getwindowname", "%@"],
        )
        return (proc.stdout or "").strip()


def wait_for_title(
    cexec: ContainerExec,
    container: str,
    hint: str,
    browser_class: str | None,
    *,
    timeout: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = time.monotonic() + timeout
    low = hint.lower()
    while time.monotonic() < deadline:
        if low in cexec.window_titles(container, browser_class=browser_class).lower():
            return True
        sleep(1.5)
    return False


def try_load_url(
    cexec: ContainerExec,
    container: str,
    image_id: str,
    url: str,
    procs: list[ProcLine],
    browser_class: str | None,
    *,
    title_timeout: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    main = main_browser_cmdline(procs, image_id)
    hint = url_title_hint(url)
    strategy = opener_strategy(image_id, main)
    opener_rc = 0
    if strategy == "xdotool_only":
        if main:
            print(
                f"measure: firefox uses --no-remote; xdotool opener only. main_cmdline={main[:220]!r}",
                file=sys.stderr,
            )
        _, opener_rc = cexec.open_url_xdotool_sync(container, image_id, url)
    else:
        cexec.open_url_native(container, image_id, url, procs)
        if wait_for_title(
            cexec, container, hint, browser_class, timeout=title_timeout, sleep=sleep
        ):
            print(
                f"measure: url load {url!r} hint={hint!r} strategy={strategy} loaded=True",
                file=sys.stderr,
            )
            return True
        cexec.open_url_xdotool(container, image_id, url)
    loaded = wait_for_title(
        cexec, container, hint, browser_class, timeout=title_timeout, sleep=sleep
    )
    print(
        f"measure: url load {url!r} hint={hint!r} strategy={strategy} "
        f"opener_rc={opener_rc} loaded={loaded}",
        file=sys.stderr,
    )
    return loaded


def _load_settings():
    from control.settings import Settings

    return Settings()


def _active_session_containers(client) -> list[Any]:
    return client.containers.list(filters={"label": "goblin.session"})


def _pick_ports(bind_ip: str, used: set[int]) -> tuple[int, int]:
    import socket

    for http in range(19600, 19800, 2):
        if http in used:
            continue
        udp = http + 1
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((bind_ip, http))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.bind((bind_ip, udp))
        except OSError:
            continue
        return http, udp
    raise RuntimeError("could not allocate measure ports")


def _cgroup_paths(container_id: str) -> list[Path]:
    client = __import__("docker").from_env()
    c = client.containers.get(container_id)
    pid = c.attrs.get("State", {}).get("Pid")
    if not pid:
        return []
    paths: list[Path] = []
    base = Path("/sys/fs/cgroup")
    for line in Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8").splitlines():
        rel = line.split(":", 2)[-1].strip()
        mem = base / rel.lstrip("/") if rel.startswith("/") else base / rel
        if mem.is_dir():
            paths.append(mem)
    if not paths and (base / "system.slice").is_dir():
        prefix = (container_id or "")[:12]
        for ev in base.rglob("memory.current"):
            if prefix in str(ev):
                paths.append(ev.parent)
    return paths


def _read_cgroup_memory(container_id: str) -> tuple[int, int, int, int]:
    current = lifetime_peak = 0
    oom = 0
    anon_shmem = 0
    for mem_dir in _cgroup_paths(container_id):
        cur_f = mem_dir / "memory.current"
        peak_f = mem_dir / "memory.peak"
        stat_f = mem_dir / "memory.stat"
        ev_f = mem_dir / "memory.events"
        if cur_f.is_file():
            current = max(current, int(cur_f.read_text().strip()))
        if peak_f.is_file():
            lifetime_peak = max(lifetime_peak, int(peak_f.read_text().strip()))
        if stat_f.is_file():
            anon = shmem = 0
            for line in stat_f.read_text(encoding="utf-8").splitlines():
                if line.startswith("anon "):
                    anon = int(line.split()[1])
                if line.startswith("shmem "):
                    shmem = int(line.split()[1])
            anon_shmem = max(anon_shmem, anon + shmem)
        if ev_f.is_file():
            for line in ev_f.read_text(encoding="utf-8").splitlines():
                if line.startswith("oom_kill "):
                    oom = max(oom, int(line.split()[1]))
    return current, anon_shmem, lifetime_peak, oom


def _limit_hits(container_id: str) -> int:
    hits = 0
    for mem_dir in _cgroup_paths(container_id):
        ev_f = mem_dir / "memory.events"
        if ev_f.is_file():
            for line in ev_f.read_text(encoding="utf-8").splitlines():
                if line.startswith("max "):
                    hits = max(hits, int(line.split()[1]))
    return hits


def _proc_snapshot_script() -> str:
    return """
import json, os
out = []
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        with open(f'/proc/{pid}/cmdline','rb') as f:
            cmd = f.read().replace(b'\\0', b' ').decode('utf-8','replace').strip()
        if not cmd:
            continue
        stat = open(f'/proc/{pid}/stat').read().split()
        starttime = int(stat[21])
        out.append({'pid': int(pid), 'cmdline': cmd, 'starttime': starttime})
    except OSError:
        pass
print(json.dumps(out))
"""


def _container_procs(cexec: ContainerExec, name: str) -> list[ProcLine]:
    proc = cexec.run_sync(name, ["python3", "-c", _proc_snapshot_script()], user="root")
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return []
    try:
        return parse_proc_snapshot(proc.stdout or "[]")
    except json.JSONDecodeError:
        return []


def _content_process_count(cexec: ContainerExec, name: str, image_id: str) -> int:
    return browser_content_process_count(_container_procs(cexec, name), image_id)


def _main_browser_pid(cexec: ContainerExec, name: str, image_id: str) -> int | None:
    return browser_main_pid(_container_procs(cexec, name), image_id)


def _run_spec(
    client,
    spec: ContainerSpec,
    *,
    container_name: str,
) -> str:
    violations = spec_is_safe(spec)
    if violations:
        raise RuntimeError(f"unsafe spec: {violations}")
    if not DockerRunner(client).image_status(spec.image_ref).get("pulled"):
        raise RuntimeError(f"image not pulled: {spec.image_ref}")
    mem_bytes = int(spec.mem_limit_mib) * 1024 * 1024
    soft_bytes = int(spec.mem_soft_mib or (spec.mem_limit_mib * 9) // 10) * 1024 * 1024
    labels = {k: v for k, v in spec.labels.items() if k != "goblin.session"}
    labels[_MEASURE_LABEL] = "1"
    labels["goblin.image_id"] = spec.image_id
    run_kw: dict[str, Any] = {
        "name": container_name,
        "detach": True,
        "privileged": False,
        "cap_drop": list(spec.cap_drop),
        "cap_add": list(spec.cap_add),
        "security_opt": list(spec.security_opt),
        "shm_size": spec.shm_size,
        "network": spec.network,
        "mem_limit": mem_bytes,
        "memswap_limit": mem_bytes,
        "mem_reservation": soft_bytes,
        "nano_cpus": int(float(spec.cpus) * 1_000_000_000),
        "pids_limit": int(spec.pids_limit),
        "ports": spec.ports,
        "environment": spec.environment,
        "labels": labels,
        "restart_policy": {"Name": "no"},
    }
    if spec.binds:
        run_kw["volumes"] = list(spec.binds)
    container = client.containers.run(spec.image_ref, **run_kw)
    return str(container.id)


def _remove_container(client, name: str) -> None:
    try:
        c = client.containers.get(name)
    except Exception:
        return
    try:
        c.stop(timeout=10)
    except Exception:
        pass
    try:
        c.remove(force=True)
    except Exception:
        pass


def _cleanup_all(client) -> None:
    for name in list(_REMOVED):
        _remove_container(client, name)


def _bytes_to_mib(n: int) -> int:
    return int(round(n / (1024 * 1024)))


def run_measurement(
    *,
    image_id: str,
    limit_mib: int,
    urls: list[str],
    _run_index: int,
    cexec: ContainerExec | None = None,
) -> tuple[RunResult, bool]:
    cexec = cexec or ContainerExec()

    settings = _load_settings()
    catalog = load_catalog(settings.goblin_catalog_path)
    image = resolve_image(catalog, image_id, enable_tor=bool(settings.goblin_enable_tor), require_digest=True)
    client = __import__("docker").from_env()
    used_http = {int(p) for c in _active_session_containers(client) for p in _published_http_ports(c)}
    http_port, udp_port = _pick_ports(settings.goblin_bind_ip, used_http)
    session_id = f"measure_{uuid.uuid4().hex[:10]}"
    container_name = f"goblin-measure-{session_id}"
    _REMOVED.append(container_name)

    spec = build_spec(
        session_id=session_id,
        image=image,
        bind_ip=settings.goblin_bind_ip,
        http_port=http_port,
        udp_port=udp_port,
        session_password=os.environ.get("GOBLIN_MEASURE_PASSWORD", "measure-session-password-not-secret"),
        network=settings.goblin_session_network,
        mem_limit_mib=limit_mib,
        cpus=float(settings.goblin_session_cpus),
        pids_limit=int(settings.goblin_session_pids),
        require_digest=settings.goblin_require_digest,
    )
    shm_mib = _bytes_to_mib(spec.shm_size)
    container_id = _run_spec(client, spec, container_name=container_name)

    browser_class = xdotool_class_for(image_id)
    startup_deadline = time.time() + 30.0
    startup_peak_current = 0
    browser_pid = _main_browser_pid(cexec, container_name, image_id)
    content_baseline = _content_process_count(cexec, container_name, image_id)
    restarts = 0
    browsing_started = False
    content_drop_seen = False

    def _sample_restarts() -> None:
        nonlocal browser_pid, restarts, content_drop_seen
        pid = _main_browser_pid(cexec, container_name, image_id)
        count = _content_process_count(cexec, container_name, image_id)
        browser_pid, inc, content_drop_seen = browsing_restart_events(
            browsing_started=browsing_started,
            content_baseline=content_baseline,
            prev_pid=browser_pid,
            pid=pid,
            content_count=count,
            content_drop_seen=content_drop_seen,
        )
        restarts += inc

    try:
        while time.time() < startup_deadline:
            current, _anon, _peak, _oom = _read_cgroup_memory(container_id)
            startup_peak_current = max(startup_peak_current, current)
            time.sleep(2.0)

        content_baseline = _content_process_count(cexec, container_name, image_id)
        browser_pid = _main_browser_pid(cexec, container_name, image_id)

        tab_times = [0.0] + [25.0 * i for i in range(1, len(urls))]
        t0 = time.time()
        browsing_peak_current = 0
        oom_final = 0
        urls_loaded = 0

        for offset, url in zip(tab_times, urls, strict=False):
            while time.time() - t0 < offset:
                current, _anon, _peak, oom = _read_cgroup_memory(container_id)
                browsing_peak_current = max(browsing_peak_current, current)
                oom_final = max(oom_final, oom)
                _sample_restarts()
                time.sleep(2.0)

            browsing_started = True
            procs = _container_procs(cexec, container_name)
            if try_load_url(cexec, container_name, image_id, url, procs, browser_class):
                urls_loaded += 1
            _sample_restarts()

        soak_end = time.time() + 45.0
        while time.time() < soak_end:
            current, _anon, _peak, oom = _read_cgroup_memory(container_id)
            browsing_peak_current = max(browsing_peak_current, current)
            oom_final = max(oom_final, oom)
            _sample_restarts()
            time.sleep(2.0)

        cexec.log_opener_exit_once(container_name)

        final_proc = _content_process_count(cexec, container_name, image_id)
        _cur, _anon, lifetime_peak, oom_final = _read_cgroup_memory(container_id)
        oom_final = max(oom_final, oom)
        limit_hits = _limit_hits(container_id)

        invalid = urls_loaded < _MIN_URLS_LOADED
        result = RunResult(
            limit_mib=limit_mib,
            shm_mib=shm_mib,
            startup_peak_mib=_bytes_to_mib(startup_peak_current),
            browsing_peak_mib=_bytes_to_mib(browsing_peak_current),
            lifetime_peak_mib=_bytes_to_mib(lifetime_peak),
            oom_kill=oom_final,
            limit_hits=limit_hits,
            browser_restarts=restarts,
            content_processes=final_proc,
            urls_loaded=urls_loaded,
            urls_total=len(urls),
        )
        return result, invalid
    finally:
        _remove_container(client, container_name)
        if container_name in _REMOVED:
            _REMOVED.remove(container_name)


def _published_http_ports(container) -> list[int]:
    out: list[int] = []
    ports = (container.attrs.get("NetworkSettings") or {}).get("Ports") or {}
    for key, bindings in ports.items():
        if not str(key).startswith("8080"):
            continue
        for b in bindings or []:
            try:
                out.append(int(b.get("HostPort")))
            except (TypeError, ValueError):
                pass
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure Neko browser session memory under cgroup limits.")
    parser.add_argument("image_id", choices=sorted(_BROWSER_ANCHOR.keys()))
    parser.add_argument("--limits", default="2048 2560 3072 4096", help="MiB limits to test (space-separated)")
    parser.add_argument("--runs", type=int, default=2, help="Runs per limit")
    parser.add_argument("--urls", default="", help="Override tab URLs (comma-separated)")
    parser.add_argument("--force", action="store_true", help="Run even when goblin.session containers exist")
    args = parser.parse_args(argv)

    client = __import__("docker").from_env()
    active = _active_session_containers(client)
    if active and not args.force:
        print(
            f"refusing: {len(active)} session container(s) with goblin.session label (use --force)",
            file=sys.stderr,
        )
        return 2

    atexit.register(lambda: _cleanup_all(client))

    def _sig(_signum, _frame) -> None:
        _cleanup_all(client)
        sys.exit(130)

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)

    limits = parse_limits(args.limits)
    urls = [u.strip() for u in args.urls.split(",") if u.strip()] or list(_DEFAULT_URLS)

    print(
        "| limit_mib | shm_mib | startup_peak | browsing_peak | lifetime_peak | oom_kill "
        "| limit_hits | restarts | content_procs | urls_loaded | valid |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")

    settings = _load_settings()
    catalog = load_catalog(settings.goblin_catalog_path)
    image = resolve_image(catalog, args.image_id, enable_tor=bool(settings.goblin_enable_tor), require_digest=True)
    ref = image_pull_ref(image)
    if not DockerRunner(client).image_status(ref).get("pulled"):
        print(f"image not pulled: docker pull {ref}", file=sys.stderr)
        return 1

    for limit_mib in limits:
        for run_i in range(max(1, int(args.runs))):
            try:
                result, invalid = run_measurement(
                    image_id=args.image_id,
                    limit_mib=limit_mib,
                    urls=urls,
                    _run_index=run_i,
                )
                print(markdown_row(result, invalid=invalid))
            except Exception as exc:
                print(
                    f"| {limit_mib} | — | — | — | — | — | — | — | — | ERROR {exc!s} |",
                    file=sys.stderr,
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())