"""Carry the same binary phone packets over the relay's text-only envelope."""

import asyncio
import base64
import json
from contextlib import suppress
from typing import Any

from .channel import Phone
from .clients import RELAY_HOST
from .noise import MAX_PACKET, VERSION
from .wormhole import WormholeHostBridge


class PhoneRelay(WormholeHostBridge):
    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        self._phones: dict[str, tuple[asyncio.Queue[bytes], asyncio.Task[None]]] = {}

    async def _handle_relay_message(self, conn_gen: int, ws: Any, raw: str) -> None:
        try:
            frame = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(frame, dict):
            return
        peer = frame.get("peer_id")
        if not isinstance(peer, str) or not 1 <= len(peer) <= 64:
            return
        if frame.get("type") == "wormhole_peer" and frame.get("online") is False:
            self._remove(peer)
            return
        if frame.get("type") != "wormhole_frame":
            return
        try:
            text = frame.get("envelope")
            if not isinstance(text, str) or len(text) > 87380:
                raise ValueError
            packet = base64.b64decode(text, validate=True)
            if not 16 <= len(packet) <= MAX_PACKET:
                raise ValueError
            if peer not in self._phones:
                if len(self._phones) >= 8 or not packet.startswith(VERSION):
                    return
                queue: asyncio.Queue[bytes] = asyncio.Queue(8)
                task = asyncio.create_task(self._serve(peer, queue, conn_gen, ws))
                self._phones[peer] = queue, task
            self._phones[peer][0].put_nowait(packet)
        except (ValueError, asyncio.QueueFull):
            self._remove(peer)

    async def _serve(self, peer: str, queue: asyncio.Queue[bytes], gen: int, ws: Any) -> None:
        async def send(packet: bytes) -> None:
            entry = self._phones.get(peer)
            if entry is None or entry[0] is not queue:
                raise ConnectionError("Stale relay peer")
            frame = {"type": "wormhole_frame", "peer_id": peer,
                     "envelope": base64.b64encode(packet).decode("ascii")}
            await self._send_raw(json.dumps(frame), expected_gen=gen, expected_ws=ws)

        try:
            await Phone(self.app, RELAY_HOST, send).run(queue.get)
        finally:
            if peer in self._phones and self._phones[peer][0] is queue:
                with suppress(Exception):
                    await send(b"")
                self._phones.pop(peer, None)

    def _remove(self, peer: str) -> None:
        entry = self._phones.pop(peer, None)
        if entry:
            entry[1].cancel()

    def _cleanup_all_peers(self) -> list[asyncio.Task[Any]]:
        tasks = [task for _, task in self._phones.values()]
        for peer in list(self._phones):
            self._remove(peer)
        return tasks
