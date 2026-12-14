from __future__ import annotations

import json

from control.appliance_sim_logs import (
    _parse_compose_ps,
    minimal_inspect_record,
    redacted_inspect_from_raw,
    sanitize_log_text,
)


def test_minimal_inspect_drops_config_env() -> None:
    raw = {
        "Name": "/goblin-sim-control",
        "RestartCount": 0,
        "State": {"Status": "running"},
        "Config": {
            "Env": [
                "GOBLIN_OPERATOR_TOKEN=super-secret-operator",
                "GOBLIN_HOP_TOKEN=hop-secret-value",
            ]
        },
        "HostConfig": {"Binds": ["/tmp/cert:/run/secrets/tls.crt:ro"]},
        "NetworkSettings": {"Networks": {"goblin-hop": {"IPAddress": "172.31.1.2"}}},
        "Mounts": [{"Type": "bind", "Source": "/tmp/cert", "Destination": "/run/secrets/tls.crt"}],
    }
    slim = minimal_inspect_record(raw)
    assert "Config" not in slim
    dumped = json.dumps(slim)
    assert "super-secret-operator" not in dumped
    assert "hop-secret" not in dumped
    assert redacted_inspect_from_raw([raw]) == slim


def test_parse_compose_ps_json_lines() -> None:
    raw = '{"Name":"goblin-sim-turn-render","State":"exited","ExitCode":1}\n'
    rows = _parse_compose_ps(raw)
    assert len(rows) == 1
    assert rows[0]["Name"] == "goblin-sim-turn-render"


def test_sanitize_log_text_redacts_tokens() -> None:
    text = "started GOBLIN_OPERATOR_TOKEN=abcdef0123456789\njson {\"turn_secret\": \"leak\"}\n"
    out = sanitize_log_text(text)
    assert "abcdef0123456789" not in out
    assert "REDACTED" in out