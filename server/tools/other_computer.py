"""Check a disposable computer invitation. Never print inputs, replies or exceptions."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hypergravity_server import model_wire as wire, noise

LIMIT = 16 << 20


class Line(Protocol):
    async def send(self, packet: bytes) -> None: ...
    async def read(self) -> bytes: ...


class Direct:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer

    async def send(self, packet: bytes) -> None:
        self.writer.write(len(packet).to_bytes(2) + packet)
        await self.writer.drain()

    async def read(self) -> bytes:
        size = int.from_bytes(await self.reader.readexactly(2))
        wire.require(size > 0, "TCP length at byte 0")
        return await self.reader.readexactly(size)


class NoRedirect(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class Relay:
    def __init__(self, ws: Any):
        self.ws = ws

    async def send(self, packet: bytes) -> None:
        await self.ws.send(base64.b64encode(packet).decode("ascii"))

    async def read(self) -> bytes:
        while True:
            text = await self.ws.recv()
            wire.require(isinstance(text, str) and bool(text), "relay text")
            if not text.startswith("{"):
                try:
                    return base64.b64decode(text, validate=True)
                except ValueError:
                    raise wire.WrongField("relay base64") from None
            wire.require(parse(text).get("online") is not False, "relay host offline")


def key(fields: dict[str, str], name: str) -> bytes:
    value = wire.string(fields, name)
    wire.require(re.fullmatch(r"[a-zA-Z0-9_-]{43}", value) is not None, name)
    return base64.urlsafe_b64decode(value + "=")


@asynccontextmanager
async def open_line(fields: dict[str, str], route: str) -> AsyncIterator[Line]:
    try:
        url = urlsplit(fields[route])
        port = url.port
    except ValueError:
        raise wire.WrongField(route + " address or port") from None
    wire.require(url.scheme in ("http", "https") and bool(url.hostname) and url.username is None
                 and url.path in ("", "/") and not url.query and not url.fragment, route)
    if route == "relay":
        local = url.hostname in ("127.0.0.1", "::1", "localhost")
        wire.require(url.scheme == "https" or local, "relay HTTPS")
        scheme = "wss" if url.scheme == "https" else "ws"
        address = f"{scheme}://{url.netloc}/v1/wormhole/{fields['place']}"
        headers = {"X-Wormhole-Role": "client", "X-Wormhole-Auth": fields["proof"]}
        async with NoRedirect(address, additional_headers=headers, compression=None, close_timeout=1) as ws:
            yield Relay(ws)
    else:
        port = port or (443 if url.scheme == "https" else 80)
        reader, writer = await asyncio.open_connection(url.hostname, port)
        try:
            yield Direct(reader, writer)
        finally:
            writer.close()


def parse(text: str | bytes) -> dict[str, Any]:
    if isinstance(text, bytes):
        try:
            text = text.decode()
        except UnicodeDecodeError as exc:
            raise wire.WrongField(f"UTF-8 byte {exc.start}") from None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise wire.WrongField(f"JSON byte {len(text[:exc.pos].encode())}") from None
    wire.require(isinstance(obj, dict), "JSON object")
    return obj


class Probe:
    def __init__(self, line: Line, channel: noise.Channel) -> None:
        self.line, self.channel = line, channel
        self.packet = 0
        self.stream = 0

    async def put(self, kind: bytes, data: bytes = b"") -> None:
        await self.line.send(self.channel.seal(kind + self.stream.to_bytes(4) + data))

    async def read(self, kinds: bytes) -> tuple[bytes, bytes]:
        while True:
            packet = await self.line.read()
            try:
                frame = self.channel.open(packet)
            except noise.NoiseError:
                raise wire.WrongField(f"packet {self.packet} authentication") from None
            self.packet += 1
            wire.require(len(frame) >= 5, f"frame ends at byte {len(frame)}")
            if frame[:1] == b"X" and len(frame) >= 7:
                raise wire.WrongField(f"closed with code {int.from_bytes(frame[5:7])}")
            wire.require(frame[:1] in kinds + b"G", "frame kind at byte 0")
            for i, expected in enumerate(self.stream.to_bytes(4), 1):
                wire.require(frame[i] == expected, f"stream at byte {i}")
            if frame[:1] != b"G":
                return frame[:1], frame[5:]
            wire.require(len(frame) == 9, "credit at byte 5")

    async def body(self, kinds: bytes) -> dict[str, Any]:
        data = bytearray()
        while True:
            kind, part = await self.read(kinds)
            data.extend(part)
            wire.require(len(data) <= LIMIT, "message size")
            await self.put(b"G", (len(part) + 256).to_bytes(4))
            if kind == kinds[-1:]:
                return parse(bytes(data))

    async def get(self, path: str) -> dict[str, Any]:
        print("Checking GET " + path, flush=True)
        self.stream += 1
        await self.put(b"H", json.dumps({"method": "GET", "path": path, "headers": {}, "body": False}).encode())
        _, head = await self.read(b"H")
        wire.require(parse(head).get("status") == 200, "status (expected 200)")
        return await self.body(b"DE")

    async def run(self, server_id: str) -> None:
        await self.put(b"N", b'{"name":"Compatibility test","model":"Mac","app":"1"}')
        await self.put(b"P")
        _, data = await self.read(b"Q")
        wire.require(not data, "Q byte 5")
        print("Introduction and ping passed")
        health = await self.get("/health")
        wire.require(health.get("server_id") == server_id, "server_id")
        wire.string(health, "hostname")
        wire.string(health, "version")
        wire.require(health.get("os") in ("windows", "darwin", "linux"), "os")
        version = health.get("model_stream")
        wire.require(type(version) is int and version == wire.VERSION, "model_stream (expected 1)")
        me = await self.get("/api/devices/me")
        wire.require(me.get("rights") == "all", "rights (needs Everything)")
        models = (await self.get("/api/models")).get("models")
        wire.require(isinstance(models, list) and bool(models), "models (need one test model)")
        choices = []
        seen = set()
        for i, model in enumerate(models):
            prefix = f"models[{i}]"
            wire.require(isinstance(model, dict), prefix)
            wire.string(model, "display_name", prefix + ".")
            model_id = wire.string(model, "id", prefix + ".")
            wire.require(len(model_id) <= 512 and model_id not in seen, prefix + ".id")
            seen.add(model_id)
            wire.require(isinstance(model.get("loaded"), bool), prefix + ".loaded")
            if model.get("state", "ready") in ("loaded", "ready", "loading"):
                choices.append(model_id)
        wire.require(bool(choices), "models (none available)")
        print("Checking " + wire.PATH, flush=True)
        self.stream += 1
        await self.put(b"W", wire.PATH.encode())
        _, ack = await self.read(b"W")
        wire.require(not ack, "W byte 5")
        request = {"version": wire.VERSION, "model_id": choices[0], "tools": [], "context_length": 0,
                   "messages": [{"role": "user", "content": "Say hello."}], "effort": "", "temperature": 0}
        await self.put(b"T", json.dumps(request).encode())
        words = False
        while True:
            event = await self.body(b"MT")
            kind = wire.check_event(event)
            wire.require(kind != "error", "model reported an error")
            if kind == "content_delta":
                words |= bool(event["text"])
            if kind == "done":
                wire.require(words, "missing content_delta before done")
                await self.put(b"X", (1000).to_bytes(2))
                print("Model answer passed")
                return


async def check(file: Path) -> None:
    try:
        parts = urlsplit(file.read_text(encoding="utf-8-sig").strip())
    except (OSError, ValueError):
        raise wire.WrongField("link file or URI") from None
    wire.require(parts.scheme == "hypergravity" and parts.netloc == "pair", "link scheme or host")
    fields = dict(parse_qsl(parts.query))
    server_id = wire.string(fields, "server_id")
    mac, invite = key(fields, "mac"), key(fields, "invite")
    if "relay" in fields:
        key(fields, "proof")
        wire.require(bool(re.fullmatch(r"[a-zA-Z0-9_-]{16,64}", fields.get("place", ""))), "place")
    print("Link fields passed")
    own = X25519PrivateKey.generate()
    selector = hashlib.sha256(b"HG3 secret" + invite).digest()[:16]
    for route in ("lan", "tailscale", "relay"):
        if route not in fields:
            continue
        print("Checking " + route, flush=True)
        introduced = False
        try:
            async with asyncio.timeout(10) as deadline, open_line(fields, route) as line:
                handshake = noise.Initiator(own, mac, b"HG3", selector)
                await line.send(b"HG3" + handshake.message)
                answer = await line.read()
                wire.require(answer != b"\0", "invitation refused")
                wire.require(len(answer) == 80, f"handshake length (expected 80, got {len(answer)})")
                payload, channel = handshake.finish(invite, answer)
                wire.require(payload == mac, "handshake identity")
                print("Handshake passed")
                introduced = True
                deadline.reschedule(asyncio.get_running_loop().time() + 60)
                await Probe(line, channel).run(server_id)
                return
        except (OSError, EOFError):
            if introduced:
                raise
            print("No handshake reply on " + route)
    raise wire.WrongField("no reachable route")


def main() -> int:
    logging.disable(logging.CRITICAL)
    if len(sys.argv) != 2:
        print("Usage: python other_computer.py LINK_FILE")
        return 2
    try:
        asyncio.run(check(Path(sys.argv[1])))
        return 0
    except wire.WrongField as exc:
        print("Failed at " + str(exc))
    except noise.NoiseError:
        print("Failed at handshake authentication")
    except Exception:
        print("Could not finish the last step")
    return 1


if __name__ == "__main__":
    sys.exit(main())
