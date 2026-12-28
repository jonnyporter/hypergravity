"""Less frequent actions shared with the apps. Only named operations are accepted."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import textwrap
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from . import words
from .commands import DONE, FAILED, Desk
from .mac import HygProblem


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    name: str
    required: str = ""
    optional: str = ""

    @property
    def fields(self) -> list[str]:
        return self.required.split() + self.optional.split()

    @property
    def ids(self) -> list[str]:
        return re.findall(r"{(\w+)}", self.path)


_ROUTES = (
    Route("GET", "/api/agents/mcp", "connections show"),
    Route("GET", "/api/devices", "devices list"),
    Route("GET", "/api/devices/me", "devices me"),
    Route("GET", "/api/env/kept", "environment kept"),
    Route("GET", "/api/files/archive", "files archive", "path", "offset limit"),
    Route("GET", "/api/files/archive/entry", "files member", "path member"),
    Route("GET", "/api/files/dropped", "files dropped"),
    Route("GET", "/api/files/folder", "files folder", "", "path"),
    Route("GET", "/api/files/names", "files names", "", "query limit"),
    Route("GET", "/api/files/raw", "files raw", "path"),
    Route("GET", "/api/files/words", "files words", "query", "case regex whole limit"),
    Route("GET", "/api/glance", "glance"),
    Route("GET", "/api/guests", "guests list"),
    Route("GET", "/api/hosts", "hosts list"),
    Route("GET", "/api/models/loading", "models loading"),
    Route("GET", "/api/models/suggested", "models suggested"),
    Route("GET", "/api/pending", "pending"),
    Route("GET", "/api/projects/dictionary", "dictionary project"),
    Route("GET", "/api/sessions/{session_id}/dictionary", "dictionary session"),
    Route("GET", "/api/sessions/{session_id}/file", "session file", "path"),
    Route("GET", "/api/terminals/{terminal_id}/log", "terminals log", "", "tail_bytes"),
    Route("GET", "/api/tools/servers/{id}", "servers show"),
    Route("GET", "/api/tools/skills/{id}", "skills show", "", "project"),
    Route("GET", "/api/workers/runs", "workers runs", "", "agent path days limit offset"),
    Route("GET", "/api/workspaces", "folders list", "", "path"),
    Route("GET", "/api/workspaces/starters", "folders starters", "path"),
    Route("GET", "/api/workspaces/suggested", "folders suggested"),
    Route("DELETE", "/api/agents/accounts/{id}", "accounts remove"),
    Route("DELETE", "/api/agents/acp/{id}", "acp remove"),
    Route("DELETE", "/api/agents/endpoints/{id}", "endpoints remove"),
    Route("DELETE", "/api/devices/{device_id}", "devices remove"),
    Route("DELETE", "/api/files/dropped/{id}", "files forget"),
    Route("DELETE", "/api/guests/{guest_id}", "guests remove"),
    Route("DELETE", "/api/hosts/{kind}/sign-in", "hosts cancel"),
    Route("DELETE", "/api/imports/index", "imports clear"),
    Route("DELETE", "/api/models/places", "models forget", "path"),
    Route("DELETE", "/api/pairing", "devices cancel"),
    Route("DELETE", "/api/places/{place_id}", "places forget"),
    Route("DELETE", "/api/places/{place_id}/helper", "places uninstall"),
    Route("DELETE", "/api/places/{place_id}/ports/{tunnel_id}", "places close"),
    Route("DELETE", "/api/rules/suggestions/{suggestion_id}", "rules forget"),
    Route("DELETE", "/api/rules/{rule_id}", "rules delete", "", "remove_file"),
    Route("DELETE", "/api/sessions/{session_id}", "session delete"),
    Route("DELETE", "/api/sessions/{session_id}/comments/{cid}", "comments delete"),
    Route("DELETE", "/api/tools/servers/{id}/sign-in", "servers cancel"),
    Route("DELETE", "/api/tools/skill-folders", "skills forget", "path"),
    Route(
        "PATCH", "/api/agents/endpoints/{id}", "endpoints edit",
        "", "name protocol base_url default_model extra_models clear_key replace_key",
    ),
    Route("PATCH", "/api/agents/mcp", "connections set", "enabled"),
    Route("PATCH", "/api/devices/{device_id}", "devices edit", "", "rights allow_terminal"),
    Route(
        "PATCH", "/api/groups/{group_id}", "groups edit",
        "", "title target agent_mode sandbox_policy reasoning_effort parts",
    ),
    Route("PATCH", "/api/models/settings", "models set", "", "idle_minutes folder keep_read_gb run_with"),
    Route("PATCH", "/api/project/issues/{number}", "issues edit", "", "tracker state labels"),
    Route("PATCH", "/api/rules/{rule_id}", "rules edit", "spec expected_hash"),
    Route("PATCH", "/api/sessions/{session_id}/comments/{cid}", "comments edit", "body"),
    Route("PATCH", "/api/sessions/{session_id}/parts/include", "parts include", "path part_id included"),
    Route(
        "PATCH", "/api/settings", "settings set",
        "", "default_workspace default_model lm_studio_url relay_enabled",
    ),
    Route(
        "PATCH", "/api/tools/servers/{id}", "servers edit",
        "", "name transport command args env_keys url header_name auth_kind client_id scope projects timeout_seconds enabled tool_policies",
    ),
    Route("PATCH", "/api/tools/skills/{id}", "skills edit", "", "project enabled is_hidden scope projects"),
    Route("PATCH", "/api/tools/web", "web set", "", "enabled provider custom_url allowed_domains blocked_domains"),
    Route("POST", "/api/agents/accounts", "accounts add", "kind label"),
    Route("POST", "/api/agents/acp", "acp add", "name command", "args"),
    Route(
        "POST", "/api/agents/endpoints", "endpoints add",
        "name protocol base_url default_model", "extra_models",
    ),
    Route("POST", "/api/agents/endpoints/{id}/test", "endpoints test"),
    Route("POST", "/api/agents/mcp/requests/{id}", "connections decide", "decision", "answer"),
    Route("POST", "/api/agents/mcp/rotate", "connections rotate"),
    Route("POST", "/api/env/kept/{id}/back", "environment restore", "", "names"),
    Route("POST", "/api/env/make", "environment make", "", "path"),
    Route("POST", "/api/env/paste", "environment paste", "path", "replaces"),
    Route("POST", "/api/files/delete", "files delete", "path"),
    Route("POST", "/api/files/dropped/{id}/back", "files restore"),
    Route("POST", "/api/files/new", "files new", "path", "text is_folder"),
    Route("POST", "/api/files/rename", "files rename", "path to"),
    Route("POST", "/api/files/undo", "files undo", "undo"),
    Route(
        "POST", "/api/groups", "groups new",
        "title parts", "target source_session_id agent_mode sandbox_policy reasoning_effort",
    ),
    Route("POST", "/api/hosts/{kind}/sign-in", "hosts sign-in"),
    Route("POST", "/api/hosts/{kind}/token", "hosts token", "", "account url clear"),
    Route("POST", "/api/lmstudio/start", "studio start"),
    Route("POST", "/api/models/load/cancel", "models cancel"),
    Route("POST", "/api/models/places", "models add", "path"),
    Route("POST", "/api/pairing/rotate", "devices reset"),
    Route("POST", "/api/places/mac", "places pair"),
    Route("POST", "/api/places/{place_id}/ports", "places forward", "port", "session_id"),
    Route(
        "POST", "/api/project/actions", "actions add",
        "name command", "preview_url run_on_create async stop_on_settle run_on_settle auto_open_preview",
    ),
    Route("POST", "/api/project/issues", "issues new", "title", "tracker body labels"),
    Route("POST", "/api/project/issues/{number}/link-pr", "issues link", "pr_url", "tracker"),
    Route("POST", "/api/project/publish", "publish", "name visibility", "host_account"),
    Route("POST", "/api/requests/open", "requests open", "number", "own_copy"),
    Route(
        "POST", "/api/rules/suggestions", "rules propose",
        "source target sentence", "draft_content fingerprint evidence",
    ),
    Route("POST", "/api/rules/{rule_id}/hook/rotate", "rules rotate"),
    Route("POST", "/api/secrets/{id}", "secret answer", "", "refuse"),
    Route("POST", "/api/sessions/{session_id}/comments", "comments add", "path body", "line side excerpt"),
    Route("POST", "/api/sessions/{session_id}/git/branch", "session branch", "name"),
    Route("POST", "/api/sessions/{session_id}/git/draft", "session draft", "kind"),
    Route("POST", "/api/sessions/{session_id}/messages", "session send", "", "content"),
    Route("POST", "/api/sessions/{session_id}/parts/undo", "parts undo", "path part_id", "expected_hash"),
    Route(
        "POST", "/api/sessions/{session_id}/request/{action}", "requests act",
        "", "head_sha thread_id body enabled reviewers base",
    ),
    Route("POST", "/api/sessions/{session_id}/reset-care", "session reset-care"),
    Route("POST", "/api/sessions/{session_id}/suggestions/{sid}", "session suggestion", "action"),
    Route("POST", "/api/sessions/{session_id}/undo-delete", "session restore"),
    Route("POST", "/api/simulators/boot", "simulators boot", "", "udid confirm_second"),
    Route("POST", "/api/simulators/{udid}/tap", "simulators tap", "x y", "text"),
    Route("POST", "/api/terminals/{terminal_id}/excerpt", "terminals excerpt", "", "text lines"),
    Route("POST", "/api/tools/servers/{id}/secret", "servers key", "", "header env"),
    Route("POST", "/api/tools/servers/{id}/sign-in", "servers sign-in"),
    Route("POST", "/api/tools/skill-folders", "skills add", "path"),
    Route("POST", "/api/tools/web/secret", "web key", "", "clear"),
    Route("PUT", "/api/files/save", "files save", "path based_on"),
    Route("PUT", "/api/sessions/{session_id}/fine", "parts fine", "path content_hash fine"),
)
_BY_NAME = {r.name: r for r in _ROUTES}
_BY_NAME["places mac"] = _BY_NAME["places pair"]
_GROUPS = {name.split()[0] for name in _BY_NAME}
_EXISTING = {"actions", "workers", "models", "rules", "places"}
_BOOLEAN = {
    "included", "fine", "enabled", "own_copy", "run_on_create", "async", "stop_on_settle", "run_on_settle",
    "auto_open_preview", "case", "regex", "whole", "is_folder", "refuse", "confirm_second",
    "allow_terminal", "is_hidden", "relay_enabled", "remove_file", "clear_key", "replace_key", "clear",
}
_INTEGER = {"number", "line", "days", "limit", "offset", "lines", "tail_bytes", "idle_minutes", "keep_read_gb", "timeout_seconds", "port"}
_LIST = {
    "labels", "reviewers", "names", "replaces", "args", "env_keys", "projects", "allowed_domains",
    "blocked_domains", "extra_models",
}
_JSON = {"parts", "spec", "evidence", "tool_policies"}
_PRIVATE = {
    "environment paste": "text", "secret answer": "value", "hosts token": "token",
    "servers key": "value", "web key": "key", "places pair": "uri", "endpoints add": "api_key",
}
_LOCAL = {
    "accounts add", "endpoints edit", "endpoints add", "acp add", "hosts token", "models set", "models add",
    "rules forget", "servers key", "settings set", "skills add", "web key",
}
_REQUESTS = ("merge", "squash", "ready", "close", "reopen", "auto_merge", "reply", "reviewers", "watch", "update_base")
_CHOICES = {
    "auth_kind": ("none", "oauth", "header", "env"), "provider": ("duckduckgo", "custom"),
    "source": ("correction", "agent"),
    "rights": ("look", "answer", "all"), "decision": ("approve", "reject"),
    "run_with": ("own", "lmstudio"), "protocol": ("openai", "anthropic"),
    "scope": ("global", "project"), "transport": ("http", "stdio"),
    "visibility": ("private", "public"), "state": ("open", "closed"), "action": ("accept", "dismiss"),
    "side": ("new", "old", "context"),
    "sandbox_policy": ("workspace", "read_only", "unrestricted"),
}
_PROJECT = {"requests open", "publish", "actions add", "dictionary project"}


def _boolean(value: str) -> bool:
    if value not in ("true", "false"):
        raise ValueError
    return value == "true"


def _flag(field: str) -> str:
    return "--" + field.replace("_", "-")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse errors can repeat a private argument.
        raise HygProblem(words.more_usage(self.prog.split()[1]))


def _parser(route: Route) -> _Parser:
    parser = _Parser(prog="hyg " + route.name, add_help=False, allow_abbrev=False)
    if "folder" not in route.fields:
        parser.add_argument("-C", dest="folder")
    if route.name != "files raw":
        parser.add_argument("--json", action="store_true")
    else:
        parser.set_defaults(json=False)
    if route.name.split()[0] in ("files", "environment"):
        parser.add_argument("--session", nargs=1)
    if route.name in ("rules rotate", "rules edit"):
        parser.add_argument("--key-file", required=route.name == "rules rotate")
    if route.name == "session send":
        parser.add_argument("--image", action="append", default=[])
    for field in route.ids:
        if field == "session_id" and route.name != "session restore":
            parser.add_argument("--session", nargs=1, required=route.name in {"session delete", "session send"})
        else:
            parser.add_argument(field, choices=_REQUESTS if field == "action" else None)
    for field in route.fields:
        options: dict[str, Any] = {"required": field in route.required.split()}
        if field in _CHOICES:
            options.update(choices=_CHOICES[field])
        elif field == "agent_mode":
            options.update(action=words.ModeChoice, bypass=False)
        elif field == "target" and route.name == "rules propose":
            options.update(choices=("agents_md", "claude_md", "rule"))
        elif field == "kind" and route.name == "session draft":
            options.update(choices=("commit", "pull_request", "branch"))
        elif field in _BOOLEAN:
            options.update(type=_boolean, metavar="true|false")
        elif field in _INTEGER:
            options.update(type=int)
        elif field in ("x", "y"):
            options.update(type=float)
        elif field in _LIST:
            options.update(action="append")
        elif field in _JSON:
            options.update(type=json.loads, metavar="JSON")
        parser.add_argument(_flag(field), **options)
    return parser


def help_for(argv: list[str]) -> str | None:
    if not argv or argv[0] not in _GROUPS:
        return None
    query = " ".join(argv)
    items = [r for r in _ROUTES if r.name == query or r.name.startswith(query + " ")]
    lines = [words.MORE_FLAGS]
    if any(r.method != "GET" for r in items):
        lines.append(words.SURE_HELP)
    for route in sorted(items or [r for r in _ROUTES if r.name.split()[0] == argv[0]], key=lambda r: r.name):
        usage = _parser(route).format_usage().split(" ", 1)[-1]
        lines.append(textwrap.fill(" ".join(usage.split()), width=78, subsequent_indent="    "))
    if query in ("session", "session send"):
        lines.append(textwrap.fill(words.MORE_IMAGE, width=78))
    if query in ("groups", "groups new", "groups edit"):
        lines.append(textwrap.fill(words.MORE_GROUPS, width=78))
    if query.split()[0] in ("files", "environment", "secret"):
        lines.append(textwrap.fill(words.MORE_INPUT, width=78))
    if any(name.startswith(query) for name in _PRIVATE) or query == "endpoints edit":
        lines.append(textwrap.fill(words.MORE_SECRET, width=78))
    if query in ("rules", "rules rotate", "rules edit"):
        lines.append(textwrap.fill(words.MORE_HOOK, width=78))
    if query in ("files", "files raw"):
        lines.append(textwrap.fill(words.RAW_OUTPUT, width=78))
    return "\n".join(lines)


def read_action(argv: list[str]) -> argparse.Namespace | None:
    if not argv or argv[0] not in _GROUPS:
        return None
    route = _BY_NAME.get(" ".join(argv[:2])) or _BY_NAME.get(argv[0])
    if not route:
        if argv[0] in _EXISTING:
            return None
        raise HygProblem(words.more_usage(argv[0]))
    args = _parser(route).parse_args(argv[len(route.name.split()):])
    for field in route.ids:
        if (value := getattr(args, field, None)) is not None:
            if not value.strip() or value in (".", "..") or any(c in value for c in "/\\%") or not value.isprintable():
                raise HygProblem(words.more_usage(argv[0]))
    if route.method == "PATCH" and not any(getattr(args, key) is not None for key in route.fields):
        raise HygProblem(words.more_usage(argv[0]))
    if route.name in ("files new", "files save"):
        from ..files.hiding import looks_secret
        if looks_secret(args.path):
            raise HygProblem(words.MORE_ENV)
    if route.name == "servers key" and bool(args.header) == bool(args.env):
        raise HygProblem(words.more_usage(argv[0]))
    if route.name == "endpoints edit" and args.replace_key and args.clear_key:
        raise HygProblem(words.more_usage(argv[0]))
    if route.name == "simulators tap" and not (0 <= args.x <= 1 and 0 <= args.y <= 1):
        raise HygProblem(words.more_usage(argv[0]))
    if route.name == "rules edit":
        if not isinstance(args.spec, dict) or not isinstance(args.spec.get("when"), dict):
            raise HygProblem(words.more_usage(argv[0]))
        if args.spec["when"].get("kind") == "webhook" and not args.key_file:
            raise HygProblem(words.MORE_HOOK)
    if route.name == "session send" and not (args.content or args.image):
        raise HygProblem(words.more_usage(argv[0]))
    args.route = route
    return args


def _lines(data: Any, indent: str = "") -> list[str]:
    if isinstance(data, list):
        return [line for item in data for line in _lines(item, indent)] or [indent + "[]"]
    if isinstance(data, dict):
        lines = []
        for key, value in data.items():
            label = indent + words.plain(str(key)).replace("_", " ")
            if isinstance(value, (list, dict)):
                lines.append(label)
                lines.extend(_lines(value, indent + "  "))
            elif value is not None:
                lines.append(label + "  " + words.plain(str(value)))
        return lines or [indent + "{}"]
    return [indent + words.plain(str(data))]


async def _private_input(label: str) -> str:
    from .files import _is_piped, _read_piped, _read_secret

    if _is_piped():
        return await _read_piped()
    if sys.stdin and sys.stdin.isatty():
        from .screen import Screen
        return await _read_secret(Screen(), words.env_prompt(label))
    raise HygProblem(words.ENV_NEEDS_TERMINAL)


async def _with_hook(desk: Desk, route: Route, path: str, options: dict[str, Any]) -> dict[str, Any]:
    """Reserve the destination before rotation. Keep an existing key intact."""
    name = desk.args.key_file
    fd: int | None = None

    def reserve() -> None:
        nonlocal fd
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    try:
        try:
            answer = await desk.mac.call(route.method, path, before_send=reserve, **options)
            secret = answer.pop("webhook_secret", None)
            if secret and fd is not None:
                with os.fdopen(fd, "w", encoding="utf-8", closefd=False) as stream:
                    stream.write(secret)
            elif route.name == "rules rotate":
                raise HygProblem(words.MORE_HOOK_FAILED)
            return answer
        finally:
            if fd is not None:
                try:
                    info = os.fstat(fd)
                    if not info.st_size and os.path.samestat(info, os.lstat(name)):
                        os.unlink(name)
                finally:
                    os.close(fd)
    except (OSError, TypeError, AttributeError, UnicodeError):
        raise HygProblem(words.MORE_HOOK_FAILED) from None


def _images(paths: list[str]) -> list[str]:
    import base64
    from pathlib import Path

    from ..files.hiding import looks_secret

    images = []
    left = 4_000_000
    for name in paths:
        try:
            path = Path(name).expanduser().resolve()
            if looks_secret(str(path)) or not path.is_file():
                raise HygProblem(words.MORE_IMAGE)
            with path.open("rb") as source:
                raw = source.read(left + 1)
        except (OSError, RuntimeError):
            raise HygProblem(words.MORE_IMAGE) from None
        left -= len(raw)
        kind = "png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "jpeg" if raw.startswith(b"\xff\xd8\xff") else ""
        if not kind or left < 0:
            raise HygProblem(words.MORE_IMAGE)
        images.append(f"data:image/{kind};base64," + base64.b64encode(raw).decode("ascii"))
    return images


async def perform(desk: Desk) -> int:
    args = desk.args
    route: Route = args.route
    ids = {}
    for field in route.ids:
        value = getattr(args, field, None)
        if field == "session_id" and route.name != "session restore":
            value = (await desk.session())["id"]
        ids[field] = quote(value, safe="")
    path = route.path.format(**ids)
    data = {key: getattr(args, key) for key in route.fields if getattr(args, key) is not None}
    if route.name in _PROJECT or route.name.startswith("issues "):
        data["path"] = str(desk.folder)
    if route.name == "groups new":
        data["project"] = str(desk.folder)
    params: dict[str, Any] = {}
    if route.method == "GET":
        params = data
    elif route.method == "DELETE" and route.path == "/api/sessions/{session_id}":
        params["undo"] = True
    if route.name.split()[0] in ("files", "environment"):
        if args.session:
            params["session"] = (await desk.session())["id"]
        else:
            params["project"] = str(desk.folder)
    if route.name == "files raw":
        if desk.screen.out.isatty() or not hasattr(desk.screen.out, "buffer"):
            raise HygProblem(words.RAW_OUTPUT)
        await desk.mac.download(path, params, desk.screen.out.buffer)
        return DONE
    if route.name == "session send" and args.image:
        data["images"] = _images(args.image)
    if route.name == "simulators tap":
        target = words.plain(path.split("/")[3], strict=True)
        if not await desk.confirm(words.more_confirm(route.name, target)):
            return FAILED
    if route.path == "/api/files/save":
        if not sys.stdin or sys.stdin.isatty() or not hasattr(sys.stdin, "buffer"):
            raise HygProblem(words.MORE_INPUT)
        try:
            data["text"] = sys.stdin.buffer.read(4_000_001).decode()
        except (OSError, UnicodeError) as exc:
            raise HygProblem(words.MORE_INPUT) from exc
        if len(data["text"].encode()) > 4_000_000:
            raise HygProblem(words.MORE_INPUT)
    key_change = route.name == "endpoints edit" and (data.get("clear_key") or data.get("replace_key"))
    local = route.name in _LOCAL and not data.get("clear") and not key_change
    if local or (route.method == "PATCH" and route.path == "/api/tools/web" and not data.keys() & {"enabled", "allowed_domains", "blocked_domains"}):
        target = next((str(data[k]) for k in ("name", "label", "path", "provider") if k in data), "")
        if not await desk.confirm(words.more_confirm(route.name, words.one_line(target or path, 160))):
            return FAILED
    if route.name == "places uninstall":
        params["confirmed"] = True
    if route.name == "skills edit" and "project" in data:
        params["project"] = data.pop("project")
    if route.name in ("rules delete", "rules edit"):
        data["confirm"] = True
    if route.name == "rules propose":
        data["project_path"] = str(desk.folder)
    private = None if data.get("clear") else _PRIVATE.get(route.name)
    if route.name == "endpoints edit" and data.pop("replace_key", False):
        private = "api_key"
    if route.name == "secret answer" and data.pop("refuse", False):
        data["refused"] = True
    elif private:
        value = await _private_input(route.name)
        if route.name == "servers key" and "env" in data:
            data["env"] = {data["env"]: value}
        else:
            data[private] = value
    options: dict[str, Any] = {"params": params}
    if route.method != "GET" and (data or route.fields):
        options["json"] = data
    try:
        if getattr(args, "key_file", None):
            answer = await _with_hook(desk, route, path, options)
        elif route.name == "terminals log":
            log = io.BytesIO()
            await desk.mac.download(path, params, log)
            answer = log.getvalue().decode("utf-8", "replace")
        else:
            answer = await desk.mac.call(route.method, path, **options)
    except HygProblem:
        if private:
            raise HygProblem(words.MORE_PRIVATE) from None
        raise
    if route.name in ("environment paste", "environment make") and isinstance(answer, dict):
        answer = {k: answer[k] for k in ("saved", "would_change", "odd_lines", "ok") if k in answer}
        if answer.get("would_change") or answer.get("odd_lines"):
            desk.screen.say(words.MORE_REPLACE)
            answer["ok"] = False
    elif private:
        answer = {"ok": not isinstance(answer, dict) or answer.get("ok", True)}
    if isinstance(answer, dict):
        answer.pop("webhook_secret", None)
    if args.json:
        desk.screen.tell(json.dumps(answer))
    else:
        desk.screen.tell("\n".join(_lines(answer)) if answer is not None else words.MORE_DONE)
    return FAILED if isinstance(answer, dict) and answer.get("ok") is False else DONE
