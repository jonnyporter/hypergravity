"""One owner, one marked Hands process and at most one unacknowledged picture."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import WebSocket, WebSocketDisconnect

from .computer.hands import Hands, HandsProblem
from .rights import ALL, caller_rights

AWAY = 60
HOUR = 3600
REASONS = {"secure", "locked", "permission", "invalid", "unavailable", "stopped", "away", "hour"}


class End(Exception):
    def __init__(self, reason: str = "invalid") -> None:
        self.reason = reason if reason in REASONS else "unavailable"


def unpack(value: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError
    return base64.b64decode(value, validate=True)


async def read(ws: WebSocket) -> dict[str, Any]:
    message = await ws.receive()
    if message["type"] == "websocket.disconnect":
        raise End("stopped")
    text = message.get("text")
    if not isinstance(text, str) or len(text) > 2048:
        raise End()
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise End() from None
    if not isinstance(data, dict):
        raise End()
    return data


@dataclass
class Grant:
    key: ec.EllipticCurvePublicKey
    mode: str = "off"
    version: str = field(default_factory=lambda: secrets.token_hex(16))
    revoked: asyncio.Event = field(default_factory=asyncio.Event)

    def verify(self, challenge: str, start: dict[str, Any]) -> tuple[str, str]:
        mode, codec = start.get("mode"), start.get("codec")
        if (self.mode not in ("see", "control") or mode not in ("see", self.mode)
                or codec not in ("hevc", "h264") or start.keys() != {"mode", "codec", "signature"}):
            raise End()
        try:
            self.key.verify(unpack(start["signature"]), f"screen/1|{challenge}|{mode}|{codec}".encode(),
                            ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError):
            raise End() from None
        return mode, codec


@dataclass
class Pace:
    level: int = 0
    quick: int = 0

    def reply(self, seconds: float) -> None:
        if seconds > 0.12:
            self.level = min(2, self.level + 1)
        self.quick = self.quick + 1 if seconds < 0.065 else 0
        if self.quick >= 24:
            self.level = max(0, self.level - 1)
            self.quick = 0


def owner_input(data: Any) -> dict[str, Any]:
    """Only owner gestures. Hands releases an interrupted drag locally."""
    if not isinstance(data, dict):
        raise End()
    kind = data.get("kind")
    value = data.get(kind) if kind in ("key", "text") else None
    if isinstance(value, str) and value.isprintable() and 0 < len(value) <= 64 and set(data) == {"kind", kind}:
        if kind == "key" and (len(value.encode()) > 64 or any(c.isspace() for c in value)):
            raise End()
        return data
    taps = ("tap", "right", "double")
    if kind not in (*taps, "dragStart", "dragMove", "dragEnd", "drag", "scroll"):
        raise End()
    keys = {"kind", "at"}
    if kind in taps and "modifiers" in data:
        keys.add("modifiers")
        mods = data["modifiers"]
        if (not isinstance(mods, list) or not 1 <= len(mods) <= 2
                or any(m not in ("cmd", "shift") for m in mods) or len(set(mods)) != len(mods)):
            raise End()
    if kind == "drag":
        keys.add("to")
    if kind == "scroll":
        keys.add("dy")
        if type(data.get("dy")) is not int or not 0 < abs(data["dy"]) <= 2000:
            raise End()
    if data.keys() != keys:
        raise End()
    for field in keys & {"at", "to"}:
        point = data[field]
        if not isinstance(point, list) or len(point) != 2 or not all(type(x) in (float, int) and 0 <= x <= 1 for x in point):
            raise End()
    return data


def record(fd: int, device: str, mode: str, reason: str | None = None) -> None:
    entry = {"at": time.time(), "event": "end" if reason else "start", "device": device, "mode": mode}
    if reason:
        entry["reason"] = reason
    line = (json.dumps(entry) + "\n").encode()
    if os.write(fd, line) != len(line):
        raise OSError("Incomplete screen record")
    os.fsync(fd)


@contextmanager
def journal(db: Path, *, create: bool = True) -> Iterator[int]:
    """Hold the same private file until the end. A pipe must not block the helper."""
    flags = os.O_RDWR | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(db.with_name("screen.jsonl"), flags | (os.O_CREAT if create else 0), 0o600)
    try:
        info = os.fstat(fd)
        uid_ok = not hasattr(os, "getuid") or info.st_uid == os.getuid()
        mode_ok = os.name == "nt" or not (info.st_mode & 0o077)
        if not stat.S_ISREG(info.st_mode) or not uid_ok or info.st_nlink != 1 or not mode_ok:
            raise OSError("Unsafe screen record")
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        size = os.fstat(fd).st_size
        if size:
            offset = max(0, size - 1024)
            if hasattr(os, "pread"):
                tail = os.pread(fd, 1024, offset)
            else:
                os.lseek(fd, offset, os.SEEK_SET)
                tail = os.read(fd, 1024)
            try:
                previous = json.loads(tail.splitlines()[-1])
                if not tail.endswith(b"\n") or not isinstance(previous, dict) or previous["event"] not in ("start", "end"):
                    raise ValueError
                if previous["event"] == "start":
                    # The previous helper went away before it could close its record.
                    record(fd, previous["device"], previous["mode"], "interrupted")
            except (ValueError, IndexError, KeyError, RecursionError):
                raise OSError("Incomplete screen record") from None
        yield fd
    finally:
        os.close(fd)


def recover_screen_record(db: Path) -> None:
    with suppress(OSError), journal(db, create=False):
        pass


class Viewer:
    def __init__(self, ws: WebSocket, device: str, grant: Grant, mode: str) -> None:
        self.ws, self.device, self.grant, self.mode = ws, device, grant, mode
        self.hands = Hands(arguments=["--screen"])
        self.hands.on_event = self._event
        self.pace = Pace()
        self.begin = self.heard = time.monotonic()
        self.sent: float | None = None
        self.number = 0
        self.generation: int | None = None
        self.presented = False
        self.ack = asyncio.Event()
        self.finished = asyncio.Event()
        self.reason = "stopped"

    def _event(self, event: dict[str, Any]) -> None:
        if event.get("event") == "ended":
            self.reason = event.get("reason", "unavailable")
            self.finished.set()

    def guard(self) -> None:
        if self.finished.is_set():
            raise End(self.reason)
        if self.grant.revoked.is_set() or caller_rights(self.ws) != ALL or self.ws.app.state.devices.kind_of(self.device) != "phone":
            raise End("stopped")
        if self.generation is not None and not self.hands.is_running:
            raise End("unavailable")
        now = time.monotonic()
        if now - self.begin >= HOUR:
            raise End("hour")
        if now - self.heard >= AWAY or self.sent is not None and now - self.sent >= AWAY:
            raise End("away")

    async def watch(self) -> None:
        while True:
            self.guard()
            try:
                await asyncio.wait_for(self.finished.wait(), 0.1)
            except TimeoutError:
                pass

    async def frames(self, codec: str) -> None:
        self.guard()
        await self.hands.ask("start", mode=self.mode, codec=codec, limit=12)
        self.generation = self.hands.generation
        while True:
            self.guard()
            result = await self.hands.ask("next", level=self.pace.level, of=self.generation, limit=5)
            self.guard()
            if result.get("idle") is True:
                continue
            frame = unpack(result.get("frame", ""))
            if not 0 < len(frame) <= 4 * 1024**2:
                raise End("unavailable")
            self.number += 1
            self.ack.clear()
            self.sent = time.monotonic()
            await self.ws.send_bytes(frame)
            await self.ack.wait()

    async def receive(self) -> None:
        while True:
            data = await read(self.ws)
            self.guard()
            self.heard = time.monotonic()
            if len(data) != 1:
                raise End()
            if data.get("stop") is True:
                raise End("stopped")
            if data.get("ping") is True:
                continue
            if type(data.get("ack")) is int and data["ack"] == self.number and self.sent is not None:
                self.pace.reply(self.heard - self.sent)
                self.sent = None
                self.presented = True
                self.ack.set()
                continue
            if "input" in data and self.mode == "control" and self.presented:
                action = owner_input(data["input"])
                # Two Accessibility reads per eight letters can each wait 100 ms.
                batches = (len(action.get("text", "")) + 7) // 8
                try:
                    result = await self.hands.ask("input", input=action, of=self.generation, limit=1 + 0.4 * batches)
                except HandsProblem as exc:
                    if exc.why != "busy":
                        raise
                    result = {"refused": "busy"}
                self.guard()
                if result.get("refused") in ("secure", "busy"):
                    await self.ws.send_json({"refused": result["refused"]})
                continue
            raise End()

    async def run(self, codec: str) -> str:
        with journal(self.ws.app.state.db.db_path) as fd:
            record(fd, self.device, self.mode)
            return await self._watch_session(codec, fd)

    async def _watch_session(self, codec: str, fd: int) -> str:
        jobs = [asyncio.create_task(job) for job in (self.watch(), self.frames(codec), self.receive())]
        reason = "stopped"
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                job.result()
        except End as exc:
            reason = exc.reason
        except HandsProblem as exc:
            reason = {"locked": "locked", "no_permission": "permission", "stopped": "stopped"}.get(exc.why, "unavailable")
        except (WebSocketDisconnect, ConnectionError):
            pass
        except Exception:
            reason = "unavailable"
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            try:
                await self.hands.close()
            finally:
                record(fd, self.device, self.mode, reason)
        return reason


class Screens:
    def __init__(self) -> None:
        self.grants: dict[str, Grant] = {}
        self.active: Viewer | None = None

    def version(self, device: str) -> str | None:
        grant = self.grants.get(device)
        return grant.version if grant else None

    def status(self, device: str) -> dict[str, Any]:
        grant = self.grants.get(device)
        return {"mode": grant.mode if grant else "off", "prepared": grant is not None}

    def forget(self, device: str) -> None:
        if grant := self.grants.pop(device, None):
            grant.revoked.set()

    def reset(self) -> None:
        for device in list(self.grants):
            self.forget(device)

    async def connect(self, ws: WebSocket, device: str | None) -> None:
        if not device or not (grant := self.grants.get(device)) or grant.mode == "off":
            return await ws.close(4403)
        if self.active:
            return await ws.close(4409)
        await ws.accept()
        challenge = base64.b64encode(secrets.token_bytes(32)).decode()
        await ws.send_json({"challenge": challenge})
        try:
            mode, codec = grant.verify(challenge, await asyncio.wait_for(read(ws), 30))
            if grant.revoked.is_set() or caller_rights(ws) != ALL or ws.app.state.devices.kind_of(device) != "phone":
                raise End()
        except (TimeoutError, End):
            return await ws.close(4403)
        if self.active:
            return await ws.close(4409)
        self.active = Viewer(ws, device, grant, mode)
        try:
            reason = await self.active.run(codec)
        except OSError:
            reason = "unavailable"
        finally:
            self.active = None
        with suppress(Exception):
            async with asyncio.timeout(1):
                await ws.send_json({"end": reason})
                await ws.close()
