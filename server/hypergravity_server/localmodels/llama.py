"""Runs GGUF files with llama.cpp's server, which we build ourselves and pack into the app."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx

from ..lmstudio import AnswerReader, StreamEvent
from . import fit, thinking, words
from .find import Found
from .process import Child, Engine, EngineError, Helper, ProgressCallback

_STATE = "cmd_child_to_router:state:"
_GOODBYE = "cmd_router_to_child:exit\n"
MIB = 1024 * 1024


class _Reader(AnswerReader):
    """The same as for LM Studio, and what llama.cpp says about its progress and speed."""

    def __init__(self) -> None:
        super().__init__("llama-server")

    def extra(self, chunk: dict[str, Any]) -> list[StreamEvent]:
        events: list[StreamEvent] = []
        seen = chunk.get("prompt_progress")
        if isinstance(seen, dict) and (total := int(seen.get("total") or 0)):
            done, kept = int(seen.get("processed") or 0), int(seen.get("cache") or 0)
            events.append(reading(kept, done, total, float(seen.get("time_ms") or 0) / 1000))
        speed = chunk.get("timings")
        if isinstance(speed, dict) and "predicted_n" in speed:
            events.append(StreamEvent(kind="speed", figures={
                "kept": int(speed.get("cache_n") or 0),
                "read": int(speed.get("prompt_n") or 0),
                "read_seconds": float(speed.get("prompt_ms") or 0) / 1000,
                "written": int(speed.get("predicted_n") or 0),
                "write_seconds": float(speed.get("predicted_ms") or 0) / 1000,
                "guessed": int(speed.get("draft_n_accepted") or 0),
            }))
        return events


def reading(kept: int, done: int, total: int, seconds: float) -> StreamEvent:
    """How far it is with reading what is new. `kept` was read earlier."""
    new, read = max(1, total - kept), max(0, done - kept)
    left = seconds / read * (total - done) if read and seconds else None
    return StreamEvent(kind="reading", figures={
        "progress": min(1.0, read / new), "tokens": read, "total": new, "seconds_left": left,
    })


class LlamaEngine(Engine):
    kind = "llama"

    def __init__(
        self, program: Path, found: Found, context_length: int, *, base: Path, spare: int = 0,
        helper: Helper | None = None,
    ) -> None:
        super().__init__(found, context_length, helper)
        self._program = program
        self._key = secrets.token_urlsafe(32)
        self._client: httpx.AsyncClient | None = None
        self._template = ""
        # Room for conversations of other sessions, in memory that is free anyway.
        self._others = min(4096, max(0, spare) // 2 // MIB) if spare > 1024 * MIB else 0
        # It accepts any name for the model. It is also what it writes into its answers.
        files = [Path(f) for f in found.files]
        self.child = Child(
            program, self._arguments, base=base, folders=[program.parent],
            files=[*files, *([Path(found.eyes)] if found.eyes else [])],
            env={
                # Makes it report its progress on standard output and end with standard input.
                "LLAMA_SERVER_ROUTER_PORT": "1",
                # The weights stay locked in memory as long as the program runs: 115 days.
                "GGML_METAL_RESIDENCY_KEEP_ALIVE_S": "10000000",
            },
        )

    def _arguments(self, own: Path) -> list[str]:
        (own / "key").write_text(self._key + "\n", "utf-8")
        os.chmod(own / "key", 0o600)
        copies = fit.copies(self.found)
        return [
            "--model", self.found.files[0], "--alias", "model",
            *(["--mmproj", self.found.eyes] if self.found.eyes else ["--no-mmproj"]),
            "--host", str(own / "s.sock"), "--api-key-file", str(own / "key"),
            "--ctx-size", str(self.context_length), "--parallel", "1",
            "--n-gpu-layers", "999", "--fit", "off",
            "--jinja", "--no-ui", "--offline",
            "--cache-ram", str(self._others),
            "--ctx-checkpoints", str(copies), "--checkpoint-min-step", "4096",
            "--slot-save-path", str(own) + "/",
        ]

    async def start(self, progress: ProgressCallback) -> None:
        assert self.child

        async def watch() -> None:
            # The weights are mapped from the file, so for llama.cpp they are there at once. What
            # takes the time is reading them into memory, and macOS knows how far that is.
            while True:
                await progress(min(0.99, self.memory_bytes() / max(1, self.found.size)))
                await asyncio.sleep(0.3)

        await self.child.start()
        watching = asyncio.create_task(watch())
        try:
            async for line in self.child.lines():
                if _says_ready(line):
                    self._client = self._open(self.child)
                    break
        finally:
            watching.cancel()
        if self._client is not None:
            self._template = await self._read_template(self._client)
            await progress(1.0)
            return
        await self.child.wait()
        if self.child.ran_out_of_memory():
            raise EngineError(words.OUT_OF_MEMORY)
        raise EngineError(words.damaged(self.found.name))

    def _open(self, child: Child) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=str(child.own / "s.sock")),
            base_url="http://model",
            headers={"Authorization": f"Bearer {self._key}"},
            timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0),
        )

    async def _read_template(self, client: httpx.AsyncClient) -> str:
        """How the model wants a conversation to be written."""
        try:
            return str((await client.get("/props", timeout=10.0)).json().get("chat_template") or "")
        except (httpx.HTTPError, ValueError, AttributeError):
            return ""

    async def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
    ) -> AsyncIterator[StreamEvent]:
        assert self._client
        body: dict[str, Any] = {
            "messages": messages, "stream": True, "temperature": temperature,
            "return_progress": True, "cache_prompt": True, "id_slot": 0,
            "chat_template_kwargs": thinking.settings_for(self._template, effort),
        }
        if tools:
            body |= {"tools": tools, "tool_choice": "auto", "parallel_tool_calls": True}
        reader = _Reader()
        try:
            # Leaving this block closes the connection, and with it the server stops at once.
            async with self._client.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code >= 400:
                    raise self._refused(await response.aread())
                async for line in response.aiter_lines():
                    for event in reader.line(line):
                        yield event
                    if reader.saw_done:
                        break
                for event in reader.flush():
                    yield event
        except httpx.HTTPError as exc:
            await self._settle()
            raise self.why_ended() from exc
        if not reader.saw_done and reader.finish_reason is None:
            await self._settle()
            raise self.why_ended()
        for event in reader.finish():
            yield event

    async def _settle(self) -> None:
        """After a broken connection: waits a moment, to see whether the program has ended."""
        try:
            assert self.child
            await asyncio.wait_for(asyncio.shield(self.child.wait()), 2.0)
        except TimeoutError:
            return

    def _refused(self, raw: bytes) -> EngineError:
        try:
            error = json.loads(raw)["error"]
        except (ValueError, KeyError, TypeError):
            error = {}
        if isinstance(error, dict) and error.get("type") == "exceed_context_size_error":
            used = int(error.get("n_prompt_tokens") or 0)
            return EngineError(words.conversation_too_long(used, self.context_length))
        return EngineError(words.model_refused(str(error.get("message", ""))[:200] if isinstance(error, dict) else ""))

    async def save(self, conversation: str) -> Path | None:
        assert self._client and self.child
        answer = await self._client.post(
            "/slots/0", params={"action": "save"}, json={"filename": "read.bin"}, timeout=60.0
        )
        file = self.child.own / "read.bin"
        return file if answer.status_code == 200 and file.exists() else None

    async def restore(self, conversation: str, file: Path) -> bool:
        assert self._client and self.child
        here = self.child.own / "read.bin"
        try:
            os.rename(file, here)
        except OSError:
            return False
        try:
            answer = await self._client.post(
                "/slots/0", params={"action": "restore"}, json={"filename": "read.bin"}, timeout=60.0
            )
            return answer.status_code == 200
        finally:
            here.unlink(missing_ok=True)

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        if self.child is not None:
            await self.child.end(goodbye=_GOODBYE)


def _says_ready(line: str) -> bool:
    if not line.startswith(_STATE):
        return False
    try:
        return json.loads(line[len(_STATE) :])["state"] == "ready"
    except (ValueError, KeyError, TypeError):
        return False
