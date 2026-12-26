"""A stand-in for the Worker in `relay/`, with its rules, that can also lie."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

MAX_CLIENTS = 4


class FakeRelay:
    def __init__(self) -> None:
        self.host: ServerConnection | None = None
        self.phones: dict[str, ServerConnection] = {}
        self.proofs: tuple[str, str] | None = None
        self.port = 0
        self.arrivals = 0
        # As what stands before the Worker answers when there is too much for it.
        self.is_full = False
        # Takes nothing from the host any more, and lets it stand there.
        self.is_deaf = False
        # Everything it was given, in both directions.
        self.seen: list[tuple[str, str]] = []
        # What to pass on instead of (to whom, which phone, text).
        self.lie: Callable[[str, str, str], list[tuple[str, str]]] = lambda to, phone, text: [(phone, text)]

    async def __aenter__(self) -> FakeRelay:
        self._server = await serve(
            self._visit, "127.0.0.1", self.port, process_request=self._check, max_size=16 << 20, compression=None
        )
        self.port = next(iter(self._server.sockets)).getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        self._server.close()
        await self._server.wait_closed()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _check(self, _: ServerConnection, request: Request) -> Response | None:
        self.arrivals += 1
        headers = request.headers
        if headers.get("X-Wormhole-Role") == "host":
            proofs = headers["X-Wormhole-Host-Auth"], headers["X-Wormhole-Client-Auth"]
            if self.proofs not in (None, proofs):
                return Response(403, "Forbidden", Headers())
            self.proofs = proofs
        elif self.is_full:
            return Response(429, "Too Many Requests", Headers())
        elif self.proofs is None:
            return Response(503, "Service Unavailable", Headers())
        elif headers.get("X-Wormhole-Auth") != self.proofs[1]:
            return Response(403, "Forbidden", Headers())
        return None

    async def _visit(self, socket: ServerConnection) -> None:
        assert socket.request is not None
        if socket.request.headers["X-Wormhole-Role"] == "host":
            await self._visit_of_host(socket)
        else:
            await self._visit_of_phone(socket)

    async def _visit_of_host(self, socket: ServerConnection) -> None:
        before, self.host = self.host, socket
        if before is not None:
            asyncio.create_task(before.close(4009, "Host superseded"))
        for phone in list(self.phones.values()):
            asyncio.create_task(phone.close(1012, "Host reconnected"))
        try:
            async for raw in socket:
                while self.is_deaf:
                    await asyncio.sleep(0.01)
                assert isinstance(raw, str)
                if raw == '{"type":"wormhole_ping"}':
                    await socket.send('{"type":"wormhole_pong"}')
                    continue
                told = json.loads(raw)
                if told.get("type") == "wormhole_hooks":
                    assert isinstance(told["hook_ids"], list) and isinstance(told["paused"], bool)
                    continue
                self.seen.append(("phone", told["envelope"]))
                for phone, text in self.lie("phone", told["peer_id"], told["envelope"]):
                    if phone in self.phones:
                        await _tell(self.phones[phone], text)
        except ConnectionClosed:
            pass
        finally:
            if self.host is socket:
                self.host = None
                for phone_socket in list(self.phones.values()):
                    await _tell(phone_socket, _peer("host", False))

    async def _visit_of_phone(self, socket: ServerConnection) -> None:
        name = str(uuid.uuid4())
        while len(self.phones) >= MAX_CLIENTS:
            oldest = next(iter(self.phones))
            asyncio.create_task(self.phones.pop(oldest).close(1012, "Evicted by newer client"))
            await self._tell_host(_peer("client", False, oldest))
        self.phones[name] = socket
        await _tell(socket, _peer("host", self.host is not None))
        await self._tell_host(_peer("client", True, name))
        try:
            async for raw in socket:
                assert isinstance(raw, str)
                self.seen.append(("host", raw))
                for phone, text in self.lie("host", name, raw):
                    await self.to_host(phone, text)
        except ConnectionClosed:
            pass
        finally:
            if self.phones.pop(name, None) is not None:
                await self._tell_host(_peer("client", False, name))

    async def to_host(self, phone: str, text: str) -> None:
        await self._tell_host(json.dumps({"type": "wormhole_frame", "peer_id": phone, "envelope": text}))

    async def _tell_host(self, text: str) -> None:
        if self.host is not None:
            await _tell(self.host, text)


async def _tell(socket: ServerConnection, text: str) -> None:
    try:
        await socket.send(text)
    except ConnectionClosed:
        pass


def _peer(role: str, online: bool, name: str | None = None) -> str:
    told: dict[str, Any] = {"type": "wormhole_peer", "role": role, "online": online}
    return json.dumps(told if name is None else {**told, "peer_id": name})
