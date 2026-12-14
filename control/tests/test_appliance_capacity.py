from __future__ import annotations

from control.appliance import effective_max_sessions


def test_appliance_seat_table_firefox_2560() -> None:
    reserve = 12288 + 1024
    mib = 2560
    assert (
        effective_max_sessions(
            configured=10,
            product_max=10,
            licence_cap=None,
            mem_total_mib=16 * 1024,
            gateway_reserve_mib=12288,
            goblin_reserve_mib=1024,
            per_session_mib=mib,
        )
        == 1
    )
    assert (
        effective_max_sessions(
            configured=10,
            product_max=10,
            licence_cap=None,
            mem_total_mib=24 * 1024,
            gateway_reserve_mib=12288,
            goblin_reserve_mib=1024,
            per_session_mib=mib,
        )
        == 4
    )
    assert (
        effective_max_sessions(
            configured=10,
            product_max=10,
            licence_cap=None,
            mem_total_mib=32 * 1024,
            gateway_reserve_mib=12288,
            goblin_reserve_mib=1024,
            per_session_mib=mib,
        )
        == 7
    )
    assert (
        effective_max_sessions(
            configured=10,
            product_max=10,
            licence_cap=None,
            mem_total_mib=40 * 1024,
            gateway_reserve_mib=12288,
            goblin_reserve_mib=1024,
            per_session_mib=mib,
        )
        == 10
    )