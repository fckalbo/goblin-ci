from __future__ import annotations

from control.capacity import check_capacity, ram_cost_mib


def test_ram_cost_classes() -> None:
    assert ram_cost_mib("firefox", firefox_mib=1024, chromium_mib=2200) == 1024
    assert ram_cost_mib("chromium", firefox_mib=1024, chromium_mib=2200) == 2200
    assert ram_cost_mib("brave", firefox_mib=1024, chromium_mib=2200) == 2200


def _firefox_kw(**extra: object) -> dict[str, object]:
    base = dict(
        active=0,
        max_sessions=100,
        cost_mib=1536,
        cpus=1.5,
        mem_total=8192,
        mem_available=8192,
        reserved_mib=0,
        reserved_cpus=0.0,
        reserve_mib=1024,
        ncpu=4,
        cpu_overcommit=2.0,
    )
    base.update(extra)
    return base


def test_max_sessions_gate() -> None:
    d = check_capacity(**_firefox_kw(active=100))
    assert d.ok is False
    assert d.reason == "max_sessions"


def test_ram_gate_even_under_100() -> None:
    d = check_capacity(**_firefox_kw(active=1, mem_available=1500, mem_total=8192, reserved_mib=5000))
    assert d.ok is False
    assert d.reason == "ram"


def test_ok_when_ram_and_count_fit() -> None:
    d = check_capacity(**_firefox_kw(active=2, reserved_mib=3072))
    assert d.ok is True


def test_ram_accounting_refuses_third_firefox_on_8gib() -> None:
    """Reserved RAM accounting, not MemAvailable alone, limits Firefox seats."""
    reserved = 2 * 2560
    d = check_capacity(
        active=2,
        max_sessions=100,
        cost_mib=2560,
        cpus=1.5,
        mem_total=8192,
        mem_available=7000,
        reserved_mib=reserved,
        reserved_cpus=4 * 1.5,
        reserve_mib=1024,
        ncpu=4,
        cpu_overcommit=2.0,
    )
    assert d.ok is False
    assert d.reason == "ram"
