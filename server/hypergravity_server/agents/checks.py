"""Asks the program of an agent whether one can work with it, and what it has to offer.

The makers change their programs every few days. So this is also the test whether they still have
what Hypergravity uses, and what is missing is said in plain words. It only looks: nobody is signed
in or out, and of an account nothing but the name of the plan is taken.
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext, suppress
import hashlib
import json
import os
import re
import signal
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

from .. import platform, words
from ..efforts import is_effort, ordered
from ..lifecycle import CommandRegistry
from .acp import NEEDS_SIGN_IN, option_descriptions, option_values, options_map, start_acp
from .adapters import ADAPTERS
from .codex import start_codex, usage_of
from .process import AgentProblem, RpcError, run
from ..starting import own_group, startable, system_reason
from .programs import ACCOUNT_ENV_VARS, MAKER_ENV_PREFIXES, Place, env_prefix, typed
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

AGENT_NAMES = {**{spec.id: spec.name for spec in ADAPTERS.values()}, "phone": "iPhone"}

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
CLAUDE_MODES = ("default", "plan", "auto", "bypassPermissions")
CLAUDE_OPTIONS = (
    "--allow-dangerously-skip-permissions",
    "--append-system-prompt",
    "--input-format",
    "--output-format",
    "--include-partial-messages",
    "--verbose",
    "--permission-mode",
    "--mcp-config",
    "--settings",
    "--setting-sources",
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
_VERSION_OPTIONAL_TIMEOUT = 3.0


def _question(id: str, **request: Any) -> bytes:
    """What Claude Code can be asked without giving it any work."""
    asked = {"type": "control_request", "request_id": id, "request": request}
    return json.dumps(asked, separators=(",", ":")).encode("utf-8") + b"\n"


_CLAUDE_INIT_REQUEST = _question("models", subtype="initialize")
# Without the last part it goes through all conversations of the last weeks first, to say what used
# the most. On a Mac with many of them that takes 10 seconds and more, instead of a third of one.
_CLAUDE_USAGE_REQUEST = _question("usage", subtype="get_usage", skip_behaviors=True)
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
    accepts_audio: bool = False
    fast_description: str | None = None
    # What its maker says it is good for, in the maker's own words.
    description: str | None = None


class AgentUsage(BaseModel):
    """How much of what the person's plan allows is used, as the agent itself says it."""

    name: str
    used: float
    resets_at: float | None = None

    @property
    def is_for_one_model(self) -> bool:
        """A week that counts for one model beside the week of the whole plan."""
        return self.name.startswith("seven day ")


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
    # Its sign-in asks questions of its own, so the app on the Mac shows them and passes the answers on.
    sign_in_asks: bool = False
    version: str | None = None
    can_check_update: bool = False
    # The app of the maker that it is a part of, such as "ChatGPT".
    found_in: str | None = None
    plan: str | None = None
    models: list[AgentModel] = Field(default_factory=list)
    default_model: str = "default"
    usage: list[AgentUsage] = Field(default_factory=list)
    # When these numbers were read, and whether newer ones come in a moment.
    usage_at: float | None = None
    reads_usage: bool = False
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
    return words.no_longer_has(info.name, info.version or "on your computer", part)


async def _run_in_dir(
    argv: list[str], env: dict[str, str], *, cwd: str, limit: float = 20
) -> tuple[int, str, str]:
    """Run a short probe command in `cwd` so unrecognized flags cannot touch the helper folder."""
    process = await asyncio.create_subprocess_exec(
        *startable(argv, env.get("PATH", "")),
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **own_group(),
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), limit)
    except BaseException:
        _signal_group(process.pid, platform.SIGKILL)
        await process.wait()
        raise
    return process.returncode or 0, *(text.decode("utf-8", "replace").strip() for text in (out, err))


# Windows shows the maker of a file as the owner of the certificate, with quotes around a name that has a comma.
_IS_ANTHROPIC = re.compile(r'(?:^|, )O="Anthropic, PBC"(?:,|$)')
_ASKS_WINDOWS = (
    "$found = Get-AuthenticodeSignature -LiteralPath $env:HYPERGRAVITY_LOOKS_AT; "
    "[string]$found.Status; $found.SignerCertificate.Subject"
)


async def _signed_for_windows(program: str, env: dict[str, str]) -> bool:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    # The folders of a newer PowerShell would keep this one from finding its own parts.
    asked = {key: value for key, value in env.items() if key.upper() != "PSMODULEPATH"}
    code, said, _ = await run(
        [rf"{root}\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _ASKS_WINDOWS],
        {**asked, "HYPERGRAVITY_LOOKS_AT": program}, limit=20,
    )  # fmt: skip
    status, _, subject = said.partition("\n")
    return code == 0 and status.strip() == "Valid" and _IS_ANTHROPIC.search(subject.strip()) is not None


async def _signed_by_anthropic(program: str, env: dict[str, str]) -> bool:
    """Check the downloaded Mac executable before asking it anything, even its version."""
    if platform.IS_WINDOWS:
        return await _signed_for_windows(program, env)
    requirement = (
        'anchor apple generic and identifier "com.anthropic.claude-code" '
        'and certificate leaf[subject.OU] = "Q6L2SF6YDW"'
    )
    code, _, _ = await run(
        ["/usr/bin/codesign", "--verify", "--strict", f"-R={requirement}", program], env, limit=8
    )
    return code == 0


async def check(
    id: str,
    place: Place,
    env: dict[str, str],
    *,
    parent_id: str | None = None,
    label: str | None = None,
    kind: AgentKind = "builtin",
    name: str | None = None,
    acp_args: tuple[str, ...] | None = None,
    account_env: Mapping[str, str] | None = None,
    version_optional: bool = False,
) -> AgentInfo:
    """What there is to say about one copy of a program. Its limits can come later."""
    spec_id = parent_id or id
    spec = ADAPTERS.get(spec_id)
    if account_env is not None or kind == "account":
        base_env = {
            key: value
            for key, value in env.items()
            if key not in ACCOUNT_ENV_VARS and not key.startswith(MAKER_ENV_PREFIXES)
        }
        run_env = {**base_env, **(account_env or {})}
    else:
        run_env = env
    is_acp = (
        kind == "acp"
        or acp_args is not None
        or (spec is not None and spec.driver_kind == "acp")
    )
    info = AgentInfo(
        id=id,
        name=name or (spec.name if spec is not None else id),
        found_in=place.app,
        kind=kind,
        parent_id=parent_id,
        label=label,
        update_command=spec.update_command if spec is not None else None,
        supports_helpers=spec.supports_helpers if spec is not None else False,
    )
    try:
        async with asyncio.timeout(45):
            if place.app == "Claude" and not await _signed_by_anthropic(place.program, run_env):
                info.state, info.detail = "problem", words.CLAUDE_UNVERIFIED
                return info
            with (
                tempfile.TemporaryDirectory(prefix="hypergravity-acp-")
                if is_acp or spec and spec.driver_kind in ("pi", "muse")
                else nullcontext(None)
            ) as probe_dir:
                version_limit = _VERSION_OPTIONAL_TIMEOUT if version_optional else 20
                try:
                    if probe_dir is not None:
                        code, said, problem = await _run_in_dir(
                            [place.program, "--version"],
                            run_env,
                            cwd=probe_dir,
                            limit=version_limit,
                        )
                    else:
                        code, said, problem = await run(
                            [place.program, "--version"], run_env, limit=version_limit
                        )
                except TimeoutError:
                    if not version_optional:
                        raise
                    code, said, problem = 1, "", ""
                if not (code and version_optional) and (
                    version := re.search(r"\d+\.\d+\.\d+(-[\w.]+)?", said)
                ):
                    info.version = version[0]
                elif code and not version_optional:
                    raise AgentProblem(words.does_not_start(info.name, _reason(problem or said)))
                if spec is not None and _is_older(info, _OLDEST[spec_id]):
                    _too_old(info, place)
                elif spec and spec.driver_kind in ("pi", "muse"):
                    from . import inventory

                    assert probe_dir
                    models, default = await inventory.models(place.program, run_env, probe_dir, spec.id == "muse")
                    if not models:
                        _signed_out(info, place, account_env)
                        if spec.id == "pi":
                            info.command = "pi"
                            info.detail = "Run pi and use /login to sign in."  # words: draft
                        return info
                    info.state = "ready"
                    info.models = [AgentModel(id=k, name=v) for k, v in models.items()]
                    info.default_model = default if default in models else next(iter(models))
                    info.notes.append(
                        "Pi has no permission controls. Tools and extensions stay off. Sign in with /login in pi."  # words: draft
                        if spec.id == "pi" else
                        "Muse Code can review steps in Auto. Sign in with muse login."  # words: draft
                    )
                elif kind == "acp" or acp_args is not None:
                    await _check_acp(
                        info,
                        place,
                        run_env,
                        [place.program, *(acp_args or ())],
                        account_env=account_env,
                        folder=probe_dir,
                    )
                elif spec is not None and spec.driver_kind == "acp":
                    await _check_acp(
                        info,
                        place,
                        run_env,
                        [place.program, *spec.acp_args],
                        account_env=account_env,
                        folder=probe_dir,
                    )
                else:
                    await _CHECKS[spec_id](info, place, run_env, account_env)
    except _Lacks as exc:
        if spec is not None and _is_older(info, _TRIED[spec_id]):
            _too_old(info, place)
        else:
            info.state, info.detail = "problem", _no_longer_has(info, str(exc))
    except TimeoutError:
        info.state, info.detail = "problem", words.does_not_answer(info.name)
    except OSError as exc:
        info.state, info.detail = "problem", words.does_not_start(info.name, system_reason(exc))
    except (AgentProblem, RpcError) as exc:
        info.state, info.detail = "problem", words.does_not_answer(info.name)
        if isinstance(exc, AgentProblem):
            info.detail = as_sentence(exc) or info.detail
        elif reason := in_short(str(exc)):
            info.detail = words.has_a_problem(info.name, reason)
    except (AttributeError, LookupError, TypeError, ValueError):
        info.state = "problem"
        info.detail = words.answers_differently(info.name, info.version or "on your computer")
    if info.state == "ready" and spec and spec.driver_kind == "acp" and spec.id != "fx":
        info.notes.append(words.ACP_SETTINGS)
    if info.state == "ready" and words.EXTERNAL_TAINT_BOUNDARY not in info.notes:
        info.notes.append(words.EXTERNAL_TAINT_BOUNDARY)
    return info


def missing(
    id: str,
    old_app: str | None,
    *,
    parent_id: str | None = None,
    label: str | None = None,
    kind: AgentKind = "builtin",
    name: str | None = None,
) -> AgentInfo:
    """There is no copy that could be started, at most an app that is too old to have one."""
    spec_id = parent_id or id
    spec = ADAPTERS.get(spec_id)
    info = AgentInfo(
        id=id,
        name=name or (spec.name if spec is not None else id),
        state="missing",
        install=INSTALL.get(spec_id),
        kind=kind,
        parent_id=parent_id,
        label=label,
        update_command=spec.update_command if spec is not None else None,
        supports_helpers=spec.supports_helpers if spec is not None else False,
    )
    info.detail = words.not_on_this_mac(info.name)
    if old_app and spec is not None:
        _too_old(info, Place("", old_app))
    return info


def _too_old(info: AgentInfo, place: Place) -> None:
    spec_id = info.parent_id or info.id
    info.state = "too_old"
    if place.app:
        info.found_in = place.app
        info.detail = words.too_old_app(place.app)
        install = INSTALL.get(spec_id)
        if place.app in APP_PAGES and install is not None:
            info.install = Install(page=APP_PAGES[place.app], command=install.command)
    else:
        spec = ADAPTERS.get(spec_id)
        if spec and spec.update_command:
            info.command = spec.update_command
        else:
            updates_itself = spec_id != "codex" or _numbers(info) >= _CODEX_UPDATES_ITSELF
            install = INSTALL.get(spec_id)
            info.command = (
                typed(place, "update")
                if updates_itself or install is None or not install.command
                else install.command
            )
        info.detail = words.too_old(info.name, info.version or "", info.command)


def _signed_out(
    info: AgentInfo, place: Place, env_vars: Mapping[str, str] | None = None
) -> None:
    spec_id = info.parent_id or info.id
    info.state = "signed_out"
    sign_in_args = SIGN_IN.get(spec_id)
    if sign_in_args:
        command = typed(place, *sign_in_args)
        prefix = env_prefix(env_vars) if env_vars else ""
        info.command = f"{prefix} {command}" if prefix else command
    else:
        info.command = None
    way = WAYS.get(spec_id)
    if way is None:
        if info.command:
            info.detail = words.sign_in_yourself(info.name, info.command)
            info.sign_in_asks = True
        else:
            info.detail = words.sign_in_with_program(info.name)
        return
    info.sign_in_on = list(way.places)
    # Signing in to the maker app only updates the default account, not an isolated folder.
    if place.app in _ONE_SIGN_IN and not env_vars:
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


def _signal_group(pid: int, sig: int) -> None:
    platform.signal_process_group(pid, sig, force=(sig == platform.SIGKILL))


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
            _signal_group(process.pid, platform.SIGKILL)
            await process.wait()
        else:
            # Anything it started may still run.
            _signal_group(process.pid, signal.SIGTERM)
    except BaseException:
        _signal_group(process.pid, platform.SIGKILL)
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


# Long enough for a sentence. A program that says more than that is not telling a person what to choose.
_MOST_DESCRIPTION = 300


def _description(said: Any) -> str | None:
    words = " ".join(said.split()) if isinstance(said, str) else ""
    return words[:_MOST_DESCRIPTION] or None


def _parse_claude_models(raw_models: list[Any]) -> list[AgentModel]:
    entries: list[tuple[str, str, list[str], str | None, bool]] = []
    said: dict[str, str | None] = {}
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
        said[model_id] = _description(raw.get("description"))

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
                    description=said[model_id],
                )
            )
        else:
            models.append(
                AgentModel(
                    id=model_id,
                    name=name,
                    efforts=levels,
                    is_older=is_older,
                    description=said[model_id],
                )
            )

    def sort_key(model: AgentModel) -> tuple[int, int]:
        if model.is_older:
            return (2, 0)
        if model.id in _CLAUDE_RANK:
            return (0, _CLAUDE_RANK[model.id])
        return (1, 0)

    return sorted(models, key=sort_key)


async def _ask_claude(program: str, env: dict[str, str], question: bytes) -> dict[str, Any]:
    """One question to Claude Code over its control channel, without a message and so without a turn.
    What it answers also names the person's account. So whoever asks takes the part it needs, and
    nothing of it is logged. Empty when it does not answer."""
    argv = [
        program,
        "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",
        "--setting-sources", "",
    ]
    id = json.loads(question)["request_id"]
    said: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="hypergravity-claude-") as folder:
        process: asyncio.subprocess.Process | None = None
        register: asyncio.Task[None] | None = None
        got_reply = False
        try:
            async with asyncio.timeout(_CLAUDE_MODELS_TIMEOUT):
                process = await asyncio.create_subprocess_exec(
                    *startable(argv, env.get("PATH", "")),
                    cwd=folder,
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    limit=64 * 1024 * 1024,
                    **own_group(),
                )
                # So that the next helper can end it if this one crashes.
                register = asyncio.create_task(
                    asyncio.to_thread(CommandRegistry.shared().started, process.pid)
                )
                await asyncio.shield(register)
                assert process.stdin is not None and process.stdout is not None
                try:
                    process.stdin.write(question)
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    return {}
                while line := await process.stdout.readline():
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict) or message.get("type") != "control_response":
                        continue
                    response = message.get("response")
                    if not isinstance(response, dict) or response.get("request_id") != id:
                        continue
                    got_reply = True
                    if response.get("subtype") == "success":
                        inner = response.get("response")
                        if isinstance(inner, dict):
                            said = inner
                    break
        except (TimeoutError, OSError, ValueError):
            return {}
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
    return said


async def _claude_models(program: str, env: dict[str, str]) -> list[AgentModel]:
    models = (await _ask_claude(program, env, _CLAUDE_INIT_REQUEST)).get("models")
    return _parse_claude_models(models if isinstance(models, list) else [])


def _claude_window(name: str, window: Any) -> list[AgentUsage]:
    used = window.get("utilization") if isinstance(window, dict) else None
    if isinstance(used, bool) or not isinstance(used, (int, float)):
        return []
    try:
        resets_at = datetime.fromisoformat(window["resets_at"]).timestamp()
    except (LookupError, TypeError, ValueError):
        resets_at = None
    return [AgentUsage(name=name, used=used / 100, resets_at=resets_at)]


async def claude_limits(info: AgentInfo, place: Place, env: dict[str, str]) -> list[AgentUsage]:
    """Claude Code asks Anthropic for them. Empty when it does not tell, as older versions do."""
    limits = (await _ask_claude(place.program, env, _CLAUDE_USAGE_REQUEST)).get("rate_limits")
    if not isinstance(limits, dict):
        return []
    found = _claude_window("5 hours", limits.get("five_hour"))
    found += _claude_window("Week", limits.get("seven_day"))
    # What counts for one model only. Its name comes along.
    models = limits.get("model_scoped")
    for window in models if isinstance(models, list) else []:
        name = window.get("display_name") if isinstance(window, dict) else None
        if isinstance(name, str) and name.strip():
            found += _claude_window(f"seven day {name.strip().lower()}", window)
    return found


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


async def _check_claude(
    info: AgentInfo,
    place: Place,
    env: dict[str, str],
    account_env: Mapping[str, str] | None = None,
) -> None:
    # Older versions without Auto can use the helper's review.
    modes = [word for mode in ("default", "plan") for word in ("--permission-mode", mode)]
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
        return _signed_out(info, place, account_env)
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


async def _check_codex(
    info: AgentInfo,
    place: Place,
    env: dict[str, str],
    account_env: Mapping[str, str] | None = None,
) -> None:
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
            return _signed_out(info, place, account_env)
        info.state = "ready"
        info.plan = _CODEX_PLANS.get(str(account.get("planType")))
        info._account_fingerprint = _fingerprint(
            account.get("accountId"), account.get("id"), account.get("email"), info.plan
        )
        try:
            followed_by: dict[str, Any] = {}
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
                        fast_description=next((
                            item["description"].strip() for item in model.get("serviceTiers") or []
                            if isinstance(item, dict) and item.get("id") == "priority"
                            and isinstance(item.get("description"), str) and item["description"].strip()
                        ), None),
                        name=model["displayName"],
                        efforts=levels,
                        default_effort=default_effort,
                        description=_description(model.get("description")),
                    )
                )
                followed_by[model["model"]] = model.get("upgrade")
                if model.get("isDefault"):
                    info.default_model = model["model"]
            for known in info.models:
                # Only when the newer one can be chosen too.
                successor = followed_by.get(known.id)
                known.is_older = (
                    known.id not in (info.default_model, successor)
                    and any(other.id == successor for other in info.models)
                )
        except (_Lacks, AttributeError, LookupError, TypeError, ValueError):
            info.models = []
        _always_a_model(info)
        try:
            info.usage = _codex_usage(await ask("account/rateLimits/read", "rateLimits"))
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
    info: AgentInfo,
    place: Place,
    env: dict[str, str],
    argv: list[str],
    *,
    account_env: Mapping[str, str] | None = None,
    folder: str | None = None,
) -> None:
    # Probe inside an empty temp directory so agents never touch the home folder.
    with (
        nullcontext(folder)
        if folder is not None
        else tempfile.TemporaryDirectory(prefix="hypergravity-acp-")
    ) as probe_dir:
        peer = await start_acp(argv, info.name, env, probe_dir, nothing, nothing)
        try:
            protocol = peer.about.get("protocolVersion")
            if type(protocol) is not int:
                raise TypeError("protocolVersion")
            if protocol != 1:
                raise _Lacks("ACP version 1")
            # It tells its models only to a session. This one stays empty.
            opened = await peer.ask("session/new", {"cwd": probe_dir, "mcpServers": []})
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
                said = option_descriptions(model_option)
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
                        description=_description(said.get(model_id)),
                    )
                    for model_id, name in raw_models.items()
                ]
            _always_a_model(info)
        except RpcError as exc:
            if exc.code == NEEDS_SIGN_IN:
                return _signed_out(info, place, account_env)
            if exc.code in _UNKNOWN:
                raise _Lacks("session/new") from exc
            raise
        finally:
            await peer.close()


_CheckFn = Callable[
    [AgentInfo, Place, dict[str, str], Mapping[str, str] | None], Awaitable[None]
]


def _acp_check(acp_args: tuple[str, ...]) -> _CheckFn:
    async def run_check(
        info: AgentInfo,
        place: Place,
        env: dict[str, str],
        account_env: Mapping[str, str] | None = None,
    ) -> None:
        await _check_acp(info, place, env, [place.program, *acp_args], account_env=account_env)

    return run_check


_CHECKS: dict[str, _CheckFn] = {
    "claude": _check_claude,
    "codex": _check_codex,
    **{
        spec.id: _acp_check(spec.acp_args)
        for spec in ADAPTERS.values()
        if spec.driver_kind == "acp"
    },
}


def _codex_usage(answer: dict[str, Any]) -> list[AgentUsage]:
    return [AgentUsage(**usage) for usage in usage_of(answer["rateLimits"] or {})]


async def codex_limits(info: AgentInfo, place: Place, env: dict[str, str]) -> list[AgentUsage]:
    """Codex asks OpenAI for them. Empty when it does not tell."""
    try:
        async with asyncio.timeout(20):
            peer = await start_codex(place.program, env, str(Path.home()), nothing, nothing)
            try:
                return _codex_usage(await peer.ask("account/rateLimits/read", {}, limit=15))
            finally:
                await peer.close()
    except (AgentProblem, AttributeError, LookupError, OSError, RpcError, TypeError, ValueError):
        return []  # Also when it took too long.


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
                # Before its first use there is no end yet, and it says the year 1970 or nothing.
                ends = bucket.get("reset_time")
                resets_at = datetime.fromisoformat(ends).timestamp() if ends else 0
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
