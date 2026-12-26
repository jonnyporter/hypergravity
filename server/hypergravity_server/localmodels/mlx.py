"""Runs MLX models with our own program, which is in the folder `mlx_worker`.

The program is Python too, and runs with the helper's own interpreter, but in a process of its own
that has no network and can only read the model. Orders go to its standard input and events come
from its standard output, one JSON object in each line.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import secrets
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from ..config import GIB
from ..conversation import beginnings
from ..lmstudio import StreamEvent, assemble_tool_calls
from . import fit, thinking, words
from .find import Found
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

_PROGRAM = Path(__file__).parent / "mlx_worker" / "start.py"
# Seconds without a word before it counts as stuck. When it works it says something all the time.
SILENCE = 600.0
_FIGURES = ("kept", "read", "read_seconds", "written", "write_seconds", "guessed")

Event = dict[str, Any]


class MlxEngine(Engine):
    kind = "mlx"
    version = "1"

    def __init__(
        self, packages: Path, found: Found, context_length: int, *, base: Path, spare: int = 0,
        helper: Helper | None = None,
    ) -> None:
        """`packages` is the folder with MLX and what belongs to it."""
        super().__init__(found, context_length, helper)
        self._packages = Path(os.path.realpath(packages))
        self._template = ""
        # What all conversations may take together: the memory that was counted for one of full
        # length, and a little of what is free besides. One that has to go is back from the disk
        # in less than a second.
        self._room = fit.file_bytes(found, context_length) + min(GIB, max(0, spare // 2))
        # The conversations it holds and their sizes. The one used last is at the end.
        self._held: dict[str, int] = {}
        # Those of them that nobody needs any more.
        self._left: set[str] = set()
        self._numbers = itertools.count(1)
        self._orders: dict[int, asyncio.Queue[Event | None]] = {}
        self._listening: asyncio.Task[None] | None = None
        # When the program said something, the last time.
        self._heard = time.monotonic()
        self._hints: set[asyncio.Task[None]] = set()
        # For measuring: the most tokens of an answer, and whether it guesses ahead.
        self.longest_answer = 0
        self.guesses = True
        python = Path(os.path.realpath(sys.executable))
        folders = [Path(found.path), *([Path(helper.path)] if helper else [])]
        self.child = Child(
            python, self._arguments, base=base,
            folders=[Path(sys.base_prefix), self._packages, _PROGRAM.parent, *folders],
            # In some folders the files are only links to another place.
            files=[file for folder in folders if folder.is_dir() for file in folder.iterdir()],
            user_folders="net.oovra.hypergravity.engine",
        )

    def _arguments(self, own: Path) -> list[str]:
        options = {
            "packages": [str(self._packages)], "model": self.found.path, "context": self.context_length,
            "helper": self.helper.path if self.helper else "", "marks": fit.copies(self.found, 2),
        }
        return ["-I", "-B", str(_PROGRAM), json.dumps(options)]

    # --- Beginning and end ---

    async def start(self, progress: ProgressCallback) -> None:
        assert self.child
        await self.child.start()
        self._orders[0] = coming = asyncio.Queue()
        self._listening = asyncio.create_task(self._listen(self.child))
        while (event := await coming.get()) is not None:
            if event["event"] == "loading":
                await progress(min(0.99, event["share"]))
            elif event["event"] == "ready":
                self._template = event["template"]
                await progress(1.0)
                return
        await self.child.wait()
        if self.child.ran_out_of_memory():
            raise EngineError(words.OUT_OF_MEMORY)
        raise EngineError(words.damaged(self.found.name))

    @property
    def alive(self) -> bool:
        # Without somebody who listens nobody would ever hear the end of an order.
        return super().alive and not (self._listening is not None and self._listening.done())

    async def _listen(self, child: Child) -> None:
        """Hands each event to the one who waits for it."""
        try:
            async for line in child.lines():
                self._heard = time.monotonic()
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                self._held = event.get("held", self._held)
                if (queue := self._orders.get(event.get("id", 0))) is not None:
                    queue.put_nowait(event)
        finally:
            for queue in self._orders.values():
                queue.put_nowait(None)

    async def stop(self) -> None:
        if self.child is not None:
            await self.child.end()
        if self._listening is not None:
            self._listening.cancel()

    # --- Orders ---

    @asynccontextmanager
    async def _order(self, do: str, conversation: str, **more: Any) -> AsyncIterator[AsyncIterator[Event]]:
        """Gives an order, and all events up to its end. Leaving early stops the work."""
        assert self.child
        number, queue = next(self._numbers), asyncio.Queue[Event | None]()
        self._orders[number] = queue
        has_ended = False

        async def events() -> AsyncIterator[Event]:
            nonlocal has_ended
            while not has_ended:
                event = await self._next(queue)
                if event is None:
                    has_ended = True
                    await self._settle()
                    raise self.why_ended()
                has_ended = event["event"] == "end"
                yield event

        try:
            await self._send(do=do, id=number, conversation=conversation, **more)
            yield events()
        finally:
            del self._orders[number]
            if not has_ended and self.alive:
                with suppress(EngineError):
                    await self._send(do="stop", id=number)

    async def _next(self, queue: asyncio.Queue[Event | None]) -> Event | None:
        while True:
            try:
                return await asyncio.wait_for(queue.get(), SILENCE)
            except TimeoutError:
                # It may be busy with an order before this one. Then it says something about that.
                if time.monotonic() - self._heard < SILENCE:
                    continue
                await self.stop()
                raise EngineError(words.ENGINE_SILENT) from None

    async def _send(self, **order: Any) -> None:
        assert self.child
        if not self.alive:
            raise self.why_ended()
        await self.child.write(json.dumps(order) + "\n")

    async def _do(self, do: str, conversation: str, **more: Any) -> bool:
        """An order that has only one result: whether it was done."""
        async with self._order(do, conversation, **more) as events:
            async for event in events:
                if event["event"] == "end":
                    return bool(event["why"] == "stop")
        return False

    # --- Answers ---

    async def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
    ) -> AsyncIterator[StreamEvent]:
        await self._make_room(conversation, tokens_about(messages, tools))
        calls: list[dict[str, str]] = []
        end: Event = {}
        order = self._order(
            "answer", conversation, **self._to_read(messages, tools, effort), temperature=temperature,
            seed=secrets.randbits(30), longest=self.longest_answer, guess=self.guesses,
        )
        async with order as events:
            async for event in events:
                match event["event"]:
                    case "reading":
                        yield reading(event["kept"], event["done"], event["total"], event["seconds"])
                    case "thought":
                        yield StreamEvent(kind="reasoning_delta", text=event["text"])
                    case "text":
                        yield StreamEvent(kind="content_delta", text=event["text"])
                    case "call":
                        calls.append({"id": "", "name": event["name"], "arguments": ""})
                        yield StreamEvent(kind="tool_draft", tool_name=event["name"])
                    case "arguments":
                        call = calls[event["index"]]
                        call["arguments"] += event["text"]
                        yield StreamEvent(kind="tool_draft", tool_name=call["name"], text=call["arguments"])
                    case "end":
                        end = event
        why = end["why"]
        if why == "too_long":
            raise ConversationTooLong(end["used"], self.context_length)
        if why == "unreadable":
            raise EngineError(words.PICTURE_UNREADABLE)
        if why == "refused":
            raise EngineError(words.model_refused(end["text"][:200]))
        yield StreamEvent(kind="speed", figures={name: end.get(name, 0) for name in _FIGURES})
        reason = "tool_calls" if calls and why == "stop" else why
        if whole := assemble_tool_calls(calls, reason):
            yield StreamEvent(kind="tool_calls", tool_calls=whole)
        yield StreamEvent(kind="done", finish_reason=reason)

    def hint(self, conversation: str, path: str, text: str) -> None:
        task = asyncio.create_task(self._send(do="hint", conversation=conversation, path=path, text=text))
        self._hints.add(task)
        task.add_done_callback(self._hints.discard)

    async def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str = "",
    ) -> AsyncGenerator[StreamEvent, None]:
        await self._make_room(conversation, tokens_about(messages, tools))
        async with self._order("ahead", conversation, **self._to_read(messages, tools, effort)) as events:
            async for event in events:
                if event["event"] == "reading":
                    yield reading(event["kept"], event["done"], event["total"], event["seconds"])

    def _to_read(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, effort: str) -> Event:
        question = {"role": "user", "content": "."}
        return {
            "messages": messages, "tools": tools, "settings": thinking.settings_for(self._template, effort),
            # What other conversations begin with too. It marks the ends of that.
            "begins": beginnings(messages) if messages[0]["role"] == "system" else [[question]],
        }

    # --- What it holds ---

    async def _make_room(self, coming: str, tokens: int) -> None:
        """What nobody needs goes when its room is needed, and the longest unused goes first."""
        self._left.discard(coming)
        self._left.update(self.gives_up_for(coming, tokens))
        room = self._room_beside(coming, tokens)
        for name in [name for name in self._held if name in self._left]:
            if sum(size for other, size in self._held.items() if other != coming) <= room:
                return
            await self._do("forget", name)
            self._left.discard(name)

    def _room_beside(self, coming: str, tokens: int) -> int:
        return self._room - max(fit.file_bytes(self.found, tokens), self._held.get(coming, 0))

    def holds(self, conversation: str) -> bool:
        return conversation in self._held and conversation not in self._left

    def gives_up_for(self, coming: str, tokens: int = 0) -> list[str]:
        others = [name for name in self._held if name != coming and name not in self._left]
        taken, room = sum(self._held[name] for name in others), self._room_beside(coming, tokens)
        going: list[str] = []
        for name in others:
            if taken <= room:
                break
            taken -= self._held[name]
            going.append(name)
        return going

    def let_go(self, conversation: str) -> None:
        if conversation in self._held:
            self._left.add(conversation)

    async def erase(self, conversation: str) -> None:
        self._left.discard(conversation)
        if conversation in self._held:
            await self._do("forget", conversation)

    def knows_beginning(self, coming: str) -> bool:
        """It can't tell without reading, so the beginning is always asked for. `restore` and
        `read_ahead` have nothing to do when it is in memory."""
        return False

    async def save(self, conversation: str) -> Path | None:
        assert self.child
        file = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        return file if await self._do("save", conversation, file=str(file)) else None

    async def restore(self, conversation: str, file: Path) -> bool:
        assert self.child
        self._left.discard(conversation)
        if conversation in self._held:
            return True
        await self._make_room(conversation, 0)
        # It can only open files in its own folder.
        here = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        try:
            await asyncio.to_thread(copy_file, file, here)
            return await self._do("restore", conversation, file=str(here))
        except OSError:
            return False
        finally:
            here.unlink(missing_ok=True)
