"""Which agents there are on this Mac, whether they are signed in, and their models."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, Field

from .acp import AcpAgent, option_values, start_acp
from .claude_code import ClaudeCode
from .codex import Codex, start_codex, usage_of
from .process import AgentProblem, RpcError
from .programs import find_program, forget_search_path, search_path, surroundings
from .turn import AgentTurn, Ending

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

LOCAL_AGENT = "local"
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
_PROGRAMS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
_SIGN_IN = {
    id: f"{name} is not signed in. Open Terminal, run {_PROGRAMS[id]}, and sign in there."
    for id, name in AGENT_NAMES.items()
}
_FRESH_SECONDS = 600.0

AgentState = Literal["checking", "ready", "missing", "signed_out", "problem"]


class AgentModel(BaseModel):
    id: str
    name: str
    efforts: list[str] = Field(default_factory=list)


class AgentUsage(BaseModel):
    """How much of what the person's plan allows is used, as the agent itself says it."""

    name: str
    used: float
    resets_at: float | None = None


class AgentInfo(BaseModel):
    id: str
    name: str
    state: AgentState = "checking"
    detail: str | None = None
    version: str | None = None
    models: list[AgentModel] = Field(default_factory=list)
    default_model: str = "default"
    usage: list[AgentUsage] = Field(default_factory=list)


class Driver(Protocol):
    ref: str | None

    async def open(self) -> None: ...
    async def prompt(self, text: str, images: list[str]) -> Ending: ...
    async def close(self) -> None: ...


@dataclass
class _Found:
    program: str
    env: dict[str, str]


async def _run(argv: list[str], env: dict[str, str], limit: float = 20) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *argv,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(), limit)
    except BaseException as exc:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        await process.wait()
        if not isinstance(exc, TimeoutError):
            raise
        raise AgentProblem("It did not answer.") from exc
    return process.returncode or 0, out.decode("utf-8", "replace").strip()


async def _nothing(_: str, __: dict[str, Any]) -> Any:
    return None


class AgentCatalog:
    def __init__(self) -> None:
        self._infos = {id: AgentInfo(id=id, name=name) for id, name in AGENT_NAMES.items()}
        self._checked_at = 0.0
        self._check: asyncio.Task[None] | None = None

    def infos(self, *, again: bool = False) -> list[AgentInfo]:
        """What is known now. Looks again in the background when that is old."""
        is_old = time.monotonic() - self._checked_at > _FRESH_SECONDS or not self._checked_at
        if (again or is_old) and (self._check is None or self._check.done()):
            if again:
                forget_search_path()
                for info in self._infos.values():
                    if info.state != "ready":
                        info.state = "checking"
            self._check = asyncio.create_task(self._check_all())
        return list(self._infos.values())

    async def settled(self) -> list[AgentInfo]:
        """The same, once it has looked."""
        self.infos()
        if self._check is not None:
            await self._check
        return list(self._infos.values())

    async def close(self) -> None:
        if self._check is not None:
            self._check.cancel()
            await asyncio.gather(self._check, return_exceptions=True)

    async def _find(self, id: str) -> _Found | None:
        path = await search_path()
        program = find_program(_PROGRAMS[id], path)
        return _Found(program, surroundings(path)) if program else None

    async def _check_all(self) -> None:
        checks: dict[str, Callable[[AgentInfo, _Found], Awaitable[None]]] = {
            "claude": self._check_claude,
            "codex": self._check_codex,
            "antigravity": self._check_antigravity,
        }

        async def check(id: str) -> None:
            info = AgentInfo(id=id, name=AGENT_NAMES[id], usage=self._infos[id].usage)
            try:
                if found := await self._find(id):
                    _, info.version = await _run([found.program, "--version"], found.env)
                    async with asyncio.timeout(45):
                        await checks[id](info, found)
                else:
                    info.state = "missing"
                    info.detail = f"{info.name} is not installed on this Mac."
            except (AgentProblem, RpcError, OSError, TimeoutError, KeyError, ValueError) as exc:
                info.state = "problem"
                info.detail = str(exc) or f"{info.name} did not answer."
            self._infos[id] = info

        await asyncio.gather(*(check(id) for id in checks))
        self._checked_at = time.monotonic()

    async def _check_claude(self, info: AgentInfo, found: _Found) -> None:
        code, out = await _run([found.program, "auth", "status"], found.env)
        try:
            is_signed_in = bool(json.loads(out).get("loggedIn"))
        except (ValueError, AttributeError):
            is_signed_in = code == 0
        efforts = ["low", "medium", "high", "xhigh"]
        info.models = [
            AgentModel(id=id, name=name, efforts=efforts)
            for id, name in (
                ("default", "Its default"),
                ("opus", "Opus"),
                ("sonnet", "Sonnet"),
                ("haiku", "Haiku"),
                ("fable", "Fable"),
            )
        ]
        self._signed(info, is_signed_in)

    async def _check_codex(self, info: AgentInfo, found: _Found) -> None:
        peer = await start_codex(found.program, found.env, str(Path.home()), _nothing, _nothing)
        try:
            account = await peer.ask("account/read", {})
            if account.get("requiresOpenaiAuth") and not account.get("account"):
                return self._signed(info, False)
            listed = await peer.ask("model/list", {})
            for model in listed.get("data") or []:
                if model.get("hidden"):
                    continue
                efforts = [
                    str(e.get("reasoningEffort")) for e in model.get("supportedReasoningEfforts") or []
                ]
                info.models.append(
                    AgentModel(id=model["model"], name=model["displayName"], efforts=efforts)
                )
                if model.get("isDefault"):
                    info.default_model = model["model"]
            self._signed(info, True)
            try:
                limits = await peer.ask("account/rateLimits/read", {}, limit=10)
                info.usage = [AgentUsage(**u) for u in usage_of(limits.get("rateLimits") or {})]
            except (RpcError, AgentProblem):
                pass
        finally:
            await peer.close()

    async def _check_antigravity(self, info: AgentInfo, found: _Found) -> None:
        # Its models are only told to a session. This one stays empty.
        peer = await start_acp(
            [found.program, "acp"], info.name, found.env, str(Path.home()), _nothing, _nothing
        )
        try:
            opened = await peer.ask("session/new", {"cwd": str(Path.home()), "mcpServers": []})
            options = {str(o.get("id")): o for o in opened.get("configOptions") or []}
            efforts = list(option_values(options.get("thought_level") or {}))
            models = options.get("model") or {}
            info.models = [
                AgentModel(id=id, name=name, efforts=efforts)
                for id, name in option_values(models).items()
            ]
            info.default_model = str(models.get("currentValue") or "default")
            self._signed(info, True)
        except RpcError as exc:
            if exc.code != -32000:
                raise
            self._signed(info, False)
        finally:
            await peer.close()

    @staticmethod
    def _signed(info: AgentInfo, is_signed_in: bool) -> None:
        info.state = "ready" if is_signed_in else "signed_out"
        info.detail = None if is_signed_in else _SIGN_IN[info.id]

    async def driver(self, id: str, turn: AgentTurn, ref: str | None) -> Driver:
        found = await self._find(id)
        if found is None:
            forget_search_path()
            raise AgentProblem(f"{AGENT_NAMES[id]} is not installed on this Mac.")

        def note(usage: list[dict[str, Any]]) -> None:
            if usage:
                self._infos[id].usage = [AgentUsage(**u) for u in usage]

        if id == "claude":
            return ClaudeCode(found.program, found.env, turn, ref, note)
        if id == "codex":
            return Codex(found.program, found.env, turn, ref, note)
        return AcpAgent(
            [found.program, "acp"], AGENT_NAMES[id], _SIGN_IN[id], found.env, turn, ref
        )
