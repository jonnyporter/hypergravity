"""`hyg tools`: web settings, MCP servers, and skills managed by the helper on this Mac."""

from __future__ import annotations

from .. import i18n

import argparse
import json
import re
import shlex
from collections.abc import Awaitable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from .. import words as texts
from ..platform.names import here
from .commands import DONE, FAILED, Desk, reviews
from .mac import HygProblem
from .screen import Screen
from .words import count, one_line, plain

# Continuation lines for `hyg help`. 80 characters in a line at most.
# words: draft
HELP_WITH_TOOLS = """\
Tools
  hyg tools              show web access, MCP servers, and skills
  hyg tools servers      list, add, stop, remove, or retry MCP servers
  hyg tools skills       list discovered skills"""

_OLD_HELPER = here("Update Hypergravity on your Mac to use this command.")
_TOOLS_USAGE = "Use hyg tools, hyg tools skills, or hyg tools servers (list, add, stop, remove, or retry)."  # words: draft
_ADD_NEEDS_TERMINAL = "Run hyg tools servers add in a terminal."  # words: draft
_REMOVE_NEEDS_TERMINAL = "Needs confirmation in a terminal."
_NOTHING_CHANGED = "Nothing changed."
_NO_SERVERS = "No MCP servers added yet"  # words: draft
_NO_SKILLS = "No skills found. Add a folder or place a SKILL.md in a project."  # words: draft
_STDIO_WARNING = (  # words: draft
    here("This command runs on your Mac with your account. "
    "It does not receive your Hypergravity pairing key.")
)
_REMOVE_NOTE = "Stops its connection and deletes saved keys. Existing sessions keep their history."  # words: draft
_ENV_VALUE_CLI = "Don’t pass environment values on the command line. Use --env-key NAME with variable names only."  # words: draft
_HEADER_VALUE_CLI = "Don’t pass header values on the command line. Use --header NAME with the header name only."  # words: draft
_URL_CREDENTIALS = "Web addresses can’t include sign-in credentials."  # words: draft
_LOOKING = "Checking MCP servers and skills"  # words: draft
_SERVER_ACTIONS = frozenset({"stop", "remove", "retry"})
_ADD_ATTRS = ("name", "transport", "url", "command", "server_args", "env_keys", "header_name", "auth", "client_id", "scope", "timeout")
# Matches _HEADER_NAME_RE in tools_store.py so header values fail before reaching the helper.
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$", re.ASCII)
# Matches call timeout bounds in tools_store.py / mcp_client.py.
_MIN_TIMEOUT = 5
_MAX_TIMEOUT = 3600
_WEB_PROVIDERS = {
    "duckduckgo": "DuckDuckGo",
    "custom": "Custom",
}
_STATE_RANK = {
    "sign_in_needed": 0,
    "failed": 0,
    "too_many_tools": 0,
    "connecting": 1,
    "signing_in": 1,
    "ready": 2,
    "off": 3,
    "stopped": 3,
}
_STATE_LABELS = {
    "ready": "Ready",  # words: draft
    "connecting": "Connecting",  # words: draft
    "signing_in": "Waiting for sign-in",  # words: draft
    "sign_in_needed": "Sign-in needed",  # words: draft
    "off": "Off",  # words: draft
    "stopped": "Stopped",  # words: draft
    "failed": "Failed",  # words: draft
    "too_many_tools": "Too many tools",  # words: draft
}
_CUE_LABELS = {
    "commands": "mentions commands",  # words: draft
    "network": "mentions network",  # words: draft
    "outside_files": "mentions outside files",  # words: draft
}
_SOURCE_LABELS = {
    "project": "project",  # words: draft
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "agents": "Agents",
    "hypergravity": "Hypergravity",
    "added": "added folder",  # words: draft
}


def join_arg_values(args: list[str]) -> list[str]:
    """Keeps values like `-y` attached to `--arg` so argparse does not read them as flags."""
    joined: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            joined.extend(args[i:])
            break
        if arg in ("-C", "--folder") and i + 1 < len(args):
            joined.extend(args[i : i + 2])
            i += 2
            continue
        if arg == "--arg" and i + 1 < len(args):
            joined.append(f"--arg={args[i + 1]}")
            i += 2
            continue
        joined.append(arg)
        i += 1
    return joined


def _has_add_flags(args: argparse.Namespace) -> bool:
    return any(getattr(args, attr, None) is not None for attr in _ADD_ATTRS)


def _transport_flags(args: argparse.Namespace) -> tuple[bool, bool]:
    has_http = (
        args.url is not None
        or args.header_name is not None
        or args.client_id is not None
        or args.auth in ("oauth", "header")
    )
    has_stdio = (
        args.command is not None
        or bool(args.server_args)
        or bool(args.env_keys)
        or args.auth == "env"
    )
    return has_http, has_stdio


def _check_header_name(raw: str) -> str:
    if any(ch in raw for ch in (":", "\r", "\n")):
        raise HygProblem(_HEADER_VALUE_CLI)
    header = raw.strip()
    if header and not _HEADER_NAME_RE.fullmatch(header):
        raise HygProblem(_HEADER_VALUE_CLI)
    return header


def _check_url_credentials(raw: str) -> None:
    url = raw.strip()
    if not url:
        return
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise HygProblem(i18n.t("hyg.tools._check_url_credentials", "That web address isn’t valid.")) from exc  # words: draft
    if parts.username is not None or parts.password is not None:
        raise HygProblem(_URL_CREDENTIALS)


def check_tools_args(args: argparse.Namespace) -> None:
    """Rejects bad `hyg tools` subcommands, conflicting flags, and CLI secret values early."""
    what = list(args.what or ())
    if any("=" in item for item in (args.env_keys or ())):
        raise HygProblem(_ENV_VALUE_CLI)
    if args.header_name is not None:
        _check_header_name(args.header_name)
    if args.url is not None:
        _check_url_credentials(args.url)
    if not what or what == ["skills"] or what == ["servers"] or what == ["servers", "list"]:
        if _has_add_flags(args):
            raise HygProblem(_TOOLS_USAGE)
        return
    if what == ["servers", "add"]:
        has_http, has_stdio = _transport_flags(args)
        if args.transport == "http" and has_stdio:
            raise HygProblem(i18n.t("hyg.tools.check_tools_args", "Options for local command servers can’t be used with --transport http."))  # words: draft
        if args.transport == "stdio" and has_http:
            raise HygProblem(i18n.t("hyg.tools.check_tools_args.1", "Options for HTTP servers can’t be used with --transport stdio."))  # words: draft
        if args.transport is None and has_http and has_stdio:
            raise HygProblem(i18n.t("hyg.tools.check_tools_args.2", "Choose either HTTP options or local command options, not both."))  # words: draft
        if args.auth is None and args.header_name is not None and args.client_id is not None:
            raise HygProblem(i18n.t("hyg.tools.check_tools_args.3", "Choose --auth oauth or --auth header when combining --header and --client-id."))  # words: draft
        if args.timeout is not None and not (_MIN_TIMEOUT <= args.timeout <= _MAX_TIMEOUT):
            raise HygProblem(i18n.t("hyg.tools.check_tools_args.4", "Timeout must be between {_MIN_TIMEOUT} and {_MAX_TIMEOUT} seconds.", _MIN_TIMEOUT=_MIN_TIMEOUT, _MAX_TIMEOUT=_MAX_TIMEOUT))  # words: draft
        return
    if len(what) >= 2 and what[0] == "servers" and what[1] in _SERVER_ACTIONS:
        if _has_add_flags(args):
            raise HygProblem(_TOOLS_USAGE)
        if not " ".join(what[2:]).strip():
            action = what[1]
            raise HygProblem(i18n.t("hyg.tools.check_tools_args.5", "Name the server to {action}: hyg tools servers {action_1} ID.", action=action, action_1=action))  # words: draft
        return
    raise HygProblem(_TOOLS_USAGE)


async def _request(call: Awaitable[Any]) -> Any:
    try:
        return await call
    except HygProblem as exc:
        if exc.matches("old_helper", _OLD_HELPER):
            raise HygProblem(texts.UPDATE_FOR_TOOLS) from exc
        raise


def _project_params(desk: Desk) -> dict[str, str]:
    try:
        home: Path | None = Path.home().resolve()
    except OSError:
        home = None
    if getattr(desk.args, "folder", None) is not None:
        folder = desk.folder
        # Passing HOME as a project would duplicate ~/.<agent>/skills as project skills.
        return {"project": str(folder)} if home is None or folder != home else {}
    try:
        cwd = Path.cwd().resolve()
    except OSError:
        return {}
    return {"project": str(cwd)} if cwd.is_dir() and (home is None or cwd != home) else {}


async def _snapshot(desk: Desk, *, include_project: bool = True) -> dict[str, Any]:
    params = (_project_params(desk) or None) if include_project else None
    found = await _request(desk.mac.get("/api/tools", params=params))
    return found if isinstance(found, dict) else {}


def _items(snapshot: dict[str, Any], key: str) -> list[dict[str, Any]]:
    raw = snapshot.get(key)
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _json(desk: Desk, value: Any) -> None:
    desk.screen.tell(json.dumps(value, ensure_ascii=False))


def _sort_servers(servers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        servers,
        key=lambda s: (
            _STATE_RANK.get(str(s.get("state") or "off"), 3),
            str(s.get("name") or s.get("id") or "").lower(),
            str(s.get("id") or ""),
        ),
    )


def _server_summary(servers: list[dict[str, Any]]) -> str:
    if not servers:
        return ""
    active = sum(1 for s in servers if s.get("state") == "ready")
    sign_in = sum(1 for s in servers if s.get("state") == "sign_in_needed")
    failed = sum(1 for s in servers if s.get("state") == "failed")
    too_many = sum(1 for s in servers if s.get("state") == "too_many_tools")
    parts: list[str] = []
    if active:
        parts.append(i18n.t("hyg.tools._server_summary", "{active} ready", active=f'{active:,}'))  # words: draft
    if sign_in:
        parts.append(i18n.t("hyg.tools._server_summary.1", "{sign_in} needing sign-in", sign_in=f'{sign_in:,}'))  # words: draft
    if failed:
        parts.append(i18n.t("hyg.tools._server_summary.2", "{failed} failed", failed=f'{failed:,}'))  # words: draft
    if too_many:
        parts.append(i18n.t("hyg.tools._server_summary.3", "{too_many} with too many tools", too_many=f'{too_many:,}'))  # words: draft
    return ", ".join(parts) if parts else count(len(servers), "server")


def _skills_summary(skills: list[dict[str, Any]]) -> str:
    if not skills:
        return ""
    on = sum(1 for s in skills if s.get("enabled") is not False and not s.get("is_hidden") and not s.get("shadowed_by"))
    hidden = sum(1 for s in skills if s.get("is_hidden"))
    off = sum(1 for s in skills if s.get("enabled") is False and not s.get("is_hidden"))
    shadowed = sum(1 for s in skills if s.get("shadowed_by") and not s.get("is_hidden") and s.get("enabled") is not False)
    parts = [f"{on:,} on"]  # words: draft
    if hidden:
        parts.append(i18n.t("hyg.tools._skills_summary", "{hidden} hidden", hidden=f'{hidden:,}'))  # words: draft
    if off:
        parts.append(i18n.t("hyg.tools._skills_summary.1", "{off} off", off=f'{off:,}'))  # words: draft
    if shadowed:
        parts.append(i18n.t("hyg.tools._skills_summary.2", "{shadowed} shadowed", shadowed=f'{shadowed:,}'))  # words: draft
    return ", ".join(parts)


def _server_mark(screen: Screen, state: str) -> str:
    if state == "ready":
        return screen.good("●")
    if state in ("connecting", "signing_in"):
        return screen.accent("◐")
    if state in ("failed", "sign_in_needed", "too_many_tools"):
        return screen.bad("×")
    return screen.dim("○")


def _server_line(server: dict[str, Any]) -> str:
    if line := server.get("line"):
        return plain(str(line), strict=True)
    state = str(server.get("state") or "off")
    return _STATE_LABELS.get(state, plain(state, strict=True).replace("_", " ").capitalize())


def _print_servers(screen: Screen, servers: list[dict[str, Any]]) -> None:
    if not servers:
        screen.tell(screen.dim(_NO_SERVERS))
        return
    names = [plain(str(s.get("name") or s.get("id") or "server"), strict=True) for s in servers]
    room = max(len(name) for name in names)
    for server, name in zip(servers, names, strict=True):
        state = str(server.get("state") or "off")
        sid = plain(str(server.get("id") or ""), strict=True)
        suffix = f"  {screen.dim(sid)}" if sid else ""
        screen.tell(f"{_server_mark(screen, state)} {name:<{room}}  {screen.dim(_server_line(server))}{suffix}")
        if error := server.get("last_error"):
            screen.tell(f"    {screen.bad(one_line(plain(str(error), strict=True), max(20, screen.width - 6)))}")


def _print_skills(screen: Screen, skills: list[dict[str, Any]], folders: list[dict[str, Any]]) -> None:
    if not skills:
        screen.tell(screen.dim(_NO_SKILLS))
    else:
        names = [plain(str(s.get("name") or s.get("id") or "skill"), strict=True) for s in skills]
        room = max(len(name) for name in names)
        for skill, name in zip(skills, names, strict=True):
            enabled = skill.get("enabled") is not False
            hidden = bool(skill.get("is_hidden"))
            shadowed = bool(skill.get("shadowed_by"))
            mark = screen.good("●") if enabled and not hidden and not shadowed else screen.dim("○")
            scripts = skill.get("script_count")
            count_val = scripts if isinstance(scripts, int) and not isinstance(scripts, bool) else 0
            parts = [count(count_val, "script")]
            raw_cues = skill.get("cues")
            if isinstance(raw_cues, list):
                parts.extend(_CUE_LABELS.get(str(cue), plain(str(cue), strict=True)) for cue in raw_cues)
            source = str(skill.get("source") or "")
            if source:
                parts.append(_SOURCE_LABELS.get(source, plain(source, strict=True)))
            if hidden:
                parts.append("hidden")  # words: draft
            elif not enabled:
                parts.append("off")  # words: draft
            if shadowed:
                parts.append("shadowed")  # words: draft
            detail = screen.dim(", ".join(parts))
            if skill.get("has_unseen"):
                detail += f", {screen.bad(i18n.t("hyg.tools._print_skills", "contains invisible characters"))}"  # words: draft
            screen.tell(f"{mark} {name:<{room}}  {detail}")
            if desc := skill.get("description"):
                screen.tell(f"    {screen.dim(one_line(plain(str(desc), strict=True), max(20, screen.width - 6)))}")
    if line := _folders_line(folders):
        screen.tell(screen.dim(line))


def _folders_line(folders: list[dict[str, Any]]) -> str:
    names = [plain(str(f.get("name") or f.get("path") or ""), strict=True) for f in folders if f.get("name") or f.get("path")]
    if not names:
        return ""
    if len(names) == 1:
        return i18n.t("hyg.tools._folders_line.1", "Checked {value1}.", value1=names[0])  # words: draft
    if len(names) == 2:
        return i18n.t("hyg.tools._folders_line.2", "Checked {value1} and {value2}.", value1=names[0], value2=names[1])  # words: draft
    return i18n.t("hyg.tools._folders_line", "Checked {value1}, {value2}, and {value3} more.", value1=names[0], value2=names[1], value3=f'{len(names) - 2:,}')  # words: draft


def _print_web(screen: Screen, web: dict[str, Any]) -> None:
    screen.tell(screen.bold(i18n.t("hyg.tools._print_web", "Web access")))  # words: draft
    state = "On" if web.get("enabled") else "Off"
    provider = str(web.get("provider") or "duckduckgo")
    provider_label = _WEB_PROVIDERS.get(provider, plain(provider, strict=True).replace("_", " ").capitalize())
    parts = [state, provider_label]
    if provider == "custom" and (url := web.get("custom_url")):
        parts.append(plain(str(url), strict=True))
    if web.get("has_secret"):
        parts.append("key saved")  # words: draft
    screen.tell("  " + ", ".join(parts))
    allowed = web.get("allowed_domains") if isinstance(web.get("allowed_domains"), list) else []
    if allowed:
        shown = ", ".join(plain(str(d), strict=True) for d in allowed)
        screen.tell(screen.dim(i18n.t("hyg.tools._print_web.1", "  Allowed domains: {shown}", shown=shown)))  # words: draft
    blocked = web.get("blocked_domains") if isinstance(web.get("blocked_domains"), list) else []
    if blocked:
        shown = ", ".join(plain(str(d), strict=True) for d in blocked)
        screen.tell(screen.dim(i18n.t("hyg.tools._print_web.2", "  Blocked domains: {shown}", shown=shown)))  # words: draft


def _heading(screen: Screen, title: str, trailing: str) -> str:
    return f"{screen.bold(title)}  {screen.dim(trailing)}" if trailing else screen.bold(title)


async def _overview(desk: Desk) -> int:
    snapshot = await _snapshot(desk)
    if desk.args.json:
        _json(desk, snapshot)
        return DONE
    screen = desk.screen
    if snapshot.get("is_looking"):
        screen.say(screen.dim(_LOOKING))
    web = snapshot.get("web") if isinstance(snapshot.get("web"), dict) else {}
    servers = _sort_servers(_items(snapshot, "servers"))
    skills = _items(snapshot, "skills")
    folders = _items(snapshot, "skill_folders")
    _print_web(screen, web)
    screen.tell("")
    screen.tell(_heading(screen, "MCP servers", _server_summary(servers)))  # words: draft
    _print_servers(screen, servers)
    screen.tell("")
    screen.tell(_heading(screen, "Skills", _skills_summary(skills)))  # words: draft
    _print_skills(screen, skills, folders)
    return DONE


async def _list_servers(desk: Desk) -> int:
    snapshot = await _snapshot(desk)
    servers = _sort_servers(_items(snapshot, "servers"))
    if desk.args.json:
        _json(desk, servers)
        return DONE
    if snapshot.get("is_looking"):
        desk.screen.say(desk.screen.dim(_LOOKING))
    _print_servers(desk.screen, servers)
    return DONE


async def _list_skills(desk: Desk) -> int:
    snapshot = await _snapshot(desk)
    skills = _items(snapshot, "skills")
    folders = _items(snapshot, "skill_folders")
    if desk.args.json:
        _json(desk, skills)
        return DONE
    if snapshot.get("is_looking"):
        desk.screen.say(desk.screen.dim(_LOOKING))
    _print_skills(desk.screen, skills, folders)
    return DONE


def _find_server(servers: list[dict[str, Any]], named: str) -> dict[str, Any]:
    wanted = named.strip()
    lower = wanted.lower()
    with_id = [s for s in servers if isinstance(s.get("id"), str) and s["id"]]
    found = [s for s in with_id if s["id"] == wanted]
    found = found or [s for s in with_id if s["id"].lower() == lower]
    found = found or [s for s in with_id if str(s.get("name") or "").lower() == lower]
    found = found or [s for s in with_id if lower in str(s.get("name") or "").lower() or lower in s["id"].lower()]
    if not found:
        raise HygProblem(i18n.t("hyg.tools._find_server", "No MCP server matches “{value1}”. List all with hyg tools servers.", value1=plain(wanted, strict=True)))  # words: draft
    if len(found) > 1:
        lines = "\n".join(
            f"  {plain(str(s['id']), strict=True)}  {plain(str(s.get('name') or s['id']), strict=True)}"
            for s in found[:8]
        )
        raise HygProblem(i18n.t("hyg.tools._find_server.1", "{value1} match. Specify one by its ID:\n{lines}", value1=count(len(found), 'server'), lines=lines))  # words: draft
    return found[0]


async def _ask_required(desk: Desk, prompt: str, error: str) -> str:
    if desk.keyboard is None:
        raise HygProblem(error)
    desk.screen.say(desk.screen.bold(prompt))
    try:
        answer = (await desk.keyboard.line(or_empty=True)).strip()
    except EOFError as exc:
        raise HygProblem(_NOTHING_CHANGED) from exc
    if not answer:
        raise HygProblem(error)
    return answer


async def _ask_optional(desk: Desk, prompt: str, default: str = "") -> str:
    if desk.keyboard is None:
        return default
    try:
        if default:
            return (await desk.ask_line(prompt, default)).strip()
        desk.screen.say(desk.screen.bold(prompt))
        return (await desk.keyboard.line(or_empty=True)).strip()
    except EOFError as exc:
        raise HygProblem(_NOTHING_CHANGED) from exc


async def _add_server(desk: Desk) -> int:
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(_ADD_NEEDS_TERMINAL)
    args = desk.args
    project_folder = desk.folder if (args.folder is not None or args.scope == "project") else None
    # Probe the helper up front so older versions fail before prompting.
    await _snapshot(desk, include_project=False)
    has_http, has_stdio = _transport_flags(args)

    name = (
        args.name.strip()
        if args.name is not None
        else await _ask_required(desk, "Server name?", "Enter a server name.")  # words: draft
    )
    if not name:
        raise HygProblem(i18n.t("hyg.tools._add_server", "Enter a server name."))  # words: draft

    transport = args.transport or ("http" if has_http else "stdio" if has_stdio else None)
    if transport is None:
        transport = (await _ask_optional(desk, "Transport (http or stdio)?", "http")).lower()  # words: draft
    if transport not in ("http", "stdio"):
        raise HygProblem(i18n.t("hyg.tools._add_server.1", "Choose http or stdio."))  # words: draft

    has_endpoint = args.url is not None if transport == "http" else args.command is not None
    # Skip optional prompts only when both name and endpoint were passed on the command line.
    skip_optional = args.name is not None and has_endpoint

    body: dict[str, Any] = {"name": name, "transport": transport}
    if transport == "http":
        url = (
            args.url.strip()
            if args.url is not None
            else await _ask_required(desk, "Server address (https://...)?", "Enter a server address.")  # words: draft
        )
        if not url:
            raise HygProblem(i18n.t("hyg.tools._add_server.3", "Enter a server address."))  # words: draft
        _check_url_credentials(url)
        body["url"] = url
        auth = args.auth
        if auth is None:
            if args.header_name is not None:
                default_auth = "header"
            elif args.client_id is not None:
                default_auth = "oauth"
            else:
                default_auth = "none"
            auth = (
                default_auth
                if skip_optional
                else (await _ask_optional(desk, "Sign-in (none, oauth, or header)?", default_auth)).lower()  # words: draft
            )
        if auth not in ("none", "oauth", "header"):
            raise HygProblem(i18n.t("hyg.tools._add_server.4", "Choose none, oauth, or header."))  # words: draft
        body["auth_kind"] = auth
        if args.header_name is not None:
            header = _check_header_name(args.header_name)
            if auth == "header" and not header:
                raise HygProblem(i18n.t("hyg.tools._add_server.7", "Enter a header name."))  # words: draft
            body["header_name"] = header
        elif auth == "header":
            header = _check_header_name(await _ask_required(desk, "Header name?", "Enter a header name."))  # words: draft
            if not header:
                raise HygProblem(i18n.t("hyg.tools._add_server.10", "Enter a header name."))  # words: draft
            body["header_name"] = header
        if args.client_id is not None:
            if args.client_id.strip():
                body["client_id"] = args.client_id.strip()
        elif auth == "oauth" and not skip_optional:
            if client_id := await _ask_optional(desk, "OAuth client ID (optional)?"):  # words: draft
                body["client_id"] = client_id
    else:
        command = (
            args.command.strip()
            if args.command is not None
            else await _ask_required(desk, "Command?", "Enter a command.")  # words: draft
        )
        if not command:
            raise HygProblem(i18n.t("hyg.tools._add_server.5", "Enter a command."))  # words: draft
        body["command"] = command
        if args.server_args is not None:
            body["args"] = list(args.server_args)
        elif not skip_optional:
            raw_args = await _ask_optional(desk, "Arguments (optional)?")  # words: draft
            try:
                body["args"] = shlex.split(raw_args) if raw_args else []
            except ValueError as exc:
                raise HygProblem(i18n.t("hyg.tools._add_server.11", "Couldn’t parse arguments. Check your quotes.")) from exc  # words: draft
        if args.env_keys is not None:
            body["env_keys"] = list(args.env_keys)
        elif not skip_optional:
            raw_env = await _ask_optional(desk, "Environment keys (optional, names only)?")  # words: draft
            keys = [item for item in raw_env.replace(",", " ").split() if item]
            if any("=" in item for item in keys):
                raise HygProblem(_ENV_VALUE_CLI)
            body["env_keys"] = keys
        body["auth_kind"] = args.auth or ("env" if body.get("env_keys") else "none")

    default_scope = "project" if args.folder is not None else "global"
    scope = args.scope
    if scope is None:
        scope = (
            default_scope
            if skip_optional
            else (await _ask_optional(desk, "Scope (global or project)?", default_scope)).lower()  # words: draft
        )
    if scope not in ("global", "project"):
        raise HygProblem(i18n.t("hyg.tools._add_server.2", "Choose global or project."))  # words: draft
    body["scope"] = scope
    if scope == "project":
        body["projects"] = [str(project_folder or desk.folder)]
    if args.timeout is not None:
        body["timeout_seconds"] = args.timeout

    shown_name = plain(name, strict=True)
    if transport == "stdio":
        desk.screen.say(desk.screen.bad(_STDIO_WARNING), "asked")
        preview = " ".join(shlex.quote(part) for part in (body["command"], *body.get("args", ())))
        desk.screen.say(f"  {plain(preview, strict=True)}", "asked")
        if body.get("env_keys"):
            env_shown = ", ".join(plain(k, strict=True) for k in body["env_keys"])
            desk.screen.say(desk.screen.dim(i18n.t("hyg.tools._add_server.8", "  Environment keys: {env_shown}", env_shown=env_shown)), "asked")  # words: draft
        question = i18n.t("hyg.tools._add_server.12", "Add and start {shown_name}?", shown_name=shown_name)  # words: draft
    else:
        desk.screen.say(f"  {plain(body['url'], strict=True)}", "asked")
        question = i18n.t("hyg.tools._add_server.13", "Add and connect to {shown_name}?", shown_name=shown_name)  # words: draft
    if not await desk.review(question):
        desk.screen.say(desk.screen.dim(_NOTHING_CHANGED))
        return FAILED

    created = await _request(desk.mac.post("/api/tools/servers", body, limit=60))
    if args.json:
        _json(desk, created)
        return DONE
    shown = created if isinstance(created, dict) else body
    _print_servers(desk.screen, [shown])
    if shown.get("auth_kind") == "oauth":
        desk.screen.say(desk.screen.dim(i18n.t("hyg.tools._add_server.6", "Sign in from This computer, Tools in Hypergravity to finish connecting.")))  # words: draft
    elif shown.get("auth_kind") in ("header", "env") or shown.get("env_keys"):
        desk.screen.say(desk.screen.dim(i18n.t("hyg.tools._add_server.9", "Add keys under This computer, Tools in Hypergravity.")))  # words: draft
    return DONE


async def _stop_server(desk: Desk, target: str) -> int:
    server = _find_server(_items(await _snapshot(desk, include_project=False), "servers"), target)
    encoded = quote(str(server["id"]), safe="")
    updated = await _request(desk.mac.post(f"/api/tools/servers/{encoded}/stop", limit=60))
    if desk.args.json:
        _json(desk, updated)
        return DONE
    _print_servers(desk.screen, [updated if isinstance(updated, dict) else server])
    return DONE


async def _remove_server(desk: Desk, target: str) -> int:
    server = _find_server(_items(await _snapshot(desk, include_project=False), "servers"), target)
    if desk.keyboard is None and not reviews(desk):
        raise HygProblem(_REMOVE_NEEDS_TERMINAL)
    shown_name = plain(str(server.get("name") or server["id"]), strict=True)
    desk.screen.say(desk.screen.dim(_REMOVE_NOTE), "asked")
    if not await desk.review(i18n.t("hyg.tools._remove_server.1", "Remove {shown_name} server?", shown_name=shown_name)):  # words: draft
        desk.screen.say(desk.screen.dim(_NOTHING_CHANGED))
        return FAILED
    encoded = quote(str(server["id"]), safe="")
    deleted = await _request(desk.mac.delete(f"/api/tools/servers/{encoded}"))
    if desk.args.json:
        _json(desk, deleted)
        return DONE
    desk.screen.tell(i18n.t("hyg.tools._remove_server", "Removed {shown_name} server.", shown_name=shown_name))  # words: draft
    return DONE


async def _retry_server(desk: Desk, target: str) -> int:
    server = _find_server(_items(await _snapshot(desk, include_project=False), "servers"), target)
    encoded = quote(str(server["id"]), safe="")
    updated = await _request(desk.mac.post(f"/api/tools/servers/{encoded}/retry", limit=60))
    shown = updated if isinstance(updated, dict) else {}
    if desk.args.json:
        _json(desk, shown)
    else:
        _print_servers(desk.screen, [shown])
    return DONE if shown.get("state") in ("ready", "too_many_tools") else FAILED


async def tools(desk: Desk) -> int:
    check_tools_args(desk.args)
    what = list(desk.args.what or ())
    if not what:
        return await _overview(desk)
    if what == ["skills"]:
        return await _list_skills(desk)
    if what == ["servers"] or what == ["servers", "list"]:
        return await _list_servers(desk)
    if what == ["servers", "add"]:
        return await _add_server(desk)
    target = " ".join(what[2:]).strip()
    if what[1] == "stop":
        return await _stop_server(desk, target)
    if what[1] == "remove":
        return await _remove_server(desk, target)
    if what[1] == "retry":
        return await _retry_server(desk, target)
    raise HygProblem(_TOOLS_USAGE)
