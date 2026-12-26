"""Which agents there are on this Mac, and which of them one can work with.

The programs belong to the person, who installs, updates and signs in to them whenever they like. So
what is known here gets old. As long as somebody looks at it, it is brought up to date by itself.
When nobody does, nothing is started.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any, Protocol

from .. import words
from .acp import AcpAgent
from .checks import AGENT_NAMES, AgentInfo, AgentUsage, antigravity_limits, check, missing
from .claude_code import ClaudeCode
from .codex import Codex
from .process import AgentProblem
from .programs import (
    Place,
    find_old_app,
    find_places,
    forget_search_path,
    marks_of,
    search_path,
    surroundings,
)
from .setup import SignIns, Where
from .turn import AgentTurn, Ending

LOCAL_AGENT = "local"
_PROGRAMS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}

_FRESH_SECONDS = 600.0
# The same while somebody looks at the list of agents. Who is not signed in may be doing that right
# now, in Terminal or in an app of the maker.
_FRESH_IN_VIEW = {"signed_out": 3.0, "problem": 20.0}
# A check that takes long is made less often.
_PAUSE_TIMES = 5


class Driver(Protocol):
    ref: str | None

    async def open(self) -> None: ...
    async def prompt(self, text: str, images: list[str]) -> Ending: ...
    async def close(self) -> None: ...


@dataclass
class _Known:
    """What is known about one agent, and how old that is."""

    info: AgentInfo
    # The copy of its program to work with.
    place: Place | None = None
    marks: tuple[Any, ...] = ()
    checked_at: float | None = None
    took: float = 0.0
    check: asyncio.Task[None] | None = None

    @property
    def is_checked_now(self) -> bool:
        return self.check is not None and not self.check.done()

    def is_older_than(self, seconds: float) -> bool:
        return self.checked_at is None or time.monotonic() - self.checked_at > seconds


class AgentCatalog:
    def __init__(self) -> None:
        self._known = {
            id: _Known(AgentInfo(id=id, name=name)) for id, name in AGENT_NAMES.items()
        }
        self._tasks: set[asyncio.Task[None]] = set()
        self._sign_ins = SignIns(done=self.recheck)

    # What there is

    def infos(self) -> list[AgentInfo]:
        """What is known now. Checks again in the background when that is old."""
        for id, known in self._known.items():
            if known.is_older_than(_FRESH_SECONDS):
                self._begin(id)
        return [self._info(id) for id in self._known]

    async def look(self, *, again: bool = False, in_view: bool = False) -> list[AgentInfo]:
        """The same for a person. What was installed, updated or removed since is noticed at once.
        `in_view` says that they have the list of agents open."""
        if again:
            forget_search_path()
            for id, known in self._known.items():
                # Pressed twice, the first check goes on. Otherwise it would never come to an end.
                if not known.is_checked_now:
                    self.recheck(id)
        self.infos()
        for id, known in self._known.items():
            if known.is_checked_now:
                continue
            if await self._has_changed(id):
                self.recheck(id)
            elif in_view and (fresh := _FRESH_IN_VIEW.get(known.info.state)):
                if known.is_older_than(max(fresh, known.took * _PAUSE_TIMES)):
                    self._begin(id)
        return [self._info(id) for id in self._known]

    async def settled(self) -> list[AgentInfo]:
        """The same, once everything is checked."""
        self.infos()
        while self._tasks:
            await asyncio.wait(self._tasks)
        return [self._info(id) for id in self._known]

    def recheck(self, id: str) -> None:
        """Something has happened to it, so what is known no longer counts. Only one that was ready
        is taken for ready until something else is found."""
        known = self._known[id]
        if known.check is not None:
            known.check.cancel()
            known.check = None
        if known.info.state != "ready":
            known.info = AgentInfo(id=id, name=known.info.name, usage=known.info.usage)
        self._begin(id)

    async def close(self) -> None:
        await self._sign_ins.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _info(self, id: str) -> AgentInfo:
        info = self._known[id].info
        return info.model_copy(update={"sign_in": self._sign_ins.of(id)})

    async def _has_changed(self, id: str) -> bool:
        return marks_of(_PROGRAMS[id], await search_path()) != self._known[id].marks

    def _start(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _begin(self, id: str) -> None:
        if not (known := self._known[id]).is_checked_now:
            known.check = self._start(self._check(id))

    async def _check(self, id: str) -> None:
        """The first copy that can be used is taken, also when nobody is signed in to it yet."""
        known, name = self._known[id], _PROGRAMS[id]
        path = await search_path()
        began = time.monotonic()
        env, marks = surroundings(path), marks_of(name, path)
        info, place = missing(id, find_old_app(name)), None
        for number, other in enumerate(find_places(name, path)):
            found = await check(id, other, env)
            is_usable = found.state in ("ready", "signed_out")
            if number == 0 or is_usable:
                info, place = found, other
            if is_usable:
                break
        if info.state != "signed_out":  # Whoever signs in next may be somebody else.
            info.usage = info.usage or known.info.usage
        known.info, known.place, known.marks = info, place, marks
        known.checked_at = time.monotonic()
        known.took = known.checked_at - began
        if info.state == "ready":
            self._sign_ins.drop(id)
            if id == "antigravity" and place is not None:
                self._start(self._ask_for_limits(info, place, env))

    async def _ask_for_limits(self, info: AgentInfo, place: Place, env: dict[str, str]) -> None:
        info.usage = await antigravity_limits(info, place, env) or info.usage

    async def _checked(self, id: str, *, even_ready: bool = False) -> _Known:
        """What is true at this moment, for something that is to be done with it."""
        known = self._known[id]
        if known.info.state == "missing":
            forget_search_path()
        if even_ready or known.info.state != "ready" or await self._has_changed(id):
            self._begin(id)
            while known.check is not None and not known.check.done():
                await asyncio.wait({known.check})
        return known

    # Signing in

    async def sign_in(self, id: str, on: Where) -> AgentInfo:
        """Starts the maker's own way. If that is not possible, it raises an `AgentProblem` that
        says why."""
        # Somebody may have signed out in Terminal a moment ago.
        known = await self._checked(id, even_ready=True)
        info = known.info
        if info.state == "ready":
            raise AgentProblem(words.already_signed_in(info.name))
        if known.place is None or info.state != "signed_out" or not info.sign_in_on:
            raise AgentProblem(info.detail or words.does_not_answer(info.name))
        if on not in info.sign_in_on:
            raise AgentProblem(words.only_on_the_mac(info.name))
        env = surroundings(await search_path())
        await self._sign_ins.start(id, known.place.program, env, on)
        return self._info(id)

    async def stop_signing_in(self, id: str) -> AgentInfo:
        await self._sign_ins.stop(id)
        return self._info(id)

    # Working

    def efforts_of(self, id: str, model_id: str) -> list[str] | None:
        """Levels of a model of this agent, or `None` when they are not known yet."""
        known = self._known.get(id)
        if known is None or known.info.state != "ready":
            return None
        info = known.info
        if words.TELLS_NO_MODELS in info.notes:
            return None
        wanted = model_id if model_id not in ("", "default") else "default"
        model = next((m for m in info.models if m.id == wanted), None)
        if model is None and wanted == "default":
            model = next((m for m in info.models if m.id == info.default_model), None)
        return list(model.efforts) if model is not None else None

    async def driver(self, id: str, turn: AgentTurn, ref: str | None) -> Driver:
        known = await self._checked(id)
        name = known.info.name
        if known.info.state == "signed_out":
            raise AgentProblem(words.sign_in_first(name))
        if known.info.state != "ready" or known.place is None:
            raise AgentProblem(known.info.detail or words.does_not_answer(name))
        program, env = known.place.program, surroundings(await search_path())

        def note(usage: list[dict[str, Any]]) -> None:
            if usage:
                known.info.usage = [AgentUsage(**u) for u in usage]

        def efforts_of(model_id: str) -> list[str] | None:
            return self.efforts_of(id, model_id)

        if id == "claude":
            return ClaudeCode(program, env, turn, ref, note, efforts_of)
        if id == "codex":
            return Codex(program, env, turn, ref, note, efforts_of)
        return AcpAgent(
            [program, "acp"], name, words.sign_in_first(name), env, turn, ref, efforts_of
        )
