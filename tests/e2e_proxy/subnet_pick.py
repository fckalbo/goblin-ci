"""Pick a Docker session subnet that does not overlap farm, H6 sim, or existing networks."""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Production session bridge on goblin-01 (docs/vm-lab.md).
_RESERVED_NETS: tuple[str, ...] = (
    "172.30.0.0/24",
    "172.31.0.0/30",
    "172.31.60.0/24",
    "172.31.61.0/24",
)

_E2E_CANDIDATE_START = ipaddress.ip_address("172.31.62.0")
_E2E_CANDIDATE_END = ipaddress.ip_address("172.31.255.240")
_E2E_BLOCK_PREFIX = 28


def _reserved() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [ipaddress.ip_network(s, strict=False) for s in _RESERVED_NETS]


def _network_subnets_from_docker(client: Any) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    out: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for net in client.networks.list():
        cfg = (net.attrs.get("IPAM") or {}).get("Config") or []
        for entry in cfg:
            raw = (entry.get("Subnet") or "").strip()
            if not raw:
                continue
            try:
                out.append(ipaddress.ip_network(raw, strict=False))
            except ValueError:
                continue
    return out


def _overlaps_any(
    candidate: ipaddress.IPv4Network | ipaddress.IPv6Network,
    occupied: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    for other in occupied:
        if candidate.overlaps(other):
            return True
    return False


def iter_e2e_subnet_candidates() -> list[ipaddress.IPv4Network]:
    """All /28 candidates in the e2e scan range (for tests)."""
    step = 2 ** (32 - _E2E_BLOCK_PREFIX)
    start = int(_E2E_CANDIDATE_START)
    end = int(_E2E_CANDIDATE_END)
    candidates: list[ipaddress.IPv4Network] = []
    for net_int in range(start, end + 1, step):
        candidates.append(ipaddress.ip_network((net_int, _E2E_BLOCK_PREFIX), strict=False))
    return candidates


def pick_free_session_subnet(client: Any | None = None) -> str:
    """Return a /28 private subnet for one e2e run."""
    occupied = _reserved()
    if client is not None:
        occupied = occupied + _network_subnets_from_docker(client)
    for candidate in iter_e2e_subnet_candidates():
        if not _overlaps_any(candidate, occupied):
            proxy_ip = str(candidate.network_address + 2)
            logger.info(
                "e2e picked subnet=%s proxy_ip=%s (occupied=%s)",
                candidate,
                proxy_ip,
                len(occupied),
            )
            return str(candidate)
    raise RuntimeError(
        "no free /28 in 172.31.62.0–172.31.255.240 for e2e; remove stale Docker networks"
    )


def default_proxy_ip_for_subnet(subnet: str) -> str:
    net = ipaddress.ip_network(subnet.strip(), strict=False)
    return str(net.network_address + 2)