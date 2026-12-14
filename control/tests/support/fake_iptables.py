#!/usr/bin/env python3
"""Minimal stateful iptables stub for host firewall integration tests."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def _state_path() -> Path:
    return Path(os.environ.get("FAKE_IPTABLES_STATE", "/tmp/fake-iptables.json"))


def _load() -> dict[str, Any]:
    path = _state_path()
    if not path.is_file():
        return {"chains": {}, "rules": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _save(data: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _rule_line(chain: str, parts: list[str]) -> str:
    return "-A " + chain + " " + " ".join(parts)


def _chain_rules(data: dict[str, Any], chain: str) -> list[list[str]]:
    return list(data["rules"].get(chain, []))


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    cmd = sys.argv[1]
    args = sys.argv[2:]
    data = _load()

    if cmd == "-N" and len(args) == 1:
        chain = args[0]
        data["chains"][chain] = True
        data["rules"].setdefault(chain, [])
        _save(data)
        return 0

    if cmd == "-F" and len(args) == 1:
        chain = args[0]
        if chain in data["rules"]:
            data["rules"][chain] = []
        _save(data)
        return 0

    if cmd == "-X" and len(args) == 1:
        chain = args[0]
        data["chains"].pop(chain, None)
        data["rules"].pop(chain, None)
        _save(data)
        return 0

    if cmd == "-S" and len(args) == 1:
        chain = args[0]
        if chain not in data.get("chains", {}):
            return 1
        for parts in _chain_rules(data, chain):
            print(_rule_line(chain, parts))
        return 0

    if cmd == "-A" and len(args) >= 1:
        chain = args[0]
        parts = args[1:]
        data["chains"][chain] = True
        data["rules"].setdefault(chain, []).append(parts)
        _save(data)
        return 0

    if cmd == "-I" and len(args) >= 1:
        chain = args[0]
        parts = args[1:]
        data["chains"][chain] = True
        rules = data["rules"].setdefault(chain, [])
        rules.insert(0, parts)
        _save(data)
        return 0

    if cmd == "-D" and len(args) >= 1:
        chain = args[0]
        parts = args[1:]
        rules = data["rules"].get(chain, [])
        for idx, rule in enumerate(rules):
            if rule == parts:
                del rules[idx]
                _save(data)
                return 0
        return 1

    if cmd == "-C" and len(args) >= 1:
        chain = args[0]
        parts = args[1:]
        if parts in _chain_rules(data, chain):
            return 0
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())