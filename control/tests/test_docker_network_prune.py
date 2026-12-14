from __future__ import annotations

from unittest.mock import MagicMock

from control.docker_runner import _prune_session_networks


def test_prune_disconnects_foreign_network() -> None:
    client = MagicMock()
    container = MagicMock()
    container.id = "cid"
    container.name = "goblin-gbl_test"
    container.attrs = {
        "NetworkSettings": {
            "Networks": {"goblin-sessions": {}, "goblin-hop": {}},
        }
    }
    hop_net = MagicMock()
    client.networks.get.return_value = hop_net
    _prune_session_networks(client, container, "goblin-sessions")
    client.networks.get.assert_called_once_with("goblin-hop")
    hop_net.disconnect.assert_called_once_with(container, force=True)