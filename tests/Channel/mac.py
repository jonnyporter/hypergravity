"""A Mac for the tests of the phone's side: the real door and the real way through the relay, with a
small app behind them. Started by the tests, which write one word a line and get one line of JSON."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from typing import Any

import uvloop

SETTINGS = Path(tempfile.mkdtemp(prefix="hg-channel-")) / "config.json"
os.environ["HYPERGRAVITY_CONFIG"] = str(SETTINGS)
# As a version from before version 3 has left it, with a phone that was paired then.
SETTINGS.write_text(json.dumps({"token": "the key of an old phone", "server_id": "mac-1"}))

from hypergravity_server.before import Before  # noqa: E402
from hypergravity_server.config import load_or_create_config  # noqa: E402
from hypergravity_server.devices import Devices  # noqa: E402
from hypergravity_server.door import Door  # noqa: E402
from hypergravity_server.pairing import new_pairing_code, pairing_places  # noqa: E402
from hypergravity_server.relay import Relay  # noqa: E402
from tests.fake_relay import FakeRelay  # noqa: E402

BLOCK = bytes(range(256)) * 256
seen: list[str] = []
others: list[asyncio.Server] = []


async def app(scope: Any, receive: Any, send: Any) -> None:
    path = scope["path"]
    if scope["type"] == "websocket":
        return await session(path.rsplit("/", 1)[-1], receive, send)
    seen.append(f"{scope['method']} {path}")

    async def body() -> Any:
        while (part := await receive())["type"] == "http.request":
            yield part["body"]
            if not part["more_body"]:
                return
        raise ConnectionError("The phone left")

    async def begin(status: int = 200) -> None:
        kind = dict(scope["headers"]).get(b"content-type", b"none")
        await send({"type": "http.response.start", "status": status, "headers": [(b"X-Kind", kind)]})

    async def piece(data: bytes, more: bool = True) -> None:
        await send({"type": "http.response.body", "body": data, "more_body": more})

    if path == "/echo":
        await begin(201)
        async for part in body():
            await piece(part)
        await piece(b"", False)
    elif path == "/size":
        size = 0
        async for part in body():
            size += len(part)
        await begin()
        await piece(str(size).encode(), False)
    elif path == "/large":
        left = int(scope["query_string"])
        await begin()
        while left:
            data = BLOCK[:left]
            left -= len(data)
            await piece(data, bool(left))
    elif path == "/refuse":
        await begin(413)
        await piece(b"Too much", False)
    elif path == "/half":
        await begin()
        await piece(b"half of it")
        raise RuntimeError("As it should")
    else:
        await receive()
        assert (await receive())["type"] == "http.disconnect"
        seen.append("left")


async def session(name: str, receive: Any, send: Any) -> None:
    await receive()
    if name == "none":
        return await send({"type": "websocket.close", "code": 4404, "reason": "No such session"})
    await send({"type": "websocket.accept"})
    if name == "flood":
        for number in range(5000):
            await send({"type": "websocket.send", "text": json.dumps(number)})
        return await send({"type": "websocket.close", "code": 1000, "reason": "That was all"})
    while (message := await receive())["type"] == "websocket.receive":
        await send({"type": "websocket.send", "text": message["text"]})
    seen.append(f"closed {message['code']}")


async def main() -> None:
    config = load_or_create_config()
    devices = Devices(config)
    before = Before(config)
    door = Door(app, devices, before)
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    await door.open(listener)
    async with FakeRelay() as fake:
        relay = Relay(app, devices, config, fake.url)
        relay.start()
        while not relay.connected:
            await asyncio.sleep(0.01)

        async def answer(word: str) -> Any:
            if word == "code":
                places = pairing_places(
                    config, lan_url=f"http://127.0.0.1:{port}", tailscale_url=None, relay_url=fake.url
                )
                return new_pairing_code(config, devices, places)["pairing_uri"]
            if word == "phones":
                return devices.summary()
            if word == "old phone":
                return before.is_here
            if word == "seen":
                told = list(seen)
                seen.clear()
                return told
            if word.startswith("remove "):
                return devices.remove(word.split()[1])
            if word == "away":
                return await relay.stop()
            if word == "back":
                return relay.start()
            if word in ("full", "free"):
                fake.is_full = word == "full"
                return None
            if word.startswith("put "):  # A frame of somebody's choice, to every phone.
                _, kind, number, data = word.split(" ")
                for phone in [one for here in devices._here.values() for one in here]:
                    phone.put(kind.encode(), int(number), bytes.fromhex(data))
                return None
            if word.startswith("say "):  # Something else at an address of its own, with one answer for all.
                words = bytes.fromhex(word.split(" ")[1])

                async def say(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                    writer.write(words)

                server = await asyncio.start_server(say, "127.0.0.1", 0)
                others.append(server)
                return f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            raise ValueError(word)

        lines = asyncio.StreamReader()
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
        print("ready", flush=True)
        # Ends with the tests, whichever way they end.
        while line := await lines.readline():
            print(json.dumps(await answer(line.decode().rstrip("\n"))), flush=True)
        door.close()
        await relay.stop()
        await devices.close(0.2)


# The loop that the real helper has.
asyncio.run(main(), loop_factory=uvloop.new_event_loop)
