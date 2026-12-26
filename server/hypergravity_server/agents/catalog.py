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
from .adapters import ADAPTERS
from .checks import AGENT_NAMES, AgentInfo, AgentUsage, antigravity_limits, check, missing
from .claude_code import ClaudeCode
from .codex import Codex
from .process import AgentProblem
from .programs import (
    Place,
    find_old_app,
    find_places,
    forget_search_path,
    has_agents_override,
    marks_of,
    search_path,
    surroundings,
)
from .setup import SignIns, Where
from .turn import AgentTurn, Ending

LOCAL_AGENT = "local"
_PROGRAMS = {spec.id: spec.program for spec in ADAPTERS.values()}

_FRESH_SECONDS = 600.0
# The same while somebody looks at the list of agents. Who is not signed in may be doing that right
# now, in Terminal or in an app of the maker.
_FRESH_IN_VIEW = {"signed_out": 3.0, "problem": 20.0}
# A check that takes long is made less often.
_PAUSE_TIMES = 5
# Avoid re-running the login shell on repeated requests for an absent agent.
_MISS_REFRESH_SECONDS = 30.0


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
            spec.id: _Known(
                AgentInfo(
                    id=spec.id,
                    name=spec.name,
                    update_command=spec.update_command,
                    supports_helpers=spec.supports_helpers,
                )
            )
            for spec in ADAPTERS.values()
            if spec.always_shown
        }
        self._tasks: set[asyncio.Task[None]] = set()
        self._sign_ins = SignIns(done=self.recheck)
        self._path_refreshed_at: float | None = None

    def _refresh_search_path(self) -> bool:
        if has_agents_override():
            return False
        now = time.monotonic()
        if (
            self._path_refreshed_at is not None
            and now - self._path_refreshed_at < _MISS_REFRESH_SECONDS
        ):
            return False
        self._path_refreshed_at = now
        forget_search_path()
        return True

    # What there is

    async def _discover(self, path: str | None = None) -> None:
        """Adds allowlisted optional built-in agents found on the search path."""
        if path is None:
            path = await search_path()
        for spec in ADAPTERS.values():
            if spec.always_shown or spec.id in self._known:
                continue
            if find_places(spec.program, path):
                self._known[spec.id] = _Known(
                    AgentInfo(
                        id=spec.id,
                        name=spec.name,
                        update_command=spec.update_command,
                        supports_helpers=spec.supports_helpers,
                    )
                )

    async def _ensure_known(self, id: str) -> _Known | None:
        """Discovers an installed optional built-in agent when it is not known yet."""
        known = self._known.get(id)
        if known is None and id in ADAPTERS:
            await self._discover()
            known = self._known.get(id)
            if known is None and self._refresh_search_path():
                await self._discover()
                known = self._known.get(id)
        return known

    async def knows(self, id: str) -> bool:
        """Whether an agent with this id is known, discovering installed built-ins on demand."""
        return await self._ensure_known(id) is not None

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
            self._path_refreshed_at = time.monotonic()
            forget_search_path()
        path = await search_path()
        await self._discover(path)
        if again:
            for id, known in self._known.items():
                # Pressed twice, the first check goes on. Otherwise it would never come to an end.
                if not known.is_checked_now:
                    self.recheck(id)
        self.infos()
        for id, known in self._known.items():
            if known.is_checked_now:
                continue
            if await self._has_changed(id, path):
                self.recheck(id)
            elif in_view and (fresh := _FRESH_IN_VIEW.get(known.info.state)):
                if known.is_older_than(max(fresh, known.took * _PAUSE_TIMES)):
                    self._begin(id)
        return [self._info(id) for id in self._known]

    async def settled(self) -> list[AgentInfo]:
        """The same, once everything is checked."""
        await self._discover()
        self.infos()
        while self._tasks:
            await asyncio.wait(self._tasks)
        return [self._info(id) for id in self._known]

    def recheck(self, id: str) -> None:
        """Something has happened to it, so what is known no longer counts. Only one that was ready
        is taken for ready until something else is found."""
        known = self._known.get(id)
        if known is None:
            return
        if known.check is not None:
            known.check.cancel()
            known.check = None
        if known.info.state != "ready":
            known.info = AgentInfo(
                id=id,
                name=known.info.name,
                usage=known.info.usage,
                update_command=known.info.update_command,
                supports_helpers=known.info.supports_helpers,
            )
        self._begin(id)

    async def close(self) -> None:
        await self._sign_ins.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _info(self, id: str) -> AgentInfo:
        info = self._known[id].info
        return info.model_copy(update={"sign_in": self._sign_ins.of(id)})

    async def _has_changed(self, id: str, path: str | None = None) -> bool:
        program = _PROGRAMS.get(id)
        known = self._known.get(id)
        if program is None or known is None:
            return False
        if path is None:
            path = await search_path()
        return marks_of(program, path) != known.marks

    def _start(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _begin(self, id: str) -> None:
        known = self._known.get(id)
        if known is not None and not known.is_checked_now:
            known.check = self._start(self._check(id))

    async def _check(self, id: str) -> None:
        """The first copy that can be used is taken, also when nobody is signed in to it yet."""
        known = self._known.get(id)
        name = _PROGRAMS.get(id)
        if known is None or name is None:
            return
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
        if self._known.get(id) is not known:
            return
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
        known = await self._ensure_known(id)
        if known is None:
            if spec := ADAPTERS.get(id):
                raise AgentProblem(words.not_on_this_mac(spec.name))
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        if known.info.state == "missing":
            self._refresh_search_path()
        if even_ready or known.info.state != "ready" or await self._has_changed(id):
            self._begin(id)
            while known.check is not None and not known.check.done():
                await asyncio.wait({known.check})
        known = self._known.get(id)
        if known is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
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
        if id not in self._known:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        return self._info(id)

    async def stop_signing_in(self, id: str) -> AgentInfo:
        if id not in self._known:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        await self._sign_ins.stop(id)
        if id not in self._known:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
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

        spec = ADAPTERS.get(id)
        if spec is not None and spec.driver_kind == "claude":
            return ClaudeCode(program, env, turn, ref, note, efforts_of)
        if spec is not None and spec.driver_kind == "codex":
            return Codex(program, env, turn, ref, note, efforts_of)
        acp_args = spec.acp_args if spec is not None else ("acp",)
        return AcpAgent(
            [program, *acp_args], name, words.sign_in_first(name), env, turn, ref, efforts_of
        )
