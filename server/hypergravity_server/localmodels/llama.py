"""Runs GGUF files with llama.cpp's server, which we build ourselves and pack into the app."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import secrets
import socket
import sys
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx

from ..lmstudio import AnswerReader, StreamEvent
from . import fit, thinking, words
from .find import Found
from .finish import finish
from .process import (
    Child,
    ConversationTooLong,
    Engine,
    EngineError,
    Helper,
    ProgressCallback,
    copy_file,
    reading,
    tokens_about,
)

logger = logging.getLogger(__name__)

# Between two of these it looks whether the answer is still wanted, and says how far it is.
_LONGEST_STEP = 512
_STATE = "cmd_child_to_router:state:"
_GOODBYE = "cmd_router_to_child:exit\n"
# It says how far it is after each step, which takes seconds.
SILENCE = 600.0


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


class LlamaEngine(Engine):
    kind = "llama"
    version = "1.2.0-2"

    def __init__(
        self, program: Path, found: Found, context_length: int, *, base: Path, spare: int = 0,
        helper: Helper | None = None,
    ) -> None:
        """`spare` is the memory that nothing needs when the model holds one conversation."""
        super().__init__(found, context_length, helper)
        # Copies of a conversation hold what the helper knows of it too.
        both = fit.together(found, helper.found) if helper else found
        self._program, self._base = program, base
        self._key = secrets.token_urlsafe(32)
        self._port = _pick_free_port() if sys.platform == "win32" else 0
        self._client: httpx.AsyncClient | None = None
        self._template = ""
        self._places = fit.conversations(both, spare)
        self._each_copy = fit.copy_bytes(both)
        self._copies = fit.copies(both, self._places)
        # Where each conversation is and how many tokens it has. The one used last is at the end.
        self._held: dict[str, tuple[int, int]] = {}
        # Places with a conversation that nobody needs any more, and its tokens.
        self._left: dict[int, int] = {}
        self.child = self._program_for(found)

    def _layout(self) -> str:
        # A state that can't be taken back is kept together with as many words as are guessed at once.
        return str(self.helper.ahead) if self.helper and self.found.shape.get("fixed") else ""

    def _used_in_place(self) -> list[str]:
        return [*self.found.files, *([self.helper.path] if self.helper and self.helper.path else [])]

    def _program_for(self, found: Found) -> Child:
        helper = self.helper.path if self.helper else ""
        env: dict[str, str] = {
            # Makes it report its progress on standard output and end with standard input.
            "LLAMA_SERVER_ROUTER_PORT": "1",
        }
        if sys.platform == "win32":
            from .perigee_hip import rocm_dll_dirs

            path_dirs = [str(self._program.parent), *rocm_dll_dirs()]
            env["PATH"] = os.pathsep.join(dict.fromkeys(path_dirs))
        elif sys.platform == "darwin":
            # The weights stay locked in memory as long as the program runs: 115 days. macOS 14
            # does not know that yet, there `--load-mode` does it.
            env["GGML_METAL_RESIDENCY_KEEP_ALIVE_S"] = "10000000"
        return Child(
            self._program, self._arguments, base=self._base, folders=[self._program.parent],
            files=[Path(file) for file in (*found.files, found.eyes, helper) if file],
            env=env,
        )

    def _arguments(self, own: Path) -> list[str]:
        (own / "key").write_text(self._key + "\n", "utf-8", newline="\n")
        if sys.platform != "win32":
            with suppress(OSError):
                os.chmod(own / "key", 0o600)
        bind = (
            ["--host", "127.0.0.1", "--port", str(self._port)]
            if sys.platform == "win32"
            else ["--host", str(own / "s.sock")]
        )
        # It accepts any name for the model. It is also what it writes into its answers.
        return [
            "--model", self.found.files[0], "--alias", "model",
            *(["--mmproj", self.found.eyes] if self.found.eyes else ["--no-mmproj"]),
            *bind, "--api-key-file", str(own / "key"),
            "--ctx-size", str(self.context_length),
            "--batch-size", str(_LONGEST_STEP), "--ubatch-size", str(_LONGEST_STEP),
            "--parallel", str(self._places), "--kv-unified",
            *(["--load-mode", "mmap+mlock"] if sys.platform == "darwin" and platform.mac_ver()[0].startswith("14.") else []),
            "--n-gpu-layers", "999", "--fit", "off",
            "--jinja", "--no-ui", "--offline",
            "--cache-ram", "0",
            "--ctx-checkpoints", str(self._copies), "--checkpoint-min-step", "4096",
            "--slot-save-path", str(own) + os.sep,
            *self._guessing(),
        ]

    def _guessing(self) -> list[str]:
        """The model writes several words at once where they can be guessed, and only checks them.
        What was in the conversation already is guessed from there, as when a file is written again
        with a few changes. That needs no memory, and new words come no slower."""
        kinds, helper = ["ngram-mod"], self.helper
        settings = [
            "--spec-ngram-mod-n-match", "24", "--spec-ngram-mod-n-min", "48",
            "--spec-ngram-mod-n-max", "64",
        ]
        if helper is not None:
            kinds.append(helper.kind)
            settings += ["--spec-draft-n-max", str(helper.ahead)]
            settings += ["--spec-draft-model", helper.path] if helper.path else []
        return ["--spec-type", ",".join(kinds), *settings]

    async def start(self, progress: ProgressCallback) -> None:
        if await self._came_up(progress):
            return
        assert self.child
        if self.helper is not None:
            # The model works without its helper too, only slower, and needs less memory.
            told = list(self.child.complaints)
            why = [line for line in told if " E " in line][:3] or told[-3:]
            logger.warning("A model does not start with its helper: %s", why)
            await self.child.end()
            self.helper = None
            self.identity = self._describe()
            self.child = self._program_for(self.found)
            if await self._came_up(progress):
                return
        if self.child.ran_out_of_memory():
            raise EngineError(words.OUT_OF_MEMORY)
        raise EngineError(words.damaged(self.found.name))

    async def _came_up(self, progress: ProgressCallback) -> bool:
        assert self.child

        async def watch() -> None:
            # The weights are used from the file, so for llama.cpp they are there at once. What takes
            # the time is reading them into memory, and macOS knows how far that is. Elsewhere that
            # counts as the program's own, and `look` finds nothing.
            share = 0.0
            while True:
                await asyncio.to_thread(self.look)
                read = self.memory_bytes() if sys.platform != "darwin" else self._from_files
                share = max(share, min(0.99, read / max(1, self.found.size)))
                await progress(share)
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
            with suppress(asyncio.CancelledError):
                await watching
        if self._client is not None:
            await asyncio.to_thread(self.look)
            self._template = await self._read_template(self._client)
            await progress(1.0)
            return True
        await self.child.wait()
        return False

    def _open(self, child: Child) -> httpx.AsyncClient:
        if sys.platform == "win32":
            return httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{self._port}",
                headers={"Authorization": f"Bearer {self._key}"},
                timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0),
            )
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

    @asynccontextmanager
    async def _within(self, seconds: float) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(seconds):
                yield
        except TimeoutError as exc:
            self.cancel()
            await self.stop()
            raise EngineError(words.ENGINE_SILENT) from exc

    async def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
    ) -> AsyncIterator[StreamEvent]:
        body = await self._request(conversation, messages, tools, effort) | {
            "stream": True, "temperature": temperature, "return_progress": True,
        }
        saw_words = False
        # Stop the timer while the caller handles a word.
        async with aclosing(self._reply(conversation, body)) as events:
            while True:
                async with self._within(SILENCE):
                    try:
                        event = await anext(events, None)
                    except EngineError:
                        raise
                    except (RuntimeError, ValueError, TypeError, KeyError, OverflowError) as exc:
                        raise EngineError(words.model_refused("")) from exc
                if event is None:
                    return
                if event.kind == "done" and not event.finish_reason and not saw_words:
                    raise EngineError(words.model_refused(""))
                saw_words = saw_words or bool(event.text or event.tool_calls)
                yield event

    async def _reply(self, conversation: str, body: dict[str, Any]) -> AsyncGenerator[StreamEvent, None]:
        assert self._client
        reader = _Reader()
        try:
            # Leaving this block closes the connection, and with it the server stops at once.
            async with self._client.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code >= 400:
                    raise self._refused(await response.aread())
                async for line in response.aiter_lines():
                    for event in reader.line(line):
                        if event.kind == "speed":
                            seen = event.figures
                            self._count(conversation, seen["kept"] + seen["read"] + seen["written"])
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

    async def _request(
        self, conversation: str, messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None, effort: str,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "messages": messages, "cache_prompt": True,
            "id_slot": await self._place_for(conversation, tokens_about(messages, tools)),
            # Many templates drop old thoughts when the next message comes. The conversation then
            # goes back to the end of the message before, and has to find a copy there.
            "pin_checkpoint": messages[-1]["role"] == "user",
            "chat_template_kwargs": thinking.settings_for(self._template, effort),
        }
        if tools:
            body |= {"tools": tools, "tool_choice": "auto", "parallel_tool_calls": True}
        return body

    async def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str = "",
    ) -> AsyncGenerator[StreamEvent, None]:
        body = await self._request(conversation, messages, tools, effort) | {
            "stream": True, "max_tokens": 0, "return_progress": True,
        }
        try:
            async with aclosing(self._reply(conversation, body)) as events:
                while True:
                    async with self._within(SILENCE):
                        event = await anext(events, None)
                    if event is None:
                        return
                    if event.kind == "reading":
                        yield event
        except (EngineError, RuntimeError, ValueError, TypeError, KeyError, OverflowError):
            # It was only meant to save time.
            if not self.alive:
                raise

    # --- What it holds ---

    # Each conversation has a place (a slot, as the server calls it). All places share the memory
    # for `context_length` tokens, so a second conversation costs nothing as long as there is room.

    async def _place_for(self, conversation: str, tokens: int) -> int:
        """Its place from now on. A part of it is there also when reading it is broken off."""
        for name in self.gives_up_for(conversation, tokens):
            self.let_go(name)
        place = self._next_place(conversation)
        tokens = max(tokens, self._held.pop(conversation, (0, 0))[1])
        self._held[conversation] = (place, tokens)
        self._left.pop(place, None)
        room = self.context_length - self._for_answers - sum(size for _, size in self._held.values())
        while self._left and sum(self._left.values()) > room:
            other = next(iter(self._left))
            del self._left[other]
            await self._slot(other, "erase")
        return place

    def _next_place(self, conversation: str) -> int:
        """The one it has, or one where another conversation was, or an empty one."""
        if conversation in self._held:
            return self._held[conversation][0]
        if self._left:
            return next(reversed(self._left))
        taken = {place for place, _ in self._held.values()}
        return next((n for n in range(self._places) if n not in taken), 0)

    def _count(self, conversation: str, tokens: int) -> None:
        if conversation in self._held:
            self._held[conversation] = (self._held[conversation][0], tokens)
        # When there is no room left in the middle of an answer, the server empties the first place
        # that does not work.
        places = {place: name for name, (place, _) in self._held.items() if name != conversation}
        for place in sorted(places.keys() | self._left.keys()):
            if self._used() <= self.context_length:
                return
            self._left.pop(place, None)
            self._held.pop(places.get(place, ""), None)

    def _used(self) -> int:
        return sum(size for _, size in self._held.values()) + sum(self._left.values())

    @property
    def _for_answers(self) -> int:
        return min(8192, self.context_length // 4)

    def holds(self, conversation: str) -> bool:
        return conversation in self._held

    def gives_up_for(self, coming: str, tokens: int = 0) -> list[str]:
        others = {name: size for name, (_, size) in self._held.items() if name != coming}
        going: list[str] = []
        tokens = max(tokens, self._held.get(coming, (0, 0))[1])
        room = self.context_length - self._for_answers - tokens
        for name in list(others):
            has_place = coming in self._held or len(others) < self._places
            if has_place and sum(others.values()) <= room:
                break
            del others[name]
            going.append(name)
        return going

    def let_go(self, conversation: str) -> None:
        if conversation in self._held:
            place, tokens = self._held.pop(conversation)
            self._left[place] = tokens

    async def erase(self, conversation: str) -> None:
        if conversation in self._held:
            place, _ = self._held.pop(conversation)
            await self._slot(place, "erase")

    def knows_beginning(self, coming: str) -> bool:
        # A model that can't go back needs a copy of the beginning, and that is kept only where
        # there is room for more than two.
        return self._next_place(coming) in self._left and (self._copies > 2 or not self._each_copy)

    def _refused(self, raw: bytes) -> EngineError:
        try:
            error = json.loads(raw)["error"]
        except (ValueError, KeyError, TypeError):
            error = {}
        if isinstance(error, dict) and error.get("type") == "exceed_context_size_error":
            return ConversationTooLong(int(error.get("n_prompt_tokens") or 0), self.context_length)
        return EngineError(words.model_refused(str(error.get("message", ""))[:200] if isinstance(error, dict) else ""))

    async def save(self, conversation: str) -> Path | None:
        assert self.child
        if conversation not in self._held:
            return None
        file = self.child.own / f"{secrets.token_hex(4)}.bin"
        saved = await self._slot(self._held[conversation][0], "save", file)
        return file if saved is not None and file.exists() else None

    async def restore(self, conversation: str, file: Path) -> bool:
        assert self.child
        # It can only open files in its own folder.
        here = self.child.own / f"{secrets.token_hex(4)}.bin"
        place = await self._place_for(conversation, 0)
        count: Any = None
        try:
            await finish(asyncio.to_thread(copy_file, file, here))
            there = await self._slot(place, "restore", here)
            count = there.get("n_restored") if there else None
        except OSError:
            return False
        finally:
            here.unlink(missing_ok=True)
            is_there = type(count) is int and 0 < count <= self.context_length
            if not is_there:
                # Also when it was broken off. Another conversation may still be in its place.
                self._held.pop(conversation, None)
                if self.alive:
                    await finish(self._slot(place, "erase"))
        if is_there:
            self._count(conversation, count)
        return is_there

    async def _slot(self, place: int, action: str, file: Path | None = None) -> dict[str, Any] | None:
        """What the server says about it, or nothing when it did not work."""
        assert self._client
        try:
            async with self._within(min(60.0, SILENCE)):
                answer = await self._client.post(
                    f"/slots/{place}", params={"action": action},
                    json={"filename": file.name} if file else {},
                )
            return dict(answer.json()) if answer.status_code == 200 else None
        except (httpx.HTTPError, ValueError, TypeError):
            return None

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        if self.child is not None:
            await self.child.end(goodbye=_GOODBYE)


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _says_ready(line: str) -> bool:
    if not line.startswith(_STATE):
        return sys.platform == "win32" and "server is listening on" in line.lower()
    try:
        return json.loads(line[len(_STATE) :])["state"] == "ready"
    except (ValueError, KeyError, TypeError):
        return False
