"""Asks the engine, the program that knows Git, checks and running programs.

It is started with the first question and answers many side by side. If it ends by itself it is
started again, and a question that only looks at something is asked once more. Without the program
everything else goes on working.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import sys
import time
from collections import deque
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import words
from .agents.process import AgentProblem, AgentProcess
from .agents.programs import search_path, surroundings
from .config import get_db_path, without_git_above
from .tools import without_secrets

logger = logging.getLogger(__name__)

NAME = "hypergravity-engine"
# These change something or take long, so they are not simply asked again.
_ASKED_ONCE = {"run_check", "save", "go_back", "stop"}
# So many ends within a minute, and it is left alone for a while.
_MOST_ENDS = 3
_PAUSE_SECONDS = 60.0


class EngineProblem(RuntimeError):
    """What the engine could not do, in words for the person."""

    def __init__(self, text: str, why: str | None = None) -> None:
        super().__init__(text)
        # The engine's word for it, where it has one.
        self.why = why


class EngineGone(EngineProblem):
    """There is no engine that could answer."""


def find_engine() -> Path | None:
    """Next to the helper in the app, or the newest one that was built in the checkout."""
    chosen = os.environ.get("HYPERGRAVITY_ENGINE")
    if chosen is not None:
        return Path(chosen) if Path(chosen).is_file() else None
    name = f"{NAME}.exe" if sys.platform == "win32" else NAME
    for folder in Path(sys.executable).parents[: 1 if sys.platform == "darwin" else 4]:
        if (beside := folder / name).is_file():
            return beside
    if sys.platform == "darwin":
        built = Path(__file__).resolve().parents[2] / "engine" / ".build"
        places = ("out/Products/Release", "out/Products/Debug", "release", "debug")
    else:
        built = Path(__file__).resolve().parents[2] / "engine" / "rust" / "target"
        places = ("release", "debug")
    found = [path for place in places if (path := built / place / name).is_file()]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


@dataclass
class _Open:
    process: AgentProcess
    answer: asyncio.Future[dict[str, Any]]
    on_event: Callable[[str, str], None] | None


class Engine:
    def __init__(self, program: Path | None = None, *, store: Path | None = None) -> None:
        self._program = program or find_engine()
        self._store = store or get_db_path().parent / "engine"
        self._process: AgentProcess | None = None
        self._reader: asyncio.Task[None] | None = None
        self._starting = asyncio.Lock()
        self._open: dict[int, _Open] = {}
        self._numbers = itertools.count(1)
        self._ends: deque[float] = deque(maxlen=_MOST_ENDS)
        self._watched: list[str] = []
        self._work: set[asyncio.Task[Any]] = set()
        self._is_closed = False
        # Called with a folder of `watch` in which something has changed.
        self.on_change: Callable[[str], None] = lambda path: None

    @property
    def is_there(self) -> bool:
        return self._program is not None

    async def ask(
        self,
        what: str,
        *,
        limit: float | None = 60,
        on_event: Callable[[str, str], None] | None = None,
        on_cancel_pending: Callable[[asyncio.Future[dict[str, Any]]], None] | None = None,
        **given: Any,
    ) -> dict[str, Any]:
        question = {key: value for key, value in given.items() if value is not None}
        for is_last in (what in _ASKED_ONCE, True):
            process = await self._running()
            number = next(self._numbers)
            answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            self._open[number] = _Open(process, answer, on_event)
            pending = False
            try:
                async with asyncio.timeout(limit):
                    send = process.send({"id": number, "do": what, **question})
                    if on_cancel_pending is not None:
                        # The write lock orders the cancel after the submitted request.
                        await asyncio.shield(send)
                        return await asyncio.shield(answer)
                    await send
                    return await answer
            except EngineGone:
                if is_last:
                    raise
            except (asyncio.CancelledError, TimeoutError) as exc:
                if on_cancel_pending is not None and not answer.done():
                    # Swift replies after it has stopped touching the worktree.
                    pending = True
                    answer.add_done_callback(lambda _: self._open.pop(number, None))
                    on_cancel_pending(answer)
                self._in_background(process.send({"id": number, "do": "cancel"}))
                if isinstance(exc, TimeoutError):
                    raise EngineProblem(words.TOOK_TOO_LONG) from exc
                raise
            finally:
                if not pending:
                    self._open.pop(number, None)
        raise AssertionError("One of the two either answers or raises.")

    async def watch(self, paths: list[str]) -> None:
        """From now on `on_change` hears about these folders and no others."""
        self._watched = paths
        if paths or self._process is not None:
            await self.ask("watch", paths=paths)

    async def close(self) -> None:
        self._is_closed = True
        async with self._starting:
            process, self._process = self._process, None
        if process is not None:
            await process.stop()
        if self._reader is not None:
            await asyncio.gather(self._reader, return_exceptions=True)
        for task in list(self._work):
            task.cancel()
        await asyncio.gather(*self._work, return_exceptions=True)

    async def _running(self) -> AgentProcess:
        async with self._starting:
            if self._process is not None and self._process.is_running:
                return self._process
            if self._is_closed or self._program is None:
                raise EngineGone(words.NO_ENGINE)
            if len(self._ends) == _MOST_ENDS and time.monotonic() - self._ends[0] < _PAUSE_SECONDS:
                raise EngineGone(words.ENGINE_KEEPS_ENDING)
            await asyncio.to_thread(self._store.mkdir, mode=0o700, parents=True, exist_ok=True)
            # It runs commands of the projects, and those get no keys of the person.
            env = {**without_secrets(surroundings(await search_path())), "GIT_TERMINAL_PROMPT": "0", **without_git_above()}
            try:
                self._process = await AgentProcess.start(
                    [str(self._program), str(self._store)], cwd=str(self._store), env=env
                )
            except AgentProblem as exc:
                self._ends.append(time.monotonic())
                raise EngineGone(str(exc)) from exc
            self._reader = asyncio.create_task(self._read(self._process))
            return self._process

    async def _read(self, process: AgentProcess) -> None:
        try:
            while (said := await process.read()) is not None:
                self._take(said)
        except ValueError as exc:  # A line longer than any answer should be.
            logger.warning("The engine wrote too much: %s", exc)
        if self._process is process:
            self._process = None
        if not self._is_closed:
            self._ends.append(time.monotonic())
            logger.warning("The engine ended by itself: %s", process.last_error() or "no reason given")
        for waiting in list(self._open.values()):
            if waiting.process is process and not waiting.answer.done():
                waiting.answer.set_exception(EngineGone(words.ENGINE_ENDED))
        if not self._is_closed:
            await process.stop()
            if self._watched:
                self._in_background(self._watch_again())

    async def _watch_again(self) -> None:
        await asyncio.sleep(1)
        paths = self._watched
        await self.watch(paths)
        # A new process has no filesystem event history from the gap.
        if self._watched is paths and not self._is_closed:
            for path in paths:
                self.on_change(path)

    def _take(self, said: dict[str, Any]) -> None:
        waiting = self._open.get(said.get("id") or 0)
        if event := said.get("event"):
            if event == "changed":
                self.on_change(str(said.get("path") or ""))
            elif waiting is not None and waiting.on_event is not None:
                waiting.on_event(event, str(said.get("text") or ""))
        elif waiting is not None and not waiting.answer.done():
            if "ok" in said:
                waiting.answer.set_result(said["ok"])
            else:
                text = words.ENGINE_SAYS.get(str(said.get("why"))) or str(said.get("error") or words.UNKNOWN_PROBLEM)
                waiting.answer.set_exception(EngineProblem(text, said.get("why")))

    def _in_background(self, work: Coroutine[Any, Any, None]) -> None:
        async def quietly() -> None:
            try:
                await work
            except EngineProblem as exc:
                logger.info("The engine did not answer: %s", exc)

        task = asyncio.create_task(quietly())
        self._work.add(task)
        task.add_done_callback(self._work.discard)
