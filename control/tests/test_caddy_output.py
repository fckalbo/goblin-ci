from __future__ import annotations

from control.caddy_output import proxy_unavailable_reason, summarize_caddy_stderr


def test_summarize_skips_info_json_keeps_error() -> None:
    stderr = '\n'.join(
        [
            '{"level":"info","msg":"using config from file","file":"/etc/caddy/Caddyfile"}',
            '{"level":"info","msg":"adapted config"}',
            'Error: adapting config using caddyfile: permission denied',
        ]
    )
    summary = summarize_caddy_stderr(stderr)
    assert "using config from file" not in summary
    assert "permission denied" in summary


def test_proxy_unavailable_reason_prefers_error_line() -> None:
    stderr = (
        '{"level":"info","msg":"using config from file"}\n'
        "Error: Could not import /etc/goblin-routes/goblin-sessions.caddy: permission denied\n"
    )
    reason = proxy_unavailable_reason(stderr)
    assert "permission denied" in reason.lower()
    assert "using config from file" not in reason