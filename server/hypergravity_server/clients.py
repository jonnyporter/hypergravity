"""Which phones use this helper, as far as their requests tell."""

from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass

from .config import TAILSCALE_CGNAT
from .db import utc_now

ROUTE_LOCAL_NETWORK = "lan"
ROUTE_TAILSCALE = "tailscale"
ROUTE_RELAY = "relay"

# The phone asks for news every few seconds and pings an open session every 20 seconds.
CONNECTED_WITHIN_SECONDS = 45.0

RELAY_HOST = "wormhole"


@dataclass
class _Seen:
    route: str
    last_seen: str
    at: float


def is_this_mac(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def route_of(host: str | None) -> str | None:
    """The way somebody came, or `None` for this Mac and for what is not an address."""
    if host == RELAY_HOST:
        return ROUTE_RELAY
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    if address.is_loopback:
        return None
    in_tailnet = isinstance(address, ipaddress.IPv4Address) and address in TAILSCALE_CGNAT
    return ROUTE_TAILSCALE if in_tailnet else ROUTE_LOCAL_NETWORK


class ClientTracker:
    """Remembers when each device was last heard from. Kept in memory only."""

    def __init__(self) -> None:
        self._seen: dict[str, _Seen] = {}

    def note(self, host: str | None) -> None:
        route = route_of(host)
        if host and route:
            self._seen[host] = _Seen(route=route, last_seen=utc_now(), at=time.monotonic())

    def clear(self) -> None:
        self._seen.clear()

    def summary(self) -> list[dict[str, object]]:
        now = time.monotonic()
        newest_first = sorted(self._seen.values(), key=lambda s: s.at, reverse=True)
        return [
            {
                "route": seen.route,
                "last_seen": seen.last_seen,
                "connected": now - seen.at <= CONNECTED_WITHIN_SECONDS,
            }
            for seen in newest_first
        ]
