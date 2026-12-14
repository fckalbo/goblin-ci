"""Offline tests for live.measure_memory process matching and openers."""

from __future__ import annotations

import subprocess

from live.measure_memory import (
    ContainerExec,
    ProcLine,
    browser_content_process_count,
    browser_main_pid,
    browsing_restart_events,
    build_chromium_open_shell,
    build_firefox_open_shell,
    build_native_open_plan,
    build_xdotool_open_plan,
    firefox_exec_env,
    firefox_uses_no_remote,
    is_measurement_noise,
    opener_strategy,
    parse_firefox_profile_flags,
    try_load_url,
    url_title_hint,
)


def test_noise_excludes_bash_pgrep_self_match() -> None:
    noise = ProcLine(
        pid=9999,
        cmdline='bash -c "pgrep -f firefox" | head -n1',
        starttime=100,
    )
    assert is_measurement_noise(noise)


def test_browser_main_pid_ignores_pgrep_picks_oldest() -> None:
    procs = [
        ProcLine(pid=9999, cmdline='bash -c "pgrep -f firefox"', starttime=50),
        ProcLine(pid=200, cmdline="/usr/lib/firefox/firefox", starttime=1000),
        ProcLine(pid=201, cmdline="/usr/lib/firefox/firefox -contentproc", starttime=2000),
    ]
    assert browser_main_pid(procs, "firefox") == 200
    assert browser_content_process_count(procs, "firefox") == 1


def test_firefox_content_process_count_only_contentproc() -> None:
    procs = [
        ProcLine(pid=200, cmdline="/usr/lib/firefox/firefox --no-remote", starttime=1),
        ProcLine(
            pid=201,
            cmdline="/usr/lib/firefox/firefox -contentproc -parent 200",
            starttime=2,
        ),
        ProcLine(
            pid=202,
            cmdline="/usr/lib/firefox/firefox -contentproc -parent 200",
            starttime=3,
        ),
    ]
    assert browser_content_process_count(procs, "firefox") == 2


def test_parse_xdotool_window_id_takes_last() -> None:
    from live.measure_memory import parse_xdotool_window_id

    assert parse_xdotool_window_id("111\n222\n333\n") == "333"
    assert parse_xdotool_window_id("") is None


def test_browser_chromium_counts_content_procs_not_shell() -> None:
    procs = [
        ProcLine(pid=50, cmdline="pgrep -f brave", starttime=1),
        ProcLine(pid=300, cmdline="/opt/brave.com/brave/brave", starttime=500),
        ProcLine(pid=301, cmdline="/opt/brave.com/brave/brave --type=renderer", starttime=600),
    ]
    assert browser_main_pid(procs, "brave") == 300
    assert browser_content_process_count(procs, "brave") == 2


def test_url_title_hints() -> None:
    assert url_title_hint("https://www.youtube.com/watch?v=x") == "YouTube"
    assert url_title_hint("https://www.google.com/maps") == "Maps"


def test_native_open_plan_firefox_uses_remote_and_timeout() -> None:
    main = "/usr/lib/firefox/firefox -P default-release"
    plan = build_native_open_plan("firefox", "https://example.com/", main)
    assert plan.binary == "/usr/lib/firefox/firefox"
    inner, _bin = build_firefox_open_shell("https://example.com/", main)
    assert "-remote" in inner
    assert "-P default-release" in inner
    assert plan.extra_env == ()
    assert "nohup" in plan.argv[-1]


def test_firefox_profile_flags_from_cmdline() -> None:
    cmd = "/usr/lib/firefox/firefox -profile /home/neko/.mozilla/foo"
    assert parse_firefox_profile_flags(cmd) == ["-profile", "/home/neko/.mozilla/foo"]


def test_firefox_exec_env_picks_moz_and_display() -> None:
    env = firefox_exec_env({"HOME": "/home/neko", "MOZ_HEADLESS": "0", "DISPLAY": ":99.0"})
    joined = " ".join(env)
    assert "HOME=/home/neko" in joined
    assert "MOZ_HEADLESS=0" in joined
    assert "MOZ_APP_REMOTINGNAME=firefox" in joined


def test_browsing_restart_counts_content_collapse_once() -> None:
    pid, inc, seen = browsing_restart_events(
        browsing_started=True,
        content_baseline=8,
        prev_pid=10,
        pid=10,
        content_count=1,
        content_drop_seen=False,
    )
    assert inc == 1 and seen is True
    _, inc2, _ = browsing_restart_events(
        browsing_started=True,
        content_baseline=8,
        prev_pid=pid,
        pid=pid,
        content_count=1,
        content_drop_seen=seen,
    )
    assert inc2 == 0


def test_firefox_xdotool_plan_uses_ctrl_l_and_window_id() -> None:
    plan = build_xdotool_open_plan("firefox", "https://a/")
    joined = " ".join(plan.argv)
    assert "tail -1" in joined
    assert "ctrl+l" in joined
    assert '--window "$W"' in joined or "--window" in joined
    assert "ctrl+t" not in joined


def test_no_remote_skips_native_opener() -> None:
    main = "/usr/bin/firefox --no-remote -P default --display=:99.0"
    assert firefox_uses_no_remote(main)
    assert opener_strategy("firefox", main) == "xdotool_only"
    assert opener_strategy("brave", main) == "native_then_xdotool"


def test_no_remote_never_execs_firefox_binary() -> None:
    calls: list[str] = []

    def fake_runner(cmd, **kwargs):
        calls.append(" ".join(cmd))
        joined = " ".join(cmd)
        if "python3" in joined:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout='[{"pid":1,"cmdline":"/usr/bin/firefox --no-remote -P default","starttime":1}]',
                stderr="",
            )
        if "class firefox" in joined and "tail -1" in joined:
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout="99999\n", stderr=""
            )
        if "getwindowname" in joined:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout="YouTube - Video — Mozilla Firefox\n",
                stderr="",
            )
        if "xdotool" in joined:
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    cexec = ContainerExec(runner=fake_runner, sync_timeout=5.0)
    procs = [ProcLine(1, "/usr/bin/firefox --no-remote -P default", 1)]
    try_load_url(
        cexec,
        "ctr",
        "firefox",
        "https://www.youtube.com/watch?v=x",
        procs,
        "firefox",
        title_timeout=1.0,
        sleep=lambda _s: None,
    )
    assert not any(" exec -d " in c and "firefox" in c and "--new-tab" in c for c in calls)
    assert not any("firefox -remote" in c for c in calls)
    assert any("xdotool" in c for c in calls)
    assert any("ctrl+l" in c for c in calls)
    assert not any("ctrl+t" in c for c in calls)


def test_native_open_plan_brave_uses_main_binary_and_user_data_dir() -> None:
    main = "/opt/brave.com/brave/brave --user-data-dir=/home/neko/.config/BraveSoftware/Brave-Browser --profile-directory=Default"
    shell, binary, udd = build_chromium_open_shell("https://cnn.com/", main, "brave")
    assert binary == "/opt/brave.com/brave/brave"
    assert udd == "/home/neko/.config/BraveSoftware/Brave-Browser"
    assert "--user-data-dir=" in shell
    assert "--profile-directory=Default" in shell
    plan = build_native_open_plan("brave", "https://cnn.com/", main)
    assert plan.user_data_dir == udd
    assert plan.binary == binary


def test_native_open_plan_chrome_default_binary() -> None:
    plan = build_native_open_plan("chrome", "https://x/", None)
    assert plan.binary == "google-chrome"


def test_xdotool_plan_targets_browser_class() -> None:
    plan = build_xdotool_open_plan("firefox", "https://a/")
    assert "Brave-browser" not in " ".join(plan.argv)
    assert plan.method == "xdotool"


def test_native_open_url_uses_docker_exec_detached_only() -> None:
    calls: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    cexec = ContainerExec(runner=fake_runner)
    cexec.open_url_native(
        "ctr",
        "firefox",
        "https://example.com/",
        [ProcLine(1, "/usr/lib/firefox/firefox", 1)],
    )
    detached = [c for c in calls if len(c) > 2 and c[:3] == ["docker", "exec", "-d"]]
    assert len(detached) == 1
    assert not any("firefox --new-tab" in " ".join(c) and "-d" not in c for c in calls)

