"""Runs MLX models with our own program, which is in the folder `mlx_worker`.

The program is Python too, and runs with the helper's own interpreter, but in a process of its own
that has no network and can only read the model. Orders go to its standard input and events come
from its standard output, one JSON object in each line.
"""

from __future__ import annotations

import asyncio
import ctypes
import itertools
import json
import os
import secrets
import shutil
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from ..config import GIB
from ..lmstudio import StreamEvent, assemble_tool_calls
from . import fit, thinking, words
from .find import Found
from .llama import reading
from .process import Child, Engine, EngineError, Helper, ProgressCallback

_WORKER = Path(__file__).parent / "mlx_worker"

Event = dict[str, Any]


class MlxEngine(Engine):
    kind = "mlx"
    # A new number makes files useless that `save` has written.
    version = "1"

    def __init__(
        self, packages: Path, found: Found, context_length: int, *, base: Path, spare: int = 0,
        helper: Helper | None = None,
    ) -> None:
        """`packages` is the folder with MLX and what belongs to it."""
        super().__init__(found, context_length, helper)
        self._packages = packages
        self._template = ""
        # Room for conversations of other sessions, in memory that is free anyway.
        self._others = min(4 * GIB, spare // 2) if spare > GIB else 0
        # The conversations it holds with their sizes, and when each was last of use.
        self._held: dict[str, int] = {}
        self._used: dict[str, int] = {}
        self._numbers = itertools.count(1)
        self._orders: dict[int, asyncio.Queue[Event | None]] = {}
        self._listening: asyncio.Task[None] | None = None
        self._hints: set[asyncio.Task[None]] = set()
        # For measuring: the most tokens of an answer, and whether it guesses ahead.
        self.longest_answer = 0
        self.guesses = True
        python = Path(os.path.realpath(sys.executable))
        folder = Path(found.path)
        self.child = Child(
            python, self._arguments, base=base,
            folders=[Path(sys.base_prefix), packages, _WORKER, folder, *([Path(helper.path)] if helper else [])],
            # In some folders the files are only links to another place.
            files=[*folder.iterdir()] if folder.is_dir() else [],
            cache_name=python.name,
        )

    def _arguments(self, own: Path) -> list[str]:
        options = {
            "packages": [str(self._packages)], "model": self.found.path, "context": self.context_length,
            "helper": self.helper.path if self.helper else "", "marks": fit.copies(self.found),
        }
        return ["-I", "-B", str(_WORKER / "start.py"), json.dumps(options)]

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

    async def _listen(self, child: Child) -> None:
        """Hands each event to the one who waits for it."""
        try:
            async for line in child.lines():
                with suppress(ValueError, KeyError):
                    event = json.loads(line)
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
        self._orders[number], self._used[conversation] = queue, number
        has_ended = False

        async def events() -> AsyncIterator[Event]:
            nonlocal has_ended
            while not has_ended:
                event = await queue.get()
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

    async def _send(self, **order: Any) -> None:
        assert self.child
        await self.child.write(json.dumps(order) + "\n")

    async def _settle(self) -> None:
        """After its last word: waits a moment for its end, which tells the reason."""
        assert self.child
        with suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(self.child.wait()), 2.0)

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
        calls: list[dict[str, str]] = []
        end: Event = {}
        order = self._order(
            "answer", conversation, messages=messages, tools=tools, temperature=temperature,
            settings=thinking.settings_for(self._template, effort), seed=secrets.randbits(30),
            longest=self.longest_answer, guess=self.guesses,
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
            raise EngineError(words.conversation_too_long(end["used"], self.context_length))
        if why == "refused":
            raise EngineError(words.model_refused(end["text"][:200]))
        names = ("kept", "read", "read_seconds", "written", "write_seconds", "guessed")
        yield StreamEvent(kind="speed", figures={name: end.get(name, 0) for name in names})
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
    ) -> None:
        settings = thinking.settings_for(self._template, effort)
        await self._do("ahead", conversation, messages=messages, tools=tools, settings=settings)

    # --- What it holds ---

    @property
    def is_empty(self) -> bool:
        """It can't tell without reading, so the beginning of a new conversation is always looked
        for. When that is in memory already it costs nothing."""
        return True

    def holds(self, conversation: str) -> bool:
        return conversation in self._held

    def gives_up_for(self, coming: str) -> list[str]:
        """Those that were not used for the longest time, when there is no room for all."""
        others = sorted((name for name in self._held if name != coming), key=lambda name: -self._used.get(name, 0))
        used = itertools.accumulate(self._held[name] for name in others)
        return [name for name, sum_ in zip(others, used, strict=True) if sum_ > self._others]

    async def let_go(self, conversation: str) -> None:
        await self._do("forget", conversation)
        self._used.pop(conversation, None)

    async def save(self, conversation: str) -> Path | None:
        assert self.child
        file = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        return file if await self._do("save", conversation, file=str(file)) else None

    async def restore(self, conversation: str, file: Path) -> bool:
        assert self.child
        if self.holds(conversation):
            return True
        # It can only open files in its own folder.
        here = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        try:
            await asyncio.to_thread(_copy, file, here)
            return await self._do("restore", conversation, file=str(here))
        except OSError:
            return False
        finally:
            here.unlink(missing_ok=True)


def _copy(file: Path, here: Path) -> None:
    """On the same volume macOS makes a copy in no time that takes no room."""
    if ctypes.CDLL(None).clonefile(os.fsencode(file), os.fsencode(here), 0) != 0:
        shutil.copyfile(file, here)
