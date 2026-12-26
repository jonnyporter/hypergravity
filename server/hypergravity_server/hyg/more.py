"""Less frequent actions shared with the apps. Only named operations are accepted."""

from __future__ import annotations

import argparse
import io
import json
import re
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
)
_BY_NAME = {r.name: r for r in _ROUTES}
_GROUPS = {name.split()[0] for name in _BY_NAME}
_EXISTING = {"workers", "models"}
_BOOLEAN = {"case", "regex", "whole"}
_INTEGER = {"days", "limit", "offset", "tail_bytes"}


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
    parser.add_argument("-C", dest="folder")
    if route.name != "files raw":
        parser.add_argument("--json", action="store_true")
    else:
        parser.set_defaults(json=False)
    if route.name.split()[0] in ("files", "environment"):
        parser.add_argument("--session", nargs=1)
    for field in route.ids:
        if field == "session_id":
            parser.add_argument("--session", nargs=1)
        else:
            parser.add_argument(field)
    for field in route.fields:
        options: dict[str, Any] = {"required": field in route.required.split()}
        if field in _BOOLEAN:
            options.update(type=_boolean, metavar="true|false")
        elif field in _INTEGER:
            options.update(type=int)
        parser.add_argument(_flag(field), **options)
    return parser


def help_for(argv: list[str]) -> str | None:
    if not argv or argv[0] not in _GROUPS:
        return None
    query = " ".join(argv)
    items = [r for r in _ROUTES if r.name == query or r.name.startswith(query + " ")]
    lines = [words.MORE_FLAGS]
    for route in sorted(items or [r for r in _ROUTES if r.name.split()[0] == argv[0]], key=lambda r: r.name):
        usage = _parser(route).format_usage().split(" ", 1)[-1]
        lines.append(textwrap.fill(" ".join(usage.split()), width=78, subsequent_indent="    "))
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


async def perform(desk: Desk) -> int:
    args = desk.args
    route: Route = args.route
    ids = {}
    for field in route.ids:
        value = getattr(args, field, None)
        if field == "session_id":
            value = (await desk.session())["id"]
        ids[field] = quote(value, safe="")
    path = route.path.format(**ids)
    params = {key: getattr(args, key) for key in route.fields if getattr(args, key) is not None}
    if route.name == "dictionary project":
        params["path"] = str(desk.folder)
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
    if route.name == "terminals log":
        log = io.BytesIO()
        await desk.mac.download(path, params, log)
        answer = log.getvalue().decode("utf-8", "replace")
    else:
        answer = await desk.mac.call(route.method, path, params=params)
    if args.json:
        desk.screen.tell(json.dumps(answer))
    else:
        desk.screen.tell("\n".join(_lines(answer)) if answer is not None else words.MORE_DONE)
    return FAILED if isinstance(answer, dict) and answer.get("ok") is False else DONE
