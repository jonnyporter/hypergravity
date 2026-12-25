"""Asks the program of an agent whether one can work with it, and what it has to offer.

The makers change their programs every few days. So this is also the test whether they still have
what Hypergravity uses, and what is missing is said in plain words. It only looks: nobody is signed
in or out, and of an account nothing but the name of the plan is taken.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .. import words
from .acp import NEEDS_SIGN_IN, option_values, start_acp
from .codex import start_codex, usage_of
from .process import AgentProblem, RpcError, run
from .programs import Place, typed
from .setup import (
    APP_PAGES,
    INSTALL,
    SIGN_IN,
    WAYS,
    Install,
    SignIn,
    Where,
    as_plain,
    as_sentence,
    in_short,
    nothing,
)

AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}

AgentState = Literal["checking", "ready", "missing", "signed_out", "too_old", "problem"]
_Version = tuple[int, ...]

# Older ones lack something that is used here. T3 Code goes through all releases of the three, and
# these are the first ones that work there (its model-manifest.json, December 2026).
_OLDEST: dict[str, _Version] = {
    "claude": (2, 1, 111),
    "codex": (0, 156, 0),
    "antigravity": (1, 5, 1),
}
# The ones Hypergravity was tried with. When something is missing in a newer one, the maker has
# taken it away. Otherwise it came later.
_TRIED: dict[str, _Version] = {
    "claude": (2, 1, 352),
    "codex": (0, 180, 0),
    "antigravity": (1, 6, 4),
}
# Before that, Codex would take the word "update" for a task.
_CODEX_UPDATES_ITSELF: _Version = (0, 130, 0)
_ANTIGRAVITY_TELLS_LIMITS: _Version = (1, 5, 22)

# What `claude_code.py` starts it with. Only `--permission-prompt-tool` is not here, because its
# help does not name that one.
CLAUDE_MODES = ("default", "plan")
CLAUDE_OPTIONS = (
    "--input-format",
    "--output-format",
    "--include-partial-messages",
    "--verbose",
    "--permission-mode",
    "--mcp-config",
    "--settings",
    "--effort",
    "--disallowedTools",
    "--model",
    "--resume",
)
_ITS_DEFAULT = "Its default"
_CLAUDE_MODELS = {
    "default": _ITS_DEFAULT,
    "opus": "Opus",
    "sonnet": "Sonnet",
    "haiku": "Haiku",
    "fable": "Fable",
}
# The plans by the names that people know. Nothing else is shown, because it could say more.
_CLAUDE_PLANS = {
    "free": "Free",
    "pro": "Pro",
    "max": "Max",
    "team": "Team",
    "enterprise": "Enterprise",
}
# As Codex shows them itself (codex-rs/tui/src/subscription.rs, December 2026).
_CODEX_PLANS = {
    "free": "Free",
    "go": "Go",
    "plus": "Plus",
    "prolite": "Pro 100",
    "pro": "Pro 200",
    "promax": "Pro 500",
    "team": "Business",
    "self_serve_business_usage_based": "Business",
    "self_serve_business_prolite": "Business Premium",
    "business": "Enterprise",
    "enterprise": "Enterprise",
    "ent26": "Enterprise",
    "enterprise_cbp_usage_based": "Enterprise",
    "enterprise_cbp_automation": "Enterprise",
    "edu": "Edu",
    "edu_plus": "Edu Plus",
    "edu_pro": "Edu Pro",
}
# In these apps one signs in to the app and to the agent at once.
_ONE_SIGN_IN = {"ChatGPT"}
# "Method not found" and "invalid request", which is what Codex says to a method it does not know.
_UNKNOWN = (-32601, -32600)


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
    # What is wrong and what helps, in a sentence. Empty when it is ready.
    detail: str | None = None
    # For Terminal: signs in, or updates it.
    command: str | None = None
    # Where to get it, when it is missing.
    install: Install | None = None
    # Where the person can sign in with a button. Empty when there is none.
    sign_in_on: list[Where] = Field(default_factory=list)
    # Somebody is signing in right now, or it did not work out.
    sign_in: SignIn | None = None
    version: str | None = None
    # The app of the maker that it is a part of, such as "ChatGPT".
    found_in: str | None = None
    plan: str | None = None
    models: list[AgentModel] = Field(default_factory=list)
    default_model: str = "default"
    usage: list[AgentUsage] = Field(default_factory=list)
    # What does not fit although it works, a sentence each.
    notes: list[str] = Field(default_factory=list)


class _Lacks(Exception):
    """The program does not have a part that is needed."""


def _reason(said: str) -> str | None:
    """The line about what is wrong. Some programs print a page around it."""
    lines = [line.strip() for line in as_plain(said).splitlines() if line.strip()]
    errors = [found[1] for line in lines if (found := re.match(r"\w*error: (.+)", line, re.I))]
    return in_short((errors or lines[-1:] or [""])[0])


def _numbers(info: AgentInfo) -> _Version:
    return tuple(int(number) for number in re.findall(r"\d+", info.version or "")[:3])


def _is_older(info: AgentInfo, than: _Version) -> bool:
    """Not when it does not say its version."""
    return info.version is not None and _numbers(info) < than


def _no_longer_has(info: AgentInfo, part: str) -> str:
    return words.no_longer_has(info.name, info.version or "on this Mac", part)


async def check(id: str, place: Place, env: dict[str, str]) -> AgentInfo:
    """What there is to say about one copy of a program. Its limits can come later."""
    info = AgentInfo(id=id, name=AGENT_NAMES[id], found_in=place.app)
    try:
        async with asyncio.timeout(45):
            code, said, problem = await run([place.program, "--version"], env)
            if version := re.search(r"\d+\.\d+\.\d+(-[\w.]+)?", said):
                info.version = version[0]
            elif code:
                raise AgentProblem(words.does_not_start(info.name, _reason(problem or said)))
            if _is_older(info, _OLDEST[id]):
                _too_old(info, place)
            else:
                await _CHECKS[id](info, place, env)
    except _Lacks as exc:
        if _is_older(info, _TRIED[id]):
            _too_old(info, place)
        else:
            info.state, info.detail = "problem", _no_longer_has(info, str(exc))
    except (AttributeError, LookupError, TypeError, ValueError):
        info.state = "problem"
        info.detail = words.answers_differently(info.name, info.version or "on this Mac")
    except TimeoutError:
        info.state, info.detail = "problem", words.does_not_answer(info.name)
    except OSError as exc:
        info.state, info.detail = "problem", words.does_not_start(info.name, exc.strerror)
    except (AgentProblem, RpcError) as exc:
        info.state, info.detail = "problem", words.does_not_answer(info.name)
        if isinstance(exc, AgentProblem):
            info.detail = as_sentence(exc) or info.detail
        elif reason := in_short(str(exc)):
            info.detail = words.has_a_problem(info.name, reason)
    return info


def missing(id: str, old_app: str | None) -> AgentInfo:
    """There is no copy that could be started, at most an app that is too old to have one."""
    info = AgentInfo(id=id, name=AGENT_NAMES[id], state="missing", install=INSTALL[id])
    info.detail = words.not_on_this_mac(info.name)
    if old_app:
        _too_old(info, Place("", old_app))
    return info


def _too_old(info: AgentInfo, place: Place) -> None:
    info.state = "too_old"
    if place.app:
        info.found_in = place.app
        info.detail = words.too_old_app(place.app)
        info.install = Install(page=APP_PAGES[place.app], command=INSTALL[info.id].command)
    else:
        updates_itself = info.id != "codex" or _numbers(info) >= _CODEX_UPDATES_ITSELF
        info.command = typed(place, "update") if updates_itself else INSTALL["codex"].command
        info.detail = words.too_old(info.name, info.version or "", info.command)


def _signed_out(info: AgentInfo, place: Place) -> None:
    info.state = "signed_out"
    info.command = typed(place, *SIGN_IN[info.id])
    if info.id not in WAYS:
        info.detail = words.sign_in_yourself(info.name, info.command)
        return
    info.sign_in_on = list(WAYS[info.id].places)
    if place.app in _ONE_SIGN_IN:
        info.detail = words.not_signed_in_app(info.name, place.app)
    elif "phone" in info.sign_in_on:
        info.detail = words.not_signed_in(info.name, info.command)
    else:
        info.detail = words.not_signed_in_mac_only(info.name, info.command)


def _always_a_model(info: AgentInfo) -> None:
    """One that names none can still be worked with. It then picks one itself."""
    if not info.models:
        info.models = [AgentModel(id="default", name=_ITS_DEFAULT)]
        info.default_model = "default"
        info.notes.append(words.TELLS_NO_MODELS)


async def _check_claude(info: AgentInfo, place: Place, env: dict[str, str]) -> None:
    modes = [word for mode in CLAUDE_MODES for word in ("--permission-mode", mode)]
    code, page, problem = await run([place.program, *modes, "--help"], env)
    if code and "--permission-mode" in problem:
        raise _Lacks("--permission-mode")
    if not code and not _is_older(info, _TRIED["claude"]):
        # One that is not named there may still work, so this holds nobody up.
        named = set(re.findall(r"--[\w-]+", page))
        info.notes = [_no_longer_has(info, part) for part in CLAUDE_OPTIONS if part not in named]
    code, said, _ = await run([place.program, "auth", "status"], env)
    is_signed_in = code == 0
    try:
        status = json.loads(said)
        is_signed_in = bool(status.get("loggedIn", is_signed_in))
        info.plan = _CLAUDE_PLANS.get(str(status.get("subscriptionType")))
    except (AttributeError, ValueError) as exc:
        # The number it ends with says the same. But without the question every answer is a no.
        if not is_signed_in:
            raise _Lacks("auth status") from exc
    efforts = ["low", "medium", "high", "xhigh"]
    info.models = [
        AgentModel(id=id, name=name, efforts=efforts) for id, name in _CLAUDE_MODELS.items()
    ]
    if not is_signed_in:
        return _signed_out(info, place)
    info.state = "ready"


async def _check_codex(info: AgentInfo, place: Place, env: dict[str, str]) -> None:
    peer = await start_codex(place.program, env, str(Path.home()), nothing, nothing)

    async def ask(method: str, part: str) -> dict[str, Any]:
        try:
            answer = await peer.ask(method, {}, limit=15)
        except RpcError as exc:
            if exc.code in _UNKNOWN:
                raise _Lacks(method) from exc
            raise
        if not isinstance(answer, dict) or part not in answer:
            raise _Lacks(method)
        return answer

    try:
        said = await ask("account/read", "requiresOpenaiAuth")
        account = said.get("account") or {}
        if not account and said["requiresOpenaiAuth"]:
            return _signed_out(info, place)
        info.state = "ready"
        info.plan = _CODEX_PLANS.get(str(account.get("planType")))
        try:
            for model in (await ask("model/list", "data"))["data"]:
                if model.get("hidden"):
                    continue
                efforts = model.get("supportedReasoningEfforts") or []
                info.models.append(
                    AgentModel(
                        id=model["model"],
                        name=model["displayName"],
                        efforts=[str(effort.get("reasoningEffort")) for effort in efforts],
                    )
                )
                if model.get("isDefault"):
                    info.default_model = model["model"]
        except (_Lacks, AttributeError, LookupError, TypeError, ValueError):
            info.models = []
        _always_a_model(info)
        try:
            limits = (await ask("account/rateLimits/read", "rateLimits"))["rateLimits"]
            info.usage = [AgentUsage(**usage) for usage in usage_of(limits or {})]
        except (RpcError, AgentProblem):
            pass  # The server of the maker did not answer. That says nothing about the program.
        except (_Lacks, AttributeError, LookupError, TypeError, ValueError):
            # Who works with a key has no plan, and hears the same.
            if account.get("type") == "chatgpt":
                info.notes.append(words.TELLS_NO_LIMITS)
    finally:
        await peer.close()


async def _check_antigravity(info: AgentInfo, place: Place, env: dict[str, str]) -> None:
    home = str(Path.home())
    peer = await start_acp([place.program, "acp"], info.name, env, home, nothing, nothing)
    try:
        if peer.about.get("protocolVersion") != 1:
            raise _Lacks("ACP version 1")
        # It tells its models only to a session. This one stays empty.
        opened = await peer.ask("session/new", {"cwd": home, "mcpServers": []})
        if not isinstance(opened, dict) or not opened.get("sessionId"):
            raise _Lacks("session/new")
        info.state = "ready"
        try:
            options = {str(option["id"]): option for option in opened["configOptions"]}
            efforts = list(option_values(options.get("thought_level") or {}))
            info.models = [
                AgentModel(id=id, name=name, efforts=efforts)
                for id, name in option_values(options["model"]).items()
            ]
            info.default_model = str(options["model"].get("currentValue") or "default")
        except (AttributeError, LookupError, TypeError, ValueError):
            info.models = []
        _always_a_model(info)
    except RpcError as exc:
        if exc.code == NEEDS_SIGN_IN:
            return _signed_out(info, place)
        if exc.code in _UNKNOWN:
            raise _Lacks("session/new") from exc
        raise
    finally:
        await peer.close()


_CHECKS: dict[str, Callable[[AgentInfo, Place, dict[str, str]], Awaitable[None]]] = {
    "claude": _check_claude,
    "codex": _check_codex,
    "antigravity": _check_antigravity,
}


async def antigravity_limits(
    info: AgentInfo, place: Place, env: dict[str, str]
) -> list[AgentUsage]:
    """Antigravity asks Google for them, which takes a moment. Empty when it does not tell."""
    if _numbers(info) < _ANTIGRAVITY_TELLS_LIMITS:
        return []
    names = {"5h": "5 hours", "weekly": "Week"}
    found = []
    try:
        _, said, _ = await run([place.program, "usage", "--json"], env)
        for group in json.loads(said)["command"]["data"]["groups"]:
            # A session begins with a model of Google. Those of others are counted apart.
            if not group["name"].lower().startswith("gemini"):
                continue
            for bucket in group["buckets"]:
                if (name := names.get(bucket["window"])) is None:
                    continue
                # Before its first use there is no end yet, and it says the year 1970.
                resets_at = datetime.fromisoformat(bucket["reset_time"]).timestamp()
                found.append(
                    AgentUsage(
                        name=name,
                        used=1 - bucket["remaining_fraction"],
                        resets_at=resets_at if resets_at > 0 else None,
                    )
                )
    except (AttributeError, LookupError, OSError, TypeError, ValueError):
        return []  # Also when it took too long.
    return found
