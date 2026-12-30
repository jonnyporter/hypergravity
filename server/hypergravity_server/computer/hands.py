"""Asks the hands, the program that works in the windows of other apps.

It is started with the first question and answers many side by side. If it ends by itself it is started again. All its
numbers mean something else then, so `generation` counts the starts, and nothing is ever asked a second time.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import sys
import time
from collections import defaultdict, deque
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

from ..agents.process import AgentProblem, AgentProcess
from . import words

logger = logging.getLogger(__name__)

NAME = "hypergravity-hands"
APP = "Hypergravity Hands.app"
# So many ends within a minute, and it is left alone for a while.
_MOST_ENDS = 3
_PAUSE_SECONDS = 60.0
_SURROUNDINGS = ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "__CF_USER_TEXT_ENCODING")
if sys.platform == "win32":
    # Without the first of them not even a socket opens.
    _SURROUNDINGS = (
        "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "USERPROFILE", "USERNAME", "USERDOMAIN", "LOCALAPPDATA", "APPDATA",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "TEMP", "TMP", "PATHEXT",
    )  # fmt: skip
elif sys.platform != "darwin":
    # Where the screen of the person is, and the way to its windows.
    _SURROUNDINGS += ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS")  # fmt: skip


def _path() -> str:
    if sys.platform != "win32":
        return "/usr/bin:/bin"
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return rf"{root}\System32;{root}"


class HandsProblem(RuntimeError):
    """Something was not done. `why` is a word of the hands, `docs/plan/computer.md` lists them all.

    When no answer came at all, nobody knows whether it was done, and `is_unsure` says so.
    """

    def __init__(self, why: str, text: str, *, is_unsure: bool = False) -> None:
        super().__init__(text)
        self.why = why
        self.is_unsure = is_unsure


class HandsGone(HandsProblem):
    """There are no hands that could answer."""

    def __init__(self, text: str, *, is_unsure: bool = False) -> None:
        super().__init__("no_hands", text, is_unsure=is_unsure)


def find_hands() -> Path | None:
    """In the app that holds the helper, or explicitly chosen via HYPERGRAVITY_HANDS.

    Only macOS ties its permissions to the app around the hands. Elsewhere the newest one that was built in the checkout works too.
    """
    chosen = os.environ.get("HYPERGRAVITY_HANDS")
    if chosen is not None:
        return Path(chosen) if Path(chosen).is_file() else None
    inside = Path(sys.executable).parents
    if len(inside) > 3 and (packed := inside[3] / "Helpers" / APP / "Contents" / "MacOS" / NAME).is_file():
        return packed
    if sys.platform == "darwin":
        return None
    name = f"{NAME}.exe" if sys.platform == "win32" else NAME
    for folder in inside[:4]:
        if (beside := folder / name).is_file():
            return beside
    built = Path(__file__).resolve().parents[3] / "hands" / "rust" / "target"
    found = [path for place in ("release", "debug") if (path := built / place / name).is_file()]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)


class Hands:
    def __init__(self, program: Path | None = None, arguments: Sequence[str] = ()) -> None:
        self._program = program or find_hands()
        self._arguments = list(arguments)
        self._process: AgentProcess | None = None
        self._reader: asyncio.Task[None] | None = None
        self._starting = asyncio.Lock()
        self._open: dict[int, tuple[AgentProcess, asyncio.Future[dict[str, Any]]]] = {}
        self._numbers = itertools.count(1)
        self._ends: deque[float] = deque(maxlen=_MOST_ENDS)
        # What new hands have to know before anybody asks them something: the apps of each session, and the words of its mark.
        self._allowed: defaultdict[str, set[str]] = defaultdict(set)
        self._relaxed: set[str] = set()
        self._handed_over: set[str] = set()
        self._watched: dict[str, dict[str, Any]] = {}
        self._work: set[asyncio.Task[Any]] = set()
        self._is_closed = False
        self.generation = 0
        # Hears what the hands say without having been asked: stopped, person, came_to_front, locked, unlocked.
        self.on_event: Callable[[dict[str, Any]], None] = lambda event: None

    @property
    def is_there(self) -> bool:
        return self._program is not None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.is_running

    @property
    def is_busy(self) -> bool:
        return bool(self._open)

    async def started(self) -> int:
        """Starts the hands if they do not run. The number of this start."""
        await self._running()
        return self.generation

    async def allow(self, session: str, app: str, *, relaxed: bool = False) -> None:
        """From now on this session may use this app, until `forbid`. It holds for the next hands too."""
        needs_relaxed = relaxed and session not in self._relaxed
        if app.casefold() not in self._allowed[session] or needs_relaxed:
            await self.ask("allow", session=session, app=app, relaxed=True if relaxed else None)
            self._allowed[session].add(app.casefold())
            if relaxed:
                self._relaxed.add(session)

    async def forbid(self, session: str, app: str | None = None) -> None:
        """This session may not use this app any more, or none at all. A step that is under way there ends."""
        if app is None:
            self._allowed.pop(session, None)
            self._relaxed.discard(session)
        else:
            self._allowed[session].discard(app.casefold())
        if self.is_running:
            await self.ask("forbid", session=session, app=app)

    async def watch(
        self, session: str, words: dict[str, str], *, in_front: bool = False, live: bool = False, idle: bool = False,
    ) -> None:
        """Keep the stop keys and mark. Older hands must never take the person's pointer in live mode."""
        options: dict[str, Any] = {"words": words}
        if live:
            options.update(live=True, idle=idle)
        elif in_front:
            options["front"] = True
        if self._watched.get(session) != options:
            try:
                await self.ask("watch", session=session, on=True, **options)
            except (asyncio.CancelledError, HandsProblem):
                # The watch may have changed just as the first look timed out. Send the next state even if it was cached.
                self._watched.pop(session, None)
                self._handed_over.add(session)
                raise
            self._watched[session] = options
            self._handed_over.discard(session)

    async def hand_over(self, session: str) -> None:
        """Remove the mark and access to this window, keeping the menu and keys."""
        self._watched.pop(session, None)
        self._handed_over.add(session)
        await self.ask("watch", session=session, on=False, handOver=True)

    async def unwatch(self, session: str) -> None:
        """The mark goes, and nothing can be done in this session until the next `watch`."""
        watched = self._watched.pop(session, None) is not None or session in self._handed_over
        self._handed_over.discard(session)
        if watched and self.is_running:
            await self.ask("watch", session=session, on=False)

    async def ask(self, what: str, *, limit: float = 30, of: int | None = None, **given: Any) -> dict[str, Any]:
        """Asks one question. With `of` only the hands of this start may answer, because their numbers are in it."""
        question = {key: value for key, value in given.items() if value is not None}
        process = await self._running()
        if of is not None and of != self.generation:
            raise HandsProblem("gone", "The numbers are new.")
        number = next(self._numbers)
        answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._open[number] = (process, answer)
        try:
            async with asyncio.timeout(limit):
                await process.send({"id": number, "do": what, **question})
                return await answer
        except TimeoutError as exc:
            self._in_background(process.send({"id": number, "do": "cancel"}))
            raise HandsProblem("busy", words.TOOK_TOO_LONG, is_unsure=True) from exc
        except asyncio.CancelledError:
            # Whatever it is at ends at the next moment where nothing is half done.
            self._in_background(process.send({"id": number, "do": "cancel"}))
            raise
        finally:
            self._open.pop(number, None)

    async def rest(self) -> None:
        """Ends the program until somebody asks again. It has permissions, so it only runs while it is needed."""
        async with self._starting:
            process, self._process = self._process, None
            reader, self._reader = self._reader, None
        if process is not None:
            await process.stop()
        if reader is not None:
            await asyncio.gather(reader, return_exceptions=True)

    async def rest_if_idle(self) -> bool:
        """Ends the program only when no question is waiting on it."""
        async with self._starting:
            if self._open:
                return False
            process, self._process = self._process, None
            reader, self._reader = self._reader, None
        if process is not None:
            await process.stop()
        if reader is not None:
            await asyncio.gather(reader, return_exceptions=True)
        return True

    async def close(self) -> None:
        self._is_closed = True
        await self.rest()
        for task in list(self._work):
            task.cancel()
        await asyncio.gather(*self._work, return_exceptions=True)

    async def _running(self) -> AgentProcess:
        async with self._starting:
            if self._process is not None and self._process.is_running:
                return self._process
            if self._is_closed or self._program is None:
                raise HandsGone(words.NO_HANDS)
            if len(self._ends) == _MOST_ENDS and time.monotonic() - self._ends[0] < _PAUSE_SECONDS:
                raise HandsGone(words.HANDS_KEEP_ENDING)
            env = {name: os.environ[name] for name in _SURROUNDINGS if name in os.environ}
            try:
                process = await AgentProcess.start(
                    [str(self._program), *self._arguments], cwd=self._program.anchor or "/", env={**env, "PATH": _path()}
                )
            except AgentProblem as exc:
                self._ends.append(time.monotonic())
                raise HandsGone(str(exc)) from exc
            self._process = process
            self.generation += 1
            known = [
                {
                    "do": "allow",
                    "session": session,
                    "app": app,
                    **({"relaxed": True} if session in self._relaxed else {}),
                }
                for session, apps in self._allowed.items()
                for app in apps
            ]
            known += [
                {"do": "watch", "session": session, "on": True, **options}
                for session, options in self._watched.items()
            ]
            for question in known:
                await process.send({"id": 0, **question})
            self._reader = asyncio.create_task(self._read(process))
            return process

    async def _read(self, process: AgentProcess) -> None:
        try:
            while (said := await process.read()) is not None:
                self._take(said)
        except ValueError as exc:  # A line longer than any answer should be.
            logger.warning("The hands wrote too much: %s", exc)
        # Nobody took it away, so it ended by itself.
        is_lost = self._process is process
        if is_lost:
            self._process = None
            self._ends.append(time.monotonic())
            logger.warning("The hands ended by themselves")
        for asked, answer in list(self._open.values()):
            if asked is process and not answer.done():
                answer.set_exception(HandsGone(words.HANDS_ENDED, is_unsure=True))
        if is_lost:
            await process.stop()

    def _take(self, said: dict[str, Any]) -> None:
        if "event" in said:
            self.on_event(said)
            return
        _, answer = self._open.get(said.get("id") or 0, (None, None))
        if answer is None or answer.done():
            if "error" in said and not said.get("id"):
                logger.warning("The hands reported an error")
        elif "ok" in said:
            answer.set_result(said["ok"])
        else:
            error = said.get("error") or {}
            answer.set_exception(HandsProblem(str(error.get("why") or "unclear"), str(error.get("text") or "")))

    def _in_background(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._work.add(task)
        task.add_done_callback(self._work.discard)
