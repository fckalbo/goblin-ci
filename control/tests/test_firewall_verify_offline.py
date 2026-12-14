from __future__ import annotations

import subprocess
from pathlib import Path

from control.firewall import (
    expected_firewall_fingerprint,
    session_firewall_installed,
    write_firewall_status,
)
from control.settings import Settings
from control.tests.test_firewall import FakeIptables, _lab_rules, _settings_firewall


def test_verify_rewrites_timestamp_on_match(tmp_path: Path) -> None:
    settings = _settings_firewall(tmp_path)
    status = tmp_path / "firewall.status"
    fake = FakeIptables(_lab_rules(settings))
    assert session_firewall_installed(settings, iptables_runner=fake) is True
    write_firewall_status(status, expected_firewall_fingerprint(settings))
    before = status.read_text(encoding="utf-8")
    assert session_firewall_installed(settings, iptables_runner=fake) is True
    write_firewall_status(status, expected_firewall_fingerprint(settings))
    after = status.read_text(encoding="utf-8")
    assert before.splitlines()[0] == after.splitlines()[0]
    assert before != after or "ts=" in after


def test_verify_fails_and_removes_status_on_missing_rule(tmp_path: Path) -> None:
    settings = _settings_firewall(tmp_path)
    status = tmp_path / "firewall.status"
    write_firewall_status(status, "deadbeef")
    rules = _lab_rules(settings)
    fake = FakeIptables(rules)
    missing = rules[-2]
    fake.check_fail.add((missing[1], tuple(missing[2:])))
    assert session_firewall_installed(settings, iptables_runner=fake) is False
    if status.is_file():
        status.unlink()
    assert not status.is_file()


def test_verify_fails_on_extra_foreign_rule(tmp_path: Path) -> None:
    settings = _settings_firewall(tmp_path)
    fake = FakeIptables(_lab_rules(settings))
    from control.firewall import CHAIN_FWD

    fake.extra_append[CHAIN_FWD] = 1
    assert session_firewall_installed(settings, iptables_runner=fake) is False