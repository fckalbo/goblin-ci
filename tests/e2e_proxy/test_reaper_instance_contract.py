"""Harness needs H6 instance-scoped reaper (control/tests/test_reaper_instance.py).

Re-import the canonical tests so `pytest tests/e2e_proxy` proves the same contract
on shared CI / e2e runs without duplicating FakeRunner setup.
"""

from __future__ import annotations

from control.tests.test_reaper_instance import (  # noqa: F401
    test_foreign_unlabelled_left_alone,
    test_two_instances_do_not_reap_each_other,
    test_unlabelled_in_db_adopted_and_reaped,
)


def test_h6_reaper_contract_documented() -> None:
    assert test_two_instances_do_not_reap_each_other.__module__ == "control.tests.test_reaper_instance"