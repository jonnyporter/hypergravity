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
import shutil
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Collection
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from ..computer.tools import LOCAL_LIVE
from ..config import GIB
from ..conversation import PictureFromTool, beginnings
from ..lmstudio import StreamEvent, assemble_tool_calls
from . import fit, kept, thinking, words
from .find import Found
from .finish import finish
from .process import (
    Child,
    ConversationTooLong,
    Engine,
    EngineError,
    Helper,
    InvalidCall,
    ProgressCallback,
    copy_file,
    reading,
    tokens_about,
)

_PROGRAM = Path(__file__).parent / "mlx_worker" / "start.py"
# Seconds without a word before it counts as stuck. When it works it says something all the time.
SILENCE = 600.0
_FIGURES = ("kept", "read", "read_seconds", "written", "write_seconds", "guessed")
_DRAFT_THROTTLE_AFTER_BYTES = 256
_DRAFT_EMIT_BYTES = 1024
_DRAFT_EMIT_SECONDS = 0.1

Event = dict[str, Any]


def _reading(event: Event) -> StreamEvent:
    progress = reading(event["kept"], event["done"], event["total"], event["seconds"])
    if event.get("picture"):
        progress.text = words.READING_PICTURE
    return progress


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
        self._projects_sent: dict[str, int] = {}
        self._conversation_project: dict[str, str] = {}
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

    def _layout(self) -> str:
        return "packed" if fit.can_pack(self.found) and self.context_length > fit.PACK_AFTER else ""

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
                self._left.intersection_update(self._held)
                if (queue := self._orders.get(event.get("id", 0))) is not None:
                    queue.put_nowait(event)
        finally:
            for queue in self._orders.values():
                queue.put_nowait(None)

    async def stop(self) -> None:
        tasks: list[asyncio.Task[None]] = list(self._hints)
        self._hints.clear()
        for task in tasks:
            task.cancel()
        if self.child is not None:
            await self.child.end()
        if self._listening is not None:
            self._listening.cancel()
            tasks.append(self._listening)
            self._listening = None
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- Orders ---

    @asynccontextmanager
    async def _order(
        self, do: str, conversation: str, *, wait_stop: bool = False, **more: Any
    ) -> AsyncIterator[AsyncIterator[Event]]:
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
            try:
                if not has_ended and self.alive:
                    await finish(self._stop_order(number, queue, wait_stop))
            finally:
                del self._orders[number]

    async def _stop_order(self, number: int, queue: asyncio.Queue[Event | None], wait: bool) -> None:
        with suppress(EngineError):
            await self._send(do="stop", id=number)
        if not wait:
            return
        deadline = time.monotonic() + 5.0
        while (left := deadline - time.monotonic()) > 0:
            try:
                event = await asyncio.wait_for(queue.get(), left)
            except TimeoutError:
                return
            if event is None or event.get("event") == "end":
                return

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

    async def _do(self, do: str, conversation: str, *, wait_stop: bool = False, **more: Any) -> bool:
        """An order that has only one result: whether it was done."""
        async with self._order(do, conversation, wait_stop=wait_stop, **more) as events:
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
        arg_chunks: list[list[str]] = []
        arg_lens: list[int] = []
        draft_emitted_len: list[int] = []
        draft_emitted_at: list[float] = []
        end: Event = {}
        project = self._conversation_project.get(conversation, "")
        extra = {"project": project} if project and project in self._projects_sent else {}
        order = self._order(
            "answer", conversation, **self._to_read(messages, tools, effort),
            **self._what_may_go(conversation, tokens_about(messages, tools)), temperature=temperature,
            seed=secrets.randbits(30), longest=self.longest_answer, guess=self.guesses, **extra,
        )
        async with order as events:
            async for event in events:
                match event["event"]:
                    case "reading":
                        yield _reading(event)
                    case "thought":
                        yield StreamEvent(kind="reasoning_delta", text=event["text"])
                    case "text":
                        yield StreamEvent(kind="content_delta", text=event["text"])
                    case "call":
                        calls.append({"id": "", "name": event["name"], "arguments": ""})
                        arg_chunks.append([])
                        arg_lens.append(0)
                        draft_emitted_len.append(0)
                        draft_emitted_at.append(time.monotonic())
                        yield StreamEvent(kind="tool_draft", tool_name=event["name"])
                    case "arguments":
                        idx = event["index"]
                        call = calls[idx]
                        chunk = event["text"]
                        arg_chunks[idx].append(chunk)
                        arg_lens[idx] += len(chunk)
                        now = time.monotonic()
                        if (
                            arg_lens[idx] <= _DRAFT_THROTTLE_AFTER_BYTES
                            or arg_lens[idx] - draft_emitted_len[idx] >= _DRAFT_EMIT_BYTES
                            or now - draft_emitted_at[idx] >= _DRAFT_EMIT_SECONDS
                        ):
                            draft_emitted_len[idx] = arg_lens[idx]
                            draft_emitted_at[idx] = now
                            yield StreamEvent(
                                kind="tool_draft",
                                tool_name=call["name"],
                                text="".join(arg_chunks[idx]),
                            )
                    case "end":
                        for idx, call in enumerate(calls):
                            joined = "".join(arg_chunks[idx])
                            call["arguments"] = joined
                            if arg_lens[idx] > draft_emitted_len[idx]:
                                draft_emitted_len[idx] = arg_lens[idx]
                                yield StreamEvent(
                                    kind="tool_draft",
                                    tool_name=call["name"],
                                    text=joined,
                                )
                        end = event
        why = end["why"]
        if why == "too_long":
            raise ConversationTooLong(end["used"], self.context_length)
        if why == "unreadable":
            raise EngineError(words.PICTURE_UNREADABLE)
        if why == "refused":
            error = InvalidCall if end.get("invalid_call") else EngineError
            raise error(words.model_refused(end["text"][:200]))
        yield StreamEvent(kind="speed", figures={name: end.get(name, 0) for name in _FIGURES})
        reason = "tool_calls" if calls and why == "stop" else why
        if whole := assemble_tool_calls(calls, reason):
            yield StreamEvent(kind="tool_calls", tool_calls=whole)
        yield StreamEvent(kind="done", finish_reason=reason)

    def hint(self, conversation: str, path: str, text: str) -> None:
        task = asyncio.create_task(self._send_hint(conversation, path, text))
        self._hints.add(task)
        task.add_done_callback(self._hints.discard)

    async def _send_hint(self, conversation: str, path: str, text: str) -> None:
        with suppress(EngineError):
            await self._send(do="hint", conversation=conversation, path=path, text=text)

    def set_project(self, conversation: str, project: str, files: list[tuple[str, str]]) -> None:
        if not project or not files or not self.alive:
            return
        self._conversation_project[conversation] = project
        marker = id(files)
        if self._projects_sent.get(project) == marker:
            return
        self._projects_sent[project] = marker
        task = asyncio.create_task(self._send_project(project, files))
        self._hints.add(task)
        task.add_done_callback(self._hints.discard)

    async def _send_project(self, project: str, files: list[tuple[str, str]]) -> None:
        with suppress(EngineError):
            await self._send(do="project", project=project, files=[[p, t] for p, t in files])

    async def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str = "",
    ) -> AsyncGenerator[StreamEvent, None]:
        order = self._order(
            "ahead", conversation, **self._to_read(messages, tools, effort),
            **self._what_may_go(conversation, tokens_about(messages, tools)),
        )
        async with order as events:
            async for event in events:
                if event["event"] == "reading":
                    yield _reading(event)

    def _to_read(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, effort: str) -> Event:
        question = {"role": "user", "content": "."}
        # Qwen can see a tool result. A new user turn would drop earlier thoughts
        # and make it read all the steps since the person's last question again.
        if self.found.family in ("qwen3_5", "qwen3_5_moe") and "preserve_thinking" in self._template:
            messages = [dict(m, role="tool") if isinstance(m, PictureFromTool) else m for m in messages]
        # A person who speaks to their Mac waits for the first step. 600 tokens cut good thoughts in a real
        # window with a hundred things. This many only a thought has that no longer gets anywhere.
        is_live = messages[0]["role"] == "system" and messages[0]["content"] == LOCAL_LIVE
        return {
            "messages": messages, "tools": tools, "settings": thinking.settings_for(self._template, effort),
            # What other conversations begin with too. It marks the ends of that.
            "begins": beginnings(messages) if messages[0]["role"] == "system" else [[question]],
            **({"thought_limit": 1500} if is_live else {}),
        }

    # --- What it holds ---

    def _what_may_go(self, coming: str, tokens: int) -> Event:
        """What nobody needs goes when its room is needed, and the longest unused goes first. The
        program sees to that itself, because only there it turns out where this conversation begins:
        what it begins with was often read just before, and must not go and be read again."""
        self._left.discard(coming)
        self._left.update(self.gives_up_for(coming, tokens))
        return {"spare": [name for name in self._held if name in self._left], "room": self._room_beside(coming, tokens)}

    async def _make_room(self, coming: str, tokens: int = 0, *, need_bytes: int = 0) -> None:
        """The same, before something is read from the disk."""
        self._left.discard(coming)
        self._left.update(self.gives_up_for(coming, tokens, need_bytes=need_bytes))
        room = self._room_beside(coming, tokens, need_bytes=need_bytes)
        for name in [name for name in self._held if name in self._left]:
            if sum(size for other, size in self._held.items() if other != coming) <= room:
                return
            await self._do("forget", name)
            self._left.discard(name)

    def _room_beside(self, coming: str, tokens: int = 0, *, need_bytes: int = 0) -> int:
        needed = max(need_bytes, fit.file_bytes(self.found, tokens), self._held.get(coming, 0))
        return self._room - needed

    def holds(self, conversation: str) -> bool:
        return conversation in self._held and conversation not in self._left

    def gives_up_for(self, coming: str, tokens: int = 0, *, need_bytes: int = 0) -> list[str]:
        others = [name for name in self._held if name != coming and name not in self._left]
        taken = sum(self._held[name] for name in others)
        room = self._room_beside(coming, tokens, need_bytes=need_bytes)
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
        self._conversation_project.pop(conversation, None)
        if conversation in self._held:
            await self._do("forget", conversation)

    def knows_beginning(self, coming: str) -> bool:
        """It can't tell without reading, so the beginning is always asked for. `restore` and
        `read_ahead` have nothing to do when it is in memory."""
        return False

    async def save(self, conversation: str, *, have: Collection[str] = ()) -> Path | None:
        assert self.child
        file = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        parts = file.with_suffix(".parts")
        try:
            if await self._do(
                "save", conversation, wait_stop=True, file=str(file), parts=str(parts), have=list(have)
            ):
                return file
        except BaseException:
            file.unlink(missing_ok=True)
            shutil.rmtree(parts, ignore_errors=True)
            raise
        file.unlink(missing_ok=True)
        shutil.rmtree(parts, ignore_errors=True)
        return None

    async def restore(self, conversation: str, file: Path) -> bool:
        assert self.child
        self._left.discard(conversation)
        if conversation in self._held:
            return True
        # It can only open files in its own folder.
        here = self.child.own / f"{secrets.token_hex(4)}.safetensors"
        parts_here = here.with_suffix(".parts")
        try:
            plan = await asyncio.to_thread(_restore_plan, file)
            if plan is None:
                return False
            sources, need_bytes = plan
            await self._make_room(conversation, 0, need_bytes=need_bytes)
            await finish(asyncio.to_thread(copy_file, file, here))
            order: dict[str, Any] = {"file": str(here)}
            if sources:
                await finish(asyncio.to_thread(_clone_parts, sources, parts_here))
                order["parts"] = str(parts_here)
            return await self._do("restore", conversation, wait_stop=True, **order)
        except OSError:
            return False
        finally:
            here.unlink(missing_ok=True)
            shutil.rmtree(parts_here, ignore_errors=True)


def _restore_plan(file: Path) -> tuple[list[tuple[str, Path]], int] | None:
    """Locates the part files named by `file` and counts total bytes needed in memory."""
    need_bytes = file.stat().st_size
    part_ids = kept.parts_in(file)
    if part_ids is None:
        return None
    if not part_ids:
        return [], need_bytes
    folders = (file.parent / "parts", file.with_suffix(".parts"))
    sources: list[tuple[str, Path]] = []
    for pid in dict.fromkeys(part_ids):
        source = _locate_part(folders, pid)
        if source is None:
            return None
        need_bytes += source.stat().st_size
        sources.append((pid, source))
    return sources, need_bytes


def _clone_parts(sources: list[tuple[str, Path]], target: Path) -> None:
    """Clones the located part files into `target` for the sandboxed worker."""
    target.mkdir(exist_ok=True, mode=0o700)
    for pid, source in sources:
        copy_file(source, target / f"{pid}.safetensors")


def _locate_part(folders: tuple[Path, ...], pid: str) -> Path | None:
    for folder in folders:
        if folder.is_symlink() or not folder.is_dir():
            continue
        direct = folder / f"{pid}.safetensors"
        if direct.is_file() and not direct.is_symlink():
            return direct
        for candidate in folder.glob(f"{pid}.*.part"):
            if not candidate.is_symlink() and kept.is_part_file(candidate.name, pid):
                return candidate
    return None
