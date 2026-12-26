"""Where somebody comes from."""

from __future__ import annotations

import ipaddress

from .config import TAILSCALE_CGNAT

ROUTE_LOCAL_NETWORK = "lan"
ROUTE_TAILSCALE = "tailscale"
ROUTE_RELAY = "relay"

RELAY_HOST = "wormhole"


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
