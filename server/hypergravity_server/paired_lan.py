"""Private LAN access for desktop shells whose app API uses a random loopback port."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Callable

from .config import DEFAULT_PORT, get_lan_ip
from .door import Door
from .lifecycle import PortInUseError, open_listening_socket

_LOCAL = tuple(ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class PairedLAN:
    """Only the authenticated device protocol, only while invited or paired.

    Use a stable port on one concrete LAN address so a saved link survives a restart.
    The app's HTTP listener stays on its own loopback socket.
    """

    def __init__(self, door: Door, wanted: Callable[[], bool]) -> None:
        self.door = door
        self.wanted = wanted
        self._lock = asyncio.Lock()
        self.url = ""

    async def refresh(self, *, inviting: bool = False) -> str:
        async with self._lock:
            address = ""
            if inviting or self.wanted():
                host = await asyncio.to_thread(get_lan_ip, use_cache=not inviting)
                try:
                    ip = ipaddress.IPv4Address(host)
                    if any(ip in network for network in _LOCAL):
                        address = f"http://{ip}:{DEFAULT_PORT}"
                except ValueError:
                    pass
            if address == self.url:
                return self.url
            self.door.close()
            self.url = ""
            if address:
                try:
                    sock = open_listening_socket(host, DEFAULT_PORT, check_loopback=False)
                except (OSError, PortInUseError):
                    return ""
                try:
                    await self.door.open(sock)
                except OSError:
                    sock.close()
                    return ""
                except BaseException:
                    sock.close()
                    raise
                self.url = address
            return self.url

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(20)
            await self.refresh()
