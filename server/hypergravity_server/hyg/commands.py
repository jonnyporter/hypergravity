"""What each command does. A command gives back the number the program ends with."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, NoReturn

import httpx

from .. import words as texts
from ..plan_limits import reading
from .. import i18n, model_wire, platform
from ..platform.names import here
from . import words as hyg_words
from .confirm import NotConfirmed, Review
from .follow import DONE, FAILED, Follower, mark_of, proof_of
from .mac import APP_ID, HygProblem, Mac, NeedsYes, open_app
from .screen import Keyboard, Screen
from .words import (
    MODES,
    count,
    folder_of,
    gigabytes,
    moment,
    number_of_gigabytes,
    one_line,
    plain,
    sentence,
    short_path,
    uses_24_hour_clock,
    when,
)

AGENTS = {
    "claude": "claude",
    "claude-code": "claude",
    "codex": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "opencode": "opencode",
    "pi": "pi",
    "muse": "muse",
    "fx": "fx",
    "kiro": "kiro",
    "copilot": "copilot",
    "grok": "grok",
    "mac": "local",
    "local": "local",
}
GO_ON = "Continue with the remaining work."


def resolve_agent_id(raw: str | None) -> str | None:
    """Resolves an agent alias or catalog ID, returning None when omitted."""
    if not raw:
        return None
    wanted = raw.strip().lower()
    if mapped := AGENTS.get(wanted):
        return mapped
    from ..models import is_valid_agent_id

    if is_valid_agent_id(wanted):
        return wanted
    # words: draft
    raise HygProblem(i18n.t("hyg.commands.resolve_agent_id", "Invalid agent ID “{value1}”.", value1=plain(raw, strict=True)))


def agent_choice(raw: str) -> str:
    """Validates `-a/--agent` values against aliases and catalog ID syntax."""
    wanted = raw.strip().lower()
    if mapped := AGENTS.get(wanted):
        return mapped
    from ..models import is_valid_agent_id

    if is_valid_agent_id(wanted):
        return wanted
    raise argparse.ArgumentTypeError(f"invalid agent ID {plain(raw, strict=True)!r}")


def _agent_title(agent: dict[str, Any]) -> str:
    label = agent.get("label")
    return f"{agent['name']}, {label}" if label else str(agent["name"])
_MOST_PIPED = 400_000
_CONTEXT_RE = re.compile(
    r"^(?:(?P<whole>[1-9]\d{0,2}(?:,\d{3})+|\d+)|(?P<num>\d+(?:\.\d+)?)(?P<unit>[kKmM]))$",
    re.ASCII,
)
_CONTEXT_UNITS = {"k": 1024, "m": 1_048_576}


def parse_context(text: str) -> int:
    """A conversation length as people write it, in tokens. 0 is automatic."""
    raw = text.strip()
    if raw.lower() == "auto":
        return 0
    match = _CONTEXT_RE.fullmatch(raw) if len(raw) <= 32 else None
    if match is None:
        _bad_context(text)
    if (whole := match.group("whole")) is not None:
        value = int(whole.replace(",", ""))
        # Bare numbers below 4,096 keep their older meaning of thousands (64 is 64K).
        tokens = value * 1024 if "," not in whole and value < 4096 else value
        if 0 < tokens < 1024:
            _bad_context(text)
        return tokens
    tokens = round(Decimal(match.group("num")) * _CONTEXT_UNITS[match.group("unit").lower()])
    if tokens < 1024:
        _bad_context(text)
    return tokens


def _bad_context(text: str) -> NoReturn:
    shown = one_line(text, 40)
    what = f" “{shown}”" if shown else ""
    # words: draft
    raise HygProblem(i18n.t("hyg.commands._bad_context", "Invalid conversation length{what}. Use a length such as 64K or 1M, or auto.", what=what))


def _context_label(tokens: int) -> str:
    if tokens % 1_048_576 == 0:
        return f"{tokens // 1_048_576:,}M"
    if tokens % 1024 == 0:
        return f"{tokens // 1024:,}K"
    return i18n.number(tokens)


class Desk:
    """What every command has at hand."""

    def __init__(self, mac: Mac, screen: Screen, keyboard: Keyboard | None, args: argparse.Namespace) -> None:
        self.mac, self.screen, self.keyboard, self.args = mac, screen, keyboard, args
        if isinstance(mac, Mac):
            mac.review = Review(screen, keyboard, getattr(args, "yes", False))

    @property
    def folder(self) -> Path:
        folder = Path(getattr(self.args, "folder", None) or Path.cwd()).expanduser().resolve()
        if not folder.is_dir():
            shown = str(folder)
            raise HygProblem(i18n.t("hyg.commands.folder", "Folder not found: {shown}{value2}", shown=shown, value2='' if shown.endswith('.') else '.'))
        return folder

    async def sessions(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        """The newest first."""
        params = {"include_archived": "true"} if include_archived else None
        found = (await self.mac.get("/api/sessions", params=params))["sessions"]
        return sorted(found, key=lambda s: s["updated_at"], reverse=True)

    async def session(self) -> dict[str, Any]:
        """The one that was named, or the last one of this folder."""
        named = " ".join(getattr(self.args, "session", None) or []).strip()
        sessions = await self.sessions()
        if named:
            return find_session(sessions, named)
        here = in_folder(sessions, self.folder)
        if not here:
            raise HygProblem(i18n.t("hyg.commands.session", "No sessions in this folder yet. List all with hyg ls."))
        return here[0]

    async def ask_line(self, words: str, usual: str) -> str:
        """A line from the person, or what is usual where nobody can be asked."""
        if self.keyboard is None:
            return usual
        self.screen.say(f"{self.screen.bold(words)} {self.screen.dim(i18n.t("hyg.commands.ask_line", "Press Return for: {usual}", usual=usual))}")
        return await self.keyboard.line(or_empty=True) or usual

    async def review(self, question: str) -> bool:
        """Keep the question with the next write so the facts arrive before the key."""
        if isinstance(self.mac, Mac) and self.mac.review:
            self.mac.review.question = question
            return True
        return await self.confirm(question)

    async def confirm(self, words: str) -> bool:
        if reviews(self):
            if getattr(self.args, "yes", False):
                return True
            if self.keyboard is None:
                raise NotConfirmed(hyg_words.SURE_TERMINAL)
            self.screen.say(f"{words} [y/N]", "asked")
            try:
                return await self.keyboard.key("yn\r\n") == "y"
            except EOFError:
                return False
        if self.keyboard is None:
            raise HygProblem(i18n.t("hyg.commands.confirm", "Needs confirmation in a terminal."))
        screen = self.screen
        screen.say(f"{screen.bold(words)}  {screen.accent('y')} {screen.dim(i18n.t("hyg.commands.confirm.1", "yes"))}  {screen.accent('n')} {screen.dim(i18n.t("hyg.commands.confirm.2", "no"))}")
        return await self.keyboard.key("yn") == "y"


def reviews(desk: Desk) -> bool:
    """The HTTP client can ask with the actual request and the helper's facts."""
    return isinstance(desk.mac, Mac) and desk.mac.review is not None


def short_id(session: dict[str, Any]) -> str:
    return str(session["id"])[:4]


def in_own_copy(session: dict[str, Any]) -> bool:
    """Once everything in it is in main, the copy can be gone."""
    return session.get("copy_of") not in (None, session["workspace_path"])


def place_of(session: dict[str, Any]) -> str:
    return folder_of(session) + (", in its own copy" if in_own_copy(session) else "")


def in_folder(sessions: list[dict[str, Any]], folder: Path) -> list[dict[str, Any]]:
    """Those that work in this folder or in one around it, the nearest first, then the newest."""
    def distance(session: dict[str, Any]) -> int | None:
        places = [Path(p) for p in (session["workspace_path"], session.get("copy_of")) if p]
        found = [len(folder.parts) - len(p.parts) for p in places if folder.is_relative_to(p)]
        return min(found, default=None)

    near = [(d, s) for s in sessions if (d := distance(s)) is not None]
    closest = min((d for d, _ in near), default=0)
    return [s for d, s in near if d == closest]


def _one_match(found: list[dict[str, Any]], named: str) -> dict[str, Any]:
    if not found:
        raise HygProblem(i18n.t("hyg.commands._one_match", "No session matches “{named}”. List all with hyg ls.", named=named), code="no_session")
    if len(found) > 1:
        names = "\n".join(f"  {short_id(s)}  {one_line(s['title'], 60)}" for s in found[:8])
        raise HygProblem(i18n.t("hyg.commands._one_match.1", "{value1} match. Specify one by its ID:\n{names}", value1=count(len(found), 'session'), names=names))
    return found[0]


def find_session(sessions: list[dict[str, Any]], named: str) -> dict[str, Any]:
    wanted = named.lower()
    found = [s for s in sessions if s["id"].startswith(wanted)] if len(wanted) >= 3 else []
    found = found or [s for s in sessions if s["title"].lower() == wanted]
    found = found or [s for s in sessions if wanted in s["title"].lower()]
    return _one_match(found, named)


def _find_across(
    active: list[dict[str, Any]], archived: list[dict[str, Any]], named: str
) -> dict[str, Any]:
    """Ranks ID prefix, exact title, then substring across both sets, preferring active within a rank."""
    wanted = named.lower()
    matchers: list[Callable[[dict[str, Any]], bool]] = []
    if len(wanted) >= 3:
        matchers.append(lambda s: s["id"].startswith(wanted))
    matchers.append(lambda s: s["title"].lower() == wanted)
    matchers.append(lambda s: wanted in s["title"].lower())
    for matches in matchers:
        if found := [s for s in active if matches(s)]:
            return _one_match(found, named)
        if found := [s for s in archived if matches(s)]:
            return _one_match(found, named)
    raise HygProblem(i18n.t("hyg.commands._find_across", "No session matches “{named}”. List all with hyg ls.", named=named), code="no_session")


def find_model(models: list[dict[str, Any]], named: str, key: str = "name") -> dict[str, Any] | None:
    wanted = named.lower()
    exact = [m for m in models if wanted in (m["id"].lower(), str(m.get(key, "")).lower())]
    found = exact or [m for m in models if wanted in m["id"].lower() or wanted in str(m.get(key, "")).lower()]
    if len(found) > 1:
        names = ", ".join(str(m.get(key) or m["id"]) for m in found[:6])
        raise HygProblem(i18n.t("hyg.commands.find_model", "“{named}” matches multiple models: {names}.", named=named, names=names))
    return found[0] if found else None


# For which downloads a word changes something.
_CHANGES = {
    "pause": ("waiting", "running", "offline", "checking"),
    "resume": ("paused", "failed"),
    "cancel": ("waiting", "running", "offline", "checking", "paused", "failed"),
}


def find_download(rows: list[dict[str, Any]], do: str, named: str) -> dict[str, Any] | None:
    """The one that was named, or the only one for which it changes something."""
    if named:
        return find_model([r for r in rows if r["state"] != "done"], named, "display_name")
    rows = [r for r in rows if r["state"] in _CHANGES[do]]
    if len(rows) > 1:
        names = [row["display_name"] for row in rows]
        raise HygProblem(i18n.t("hyg.commands.find_download", "Multiple downloads: {value1}. Specify a model: hyg downloads {do} {value3}", value1=', '.join(names), do=do, value3=names[0]))
    return rows[0] if rows else None


# ---------------------------------------------------------------- who does the work


async def all_agents(mac: Mac, *, with_limits: bool = False) -> list[dict[str, Any]]:
    """Once it is known which of them can work here, and with `with_limits` what is left now."""
    agents: list[dict[str, Any]] = []
    path = "/api/agents?in_view=true" if with_limits else "/api/agents"
    for _ in range(60):
        agents = (await mac.get(path))["agents"]
        if not any(a["state"] == "checking" or with_limits and a.get("reads_usage") for a in agents):
            break
        await asyncio.sleep(0.25)
    return agents


def why_not(agent: dict[str, Any]) -> str:
    """What is in the way, for somebody in a terminal. In the apps a button helps with some of it."""
    if agent["state"] == "signed_out" and agent.get("sign_in_on"):
        return i18n.t("hyg.commands.why_not", "{value1} isn’t signed in. Run hyg agents sign-in {value2}.", value1=agent['name'], value2=agent['id'])
    install = agent.get("install")
    if agent["state"] == "missing" and install:
        return i18n.t("hyg.commands.why_not.1", "{value1} Install: {value2}", value1=agent['detail'], value2=install['command'])
    if install:
        return i18n.t("hyg.commands.why_not.2", "{value1} Download: {value2}", value1=agent['detail'], value2=install['page'])
    return agent.get("detail") or i18n.t("hyg.commands.why_not.3", "{value1} isn’t responding.", value1=agent['name'])


_READY_AGENT_ORDER = ("claude", "codex", "antigravity")
_OLD_HELPER = "Update Hypergravity on your computer to use this command."
_THIS_MAC_ONLY = "This can only be done on your computer."
_SETTINGS_TIMEOUT = 5.0
_UNRUNNABLE_MODEL_STATES = frozenset(
    {"downloading", "incomplete", "drive_missing", "no_access", "unsupported"}
)


def _is_eligible_model(model: dict[str, Any]) -> bool:
    model_id = model.get("id")
    if not isinstance(model_id, str) or not model_id or model_id.startswith("download:"):
        return False
    state = model.get("state")
    if state == "loaded" or (state is None and model.get("loaded")):
        return True
    if state == "ready" or state is None:
        return model.get("fit") != "no" and model.get("fits_in_memory") is not False
    return False


def _is_loaded_model(model: dict[str, Any]) -> bool:
    return _is_eligible_model(model) and (
        model.get("state") == "loaded" or bool(model.get("loaded"))
    )


def _is_ready_fitting_model(model: dict[str, Any]) -> bool:
    return _is_eligible_model(model) and not _is_loaded_model(model)


def _is_selectable_local_model(model: dict[str, Any], *, allow_too_large: bool) -> bool:
    """Whether `-m` may resolve to this local model entry."""
    model_id = model.get("id")
    if not isinstance(model_id, str) or not model_id or model_id.startswith("download:"):
        return False
    state = model.get("state")
    if state in _UNRUNNABLE_MODEL_STATES:
        return False
    if state == "too_large":
        return allow_too_large
    if state in ("loaded", "loading"):
        return True
    if state == "ready" or state is None:
        return allow_too_large or bool(model.get("loaded")) or (
            model.get("fit") != "no" and model.get("fits_in_memory") is not False
        )
    return False


def _pick_ready_model(models: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefers models that fit comfortably, can call tools, and are largest."""
    if not models:
        return None
    yes = [m for m in models if m.get("fit") != "tight"]
    pool = yes or models
    able = [m for m in pool if m.get("uses_tools", True)] or pool
    return max(able, key=lambda m: m.get("size_bytes") or 0)


def _first_ready_agent(agents: list[dict[str, Any]]) -> dict[str, Any] | None:
    ready = [a for a in agents if a.get("state") == "ready"]
    for agent_id in _READY_AGENT_ORDER:
        if found := next((a for a in ready if a.get("id") == agent_id), None):
            return found
    return ready[0] if ready else None


async def _agents_or_empty(mac: Mac) -> list[dict[str, Any]]:
    """Treats a missing `/api/agents` route on an older helper as no agents."""
    try:
        return await all_agents(mac)
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            return []
        raise


async def _default_model_id(mac: Mac) -> str | None:
    try:
        default_id = (await mac.get("/api/settings", limit=_SETTINGS_TIMEOUT)).get("default_model")
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER, _THIS_MAC_ONLY):
            return None
        raise
    return default_id if isinstance(default_id, str) and default_id else None


async def _pick_ready_local_model(
    mac: Mac, ready: list[dict[str, Any]], sessions: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not ready:
        return None
    ready_ids = {m["id"] for m in ready}
    default_id = await _default_model_id(mac)
    if default_id in ready_ids:
        return next(m for m in ready if m["id"] == default_id)
    used = next(
        (
            s["model_id"]
            for s in sessions
            if s["agent_id"] == "local" and s.get("model_id") in ready_ids
        ),
        None,
    )
    if used:
        return next(m for m in ready if m["id"] == used)
    return _pick_ready_model(ready)


async def choose_worker(
    mac: Mac, agent: str | None, model: str | None, sessions: list[dict[str, Any]]
) -> tuple[str, str | None]:
    """An agent and one of its models. Without a choice, follows the unified default order."""
    if agent is None and model is None:
        last = sessions[0] if sessions else None
        agents: list[dict[str, Any]] | None = None
        if last and last["agent_id"] != "local":
            agents = await _agents_or_empty(mac)
            known = next((a for a in agents if a["id"] == last["agent_id"]), None)
            if known and known["state"] == "ready":
                return last["agent_id"], last["model_id"]

        models = (await mac.get("/api/models"))["models"]
        eligible = [m for m in models if _is_eligible_model(m)]
        eligible_ids = {m["id"] for m in eligible}
        if last and last["agent_id"] == "local" and last.get("model_id") in eligible_ids:
            return "local", last["model_id"]

        if loaded := next((m for m in eligible if _is_loaded_model(m)), None):
            return "local", loaded["id"]

        if agents is None:
            agents = await _agents_or_empty(mac)
        if ready_agent := _first_ready_agent(agents):
            return ready_agent["id"], None

        ready = [m for m in eligible if _is_ready_fitting_model(m)]
        if chosen := await _pick_ready_local_model(mac, ready, sessions):
            return "local", chosen["id"]

        raise HygProblem(hyg_words.FIRST_START_NO_WORKER)

    if agent in (None, "local"):
        models = (await mac.get("/api/models"))["models"]
        if model is None:
            eligible = [m for m in models if _is_eligible_model(m)]
            if loaded := next((m for m in eligible if _is_loaded_model(m)), None):
                return "local", loaded["id"]
            ready = [m for m in eligible if _is_ready_fitting_model(m)]
            # Explicit `-a mac` ignores session history and matches `_default_local_model` (allowing tight fallback).
            if chosen := await _pick_ready_local_model(mac, ready, []):
                return "local", chosen["id"]
            # words: draft
            raise HygProblem(
                i18n.t("hyg.commands.choose_worker", "No model on this computer is ready. List models with hyg models, or download one with hyg get.")
            )
        selectable = [
            m for m in models if _is_selectable_local_model(m, allow_too_large=agent == "local")
        ]
        if found := find_model(selectable, model, "display_name"):
            return "local", found["id"]
        if agent == "local":
            raise HygProblem(i18n.t("hyg.commands.choose_worker.1", "No model on this computer matches “{model}”. List models with hyg models.", model=model))

    agents = await all_agents(mac)
    if agent is None:
        assert model is not None
        hits = [(a, m) for a in agents if a["state"] == "ready" and (m := find_model(a["models"], model))]
        if not hits:
            raise HygProblem(i18n.t("hyg.commands.choose_worker.2", "No model matches “{model}”. List models with hyg models.", model=model))
        if len(hits) > 1:
            names = " or ".join(f"-a {a['id']}" for a, _ in hits)
            raise HygProblem(i18n.t("hyg.commands.choose_worker.3", "Multiple agents offer “{model}”. Choose one: {names}", model=model, names=names))
        return hits[0][0]["id"], hits[0][1]["id"]

    known = next((a for a in agents if a["id"] == agent), None)
    if known is None or known["state"] != "ready":
        raise HygProblem(why_not(known) if known else i18n.t("hyg.commands.choose_worker.4", "{agent} isn’t available here.", agent=agent))
    if model is None:
        return agent, None
    found = find_model(known["models"], model)
    # An agent may know more names than it lists.
    return agent, found["id"] if found else model


async def _session_models(mac: Mac, model_id: str | None) -> list[dict[str, Any]]:
    if model_id and model_wire.borrowed(model_id):
        for place in (await mac.get("/api/places")).get("places", []):
            for entry in place.get("models", []):
                model = entry.get("borrowed")
                if model and model.get("id") == model_id:
                    name = one_line(f"{model['display_name']}, {place['name']}", 120)
                    return [{**model, "display_name": name}]
        return []
    return (await mac.get("/api/models"))["models"]


async def worker_name(mac: Mac, session: dict[str, Any]) -> str:
    if session["agent_id"] == "local":
        models = await _session_models(mac, session["model_id"])
        if not models and model_wire.borrowed(session["model_id"]):
            return i18n.t("hyg.commands.otherComputer", "Other computer")  # words: draft
        return next((m["display_name"] for m in models if m["id"] == session["model_id"]), session["model_id"])
    for agent in (await mac.get("/api/agents"))["agents"]:
        if agent["id"] == session["agent_id"]:
            title = _agent_title(agent)
            model = next((m["name"] for m in agent["models"] if m["id"] == session["model_id"]), session["model_id"])
            if session.get("fast"):
                title += " · Fast"
            return title if model in ("", "default") else f"{title}, {model}"
    return str(session["agent_id"])


# -------------------------------------------------------------------------- work


def piped_in() -> str:
    """What comes through a pipe or from a file. Nothing where a person or nobody types."""
    if sys.stdin is None or sys.stdin.closed or sys.stdin.isatty():
        return ""
    import stat

    kind = os.fstat(sys.stdin.fileno()).st_mode
    if not (stat.S_ISFIFO(kind) or stat.S_ISREG(kind)):
        return ""
    text = sys.stdin.buffer.read(_MOST_PIPED + 1).decode("utf-8", "replace")
    if platform.IS_WINDOWS:
        # PowerShell ends its lines in its own way, and can begin with a mark.
        text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if len(text) > _MOST_PIPED:
        raise HygProblem(i18n.t("hyg.commands.piped_in", "Piped input is too large. Name the file instead so the agent can read what it needs."))
    return text.strip("\n")


def with_piped(words: str, piped: str) -> str:
    if not piped.strip():
        return words
    fence = "```"
    while fence in piped:
        fence += "`"
    return f"{words}\n\n{fence}\n{piped}\n{fence}".strip()


async def _default_local_model(mac: Mac, models: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Matches `choose_worker` for explicit `-a mac` when no local model is loaded."""
    eligible = [m for m in models if _is_eligible_model(m)]
    ready = [m for m in eligible if _is_ready_fitting_model(m)]
    return await _pick_ready_local_model(mac, ready, [])


async def check_effort(mac: Mac, agent_id: str, model_id: str | None, effort: str) -> None:
    """Refuses a level that the chosen model does not have."""
    shown = plain(effort, strict=True)
    if agent_id == "local":
        models = await _session_models(mac, model_id)
        if model_id:
            chosen = next((m for m in models if m["id"] == model_id), None)
        else:
            chosen = next((m for m in models if m.get("loaded")), None)
            if chosen is None:
                chosen = await _default_local_model(mac, models)
        if chosen is not None:
            available = list(chosen.get("efforts") or [])
            # A thinking model with an empty list has not had its levels populated yet.
            if available or (chosen.get("engine") != "lmstudio" and not chosen.get("thinks")):
                _require_effort(
                    str(chosen.get("display_name") or chosen["id"]), available, effort, shown
                )
                return
    else:
        agents = await all_agents(mac)
        agent = next((a for a in agents if a["id"] == agent_id), None)
        if agent and agent["state"] == "ready" and texts.TELLS_NO_MODELS not in (agent.get("notes") or []):
            models = agent.get("models") or []
            wanted = model_id or agent.get("default_model") or "default"
            chosen = next((m for m in models if m["id"] == wanted), None)
            if chosen is None and wanted == "default":
                chosen = next((m for m in models if m["id"] == agent.get("default_model")), None)
            if chosen is not None:
                label = (
                    chosen.get("stands_for") or agent["name"]
                    if chosen["id"] == "default"
                    else chosen.get("name") or chosen["id"]
                )
                _require_effort(str(label), list(chosen.get("efforts") or []), effort, shown)
                return
    from ..efforts import is_effort

    if not is_effort(effort):
        # words: draft
        raise HygProblem(i18n.t("hyg.commands.check_effort", "Invalid effort “{shown}”.", shown=shown))


def _require_effort(model_name: str, available: list[str], effort: str, shown: str) -> None:
    if effort in available:
        return
    if not available:
        # words: draft
        raise HygProblem(i18n.t("hyg.commands._require_effort.1", "{model_name} doesn’t support effort levels.", model_name=model_name))
    # words: draft
    raise HygProblem(i18n.t("hyg.commands._require_effort", "{model_name} doesn’t support “{shown}” effort. Available: {value3}.", model_name=model_name, shown=shown, value3=', '.join(available)))


def new_mode() -> tuple[str, str]:
    """Read the last choice from the Mac app. A missing preference means Auto."""
    import plistlib

    path = Path.home() / "Library/Preferences" / f"{APP_ID}.plist"
    try:
        with path.open("rb") as stream:
            prefs = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return "auto", ""
    if not isinstance(prefs, dict):
        return "auto", ""
    mode, approved = prefs.get("LastMode"), prefs.get("BypassDefault")
    return (
        mode if isinstance(mode, str) and mode in MODES else "auto",
        approved if isinstance(approved, str) else "",
    )


async def mode_fields(
    desk: Desk, mode: str, session: dict[str, Any] | None = None, *, approved: str = "",
) -> dict[str, Any]:
    if approved and session is None:
        status = await desk.mac.get("/api/status")
        if status.get("bypass_modes") is True and status.get("server_id") == approved:
            mode = "bypass"
    if mode != "bypass":
        fields: dict[str, Any] = {"agent_mode": mode}
        if session and session.get("bypass"):
            fields["bypass"] = False
        return fields
    if desk.keyboard is None:
        raise HygProblem(hyg_words.BYPASS_TERMINAL)
    if session and session.get("bypass"):
        return {}
    if not approved and (await desk.mac.get("/api/status")).get("bypass_modes") is not True:
        raise HygProblem(hyg_words.BYPASS_OLD)
    return {"agent_mode": "auto", "bypass": True}


async def change_mode(desk: Desk) -> int:
    session = await desk.session()
    if changes := await mode_fields(desk, desk.args.mode, session):
        session = await desk.mac.patch(f"/api/sessions/{session['id']}", changes)
    await introduce(desk, session)
    return DONE


async def place_for_new(desk: Desk) -> dict[str, Any]:
    """This folder, or without a project one that is made for the work. `hyg ask` only needs an empty one to look at."""
    args = desk.args
    if not getattr(args, "no_project", False):
        return {"workspace_path": str(desk.folder)}
    if args.mode == "ask":
        return {"workspace_path": "hypergravity://question"}
    if (await desk.mac.get("/api/status")).get("work_without_project") is not True:
        raise HygProblem(hyg_words.NO_PROJECT_OLD)
    return {"workspace_path": "hypergravity://work", "first_words": (getattr(args, "text", None) or "")[:400]}


async def begin(desk: Desk) -> dict[str, Any]:
    """A new session in this folder, with what was chosen on the command line."""
    args, mac = desk.args, desk.mac
    mode, approved = (args.mode, "") if args.mode else new_mode()
    fields = await mode_fields(desk, mode, approved=approved)
    sessions = await desk.sessions()
    agent, model = await choose_worker(mac, resolve_agent_id(args.agent), args.model, sessions)
    if args.effort is not None:
        await check_effort(mac, agent, model, args.effort)
    body = {
        **await place_for_new(desk),
        "agent_id": agent,
        **fields,
        "own_copy": args.copy,
        "auto_approve": args.edits,
    }
    if model:
        body["model_id"] = model
    if args.effort is not None:
        body["reasoning_effort"] = args.effort
    if getattr(args, "speed", None):
        body["fast"] = args.speed == "fast"
    options = {"extensions": {"bypass_default": True}} if approved and fields.get("bypass") else {}
    session = await mac.post("/api/sessions", body, limit=120, **options)
    if not args.json:
        await introduce(desk, session)
    return session


async def introduce(desk: Desk, session: dict[str, Any]) -> None:
    worker = await worker_name(desk.mac, session)
    if session.get("bypass"):
        desk.screen.say(desk.screen.bad(f"{short_id(session)}  {place_of(session)}. {worker}. {hyg_words.BYPASS_ON}"))
        return
    mode = session["agent_mode"]
    desk.screen.say(desk.screen.dim(f"{short_id(session)}  {place_of(session)}. {worker}. {hyg_words.MODE_NAMES[mode].capitalize()}: {hyg_words.MODES[mode]}."))


async def follow(
    desk: Desk, session: dict[str, Any], words: str | None, *, stops: bool = True, worker: dict[str, str] | None = None,
) -> int:
    args = desk.args
    follower = Follower(
        desk.mac,
        desk.screen,
        desk.keyboard,
        session["id"],
        stops=stops,
        as_json=getattr(args, "json", False),
        thoughts=getattr(args, "thoughts", False),
    )
    return await follower.run(words, worker=worker) if worker else await follower.run(words)


async def leave_working(desk: Desk, session: dict[str, Any], words: str) -> int:
    """Hands the words over and does not wait."""
    import json

    async with desk.mac.live(session["id"]) as live:
        queue = session.get("is_active")
        action = {"type": "steer", "mode": "queue"} if queue else {"type": "send_message"}
        await live.send(json.dumps({**action, "content": words}))
        async with asyncio.timeout(20):
            async for raw in live:
                event = json.loads(raw)
                if event.get("type") == "error":
                    raise HygProblem(event.get("message") or "Couldn’t start.")
                if queue and event.get("type") == "steer_queued":
                    break
                if event.get("type") == "message_created" and event["message"]["role"] == "user":
                    break
    desk.screen.tell(session["id"] if desk.args.json else short_id(session))
    desk.screen.say(desk.screen.dim(i18n.t("hyg.commands.leave_working", "Running in the background. Watch with hyg watch {value1}.", value1=short_id(session))))
    return DONE


async def run(desk: Desk) -> int:
    session = await begin(desk)
    if desk.args.detach:
        return await leave_working(desk, session, desk.args.text)
    return await follow(desk, session, desk.args.text)


async def _go_clean(desk: Desk) -> int:
    """Hands the session cleanly to another agent after confirming Step 5 helper support."""
    args = desk.args
    try:
        await desk.mac.get("/api/workers")
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(hyg_words.GO_CLEAN_OLD_HELPER) from exc
        raise
    session = await desk.session()
    work = session.get("work") if isinstance(session.get("work"), dict) else {}
    target_agent = resolve_agent_id(args.agent)
    if target_agent is None:
        nxt = work.get("next") if isinstance(work.get("next"), dict) else {}
        if isinstance(nxt.get("agent"), str) and nxt["agent"]:
            target_agent = nxt["agent"]
    if target_agent is None:
        also = work.get("also") if isinstance(work.get("also"), list) else []
        for step in also:
            if (
                isinstance(step, dict)
                and step.get("do") == "clean_switch"
                and isinstance(step.get("agent"), str)
                and step["agent"]
            ):
                target_agent = step["agent"]
                break
    if not target_agent:
        raise HygProblem(hyg_words.GO_CLEAN_AGENT_REQUIRED)
    body: dict[str, Any] = {"do": "switch", "agent": target_agent, "clean": True}
    if work.get("why") == "limit":
        body["why"] = "limit"
    updated_work = await desk.mac.post(f"/api/sessions/{session['id']}/do", body, limit=60)
    if args.detach:
        import json

        if args.json:
            desk.screen.tell(json.dumps(updated_work, ensure_ascii=False))
        else:
            if isinstance(updated_work, dict) and updated_work.get("line") is not None:
                desk.screen.tell(proof_of(desk.screen, updated_work))
            desk.screen.say(desk.screen.dim(i18n.t("hyg.commands._go_clean", "Running in the background. Watch with hyg watch {value1}.", value1=short_id(session))))
        return DONE
    if not args.json:
        desk.screen.say(desk.screen.bold(one_line(session["title"], 70)))
    return await follow(desk, session, None)


async def go(desk: Desk) -> int:
    """Goes on with a session, with other choices if there are any."""
    args = desk.args
    if getattr(args, "clean", False):
        return await _go_clean(desk)
    session = await desk.session()
    changes: dict[str, Any] = {}
    if args.agent or args.model:
        agent = resolve_agent_id(args.agent) or (session["agent_id"] if args.model else None)
        agent, model = await choose_worker(desk.mac, agent, args.model, [])
        changes["agent_id"] = agent
        if model:
            changes["model_id"] = model
    if args.mode:
        changes.update(await mode_fields(desk, args.mode, session))
    if args.effort is not None:
        target_agent = changes.get("agent_id", session["agent_id"])
        switched_agent = target_agent != session["agent_id"]
        target_model = (
            changes.get("model_id")
            if "model_id" in changes
            else (None if switched_agent else session["model_id"])
        )
        await check_effort(desk.mac, target_agent, target_model, args.effort)
        changes["reasoning_effort"] = args.effort
    if getattr(args, "speed", None):
        changes["fast"] = args.speed == "fast"
    if args.edits:
        changes["auto_approve"] = True
    if changes:
        session = await desk.mac.patch(f"/api/sessions/{session['id']}", changes)
    if not args.json:
        desk.screen.say(desk.screen.bold(one_line(session["title"], 70)))
        await introduce(desk, session)
    words = args.text or GO_ON
    if args.detach:
        return await leave_working(desk, session, words)
    return await follow(desk, session, words)


async def watch(desk: Desk) -> int:
    args = desk.args
    named = args.session
    filters = ("since", "project", "kind")
    if getattr(args, "all", False) or any(getattr(args, key, None) is not None for key in filters):
        if not args.all or named or args.thoughts or not args.json:
            raise HygProblem(i18n.t("hyg.watch.all", "Use hyg watch --all --json without a session."))  # words: draft
        query = {key: value for key in filters if (value := getattr(args, key)) is not None}
        if args.project:
            query["project"] = str((desk.folder / args.project).resolve())
        while True:
            page = await desk.mac.get("/api/agents/events", params={**query, "timeout": 60}, limit=70)
            if page["missed"]:
                desk.screen.tell(json.dumps({"missed": True, "cursor": page["cursor"]}))
            for event in page["events"]:
                desk.screen.tell(json.dumps(event, ensure_ascii=False))
            query["since"] = page["cursor"]
    if not named:
        working = [s for s in in_folder(await desk.sessions(), desk.folder) if s["is_active"]]
        if working:
            desk.args.session = [working[0]["id"]]
    session = await desk.session()
    desk.screen.say(desk.screen.bold(one_line(session["title"], 70)))
    return await follow(desk, session, None, stops=False)


async def quiet(desk: Desk) -> int:
    from ..config import get_config_path

    marker = get_config_path().with_name("hyg-quiet")
    try:
        if desk.args.setting == "on":
            if not marker.is_file():
                marker.touch(mode=0o600, exist_ok=False)
        else:
            marker.unlink(missing_ok=True)
    except OSError:
        raise HygProblem("Couldn’t save the quiet view setting.") from None  # words: draft
    return DONE


async def retitle(desk: Desk) -> int:
    session = await desk.session()
    path = f"/api/sessions/{session['id']}"
    answer = await desk.mac.post(path + "/side", {"question": "Title", "retitle": True}, limit=65)
    if (await desk.mac.get(path))["session"]["title"] != session["title"]:
        raise HygProblem("The title changed. Try again.")  # words: draft
    updated = await desk.mac.patch(path, {"title": answer["answer"]})
    desk.screen.tell(plain(updated["title"], strict=True))
    return DONE


async def snip(desk: Desk) -> int:
    name = desk.args.name
    if desk.args.save is not None:
        if not name:
            raise HygProblem(texts.NOT_OFFERED)
        await desk.mac.post("/api/snippets", {"name": name, "text": desk.args.save})
        return DONE
    items = await desk.mac.get("/api/snippets")
    if name and name not in items:
        raise HygProblem(texts.NOT_OFFERED)
    desk.screen.tell(plain(items[name] if name else "\n".join(items), strict=True))
    return DONE


async def side(desk: Desk) -> int:
    session = await desk.session()
    response = await desk.mac.post(f"/api/sessions/{session['id']}/side",
                                   {"question": " ".join(desk.args.question)}, limit=65)
    desk.screen.tell(plain(response["answer"], strict=True))
    return DONE


async def stop(desk: Desk) -> int:
    import json

    if not desk.args.session:
        working = [s for s in in_folder(await desk.sessions(), desk.folder) if s["is_active"]]
        if not working:
            raise HygProblem(i18n.t("hyg.commands.stop.2", "No sessions working in this folder. List all with hyg ls."))
        if len(working) > 1:
            names = "\n".join(f"  hyg stop {short_id(s)}  {one_line(s['title'], 60)}" for s in working)
            raise HygProblem(i18n.t("hyg.commands.stop.3", "{value1} are working here. Specify one:\n{names}", value1=count(len(working), 'session'), names=names))
        desk.args.session = [working[0]["id"]]
    session = await desk.session()
    title = one_line(session["title"], 60)
    if not session["is_active"]:
        raise HygProblem(i18n.t("hyg.commands.stop.1", "“{title}” isn’t running.", title=title))
    async with desk.mac.live(session["id"]) as live:
        await live.send(json.dumps({"type": "stop_generation"}))
        for _ in range(100):
            await asyncio.sleep(0.1)
            if not (await desk.mac.get(f"/api/sessions/{session['id']}"))["is_active"]:
                desk.screen.tell(sentence(i18n.t("hyg.commands.stop.4", "Stopped {title}", title=title)))
                return DONE
    raise HygProblem(i18n.t("hyg.commands.stop", "The session hasn’t stopped yet. Check Hypergravity."))


_STATE_RANK = {"needs_you": 0, "ready": 1, "working": 2, "done": 3}
_LIST_LIMIT = 15
_ARCHIVED_PAGE_SIZE = 50
_RELATIVE_TIME_RE = re.compile(r"^([1-9]\d*)([mhd])$", re.IGNORECASE | re.ASCII)
_RELATIVE_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def _session_state(session: dict[str, Any]) -> str:
    work = session.get("work")
    if isinstance(work, dict) and work.get("state") in _STATE_RANK:
        return str(work["state"])
    if session.get("has_pending_approval") or session.get("has_pending_question"):
        return "needs_you"
    return "working" if session.get("is_active") else "done"


def _work_order(session: dict[str, Any]) -> int:
    work = session.get("work")
    if isinstance(work, dict) and isinstance(work.get("order"), int):
        return work["order"]
    return _STATE_RANK.get(_session_state(session), 3) * 1000 + 999


def _next_hint(screen: Screen, work: dict[str, Any]) -> str:
    if work.get("why") == "rule_step":
        return "hyg rules"
    if work.get("state") not in ("needs_you", "ready") or not work.get("next"):
        return ""
    return proof_of(screen, work, with_line=False)


def _until_text(raw: str, now: datetime | None = None) -> str:
    if raw == "needs_you":
        return hyg_words.UNTIL_NEEDS_YOU
    at = moment(raw)
    if at is None:
        return hyg_words.UNTIL_NEEDS_YOU
    now = now or datetime.now().astimezone()
    clock = i18n.clock(at, uses_24_hour_clock())
    days = (at.date() - now.date()).days
    if days <= 0:
        return hyg_words.until_time(clock)
    if days == 1:
        return hyg_words.until_time(f"{texts.TOMORROW}, {clock}")
    if days < 7:
        return hyg_words.until_time(f"{i18n.date(at, True)}, {clock}")
    return hyg_words.until_time(f"{i18n.date(at, False)}, {clock}")


def _later_value(raw: str) -> str:
    value = raw.strip()
    if match := _RELATIVE_TIME_RE.fullmatch(value):
        amount = int(match.group(1))
        unit = _RELATIVE_UNITS[match.group(2).lower()]
        try:
            target = datetime.now(UTC) + timedelta(**{unit: amount})
        except OverflowError as exc:
            raise HygProblem(texts.BAD_LATER_TIME) from exc
        if target.microsecond:
            target = target.replace(microsecond=0) + timedelta(seconds=1)
        return target.strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


def _sort_later(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(session: dict[str, Any]) -> tuple[int, float, str]:
        at = moment(session.get("later_until"))
        if at is not None:
            return (0, at.timestamp(), "")
        return (1, 0.0, "")

    ordered = sorted(sessions, key=lambda s: (s.get("updated_at") or "", s["id"]), reverse=True)
    return sorted(ordered, key=key)


def _project_path(session: dict[str, Any]) -> str:
    raw = str(session.get("project_path") or session.get("copy_of") or session.get("workspace_path") or "")
    while len(raw) > 1 and raw.endswith(("/", "\\") if platform.IS_WINDOWS else "/"):
        raw = raw[:-1]
    return raw or "/"


def _project_name(path: str) -> str:
    return plain(Path(path).name or path, strict=True) or "/"


def _state_groups(sessions: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    ordered = sorted(sessions, key=_work_order)
    needs_you = [s for s in ordered if _session_state(s) == "needs_you"]
    pinned = sorted(
        (s for s in ordered if s.get("pinned") and _session_state(s) != "needs_you"),
        key=lambda s: (_STATE_RANK.get(_session_state(s), 3), _work_order(s)),
    )
    groups: list[tuple[str, list[dict[str, Any]]]] = []
    if needs_you:
        groups.append((texts.STATES["needs_you"], needs_you))
    if pinned:
        groups.append((hyg_words.PINNED, pinned))
    for state in ("ready", "working", "done"):
        items = [s for s in ordered if not s.get("pinned") and _session_state(s) == state]
        if items:
            groups.append((texts.STATES[state], items))
    return groups


def _project_groups(sessions: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        buckets.setdefault(_project_path(session), []).append(session)
    built: list[tuple[int, str, str, str, list[dict[str, Any]]]] = []
    for path, members in buckets.items():
        ordered = sorted(
            members,
            key=lambda s: (
                0 if _session_state(s) == "needs_you" else 1,
                0 if s.get("pinned") else 1,
                _STATE_RANK.get(_session_state(s), 3),
                _work_order(s),
            ),
        )
        top_rank = min(_STATE_RANK.get(_session_state(s), 3) for s in ordered)
        latest = max(s.get("updated_at") or "" for s in ordered)
        built.append((top_rank, latest, _project_name(path).lower(), path, ordered))
    built.sort(key=lambda item: (item[2], item[3]))
    built.sort(key=lambda item: item[1], reverse=True)
    built.sort(key=lambda item: item[0])
    return [(_project_name(path), members) for _, _, _, path, members in built]


def _more_command(args: argparse.Namespace) -> str:
    parts = ["hyg", "ls"]
    if args.project:
        parts.append("--project")
    if args.search is not None and (query := " ".join(args.search).strip()):
        parts.extend(["--search", shlex.quote(query)])
    if args.later:
        parts.append("--later")
    if args.archived:
        parts.append("--archived")
    if args.here:
        parts.append("--here")
    parts.append("--all")
    return " ".join(parts)


def _row_kind(session: dict[str, Any], default: str | None) -> str:
    if default is not None:
        return default
    if session.get("archived_at"):
        return "archived"
    if session.get("later_until"):
        return "later"
    return "active"


def _group_info(session: dict[str, Any]) -> dict[str, Any] | None:
    work = session.get("work")
    if not isinstance(work, dict):
        return None
    group = work.get("group")
    if not isinstance(group, dict):
        return None
    gid = group.get("id")
    if not isinstance(gid, str) or not gid:
        return None
    return group


def _part_number(session: dict[str, Any]) -> int:
    group = _group_info(session) or {}
    part = group.get("part")
    return part if isinstance(part, int) and not isinstance(part, bool) and part > 0 else 10**6


def _is_nested_group(members: list[dict[str, Any]]) -> bool:
    if len(members) > 1:
        return True
    group = _group_info(members[0]) if members else None
    total = group.get("of") if isinstance(group, dict) else None
    return isinstance(total, int) and not isinstance(total, bool) and total > 1


def _nest_entries(sessions: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        if (group := _group_info(session)) is not None:
            buckets.setdefault(str(group["id"]), []).append(session)
    seen_groups: set[str] = set()
    entries: list[list[dict[str, Any]]] = []
    for session in sessions:
        group = _group_info(session)
        if group is None:
            entries.append([session])
            continue
        gid = str(group["id"])
        if gid in seen_groups:
            continue
        seen_groups.add(gid)
        members = buckets[gid]
        if _is_nested_group(members):
            entries.append(sorted(members, key=lambda s: (_part_number(s), _work_order(s))))
        else:
            entries.append(members)
    return entries


def _worst_member(members: list[dict[str, Any]]) -> dict[str, Any]:
    return min(members, key=lambda s: (_STATE_RANK.get(_session_state(s), 3), _work_order(s)))


def _group_summary(members: list[dict[str, Any]]) -> str:
    needs = ready = working = done = waiting = 0
    blockers: list[str] = []
    for member in members:
        group = _group_info(member) or {}
        waits_for = group.get("waits_for")
        state = _session_state(member)
        if state == "needs_you":
            needs += 1
        elif state == "ready":
            ready += 1
        elif state == "working":
            if isinstance(waits_for, str) and waits_for.strip():
                waiting += 1
                name = plain(waits_for.strip(), strict=True)
                if name not in blockers:
                    blockers.append(name)
            else:
                working += 1
        else:
            done += 1
    parts: list[str] = []
    if needs:
        parts.append(i18n.tn("hyg.commands._group_summary", needs, {"one": "{n} needs you", "other": "{n} need you"}))
    if working:
        parts.append(i18n.t("hyg.commands._group_summary.1", "{working} working", working=i18n.number(working)))
    if waiting:
        if len(blockers) == 1:
            parts.append(i18n.t("hyg.commands._group_summary.4", "{waiting} waiting for {value2}", waiting=i18n.number(waiting), value2=blockers[0]))
        else:
            parts.append(i18n.t("hyg.commands._group_summary.5", "{waiting} waiting", waiting=i18n.number(waiting)))
    if ready:
        parts.append(i18n.t("hyg.commands._group_summary.2", "{ready} ready", ready=i18n.number(ready)))
    if done:
        parts.append(i18n.t("hyg.commands._group_summary.3", "{done} done", done=i18n.number(done)))
    return ", ".join(parts)


def _state_entries(sessions: list[dict[str, Any]]) -> list[tuple[str, list[list[dict[str, Any]]]]]:
    entries = _nest_entries(sorted(sessions, key=_work_order))
    entries.sort(key=lambda members: _work_order(_worst_member(members)))
    needs_you = [m for m in entries if _session_state(_worst_member(m)) == "needs_you"]
    pinned = sorted(
        (m for m in entries if any(s.get("pinned") for s in m) and _session_state(_worst_member(m)) != "needs_you"),
        key=lambda m: (_STATE_RANK.get(_session_state(_worst_member(m)), 3), _work_order(_worst_member(m))),
    )
    groups: list[tuple[str, list[list[dict[str, Any]]]]] = []
    if needs_you:
        groups.append((texts.STATES["needs_you"], needs_you))
    if pinned:
        groups.append((hyg_words.PINNED, pinned))
    for state in ("ready", "working", "done"):
        items = [
            m
            for m in entries
            if not any(s.get("pinned") for s in m) and _session_state(_worst_member(m)) == state
        ]
        if items:
            groups.append((texts.STATES[state], items))
    return groups


def _project_entries(sessions: list[dict[str, Any]]) -> list[tuple[str, list[list[dict[str, Any]]]]]:
    return [(heading, _nest_entries(members)) for heading, members in _project_groups(sessions)]


def _print_group_header(screen: Screen, members: list[dict[str, Any]], room: int) -> str:
    worst = _worst_member(members)
    work = worst.get("work") if isinstance(worst.get("work"), dict) else {}
    group = _group_info(worst) or {}
    gid = str(group.get("id") or "")
    short_gid = plain(gid.removeprefix("grp-")[:4] or gid[:4], strict=True)
    raw_total = group.get("of")
    total = raw_total if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total > len(members) else len(members)
    raw_title = str(group.get("title") or "").strip()
    folder = folder_of(worst)
    base_title = raw_title or folder or gid
    suffix_plain = f"({count(total, 'part')})"
    title_room = max(10, room - len(suffix_plain) - 1)
    title = one_line(base_title, title_room, strict=True)
    stamp = max((s.get("updated_at") or "" for s in members), default="")
    time_text = when(stamp)
    mark = mark_of(screen, work) if work.get("why") is not None and work.get("state") is not None else screen.dim("○")
    pad = " " * max(2, room + 2 - len(title) - len(suffix_plain) - 1)
    screen.tell(f"{mark} {screen.dim(short_gid)}  {title} {screen.dim(suffix_plain)}{pad}{screen.dim(time_text)}")
    summary = _group_summary(members)
    detail = f"{folder}, {summary}" if summary else folder
    screen.tell(f"        {screen.dim(detail)}")
    return raw_title


def _print_session_row(
    screen: Screen,
    session: dict[str, Any],
    room: int,
    *,
    kind: str = "active",
    match: dict[str, Any] | None = None,
    indent: str = "",
    strip_prefix: str = "",
) -> None:
    work = session.get("work") if isinstance(session.get("work"), dict) else {}
    tags: list[str] = []
    if session.get("pinned"):
        tags.append(hyg_words.PINNED.lower())
    if (kind != "archived" or match is not None) and session.get("archived_at"):
        tags.append(hyg_words.ARCHIVED.lower())
    tag_text = f"({', '.join(tags)})" if tags else ""
    suffix_plain = f" {tag_text}" if tag_text else ""
    title_room = max(10, room - len(suffix_plain))
    raw_title = str(session["title"])
    if strip_prefix and raw_title.startswith(f"{strip_prefix}: "):
        raw_title = raw_title[len(strip_prefix) + 2 :]
    title = one_line(raw_title, title_room)
    suffix = f" {screen.dim(tag_text)}" if tag_text else ""
    stamp = session.get("archived_at") if kind == "archived" else session.get("updated_at")
    time_text = when(stamp)
    mark = mark_of(screen, work) if work.get("why") is not None and work.get("state") is not None else screen.dim("○")
    pad = " " * max(2, room + 2 - len(title) - len(suffix_plain))
    screen.tell(f"{indent}{mark} {screen.dim(short_id(session))}  {title}{suffix}{pad}{screen.dim(time_text)}")

    line = plain(work.get("line") or "")
    folder = folder_of(session)
    if (kind == "later" or (match is not None and not session.get("archived_at") and session.get("later_until"))) and (
        raw_later := session.get("later_until")
    ):
        until = _until_text(str(raw_later))
        detail = f"{folder}, {until}" + (f", {line}" if line else "")
        hint = ""
    elif kind == "archived":
        archived_when = when(session.get("archived_at"))
        note = f"{hyg_words.ARCHIVED.lower()} {archived_when}" if archived_when else hyg_words.ARCHIVED.lower()
        detail = f"{folder}, {note}" + (f", {line}" if line else "")
        hint = ""
    else:
        detail = f"{folder}, {line}" if line else folder
        hint = "" if (session.get("archived_at") or session.get("later_until")) else _next_hint(screen, work)
    text = f"{sentence(detail)} " if hint else detail
    screen.tell(f"{indent}        {screen.dim(text)}{hint}")

    if match and match.get("in") != "title" and (snippet := match.get("text")):
        where = plain(str(match.get("in") or "match"))
        shown_snippet = one_line(str(snippet), max(20, screen.width - len(where) - 12))
        screen.tell(f"{indent}        {screen.dim(f'{where}: ')}{shown_snippet}")


def _print_groups(
    screen: Screen,
    groups: list[tuple[str, list[dict[str, Any]], str | None]],
    *,
    limit: int,
    total: int,
    more_cmd: str,
    show_counts: bool = False,
) -> None:
    nested = [(heading, _nest_entries(items), kind) for heading, items, kind in groups]
    _print_entries(screen, nested, limit=limit, total=total, more_cmd=more_cmd, show_counts=show_counts)


def _print_entries(
    screen: Screen,
    groups: list[tuple[str, list[list[dict[str, Any]]], str | None]],
    *,
    limit: int,
    total: int,
    more_cmd: str,
    show_counts: bool = False,
) -> None:
    room = max(20, screen.width - 20)
    shown = 0
    stopped = False
    for heading, entries, kind in groups:
        if stopped or shown >= limit:
            break
        if not entries:
            continue
        member_count = sum(len(members) for members in entries)
        label = f"{screen.bold(heading)}  {screen.dim(str(member_count))}" if show_counts else screen.bold(heading)
        heading_printed = False
        for members in entries:
            if shown >= limit:
                stopped = True
                break
            if _is_nested_group(members):
                # Keep a group together so its header count and child rows always agree.
                if shown > 0 and shown + len(members) > limit:
                    stopped = True
                    break
                if not heading_printed:
                    screen.tell(label)
                    heading_printed = True
                prefix = _print_group_header(screen, members, room)
                for session in members:
                    _print_session_row(
                        screen,
                        session,
                        max(16, room - 2),
                        kind=_row_kind(session, kind),
                        indent="  ",
                        strip_prefix=prefix,
                    )
                    shown += 1
            else:
                if not heading_printed:
                    screen.tell(label)
                    heading_printed = True
                _print_session_row(screen, members[0], room, kind=_row_kind(members[0], kind))
                shown += 1
    if total > shown:
        screen.tell(screen.dim(i18n.t("hyg.commands._print_entries", "{value1} more: {more_cmd}", value1=i18n.number(total - shown), more_cmd=more_cmd)))


async def _archived_sessions(desk: Desk, *, fetch_all: bool) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    offset = 0
    total = 0
    while True:
        page = await desk.mac.get(
            "/api/sessions",
            params={"archived_only": "true", "limit": _ARCHIVED_PAGE_SIZE, "offset": offset},
        )
        if "archived_count" not in page:
            raise HygProblem(_OLD_HELPER)
        total = int(page.get("archived_count") or 0)
        raw = page.get("sessions") or []
        batch = [s for s in raw if s.get("archived_at")]
        # Deduplicate across offset pages if another client archives a session mid-scan.
        new_rows = [s for s in batch if s["id"] not in seen]
        for session in new_rows:
            seen.add(session["id"])
        rows.extend(new_rows)
        if not fetch_all or not page.get("has_more") or not raw or not batch:
            break
        offset += len(raw)
    # What was read to the end is all there is, also when somebody archived one meanwhile.
    return rows, len(rows) if fetch_all else max(total, len(rows))


async def _search_ls(desk: Desk, query: str) -> int:
    import json

    args, screen = desk.args, desk.screen
    filtered = bool(args.later or args.archived or args.here)
    limit = 100 if (args.all or args.json or filtered or args.project) else 40
    has_more = False
    if not query:
        results: list[dict[str, Any]] = []
        is_indexing = False
    else:
        include_archived = "false" if (args.later and not args.archived) else "true"
        found = await desk.mac.get(
            "/api/sessions/search",
            params={"q": query, "include_archived": include_archived, "limit": limit},
        )
        results = list(found.get("results") or [])
        is_indexing = bool(found.get("is_indexing"))
        has_more = bool(found.get("has_more"))
    if args.later or args.archived:
        results = [
            hit
            for hit in results
            if (args.later and hit["session"].get("later_until") and not hit["session"].get("archived_at"))
            or (args.archived and hit["session"].get("archived_at"))
        ]
    if args.here:
        allowed = {s["id"] for s in in_folder([hit["session"] for hit in results], desk.folder)}
        results = [hit for hit in results if hit["session"]["id"] in allowed]
    if has_more:
        if filtered:
            screen.say(screen.dim(hyg_words.search_filtered_capped(limit)))
        elif args.all or args.json:
            screen.say(screen.dim(hyg_words.search_capped(limit)))
    if args.json:
        payload = [{**hit["session"], "match": hit.get("match")} for hit in results]
        if args.project:
            by_id = {hit["session"]["id"]: hit for hit in results}
            groups = _project_groups([hit["session"] for hit in results])
            payload = [{**s, "match": by_id[s["id"]].get("match")} for _, items in groups for s in items]
        screen.tell(json.dumps(payload, ensure_ascii=False))
        return DONE
    if is_indexing:
        screen.say(screen.dim(hyg_words.SEARCH_INDEXING))
    if not results:
        if not (has_more and filtered):
            screen.tell(hyg_words.SEARCH_NO_MATCH)
        return DONE
    cap = len(results) if args.all else _LIST_LIMIT
    room = max(20, screen.width - 20)
    if args.project:
        by_id = {hit["session"]["id"]: hit.get("match") for hit in results}
        shown = 0
        for heading, items in _project_groups([hit["session"] for hit in results]):
            if shown >= cap:
                break
            batch = items[: cap - shown]
            screen.tell(f"{screen.bold(heading)}  {screen.dim(str(len(items)))}")
            for session in batch:
                _print_session_row(
                    screen,
                    session,
                    room,
                    kind=_row_kind(session, None),
                    match=by_id.get(session["id"]),
                )
                shown += 1
    else:
        for hit in results[:cap]:
            session = hit["session"]
            _print_session_row(
                screen,
                session,
                room,
                kind=_row_kind(session, None),
                match=hit.get("match"),
            )
    if len(results) > cap:
        plus = "+" if has_more else ""
        screen.tell(screen.dim(i18n.t("hyg.commands._search_ls", "{value1}{plus} more: {value3}", value1=i18n.number(len(results) - cap), plus=plus, value3=_more_command(args))))
    return DONE


async def ls(desk: Desk) -> int:
    import json

    args, screen = desk.args, desk.screen
    if args.search is not None:
        return await _search_ls(desk, " ".join(args.search).strip())

    more_cmd = _more_command(args)
    if args.later or args.archived:
        later_rows: list[dict[str, Any]] = []
        archived_rows: list[dict[str, Any]] = []
        archived_total = 0
        if args.later:
            page = await desk.mac.get("/api/sessions")
            if "archived_count" not in page:
                raise HygProblem(_OLD_HELPER)
            all_later = sorted(page["sessions"], key=lambda s: s["updated_at"], reverse=True)
            later_rows = _sort_later([s for s in all_later if s.get("later_until")])
            if args.here:
                later_rows = in_folder(later_rows, desk.folder)
        if args.archived:
            fetch_all = args.all or args.here or args.json or args.project
            archived_rows, archived_total = await _archived_sessions(desk, fetch_all=fetch_all)
            if args.here:
                archived_rows = in_folder(archived_rows, desk.folder)
                archived_total = len(archived_rows)
        if args.later and args.archived and archived_rows:
            archived_ids = {s["id"] for s in archived_rows}
            later_rows = [s for s in later_rows if s["id"] not in archived_ids]
        combined = [*later_rows, *archived_rows]
        if args.json:
            payload = [s for _, items in _project_groups(combined) for s in items] if args.project else combined
            screen.tell(json.dumps(payload, ensure_ascii=False))
            return DONE
        if not combined:
            if args.later and args.archived:
                screen.tell(hyg_words.NO_HIDDEN_SESSIONS)
            elif args.archived:
                screen.tell(hyg_words.NO_ARCHIVED_SESSIONS)
            else:
                screen.tell(hyg_words.NO_LATER_SESSIONS)
            return DONE
        total = len(later_rows) + (archived_total if args.archived else 0)
        limit = total if args.all else _LIST_LIMIT
        if args.project:
            groups = [(heading, items, None) for heading, items in _project_groups(combined)]
        else:
            groups = []
            if later_rows:
                groups.append((hyg_words.LATER, later_rows, "later"))
            if archived_rows:
                groups.append((hyg_words.ARCHIVED, archived_rows, "archived"))
        _print_groups(screen, groups, limit=limit, total=total, more_cmd=more_cmd, show_counts=args.project)
        return DONE

    page = await desk.mac.get("/api/sessions")
    all_sessions = sorted(page["sessions"], key=lambda s: s["updated_at"], reverse=True)
    archived_count = int(page.get("archived_count") or 0)
    if args.here:
        all_sessions = in_folder(all_sessions, desk.folder)
    later = [s for s in all_sessions if s.get("later_until")]
    active = [s for s in all_sessions if not s.get("later_until")]
    if args.json:
        payload = [s for _, items in _project_groups(active) for s in items] if args.project else active
        screen.tell(json.dumps(payload, ensure_ascii=False))
        return DONE
    hidden_archived = 0 if args.here else archived_count
    if not active:
        if args.here and not later and archived_count > 0:
            here_archived, _ = await _archived_sessions(desk, fetch_all=True)
            hidden_archived = len(in_folder(here_archived, desk.folder))
        if later or hidden_archived:
            screen.tell(hyg_words.NO_ACTIVE_SESSIONS)
            if later:
                screen.tell(screen.dim(hyg_words.later_hint(len(later))))
            if hidden_archived:
                screen.tell(screen.dim(hyg_words.archived_hint(hidden_archived)))
        else:
            screen.tell(i18n.t("hyg.commands.ls", "No sessions yet. Start one with: hyg \"fix the failing test\""))
        return DONE
    raw_groups = _project_entries(active) if args.project else _state_entries(active)
    groups = [(heading, items, "active") for heading, items in raw_groups]
    limit = len(active) if args.all else _LIST_LIMIT
    _print_entries(screen, groups, limit=limit, total=len(active), more_cmd=more_cmd, show_counts=args.project)
    if later:
        screen.tell(screen.dim(hyg_words.later_hint(len(later))))
    if hidden_archived:
        screen.tell(screen.dim(hyg_words.archived_hint(hidden_archived)))
    return DONE


async def _resolve_session(desk: Desk, *, prefer_archived: bool = False) -> dict[str, Any]:
    """Finds the named session (including archived ones) or the newest matching session here."""
    named = " ".join(getattr(desk.args, "session", None) or []).strip()
    if prefer_archived:
        page = await desk.mac.get("/api/sessions", params={"include_archived": "true"})
        if "archived_count" not in page:
            raise HygProblem(_OLD_HELPER)
        all_sessions = sorted(page["sessions"], key=lambda s: s["updated_at"], reverse=True)
        archived = sorted(
            (s for s in all_sessions if s.get("archived_at")),
            key=lambda s: str(s.get("archived_at") or s.get("updated_at") or ""),
            reverse=True,
        )
        if named:
            try:
                return find_session(archived, named)
            except HygProblem as exc:
                if exc.code != "no_session":
                    raise
                active = [s for s in all_sessions if not s.get("archived_at")]
                other = find_session(active, named)
                raise HygProblem(i18n.t("hyg.commands._resolve_session.2", "“{value1}” isn’t archived.", value1=one_line(other['title'], 60))) from exc  # words: draft
        here = in_folder(archived, desk.folder)
        if not here:
            raise HygProblem(i18n.t("hyg.commands._resolve_session.1", "No archived sessions in this folder. List them with hyg ls --archived."))  # words: draft
        return here[0]

    if named:
        all_sessions = await desk.sessions(include_archived=True)
        active = [s for s in all_sessions if not s.get("archived_at")]
        archived = [s for s in all_sessions if s.get("archived_at")]
        return _find_across(active, archived, named)
    active = await desk.sessions()
    here = in_folder(active, desk.folder)
    if not here:
        raise HygProblem(i18n.t("hyg.commands._resolve_session", "No sessions in this folder yet. List all with hyg ls."))
    return here[0]


async def pin(desk: Desk) -> int:
    session = await _resolve_session(desk)
    want = not desk.args.off
    updated = await desk.mac.patch(f"/api/sessions/{session['id']}", {"pinned": want})
    if "pinned" not in updated:
        raise HygProblem(_OLD_HELPER)
    title = one_line(updated["title"], 60)
    verb = "Pinned" if want else "Unpinned"
    desk.screen.tell(f"{verb} “{title}”.")  # words: draft
    return DONE


async def later(desk: Desk) -> int:
    if desk.args.off and desk.args.until is not None:
        raise HygProblem(hyg_words.LATER_FLAG_CONFLICT)
    if desk.args.off:
        value = "off"
    elif desk.args.until is not None:
        value = _later_value(desk.args.until)
    else:
        value = "needs_you"
    session = await _resolve_session(desk)
    updated = await desk.mac.patch(f"/api/sessions/{session['id']}", {"later": value})
    if "later_until" not in updated:
        raise HygProblem(_OLD_HELPER)
    title = one_line(updated["title"], 60)
    if updated["later_until"] is None:
        desk.screen.tell(i18n.t("hyg.commands.later", "Brought back “{title}”.", title=title))  # words: draft
    else:
        until = _until_text(str(updated["later_until"]))
        desk.screen.tell(i18n.t("hyg.commands.later.1", "Set aside “{title}” {value2}{value3}.", title=title, value2=until[0].lower(), value3=until[1:]))  # words: draft
    return DONE


async def archive(desk: Desk) -> int:
    want = not desk.args.undo
    session = await _resolve_session(desk, prefer_archived=desk.args.undo)
    updated = await desk.mac.patch(f"/api/sessions/{session['id']}", {"archived": want})
    if "archived_at" not in updated:
        raise HygProblem(_OLD_HELPER)
    title = one_line(updated["title"], 60)
    verb = "Archived" if want else "Restored"
    desk.screen.tell(f"{verb} “{title}”.")  # words: draft
    return DONE


# ------------------------------------------------------------------------ changes


def through_pager(desk: Desk, lines: list[str]) -> None:
    text = "\n".join(lines)
    less = shutil.which("less") if desk.screen.answers_live else None
    if less and len(lines) > shutil.get_terminal_size().lines - 2:
        subprocess.run([less, "-R", "-F", "-X"], input=text.encode(), check=False)
    else:
        desk.screen.tell(text)


async def new_project(desk: Desk) -> int:
    from uuid import uuid4

    route = "/api/project/clone"
    body = {"id": str(uuid4()), "address": desk.args.address, "parent": str(desk.folder)}
    item = await desk.mac.post(route, {**body, "operation": "preview"})
    desk.screen.say(plain(item["address"], strict=True))
    desk.screen.say(plain(item["path"], strict=True))
    if item.get("size") is not None:
        desk.screen.say(hyg_words.clone_size(item["size"]))
    if not await desk.confirm(hyg_words.CLONE_CONFIRM):
        return DONE
    try:
        result = await desk.mac.post(route, {**body, "operation": "fetch"}, limit=1810)
    except (asyncio.CancelledError, HygProblem):
        with contextlib.suppress(HygProblem):
            await desk.mac.post(route, {"operation": "stop", "id": body["id"]})
        raise
    desk.screen.tell(plain(result["path"], strict=True))
    return DONE


async def diff(desk: Desk) -> int:
    session = await desk.session()
    scope = "turn" if desk.args.turn else "main" if desk.args.main else desk.args.commit
    found = await desk.mac.get(f"/api/sessions/{session['id']}/changes", limit=60,
                               params={"scope": scope} if scope else {})
    if scope and found.get("scope") != scope:
        raise HygProblem(hyg_words.AGREED_OLD_HELPER)
    screen = desk.screen
    if not found["is_git_repo"] and found.get("scope") not in ("turn", "session"):
        raise HygProblem(i18n.t("hyg.commands.diff", "{value1} doesn’t use Git, so there are no changes to compare.", value1=folder_of(session)))
    files = found["files"]
    if not files:
        screen.tell(hyg_words.DIFF_EMPTY if scope or not found["is_git_repo"] else i18n.t("hyg.commands.diff.1", "No uncommitted changes in {value1}", value1=folder_of(session)))
        return DONE
    lines: list[str] = []
    groups = found.get("repos") or [{"files": files}]
    for repo in groups:
        if "rel_path" in repo:
            lines.append(screen.bold(plain(repo["rel_path"], strict=True)))
        for file in repo["files"]:
            note = {"??": "new", "A": "new", "D": "removed", "R": "renamed"}.get(file["status"], "")
            lines.append(screen.file_line(file["path"], file["diff"], note))
            if not desk.args.names:
                lines += [*screen.diff(file["diff"]), ""]
    through_pager(desk, lines[:-1] if lines and not lines[-1] else lines)
    return DONE


async def _place(
    desk: Desk, session: dict[str, Any] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The session and where its work stands. Says which one it is, before anything changes."""
    session = session or await desk.session()
    state = await desk.mac.get(f"/api/sessions/{session['id']}/git")
    if not state["is_repo"]:
        raise HygProblem(i18n.t("hyg.commands._place", "{value1} doesn’t use Git.", value1=folder_of(session)))
    branch = f", on {state['branch']}" if state["branch"] else ""
    place = f"{one_line(session['title'], 60)}, {folder_of(session)}{branch}"
    desk.screen.say(desk.screen.dim(place))
    return session, state


async def commit(desk: Desk) -> int:
    session = await desk.session()
    path = f"/api/sessions/{session['id']}"
    if (session.get("work") or {}).get("repos"):
        if desk.args.push:
            raise HygProblem(texts.NOT_OFFERED)
        found = await desk.mac.get(path + "/changes", limit=60)
        selected = [r for r in found.get("repos") or [] if r["files"] and r["is_git_repo"] and not r["read_only"]]
        if not selected:
            raise HygProblem(i18n.t("hyg.commands.commit.3", "Nothing to commit."))
        messages = []
        for r in selected:
            desk.screen.say(one_line(r["rel_path"]))
            for file in r["files"]:
                desk.screen.say(desk.screen.file_line(file["path"], file["diff"]))
            message = desk.args.message or await desk.ask_line("Commit message?", r.get("default_message") or session["title"])
            if not r.get("tip") or not r.get("tree"):
                raise HygProblem(texts.NOT_OFFERED)
            messages.append({
                "repo_id": r["id"], "message": message, "expected_tip": r["tip"], "expected_tree": r["tree"],
            })
        if not await desk.review(i18n.t("hyg.review.commit", "Commit these changes?")):  # words: draft
            return FAILED
        result = await desk.mac.post(path + "/git/commit", {"repo_commits": messages}, limit=900)
        for r in selected:
            rid = r["id"]
            line = result["commits"].get(rid) or result["failed"].get(rid) or texts.NOT_OFFERED
            desk.screen.tell(f"{one_line(r['rel_path'])}  {plain(line)}")
        return FAILED if result["failed"] or not result["commits"] else DONE
    await _place(desk, session)
    files = (await desk.mac.get(f"{path}/changes", limit=60))["files"]
    if not files:
        raise HygProblem(i18n.t("hyg.commands.commit.2", "Nothing to commit."))
    desk.screen.say("\n".join(desk.screen.file_line(f["path"], f["diff"]) for f in files))
    message = desk.args.message or await desk.ask_line("Commit message?", session["title"].rstrip(". "))
    desk.screen.status(i18n.t("hyg.commands.commit", "Committing"))
    made = await desk.mac.post(f"{path}/git/commit", {"message": message, "push": desk.args.push}, limit=900)
    desk.screen.status(None)
    desk.screen.tell(i18n.t("hyg.commands.commit.1", "Committed{value1}: {value2}", value1=' and pushed' if made['pushed'] else '', value2=plain(message.splitlines()[0])))
    return DONE


async def push(desk: Desk) -> int:
    session = await desk.session()
    if repos := (session.get("work") or {}).get("repos"):
        items = []
        for r in repos:
            if (r.get("remote") and not r["read_only"] and r["kind"] != "plain" and
                    (r.get("landing_state") == "merged" or (r.get("changes") or {}).get("commits"))):
                tip = r.get("target_tip") if r.get("landing_state") == "merged" else r.get("tip")
                if not tip:
                    raise HygProblem(texts.NOT_OFFERED)
                items.append({"repo_id": r["id"], "expected_tip": tip})
                desk.screen.say(f"{one_line(r['rel_path'])}  {plain(r['remote'])}")
        if not items:
            raise HygProblem(texts.NOT_OFFERED)
        if not await desk.review(i18n.t("hyg.review.push", "Push these commits?")):  # words: draft
            return FAILED
        result = await desk.mac.post(f"/api/sessions/{session['id']}/push-all", {"repos": items}, limit=900)
        for r in repos:
            if line := result["pushed"].get(r["id"]) or result["refused"].get(r["id"]):
                desk.screen.tell(f"{one_line(r['rel_path'])}  {plain(line)}")
        return FAILED if result["refused"] or not result["pushed"] else DONE
    session, state = await _place(desk, session)
    if not state["remote"]:
        raise HygProblem(i18n.t("hyg.commands.push.2", "This project has no remote to push to."))
    desk.screen.status(i18n.t("hyg.commands.push", "Pushing"))
    await desk.mac.post(f"/api/sessions/{session['id']}/git/push", limit=320)
    desk.screen.status(None)
    desk.screen.tell(i18n.t("hyg.commands.push.1", "Pushed to {value1}", value1=state['remote']))
    return DONE


async def incoming(desk: Desk) -> int:
    session = await desk.session()
    route = f"/api/sessions/{session['id']}/git/incoming"
    item = await desk.mac.get(route, limit=45)
    desk.screen.say(plain(texts.takes_in_first(item["count"], item["branch"]), strict=True))
    if desk.args.take and item["count"]:
        await desk.mac.post(route, item, limit=90)
    return DONE


async def merge(desk: Desk) -> int:
    session, state = await _place(desk)
    if not in_own_copy(session):
        raise HygProblem(i18n.t("hyg.commands.merge.2", "This session works directly in the project folder, so there is nothing to merge."))
    desk.screen.status(i18n.t("hyg.commands.merge", "Merging"))
    made = await desk.mac.post(f"/api/sessions/{session['id']}/git/bring-back", limit=620)
    desk.screen.status(None)
    desk.screen.tell(i18n.t("hyg.commands.merge.1", "Merged {value1} into {value2} in {value3}", value1=count(state['ahead_of_original'], 'commit'), value2=made['into'], value3=short_path(session['copy_of'])))
    return DONE


async def pr(desk: Desk) -> int:
    if desk.args.list or desk.args.show:
        if desk.args.title or desk.args.body or desk.args.draft or (desk.args.list and (desk.args.show or desk.args.session)):
            raise HygProblem(texts.NOT_OFFERED)
        if desk.args.list:
            result = await desk.mac.get("/api/project/requests", params={"path": str(desk.folder), "view": desk.args.list})
            rows = result.get("requests", [])
        else:
            session = await desk.session()
            if repos := (session.get("work") or {}).get("repos"):
                rows = [
                    {**r["request"], "repo_id": r["id"], "rel_path": r["rel_path"]}
                    for r in repos if r.get("request")
                ]
                result = {"requests": rows}
            else:
                result = await desk.mac.get(f"/api/sessions/{session['id']}/request")
                rows = [result["request"]]
        if desk.args.json:
            desk.screen.tell(json.dumps(result, ensure_ascii=False))
        else:
            for row in rows:
                label = one_line(row["rel_path"]) + "  " if row.get("rel_path") else ""
                desk.screen.tell(f"{label}#{row['number']} {plain(row.get('title') or row['url'])}")
        return DONE
    session = await desk.session()
    if repos := (session.get("work") or {}).get("repos"):
        selected = [
            r for r in repos if r.get("remote") and not r["read_only"] and r["kind"] != "plain"
            and (r.get("changes") or {}).get("commits") and (r.get("main") or {}).get("state") != "in_main"
        ]
        if not selected or any(not r.get("tip") for r in selected):
            raise HygProblem(texts.NOT_OFFERED)
        items = []
        for r in selected:
            desk.screen.say(f"{one_line(r['rel_path'])}  {plain(r['remote'])}  {plain(r['tip'][:9])}")
            title = desk.args.title or await desk.ask_line("Pull request title?", session["title"])
            items.append({"repo_id": r["id"], "title": title, "body": desk.args.body or "",
                          "draft": desk.args.draft, "expected_tip": r["tip"]})
        if not await desk.review(i18n.t("hyg.review.pull", "Push these branches and open linked pull requests?")):  # words: draft
            return FAILED
        result = await desk.mac.post(f"/api/sessions/{session['id']}/pull-requests", {"items": items}, limit=900)
        if desk.args.json:
            desk.screen.tell(json.dumps(result, ensure_ascii=False))
        else:
            for r in selected:
                rid = r["id"]
                if pr := result["opened"].get(rid):
                    desk.screen.tell(f"{one_line(r['rel_path'])}  {plain(pr['url'])}")
                if error := result["failed"].get(rid):
                    desk.screen.tell(f"{one_line(r['rel_path'])}  {plain(error)}")
        return FAILED if result["failed"] or not result["opened"] else DONE
    session, state = await _place(desk, session)
    if state["pull_request"]:
        desk.screen.tell(json.dumps(state["pull_request"]) if desk.args.json else state["pull_request"]["url"])
        return DONE
    if not state["can_open_pull_request"]:
        raise HygProblem(i18n.t("hyg.commands.pr.1", "A pull request needs its own branch, a commit on it, and GitHub CLI (gh) signed in."))
    title = desk.args.title or await desk.ask_line("Pull request title?", state["last_commit"] or session["title"])
    desk.screen.status(i18n.t("hyg.commands.pr", "Opening pull request"))
    body = {"title": title, "body": desk.args.body or "", "draft": desk.args.draft}
    made = await desk.mac.post(f"/api/sessions/{session['id']}/git/pull-request", body, limit=400)
    desk.screen.status(None)
    desk.screen.tell(json.dumps(made) if desk.args.json else made["url"])
    return DONE


async def fork(desk: Desk) -> int:
    session = await desk.session()
    path = f"/api/sessions/{session['id']}"
    detail = await desk.mac.get(path)
    if "forks" not in detail:
        raise HygProblem(here("Update Hypergravity on your Mac to use conversation forks."))  # words: draft
    messages, links = detail["messages"], detail["forks"]
    before = getattr(desk.args, "before", None)
    chosen = before or getattr(desk.args, "at", None)
    if not chosen:
        if desk.args.json:
            desk.screen.tell(json.dumps({"messages": messages, "forks": links}, ensure_ascii=False))
        else:
            for m in messages:
                desk.screen.tell(f"{plain(m['id'])}  {m['role']}  {one_line(m['content'], strict=True)}")
            for link in links:
                mark = link.get("message_id") or "start"  # words: draft
                desk.screen.tell(f"{plain(mark)}  →  {plain(link['session_id'])}  {one_line(link['title'])}")
        return DONE
    matches = [m["id"] for m in messages if m["id"].startswith(chosen)]
    if len(matches) != 1:
        raise HygProblem(texts.MESSAGE_GONE)
    body = {"message_id": matches[0]}
    if before:
        body.update(last_id=messages[-1]["id"], files=desk.args.files)
        made = await desk.mac.post(f"{path}/rewind", body, limit=120)
    else:
        made = await desk.mac.post(f"{path}/fork", body, limit=120)
    if desk.args.json:
        desk.screen.tell(json.dumps(made, ensure_ascii=False))
    else:
        desk.screen.tell(f"Fork · {plain(made['fork_id'])}")  # words: draft
        desk.screen.tell(texts.FORK_MEMORY)
        for name in made["kept"]:
            desk.screen.tell(texts.rewind_path(plain(name, strict=True), True))
    return DONE


async def back(desk: Desk) -> int:
    """Puts the files back to how they were before a message."""
    session, _ = await _place(desk)
    path, screen = f"/api/sessions/{session['id']}", desk.screen
    if desk.args.undo:
        await desk.mac.post(f"{path}/restore", {"message_id": "undo"}, limit=120)
        screen.tell(i18n.t("hyg.commands.back.1", "Undone. Files returned to their previous state."))
        return DONE
    before = getattr(desk.args, "before", None)
    if not before and desk.keyboard is None:
        raise NotConfirmed(hyg_words.SURE_MESSAGE)
    messages = (await desk.mac.get(path))["messages"]
    said = [m for m in messages if m["role"] in ("user", "steer")][::-1]
    said = [m for m in said if m["id"] == before] if before else said[:9]
    if not said:
        raise HygProblem(i18n.t("hyg.commands.back.3", "No messages in this session yet."))
    lines = [screen.bold(i18n.t("hyg.commands.back.4", "Restore to before which message?"))]
    lines += [f"{screen.accent(str(n))} {one_line(m['content'], 70)}  {screen.dim(when(m['created_at']))}" for n, m in enumerate(said, 1)]
    if before:
        chosen = said[0]
    else:
        assert desk.keyboard is not None
        screen.say("\n".join(lines), "asked")
        chosen = said[int(await desk.keyboard.key("123456789"[: len(said)])) - 1]
    files = (await desk.mac.get(f"{path}/restore", params={"message_id": chosen["id"]}, limit=40))["files"]
    if not files:
        screen.tell(i18n.t("hyg.commands.back.5", "Files already match that point. Nothing to restore."))
        return DONE
    lines = []
    for file in files:
        fate = screen.bad(i18n.t("hyg.commands.back.6", "removed")) if file["change"] == "removed" else screen.dim(i18n.t("hyg.commands.back.7", "restored"))
        lines.append(f"  {plain(file['path'], strict=True)}  {fate}")
    screen.say("\n".join(lines), "asked")
    if not await desk.review(i18n.t("hyg.review.back", "Restore these files? Commits and conversation won’t change.")):  # words: draft
        return FAILED
    await desk.mac.post(f"{path}/restore", {"message_id": chosen["id"]}, limit=120)
    screen.tell(i18n.t("hyg.commands.back", "Files restored. Undo with hyg back --undo."))
    return DONE


# ------------------------------------------------------------------ this Mac


async def _lm_studio_responding(url: str) -> bool:
    """Whether LM Studio's HTTP server answers at `url`."""
    try:
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as http:
            return (await http.get(f"{url.rstrip('/')}/v1/models")).status_code == 200
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return False


async def status(desk: Desk) -> int:
    mac, tell = desk.mac, desk.screen.tell
    state = await mac.get("/api/status")
    models_data = await mac.get("/api/models")
    names = {m["id"]: m["display_name"] for m in models_data["models"]}
    has_local_models = "engines" in models_data
    settings = await mac.get("/api/models/settings") if has_local_models else {}
    engines = models_data.get("engines") or {}
    has_own = any(isinstance(info, dict) and info.get("there") for info in engines.values())
    run_with = settings.get("run_with") or ("own" if has_own else "lmstudio")
    info = state.get("model") if isinstance(state.get("model"), dict) else None
    if run_with == "own" and has_own:
        tell(here("Models on this Mac run in Hypergravity."))  # words: draft
    else:
        lm_online = bool(state.get("lm_studio_responding", state["lm_studio_online"]))
        if (
            lm_online
            and has_local_models
            and "lm_studio_responding" not in state
            and not (info and info.get("engine") == "lmstudio")
        ):
            server_settings = await mac.get("/api/settings")
            if url := server_settings.get("lm_studio_url"):
                lm_online = await _lm_studio_responding(url)
        if lm_online:
            tell("Models on this computer run in LM Studio.")  # words: draft
        else:
            tell("Models on this computer run in LM Studio, which isn’t responding.")  # words: draft
    if state["loaded_models"]:
        for model in state["loaded_models"]:
            title = (
                info["display_name"]
                if info and info.get("model_id") == model and info.get("display_name")
                else names.get(model, model)
            )
            words = i18n.t("hyg.commands.status.1", "{title} loaded", title=title)
            if used := state.get("model_memory_gb"):
                words += i18n.t("hyg.commands.status.2", ", {value1} in memory", value1=gigabytes(used))
            if moved := state.get("model_moved_out_gb"):
                words += i18n.t("hyg.commands.status.3", ", {value1} moved to disk", value1=gigabytes(moved))
            tell(sentence(words))
    elif info and info.get("state") == "loading":
        title = info.get("display_name") or names.get(info.get("model_id", ""), info.get("model_id", ""))
        line = plain(info.get("line") or "") or "Loading"
        tell(sentence(f"{title} {line[0].lower()}{line[1:]}"))  # words: draft
    else:
        tell("No model loaded.")
    tell(i18n.t("hyg.commands.status", "{value1} of {value2} memory free.", value1=number_of_gigabytes(state['memory_available_gb']), value2=gigabytes(state['memory_total_gb'])))
    if isinstance(hw := state.get("hardware"), dict):
        gpu_name = hw.get("gpu_name")
        vram_total = hw.get("gpu_memory_total_gb")
        vram_avail = hw.get("gpu_memory_available_gb")
        if gpu_name and not hw.get("memory_unified"):
            backend = str(hw.get("gpu_backend") or "").upper()
            label = f"{gpu_name} ({backend})" if backend and backend != "CPU" else str(gpu_name)
            if isinstance(vram_total, (int, float)) and vram_total > 0:
                if isinstance(vram_avail, (int, float)):
                    tell(f"{label}, {number_of_gigabytes(vram_avail)} of {gigabytes(vram_total)} VRAM free.")
                else:
                    tell(f"{label}, {gigabytes(vram_total)} VRAM.")
            else:
                tell(f"{label}.")
    if state["wormhole_url"]:
        tell("Relay connected." if state["wormhole_connected"] else "Relay isn’t responding.")
    else:
        tell("Relay is off. Your iPhone can reach this computer on the same network only.")
    if push_devices := state.get("push_devices") or 0:
        tell(texts.push_ready(push_devices) if state.get("push_ready") else texts.PUSH_WAITING)
    busy = [s for s in await desk.sessions() if s["is_active"] or s["work"]["state"] == "working"]
    for session in busy:
        tell(sentence(f"{short_id(session)}  {one_line(session['title'], 60)}, {plain(session['work']['line'])}"))
    if not busy:
        tell("No sessions working.")
    return DONE


async def agents(desk: Desk) -> int:
    screen, what = desk.screen, desk.args.what
    if what:
        if len(what) == 2 and what[0] in ("install", "update", "check"):
            id = what[1]
            if not re.fullmatch("[a-z]+", id):
                raise HygProblem(_OLD_HELPER)
            if what[0] == "install":
                tab = await desk.mac.post(f"/api/agents/{id}/install", {})
            else:
                release = await desk.mac.get(f"/api/agents/{id}/update")
                if manager := release.get("manager"):
                    screen.tell(f"{id} · {manager}")
                if command := release.get("copy"):
                    screen.tell(f"{id} → {release['latest']}   {command}")
                    return DONE
                if not release.get("latest"):
                    screen.tell(i18n.t("hyg.no_update", "No update found"))  # words: draft
                    return DONE
                screen.tell(f"{id} → {release['latest']}   hyg agents update {id}")
                if what[0] == "check":
                    return DONE
                tab = await desk.mac.post(f"/api/agents/{id}/update", {})
            old = ""
            while True:
                tabs = await desk.mac.get("/api/terminals", params={"session": tab["session_id"]})
                current = next((t for t in tabs["terminals"] if t["id"] == tab["id"]), None)
                if not current:
                    raise HygProblem(_OLD_HELPER)
                tid = tab["id"]
                output = await desk.mac.get(f"/api/terminals/{tid}/log", params={"as_text": True})
                content = plain(output["text"], strict=True)
                if content != old:
                    screen.tell(content.removeprefix(old))
                    old = content
                if current["status"] != "running":
                    break
                await asyncio.sleep(0.5)
            await desk.mac.get("/api/agents?again=true")
            found = next((a for a in await all_agents(desk.mac) if a["id"] == id), None)
            if found and found["state"] != "ready":
                screen.tell(why_not(found))
            return DONE if current.get("exit_code") == 0 and found and found["state"] == "ready" else 1
        if len(what) != 2 or what[0] != "sign-in":
            raise HygProblem(i18n.t("hyg.commands.agents.1", "Invalid arguments. To sign in, run: hyg agents sign-in codex"))
        return await _sign_in(desk, what[1])
    screen.status(i18n.t("hyg.commands.agents", "Checking agents"))
    found = await all_agents(desk.mac)
    offered = (await desk.mac.get("/api/agents", params={"installable": True}))["agents"]
    found.extend(item for item in offered if item["id"] not in {a["id"] for a in found})
    screen.status(None)
    for agent in found:
        title = _agent_title(agent)
        if agent.get("can_check_update"):
            screen.tell(f"{title} {agent['version']}   hyg agents check {agent['id']}")
        if agent["state"] == "missing" and agent.get("install"):
            screen.tell(f"{screen.bold(title)}  hyg agents install {agent['id']}")
            continue
        if agent["state"] != "ready":
            screen.tell(f"{screen.bold(title)}  {why_not(agent).removeprefix(agent['name']).strip()}")
            continue
        words = ["ready", i18n.t("hyg.commands.agents.3", "{value1} plan", value1=agent['plan']) if agent["plan"] else ""]
        words.append(i18n.t("hyg.commands.agents.4", "from the {value1} app", value1=agent['found_in']) if agent["found_in"] else "")
        words.extend(plain(reading(u), strict=True) for u in agent["usage"])
        screen.tell(f"{screen.bold(title)}  {', '.join(w for w in words if w)}")
        if agent["models"]:
            names = ", ".join(m["name"] for m in agent["models"])
            for model in agent["models"]:
                if cost := model.get("fast_description"):
                    screen.tell(f"  {model['name']} · --speed fast · {plain(cost, strict=True)}")
            screen.tell(f"  {screen.dim(f'hyg -a {agent["id"]} -m …: {names}')}")
        for note in agent["notes"]:
            screen.tell(f"  {screen.dim(note)}")
    return DONE


_MAX_SIGN_IN_CHOICES = 8
_REJECTED_422 = "Hypergravity returned error 422."
_LEGACY_AGENTS = frozenset({"claude", "codex", "antigravity"})
_NEWER_AGENTS = frozenset({"opencode", "kiro", "copilot", "grok", "fx", "pi", "muse"})


async def _sign_in_choices(desk: Desk) -> str:
    try:
        available = (await desk.mac.get("/api/agents"))["agents"]
    except HygProblem:
        return "codex, antigravity, or claude"
    choices = [
        str(a["id"])
        for a in available
        if a.get("id") and a["id"] != "local" and a.get("kind") not in ("api", "acp")
    ]
    shown = choices[:_MAX_SIGN_IN_CHOICES]
    if len(choices) > _MAX_SIGN_IN_CHOICES:
        return i18n.t("hyg.commands._sign_in_choices", "{value1}, or another ID from hyg agents", value1=', '.join(shown))
    if len(shown) > 1:
        return f"{', '.join(shown[:-1])}, or {shown[-1]}"
    return shown[0] if shown else "codex, antigravity, or claude"


async def _sign_in(desk: Desk, named: str) -> int:
    """Starts the maker's own way to sign in, and stays until it is done."""
    screen = desk.screen
    wanted = named.strip().lower()
    id = AGENTS.get(wanted, wanted)
    shown_name = plain(named, strict=True)
    from ..models import is_valid_agent_id

    if id == "local" or not is_valid_agent_id(id):
        raise HygProblem(i18n.t("hyg.commands._sign_in.2", "Unknown agent “{shown_name}”. Choose codex, antigravity, or claude.", shown_name=shown_name))
    # From another computer nobody sees a page that opens here.
    on = "phone" if desk.args.code or "SSH_CONNECTION" in os.environ else "mac"
    screen.status(i18n.t("hyg.commands._sign_in", "Requesting sign-in"))
    ticking = asyncio.create_task(_ticks(screen))
    try:
        try:
            agent = await desk.mac.post(f"/api/agents/{id}/sign-in", {"on": on}, limit=60)
        except HygProblem as exc:
            if str(exc) == "Invalid agent ID.":
                options = await _sign_in_choices(desk)
                raise HygProblem(i18n.t("hyg.commands._sign_in.5", "Unknown agent “{shown_name}”. Choose {options}.", shown_name=shown_name, options=options)) from exc
            if (exc.code == "http_error" and exc.status == 422) or (exc.status is None and str(exc) == _REJECTED_422):
                if ":" in id or id in _NEWER_AGENTS:
                    raise HygProblem(_OLD_HELPER) from exc
                if id not in _LEGACY_AGENTS:
                    options = await _sign_in_choices(desk)
                    raise HygProblem(i18n.t("hyg.commands._sign_in.6", "Unknown agent “{shown_name}”. Choose {options}.", shown_name=shown_name, options=options)) from exc
            raise
        shown = None
        while agent["state"] != "ready":
            now = agent["sign_in"]
            if now is None and agent["state"] != "checking":
                raise HygProblem(why_not(agent))
            if now and now["state"] == "failed":
                raise HygProblem(now["line"])
            if now and now["state"] == "waiting" and now != shown:
                shown = now
                screen.say("\n".join(plain(part) for part in (now["line"], now["link"], now["code"]) if part))
                screen.status(i18n.t("hyg.commands._sign_in.3", "Waiting, Ctrl-C to cancel"))
            await asyncio.sleep(1)
            found = (await desk.mac.get("/api/agents?in_view=true"))["agents"]
            agent = next((a for a in found if a["id"] == id), None)
            if agent is None:
                raise HygProblem(i18n.t("hyg.commands._sign_in.4", "{id} isn’t available here.", id=id))
    except asyncio.CancelledError:
        with contextlib.suppress(HygProblem):
            await desk.mac.delete(f"/api/agents/{id}/sign-in")
        raise
    finally:
        ticking.cancel()
        screen.status(None)
    screen.tell(i18n.t("hyg.commands._sign_in.1", "{value1}  ready", value1=screen.bold(_agent_title(agent))))
    return DONE


async def models(desk: Desk) -> int:
    found = (await desk.mac.get("/api/models"))["models"]
    screen = desk.screen
    if not found:
        raise HygProblem(i18n.t("hyg.commands.models", "No models on this computer. Browse models that fit with hyg get."))
    room = max(len(m["display_name"]) for m in found)
    for model in sorted(found, key=lambda m: (not m["loaded"], not _can_load(m), m["display_name"].lower())):
        mark = screen.good("●") if model["loaded"] else screen.dim("○")
        size = gigabytes(model["size_bytes"] / 1024**3) if model["size_bytes"] else ""
        if model.get("line"):
            says = "" if model["state"] == "ready" and model["fit"] == "yes" else model["line"]
        else:
            says = "loaded" if model["loaded"] else "" if model["fits_in_memory"] else "too large for this computer"
        if (helper := model.get("helper")) and helper["state"] == "missing" and _can_load(model):
            says = ", ".join(s for s in (says, f"{helper['line']}: hyg get --helper {model['id']}") if s)
        screen.tell(f"{mark} {model['display_name']:<{room}}  {screen.dim(', '.join(n for n in (size, says) if n))}")
    return DONE


def _can_load(model: dict[str, Any]) -> bool:
    return model.get("state", "ready") in ("ready", "loading", "loaded")


async def _named(desk: Desk) -> dict[str, Any]:
    """The model on this Mac that was named."""
    named = " ".join(desk.args.name)
    model = find_model((await desk.mac.get("/api/models"))["models"], named, "display_name")
    if model is None:
        raise HygProblem(i18n.t("hyg.commands._named", "No model on this computer matches “{named}”. List models with hyg models.", named=named))
    return model


async def load(desk: Desk) -> int:
    model = await _named(desk)
    if not _can_load(model):
        why = plain(model.get("line") or "").rstrip(".")
        raise HygProblem(i18n.t("hyg.commands.load.3", "{value1} can’t be loaded.", value1=model['display_name']) + (f" {why}." if why else ""))
    if not model["fits_in_memory"] and not await desk.confirm(
        i18n.t("hyg.commands.load.4", "{value1} exceeds this computer’s memory. Loading may slow down your computer or fail. Load anyway?", value1=model['display_name'])
    ):
        return FAILED
    await _spare_the_work(desk)
    desk.screen.status(i18n.t("hyg.commands.load", "Loading {value1}", value1=model['display_name']))
    body = {"model_id": model["id"], "context_length": desk.args.context}
    ticking = asyncio.create_task(_ticks(desk.screen))
    try:
        made = await desk.mac.post("/api/models/load", body, limit=900)
    finally:
        ticking.cancel()
        desk.screen.status(None)
    length = made.get("context_length")
    room = i18n.t("hyg.commands.load.2", " Conversation length: {value1}.", value1=_context_label(length)) if length else ""
    desk.screen.tell(i18n.t("hyg.commands.load.1", "{value1} loaded.{room}", value1=model['display_name'], room=room))
    return DONE


async def _ticks(screen: Screen) -> None:
    while True:
        await asyncio.sleep(0.25)
        screen.draw()


async def _spare_the_work(desk: Desk) -> None:
    """A model that goes ends the work that uses it."""
    busy = [s for s in await desk.sessions() if s["is_active"] and s["agent_id"] == "local"]
    if not busy:
        return
    names = [f"“{one_line(s['title'], 60)}”" for s in busy[:3]]
    rest = len(busy) - len(names)
    if rest:
        who = i18n.t("hyg.commands._spare_the_work.1", "{value1}, and {rest} more are", value1=', '.join(names), rest=i18n.number(rest))  # words: draft
    elif len(names) == 1:
        who = f"{names[0]} is"  # words: draft
    elif len(names) == 2:
        who = i18n.t("hyg.commands._spare_the_work.2", "{value1} and {value2} are", value1=names[0], value2=names[1])  # words: draft
    else:
        who = i18n.t("hyg.commands._spare_the_work.3", "{value1}, {value2}, and {value3} are", value1=names[0], value2=names[1], value3=names[2])  # words: draft
    if not await desk.confirm(i18n.t("hyg.commands._spare_the_work.4", "{who} using the loaded model and will stop. Continue?", who=who)):  # words: draft
        raise HygProblem(i18n.t("hyg.commands._spare_the_work", "Nothing was changed."))


async def get(desk: Desk) -> int:
    """Fetches a model by its name, or shows what there is."""
    wanted, screen = " ".join(desk.args.name), desk.screen
    if desk.args.helper:
        model = await _named(desk)
        row = await desk.mac.post("/api/models/helper", {"model_id": model["id"]}, limit=120)
        return await _follow(desk, row["id"])
    if "/" not in wanted:
        screen.status("Searching huggingface.co" if wanted else None)
        try:
            answer = await desk.mac.get("/api/models/search", params={"q": wanted}, limit=60)
        finally:
            screen.status(None)
        if not answer["models"]:
            raise HygProblem(answer["line"])
        for model in answer["models"]:
            says = [gigabytes(model["size_bytes"] / 1024**3), model["note"], model["room_line"]]
            says += [model.get("helper_line")]
            says += [here("on this Mac")] if model["have"] == "yes" else []
            screen.tell(f"{model['display_name']}  {screen.dim(', '.join(s.rstrip('.') for s in says if s))}")
            screen.tell(screen.dim(i18n.t("hyg.commands.get", "  hyg get {value1}", value1=model['repo'])))
        return DONE
    page = re.sub(r"^(https?://)?(huggingface\.co|hf\.co)/", "", wanted).split("/")
    row = await desk.mac.post("/api/models/downloads", {"repo": "/".join(page[:2])}, limit=120)
    return await _follow(desk, row["id"])


async def _follow(desk: Desk, id: str) -> int:
    """Shows a download until it is over. The helper goes on with it when this ends."""
    screen = desk.screen
    try:
        while True:
            rows = (await desk.mac.get("/api/models/downloads"))["downloads"]
            row = next((r for r in rows if r["id"] == id), None)
            if row is None or row["state"] in ("failed", "paused"):
                raise HygProblem(row["line"] if row else "Download canceled.")
            if row["state"] == "done":
                screen.status(None)
                screen.tell(i18n.t("hyg.commands._follow", "{value1} downloaded.", value1=row['display_name']))
                return DONE
            screen.status(", ".join(s for s in (row["line"], row["left_line"]) if s))
            await asyncio.sleep(0.5)
    finally:
        screen.status(None)


async def downloads(desk: Desk) -> int:
    """All downloads, or one of them paused, resumed or cancelled."""
    rows = (await desk.mac.get("/api/models/downloads"))["downloads"]
    do, *name = desk.args.do or [""]
    if not do:
        for row in rows:
            desk.screen.tell(f"{row['display_name']}  {desk.screen.dim(row['line'])}")
        if not rows:
            desk.screen.tell(i18n.t("hyg.commands.downloads.2", "No downloads in progress."))
        return DONE
    if do not in _CHANGES:
        raise HygProblem(i18n.t("hyg.commands.downloads", "Use hyg downloads pause, resume, or cancel followed by a model name."))
    row = find_download(rows, do, " ".join(name))
    if row is None:
        raise HygProblem(i18n.t("hyg.commands.downloads.1", "No matching download. List all with hyg downloads."))
    row = await desk.mac.post(f"/api/models/downloads/{row['id']}", {"do": do}, limit=60)
    desk.screen.tell(f"{row['display_name']}  {desk.screen.dim(row['line'])}")
    return DONE


async def trash(desk: Desk) -> int:
    model = await _named(desk)
    try:
        await desk.mac.post("/api/models/trash", {"model_id": model["id"]}, limit=60)
    except NeedsYes as asked:
        if not await desk.review(str(asked)):
            return FAILED
        await desk.mac.post("/api/models/trash", {"model_id": model["id"], "confirmed": True}, limit=60)
    desk.screen.tell(i18n.t("hyg.commands.trash", "Moved {value1} to the Trash.", value1=model['display_name']))
    return DONE


async def unload(desk: Desk) -> int:
    await _spare_the_work(desk)
    await desk.mac.post("/api/models/unload", limit=120)
    desk.screen.tell(i18n.t("hyg.commands.unload", "Model unloaded"))
    return DONE


async def pair(desk: Desk) -> int:
    # The code is the key to this Mac, so it never goes into a file or to another program.
    if not desk.screen.answers_live:
        raise NotConfirmed(i18n.t("hyg.commands.pair.1", "The QR code is only shown in a terminal."))
    from ..pairing import render_terminal_qr

    # The person sits at the Mac and shows the code to a phone of their own.
    info = await desk.mac.post("/api/pairing", {"kind": "phone", "rights": "all"})
    assert info["pairing_uri"]
    desk.screen.tell(render_terminal_qr(info["pairing_uri"]))
    desk.screen.tell(i18n.t("hyg.commands.pair", "Scan this with Hypergravity on your iPhone. Anyone with this QR code can use this computer."))
    return DONE


async def open_here(desk: Desk) -> int:
    folder = " ".join(desk.args.where)
    if folder:
        desk.args.folder = folder
        open_app(str(desk.folder))
    else:
        open_app()
    return DONE


Command = Callable[[Desk], Awaitable[int]]
