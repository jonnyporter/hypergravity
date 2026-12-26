"""Which agents there are on this Mac, and which of them one can work with.

The programs belong to the person, who installs, updates and signs in to them whenever they like. So
what is known here gets old. As long as somebody looks at it, it is brought up to date by itself.
When nobody does, nothing is started.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .. import words
from ..config import _write_private_file, get_config_path
from ..pacing import Pacer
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
_LIMITS_FRESH_SECONDS = 60.0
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
    limits_at: float | None = None
    took: float = 0.0
    check: asyncio.Task[None] | None = None
    saved_plan: str | None = None
    saved_fingerprint: str | None = None
    generation: int = 0

    @property
    def is_checked_now(self) -> bool:
        return self.check is not None and not self.check.done()

    def is_older_than(self, seconds: float) -> bool:
        return self.checked_at is None or time.monotonic() - self.checked_at > seconds


class AgentCatalog:
    def __init__(self, pacer: Pacer | None = None) -> None:
        self.pacer = (
            pacer if pacer is not None else Pacer(get_config_path().parent / "pacing" / "plans.json")
        )
        self._accounts_file: Path | None = (
            self.pacer._file.with_name("accounts.json") if self.pacer._file is not None else None
        )
        self._accounts = self._load_accounts()
        now = time.time()
        self._known = {
            spec.id: self._make_known(spec, now)
            for spec in ADAPTERS.values()
            if spec.always_shown
        }
        self._tasks: set[asyncio.Task[None]] = set()
        self._sign_ins = SignIns(done=self.recheck)
        self._path_refreshed_at: float | None = None

    def _make_known(self, spec: Any, now: float) -> _Known:
        account = self._accounts.get(spec.id) or {}
        return _Known(
            AgentInfo(
                id=spec.id,
                name=spec.name,
                usage=[AgentUsage(**row) for row in self.pacer.readings(spec.id, now)],
                update_command=spec.update_command,
                supports_helpers=spec.supports_helpers,
            ),
            saved_plan=account.get("plan"),
            saved_fingerprint=account.get("fingerprint"),
        )

    def _load_accounts(self) -> dict[str, dict[str, str | None]]:
        if self._accounts_file is None or not self._accounts_file.exists():
            return {}
        try:
            raw = json.loads(self._accounts_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        loaded: dict[str, dict[str, str | None]] = {}
        for agent_id, row in raw.items():
            if not isinstance(agent_id, str) or not isinstance(row, dict):
                continue
            plan = row.get("plan")
            fingerprint = row.get("fingerprint")
            loaded[agent_id] = {
                "plan": plan if isinstance(plan, str) else None,
                "fingerprint": fingerprint if isinstance(fingerprint, str) else None,
            }
        return loaded

    def _set_account(self, id: str, plan: str | None, fingerprint: str | None) -> None:
        if plan is None and fingerprint is None:
            self._accounts.pop(id, None)
        else:
            self._accounts[id] = {"plan": plan, "fingerprint": fingerprint}

    def _save_accounts(self) -> None:
        if self._accounts_file is None:
            return
        try:
            if self._accounts:
                _write_private_file(self._accounts_file, json.dumps(self._accounts, indent=1) + "\n")
            else:
                self._accounts_file.unlink(missing_ok=True)
        except OSError:
            pass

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
        now = time.time()
        for spec in ADAPTERS.values():
            if spec.always_shown or spec.id in self._known:
                continue
            if find_places(spec.program, path):
                self._known[spec.id] = self._make_known(spec, now)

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
        fresh_usage = list(info.usage)
        plan_changed = (
            known.saved_plan is not None
            and info.plan is not None
            and info.plan != known.saved_plan
        )
        account_changed = (
            known.saved_fingerprint is not None
            and info._account_fingerprint is not None
            and info._account_fingerprint != known.saved_fingerprint
        )
        if info.state == "signed_out" or plan_changed or account_changed:  # Whoever signs in next may be somebody else.
            self.pacer.forget(id)
            known.generation += 1
            known.limits_at = None
            if info.state == "signed_out":
                known.saved_plan = None
                known.saved_fingerprint = None
            else:
                known.saved_plan = info.plan
                known.saved_fingerprint = info._account_fingerprint
            self._set_account(id, known.saved_plan, known.saved_fingerprint)
            self._save_accounts()
        else:
            now_ts = time.time()
            kept_usage = [u for u in known.info.usage if not u.resets_at or u.resets_at > now_ts]
            info.usage = info.usage or kept_usage
            if info.plan is not None or info._account_fingerprint is not None:
                next_plan = info.plan if info.plan is not None else known.saved_plan
                next_fp = (
                    info._account_fingerprint
                    if info._account_fingerprint is not None
                    else known.saved_fingerprint
                )
                if (next_plan, next_fp) != (known.saved_plan, known.saved_fingerprint):
                    known.saved_plan = next_plan
                    known.saved_fingerprint = next_fp
                    self._set_account(id, next_plan, next_fp)
                    self._save_accounts()
        known.info, known.place, known.marks = info, place, marks
        known.checked_at = time.monotonic()
        known.took = known.checked_at - began
        if info.state == "ready":
            if fresh_usage:
                self.pacer.saw(id, [u.model_dump() for u in fresh_usage], time.time())
            self._sign_ins.drop(id)
            if id == "antigravity" and place is not None:
                known.limits_at = time.monotonic()
                self._start(self._ask_for_limits(info, place, env, known, known.generation))

    def refresh_limits(self, id: str, *, force: bool = False) -> None:
        """Refreshes limits in the background for agents with a usage command, throttled to 60 s."""
        if id != "antigravity":
            return
        known = self._known.get(id)
        if known is None or known.info.state != "ready" or known.place is None:
            return
        now = time.monotonic()
        if not force and known.limits_at is not None and now - known.limits_at < _LIMITS_FRESH_SECONDS:
            return
        known.limits_at = now
        self._start(self._refresh_antigravity_limits(known, known.info, known.place, known.generation))

    async def _refresh_antigravity_limits(
        self, known: _Known, info: AgentInfo, place: Place, generation: int
    ) -> None:
        env = surroundings(await search_path())
        await self._ask_for_limits(info, place, env, known, generation)

    async def _ask_for_limits(
        self,
        info: AgentInfo,
        place: Place,
        env: dict[str, str],
        known: _Known | None = None,
        generation: int | None = None,
    ) -> None:
        if known is not None:
            known.limits_at = time.monotonic()
        found = await antigravity_limits(info, place, env)
        if not found:
            return
        if known is not None and (
            self._known.get(info.id) is not known
            or known.info is not info
            or (generation is not None and known.generation != generation)
        ):
            return
        info.usage = found
        self.pacer.saw(info.id, [u.model_dump() for u in found], time.time())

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

        generation = known.generation

        def note(usage: list[dict[str, Any]]) -> None:
            if not usage or self._known.get(id) is not known or known.generation != generation:
                return
            known.info.usage = [AgentUsage(**u) for u in usage]
            self.pacer.saw(id, usage, time.time())

        def note_limit(until: float | None) -> None:
            if self._known.get(id) is not known or known.generation != generation:
                return
            self.pacer.said_no(id, until, time.time())

        def efforts_of(model_id: str) -> list[str] | None:
            return self.efforts_of(id, model_id)

        spec = ADAPTERS.get(id)
        if spec is not None and spec.driver_kind == "claude":
            return ClaudeCode(program, env, turn, ref, note, efforts_of, note_limit=note_limit)
        if spec is not None and spec.driver_kind == "codex":
            return Codex(program, env, turn, ref, note, efforts_of, note_limit=note_limit)
        acp_args = spec.acp_args if spec is not None else ("acp",)
        acp = AcpAgent(
            [program, *acp_args], name, words.sign_in_first(name), env, turn, ref, efforts_of
        )
        if id == "antigravity":
            self.refresh_limits(id)
            orig_close = acp.close

            async def close_and_refresh() -> None:
                await orig_close()
                self.refresh_limits(id)

            acp.close = close_and_refresh  # type: ignore[method-assign]
        return acp
