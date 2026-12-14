from __future__ import annotations

from control.sim_lab import orphan_test_container_labels, session_port_bases_overlap


def test_port_bases_farm_vs_sim_defaults_do_not_overlap() -> None:
    assert not session_port_bases_overlap(9000, 52000, 10, 9100, 53000, 10)


def test_port_bases_overlap_detects_shared_http() -> None:
    assert session_port_bases_overlap(9000, 53000, 10, 9005, 53000, 10)


def test_orphan_test_labels_without_sim_instance() -> None:
    labels = orphan_test_container_labels()
    assert labels == {"goblin.session": "gbl_orphan_test"}


def test_orphan_test_labels_with_sim_instance() -> None:
    labels = orphan_test_container_labels(instance_id="goblin-sim-instance")
    assert labels["goblin.sim"] == "1"
    assert labels["goblin.instance"] == "goblin-sim-instance"