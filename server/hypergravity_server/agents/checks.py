"""Asks the program of an agent whether one can work with it, and what it has to offer.

The makers change their programs every few days. So this is also the test whether they still have
what Hypergravity uses, and what is missing is said in plain words. It only looks: nobody is signed
in or out, and of an account nothing but the name of the plan is taken.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import json
import os
import re
import signal
import tempfile
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

from .. import words
from ..efforts import is_effort, ordered
from ..lifecycle import CommandRegistry
from .acp import NEEDS_SIGN_IN, option_values, options_map, start_acp
from .adapters import ADAPTERS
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

AGENT_NAMES = {spec.id: spec.name for spec in ADAPTERS.values()}

AgentState = Literal["checking", "ready", "missing", "signed_out", "too_old", "problem"]
AgentKind = Literal["builtin", "account", "acp", "api"]
EndpointProtocol = Literal["openai", "anthropic"]
_Version = tuple[int, ...]

# Older ones lack something that is used here. T3 Code goes through all releases of the first
# three, and these are the first ones that work there (its model-manifest.json, December 2026).
_OLDEST: dict[str, _Version] = {spec.id: spec.oldest for spec in ADAPTERS.values()}
# The ones Hypergravity was tried with. When something is missing in a newer one, the maker has
# taken it away. Otherwise it came later.
_TRIED: dict[str, _Version] = {spec.id: spec.tried for spec in ADAPTERS.values()}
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
_CLAUDE_ORDER = ("default", "opus", "sonnet", "haiku", "fable")
_CLAUDE_RANK = {name: index for index, name in enumerate(_CLAUDE_ORDER)}
_CLAUDE_MODELS = {
    "default": _ITS_DEFAULT,
    "opus": "Opus",
    "sonnet": "Sonnet",
    "haiku": "Haiku",
    "fable": "Fable",
}
_CLAUDE_MODELS_TIMEOUT = 10.0
_ANTIGRAVITY_LEVELS_TIMEOUT = 5.0
_CLAUDE_INIT_REQUEST = (
    json.dumps(
        {
            "type": "control_request",
            "request_id": "models",
            "request": {"subtype": "initialize"},
        },
        separators=(",", ":"),
    ).encode("utf-8")
    + b"\n"
)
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
    default_effort: str | None = None
    is_older: bool = False
    stands_for: str | None = None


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
    kind: AgentKind = "builtin"
    parent_id: str | None = None
    label: str | None = None
    protocol: EndpointProtocol | None = None
    base_url: str | None = None
    has_key: bool = False
    update_command: str | None = None
    supports_helpers: bool = False
    # Kept in memory only so account changes clear cached pacing without exposing account details.
    _account_fingerprint: str | None = PrivateAttr(default=None)


def _fingerprint(*parts: object) -> str | None:
    values = [str(p).strip() for p in parts if isinstance(p, (str, int)) and str(p).strip()]
    if not values:
        return None
    return hashlib.sha256("\0".join(values).encode("utf-8")).hexdigest()[:16]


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
    return words.no_longer_has(info.name, info.version or "on your Mac", part)


async def check(id: str, place: Place, env: dict[str, str]) -> AgentInfo:
    """What there is to say about one copy of a program. Its limits can come later."""
    spec = ADAPTERS[id]
    info = AgentInfo(
        id=id,
        name=AGENT_NAMES[id],
        found_in=place.app,
        update_command=spec.update_command,
        supports_helpers=spec.supports_helpers,
    )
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
        info.detail = words.answers_differently(info.name, info.version or "on your Mac")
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
    spec = ADAPTERS[id]
    info = AgentInfo(
        id=id,
        name=AGENT_NAMES[id],
        state="missing",
        install=INSTALL.get(id),
        update_command=spec.update_command,
        supports_helpers=spec.supports_helpers,
    )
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
        spec = ADAPTERS.get(info.id)
        if spec and spec.update_command:
            info.command = spec.update_command
        else:
            updates_itself = info.id != "codex" or _numbers(info) >= _CODEX_UPDATES_ITSELF
            info.command = typed(place, "update") if updates_itself else INSTALL["codex"].command
        info.detail = words.too_old(info.name, info.version or "", info.command)


def _signed_out(info: AgentInfo, place: Place) -> None:
    info.state = "signed_out"
    sign_in_args = SIGN_IN.get(info.id)
    info.command = typed(place, *sign_in_args) if sign_in_args else None
    if info.id not in WAYS:
        if info.command:
            info.detail = words.sign_in_yourself(info.name, info.command)
        else:
            info.detail = words.sign_in_with_program(info.name)
        return
    info.sign_in_on = list(WAYS[info.id].places)
    if place.app in _ONE_SIGN_IN:
        info.detail = words.not_signed_in_app(info.name, place.app)
    elif "phone" in info.sign_in_on and info.command:
        info.detail = words.not_signed_in(info.name, info.command)
    elif info.command:
        info.detail = words.not_signed_in_mac_only(info.name, info.command)
    else:
        info.detail = words.sign_in_with_program(info.name)


def _always_a_model(info: AgentInfo) -> None:
    """One that names none can still be worked with. It then picks one itself."""
    if not info.models:
        info.models = [AgentModel(id="default", name=_ITS_DEFAULT)]
        info.default_model = "default"
        info.notes.append(words.TELLS_NO_MODELS)


def _signal_group(pid: int, sig: signal.Signals) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


async def _end_claude_probe(process: asyncio.subprocess.Process, *, gently: bool) -> None:
    """Ends the probe process and everything it started."""
    try:
        if process.stdin is not None and not process.stdin.is_closing():
            with suppress(OSError):
                process.stdin.close()
        if gently and process.returncode is None:
            with suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), 0.3)
            if process.returncode is None:
                _signal_group(process.pid, signal.SIGTERM)
                with suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), 0.3)
        if process.returncode is None:
            _signal_group(process.pid, signal.SIGKILL)
            await process.wait()
        else:
            # Anything it started may still run.
            _signal_group(process.pid, signal.SIGTERM)
    except BaseException:
        _signal_group(process.pid, signal.SIGKILL)
        if process.returncode is None:
            wait = asyncio.ensure_future(process.wait())
            with suppress(BaseException):
                await asyncio.shield(wait)
        raise


def _finish_registered(task: asyncio.Task[None], pid: int) -> None:
    if not task.cancelled():
        with suppress(BaseException):
            task.result()
    CommandRegistry.shared().finished(pid)


def _parse_claude_models(raw_models: list[Any]) -> list[AgentModel]:
    entries: list[tuple[str, str, list[str], str | None, bool]] = []
    seen: set[str] = set()
    for raw in raw_models:
        if not isinstance(raw, dict):
            continue
        value = raw.get("value")
        if not isinstance(value, str) or not (model_id := value.strip()):
            continue
        if model_id in seen:
            continue
        seen.add(model_id)
        display = raw.get("displayName")
        name = display.strip() if isinstance(display, str) and display.strip() else model_id
        raw_levels = raw.get("supportedEffortLevels")
        levels = (
            ordered(level for level in raw_levels if isinstance(level, str) and is_effort(level))
            if isinstance(raw_levels, list)
            else []
        )
        resolved = raw.get("resolvedModel")
        resolved_id = resolved.strip() if isinstance(resolved, str) and resolved.strip() else None
        entries.append((model_id, name, levels, resolved_id, model_id.startswith("claude-")))

    if not entries:
        return []

    # Map resolvedModel to displayName for non-default entries, preferring short names over older ones.
    by_resolved: dict[str, str] = {}
    for model_id, name, _, resolved_id, is_older in entries:
        if model_id != "default" and not is_older and resolved_id:
            by_resolved.setdefault(resolved_id, name)
    for model_id, name, _, resolved_id, _ in entries:
        if model_id != "default" and resolved_id:
            by_resolved.setdefault(resolved_id, name)
        if model_id != "default":
            by_resolved.setdefault(model_id, name)

    models: list[AgentModel] = []
    for model_id, name, levels, resolved_id, is_older in entries:
        if model_id == "default":
            models.append(
                AgentModel(
                    id=model_id,
                    name=_ITS_DEFAULT,
                    efforts=levels,
                    stands_for=by_resolved.get(resolved_id) if resolved_id else None,
                )
            )
        else:
            models.append(
                AgentModel(
                    id=model_id,
                    name=name,
                    efforts=levels,
                    is_older=is_older,
                )
            )

    def sort_key(model: AgentModel) -> tuple[int, int]:
        if model.is_older:
            return (2, 0)
        if model.id in _CLAUDE_RANK:
            return (0, _CLAUDE_RANK[model.id])
        return (1, 0)

    return sorted(models, key=sort_key)


async def _claude_models(program: str, env: dict[str, str]) -> list[AgentModel]:
    """Asks Claude Code for its models via its control channel. Never keeps or logs anything else."""
    argv = [
        program,
        "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",
        "--setting-sources", "",
    ]
    with tempfile.TemporaryDirectory(prefix="hypergravity-claude-") as folder:
        process: asyncio.subprocess.Process | None = None
        register: asyncio.Task[None] | None = None
        raw_models: list[Any] | None = None
        got_reply = False
        try:
            async with asyncio.timeout(_CLAUDE_MODELS_TIMEOUT):
                process = await asyncio.create_subprocess_exec(
                    *argv,
                    cwd=folder,
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    limit=64 * 1024 * 1024,
                    start_new_session=True,
                )
                # So that the next helper can end it if this one crashes.
                register = asyncio.create_task(
                    asyncio.to_thread(CommandRegistry.shared().started, process.pid)
                )
                await asyncio.shield(register)
                assert process.stdin is not None and process.stdout is not None
                try:
                    process.stdin.write(_CLAUDE_INIT_REQUEST)
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    return []
                while line := await process.stdout.readline():
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict) or message.get("type") != "control_response":
                        continue
                    response = message.get("response")
                    if not isinstance(response, dict) or response.get("request_id") != "models":
                        continue
                    got_reply = True
                    if response.get("subtype") == "success":
                        inner = response.get("response")
                        if isinstance(inner, dict) and isinstance(inner.get("models"), list):
                            raw_models = inner["models"]
                    break
        except (TimeoutError, OSError, ValueError):
            return []
        finally:
            if process is not None:
                try:
                    await _end_claude_probe(process, gently=got_reply)
                finally:
                    if register is not None:
                        if register.done():
                            _finish_registered(register, process.pid)
                        else:
                            register.add_done_callback(
                                lambda done, pid=process.pid: _finish_registered(done, pid)
                            )
        return _parse_claude_models(raw_models or [])


def _claude_help_efforts(page: str) -> list[str]:
    """Reads the levels inside brackets behind `--effort <level>` in `claude --help`."""
    match = re.search(r"--effort\s+<[^>]+>(.*?)(?=\n\s*(?:--|-[a-zA-Z]\b)|\n\s*\n|\Z)", page, re.S)
    if not match:
        return []
    for bracketed in re.findall(r"[(\[]([^)\]]+)[)\]]", match.group(1)):
        body = re.sub(r"^\s*choices\s*:\s*", "", bracketed, flags=re.I)
        parts = [part.strip().strip("\"'") for part in re.split(r"[,|/]", body)]
        if len(parts) >= 2 and all(is_effort(part) for part in parts):
            return ordered(parts)
    return []


async def _check_claude(info: AgentInfo, place: Place, env: dict[str, str]) -> None:
    modes = [word for mode in CLAUDE_MODES for word in ("--permission-mode", mode)]
    code, page, problem = await run([place.program, *modes, "--help"], env)
    if code and "--permission-mode" in problem:
        raise _Lacks("--permission-mode")
    if not code and not _is_older(info, _TRIED["claude"]):
        # One that is not named there may still work, so this holds nobody up.
        named = set(re.findall(r"--[\w-]+", page))
        info.notes = [_no_longer_has(info, part) for part in CLAUDE_OPTIONS if part not in named]
    status_code, said, _ = await run([place.program, "auth", "status"], env)
    is_signed_in = status_code == 0
    try:
        status = json.loads(said)
        is_signed_in = bool(status.get("loggedIn", is_signed_in))
        info.plan = _CLAUDE_PLANS.get(str(status.get("subscriptionType")))
        info._account_fingerprint = _fingerprint(
            status.get("accountUuid"), status.get("orgId"), status.get("email"), info.plan
        )
    except (AttributeError, ValueError) as exc:
        # The number it ends with says the same. But without the question every answer is a no.
        if not is_signed_in:
            raise _Lacks("auth status") from exc
    if not is_signed_in:
        return _signed_out(info, place)
    models = await _claude_models(place.program, env)
    if not models:
        help_efforts = _claude_help_efforts(page) if not code else []
        models = [
            AgentModel(id=id, name=name, efforts=list(help_efforts))
            for id, name in _CLAUDE_MODELS.items()
        ]
    info.models = models
    info.default_model = "default" if any(m.id == "default" for m in models) else models[0].id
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
        info._account_fingerprint = _fingerprint(
            account.get("accountId"), account.get("id"), account.get("email"), info.plan
        )
        try:
            for model in (await ask("model/list", "data"))["data"]:
                if model.get("hidden"):
                    continue
                raw_efforts = model.get("supportedReasoningEfforts") or []
                levels = ordered(
                    level
                    for effort in raw_efforts
                    if isinstance(effort, dict)
                    and isinstance(level := effort.get("reasoningEffort"), str)
                    and is_effort(level)
                )
                raw_default = model.get("defaultReasoningEffort")
                default_effort = (
                    raw_default
                    if isinstance(raw_default, str) and raw_default in levels
                    else None
                )
                info.models.append(
                    AgentModel(
                        id=model["model"],
                        name=model["displayName"],
                        efforts=levels,
                        default_effort=default_effort,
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


def _acp_thought_levels(options: dict[str, dict[str, Any]]) -> tuple[list[str], str | None]:
    thought = options.get("thought_level")
    if not isinstance(thought, dict):
        return [], None
    try:
        levels = ordered(level for level in option_values(thought) if is_effort(level))
    except (AttributeError, LookupError, TypeError, ValueError):
        return [], None
    current = thought.get("currentValue")
    default = current if isinstance(current, str) and current in levels else None
    return levels, default


async def _check_acp(
    info: AgentInfo, place: Place, env: dict[str, str], argv: list[str]
) -> None:
    # Probe inside an empty temp directory so agents never touch the home folder.
    with tempfile.TemporaryDirectory(prefix="hypergravity-acp-") as folder:
        peer = await start_acp(argv, info.name, env, folder, nothing, nothing)
        try:
            protocol = peer.about.get("protocolVersion")
            if type(protocol) is not int:
                raise TypeError("protocolVersion")
            if protocol != 1:
                raise _Lacks("ACP version 1")
            # It tells its models only to a session. This one stays empty.
            opened = await peer.ask("session/new", {"cwd": folder, "mcpServers": []})
            if not isinstance(opened, dict):
                raise TypeError("session/new")
            if not opened.get("sessionId"):
                raise _Lacks("session/new")
            info.state = "ready"
            session_id = str(opened["sessionId"])
            try:
                raw_options = opened["configOptions"]
                if not isinstance(raw_options, list):
                    raise TypeError("configOptions")
                options = options_map(raw_options)
                model_option = options["model"]
                raw_models = option_values(model_option)
                if not raw_models:
                    raise ValueError("models")
                default_model = str(model_option.get("currentValue") or "default")
                info.default_model = default_model
            except (AttributeError, LookupError, TypeError, ValueError):
                info.models = []
            else:
                per_model: dict[str, tuple[list[str], str | None]] = {}
                if default_model in raw_models:
                    per_model[default_model] = _acp_thought_levels(options)
                others = [model_id for model_id in raw_models if model_id != default_model]
                if others:
                    try:
                        async with asyncio.timeout(_ANTIGRAVITY_LEVELS_TIMEOUT):
                            for model_id in others:
                                try:
                                    answer = await peer.ask(
                                        "session/set_config_option",
                                        {
                                            "sessionId": session_id,
                                            "configId": "model",
                                            "value": model_id,
                                        },
                                        limit=None,
                                    )
                                    if isinstance(answer, dict) and isinstance(
                                        answer.get("configOptions"), list
                                    ):
                                        next_options = options_map(answer["configOptions"])
                                        model_opt = next_options.get("model")
                                        if model_opt is None or str(
                                            model_opt.get("currentValue") or ""
                                        ) == model_id:
                                            per_model[model_id] = _acp_thought_levels(next_options)
                                except (RpcError, AttributeError, LookupError, TypeError, ValueError):
                                    continue
                    except (TimeoutError, AgentProblem):
                        pass
                info.models = [
                    AgentModel(
                        id=model_id,
                        name=name,
                        efforts=list(per_model.get(model_id, ([], None))[0]),
                        default_effort=per_model.get(model_id, ([], None))[1],
                    )
                    for model_id, name in raw_models.items()
                ]
            _always_a_model(info)
        except RpcError as exc:
            if exc.code == NEEDS_SIGN_IN:
                return _signed_out(info, place)
            if exc.code in _UNKNOWN:
                raise _Lacks("session/new") from exc
            raise
        finally:
            await peer.close()


def _acp_check(
    acp_args: tuple[str, ...],
) -> Callable[[AgentInfo, Place, dict[str, str]], Awaitable[None]]:
    async def run_check(info: AgentInfo, place: Place, env: dict[str, str]) -> None:
        await _check_acp(info, place, env, [place.program, *acp_args])

    return run_check


_CHECKS: dict[str, Callable[[AgentInfo, Place, dict[str, str]], Awaitable[None]]] = {
    "claude": _check_claude,
    "codex": _check_codex,
    **{
        spec.id: _acp_check(spec.acp_args)
        for spec in ADAPTERS.values()
        if spec.driver_kind == "acp"
    },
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
