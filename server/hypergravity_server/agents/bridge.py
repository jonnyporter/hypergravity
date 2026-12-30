"""Local MCP server for external agents.

Claude Code uses it to ask whether a step is allowed, and all external agents can call
`ask_for_key` and proxied web, MCP tool, and skill lookups through it. It listens on this Mac
only, on a port of its own, with a key of its own, and only while a session works.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import re
import secrets
import sys
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from ..computer.tools import COMPUTER_TOOLS, DEFINITIONS
from ..docs.tools import (
    READ_DOCUMENT_TOOL_NAME,
    bridge_read_document_definition,
    validate_doc_tool_arguments,
)
from ..files.hiding import _HAS_A_PASSWORD, _TOKEN_PREFIX_IN_TEXT, _is_worth_it, has_secret
from ..files.net import get_global_values
from ..platform.names import here
from ..preview.browser_tools import (
    BROWSER_CLICK_TOOL_NAME,
    BROWSER_CONSOLE_TOOL_NAME,
    BROWSER_LOOK_TOOL_NAME,
    BROWSER_NETWORK_TOOL_NAME,
    BROWSER_SCREENSHOT_TOOL_NAME,
    BROWSER_TYPE_TOOL_NAME,
    PREVIEW_TOOL_NAMES,
    SIMULATOR_LOOK_TOOL_NAME,
    SIMULATOR_SCREENSHOT_TOOL_NAME,
    SIMULATOR_TAP_TOOL_NAME,
    SIMULATOR_TYPE_TOOL_NAME,
    bridge_preview_tool_definitions,
    validate_preview_tool_arguments,
)

if TYPE_CHECKING:
    from .turn import AgentTurn

# How one agent asks another one for help. See `helping.py`.
ASK_AGENT, WAIT_FOR_AGENT = "ask_agent", "wait_for_agent"
TEAM_TOOLS = ("team_message", "team_inbox", "team_board")
HELPING_TOOLS = (ASK_AGENT, WAIT_FOR_AGENT)
COLLABORATION_TOOLS = (*HELPING_TOOLS, *TEAM_TOOLS)
HELPING_INPUTS = {
    ASK_AGENT: frozenset({"agent", "task", "model", "effort", "changes_files"}),
    WAIT_FOR_AGENT: frozenset({"id"}),
}
APP_INPUTS = {
    tool["function"]["name"]: frozenset(tool["function"]["parameters"]["properties"]) for tool in DEFINITIONS
}
# Agents that only read the names of the tools until they need one have to know what these are for. How to work with them
# comes with the first answer, see `AgentTurn.in_apps`.
_APPS_THERE, _NOT_WITH = {
    "darwin": ("Notes, Numbers or Mail", "osascript, screencapture"),
    "win32": ("Notepad, Excel or Outlook", "SendKeys, AutoHotkey"),
}.get(sys.platform, ("Files, Calc or Thunderbird", "xdotool, scrot"))
_ABOUT_APPS = (
    here(f"With these tools you can also work in other apps on this Mac, such as {_APPS_THERE}, in the background while "
    "the person goes on working. When they name an app or want what only an app can do, begin with app_look and its name. "
    f"Use these tools for it, not {_NOT_WITH} or others that control the screen.")
)
# What the conversation can show.
_ABOUT_PICTURES = (
    "The person reads your answer in an app that shows pictures. To show one, such as a chart or a screenshot, write "
    "![what it shows](path) with a file in the project folder."
)
_PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?"
    r"(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|$)",
    re.S,
)


def _mask_password(found: re.Match[str]) -> str:
    group = 1 if found[1] is not None else 2
    if not _is_worth_it("PASSWORD", found[group]):
        return found[0]
    start = found.start(group) - found.start(0)
    end = found.end(group) - found.start(0)
    return found[0][:start] + "..." + found[0][end:]


def _mask_token(found: re.Match[str]) -> str:
    return "..." if _is_worth_it("", found[0]) else found[0]


def redact_secrets(text: str) -> str:
    """Masks known secrets and targeted token patterns without altering hashes or emails."""
    if not text:
        return text
    global_values = get_global_values()
    if global_values is not None:
        text = global_values.out_of(text)
    text = _PRIVATE_KEY_BLOCK.sub("...", text)
    text = _TOKEN_PREFIX_IN_TEXT.sub(_mask_token, text)
    return _HAS_A_PASSWORD.sub(_mask_password, text)

SERVER_NAME = "hypergravity"
TOOL_NAME = "ask_person"
KEY_TOOL_NAME = "ask_for_key"
WEB_SEARCH_TOOL_NAME = "web_search"
WEB_FETCH_TOOL_NAME = "web_fetch"
DESCRIBE_TOOL_NAME = "describe_tool"
CALL_TOOL_NAME = "call_tool"
USE_SKILL_TOOL_NAME = "use_skill"
SUGGEST_RULE_TOOL_NAME = "suggest_rule"
_SUGGEST_RULE_TARGETS = frozenset({"rule", "agents_md", "claude_md"})
_SUGGEST_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
READ_ONLY_PROXIES = (DESCRIBE_TOOL_NAME, USE_SKILL_TOOL_NAME, READ_DOCUMENT_TOOL_NAME, SUGGEST_RULE_TOOL_NAME)
PROXY_TOOL_NAMES = (
    WEB_SEARCH_TOOL_NAME,
    WEB_FETCH_TOOL_NAME,
    DESCRIBE_TOOL_NAME,
    CALL_TOOL_NAME,
    USE_SKILL_TOOL_NAME,
    READ_DOCUMENT_TOOL_NAME,
    *PREVIEW_TOOL_NAMES,
    SUGGEST_RULE_TOOL_NAME,
)
_LARGEST_BODY = 64 * 1024 * 1024
_READ_TIMEOUT = 15.0
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
_REQUEST_TOKEN_VERSION: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "mcp_token_version", default=None
)


def request_token_version() -> int | None:
    return _REQUEST_TOKEN_VERSION.get()


Answerer = Callable[[str, dict[str, Any], str], Awaitable[dict[str, Any]]]
KeyAsker = Callable[[str, str], Awaitable[str]]
CallerCheck = Callable[[str, int], Awaitable[str | None]]
ProxyHandler = Callable[[str, dict[str, Any]], Awaitable[tuple[str, bool]]]
Scrubber = Callable[[str], str]


class PermissionBridge:
    def __init__(
        self,
        answer: Answerer | None = None,
        *,
        ask_for_key: KeyAsker | None = None,
        proxy_tool: ProxyHandler | None = None,
        computer: AgentTurn | None = None,
        preview_ready: Callable[[], bool] | None = None,
        helping: Callable[[], list[dict[str, Any]]] | None = None,
        scrub: Scrubber | None = None,
        authorization: str | None = None,
        check_caller: CallerCheck | None = None,
        server_name: str = SERVER_NAME,
        error_message: str = "Could not ask the person.",
        read_timeout: float | None = None,
    ) -> None:
        self._answer = answer
        self._ask_for_key = ask_for_key
        self._proxy_tool = proxy_tool
        self._computer = computer
        self.waiting = False
        self._preview_ready = preview_ready or (computer.preview_ready if computer else None)
        self._helping = helping
        self._scrub = scrub
        self._check_caller = check_caller
        self._server_name = server_name
        self._error_message = error_message
        self._read_timeout = read_timeout
        self._fixed_authorization = authorization is not None
        self._authorization = (
            f"Bearer {authorization}"
            if authorization is not None
            else f"Bearer {secrets.token_urlsafe(32)}"
        )
        self._token_version = 0
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task[None]] = set()
        self._authenticated: set[asyncio.Task[None]] = set()
        self._task_versions: dict[asyncio.Task[None], int] = {}

    def begin(self, turn: AgentTurn) -> None:
        self._computer = turn

    @property
    def token_version(self) -> int:
        return self._token_version

    def set_token(self, token: str) -> None:
        self._authorization = f"Bearer {token}"
        self._fixed_authorization = True
        self._token_version += 1

    def set_caller_check(self, check_caller: CallerCheck | None) -> None:
        self._check_caller = check_caller

    async def cancel_stale(self) -> None:
        """Cancel active handlers authenticated under a revoked token without closing the socket."""
        current = self._token_version
        stale = [
            task
            for task in list(self._open)
            if (ver := self._task_versions.get(task)) is not None and ver != current
        ]
        for task in stale:
            task.cancel()
        if stale:
            await asyncio.gather(*stale, return_exceptions=True)

    async def start(self) -> None:
        if not self._fixed_authorization:
            self._authorization = f"Bearer {secrets.token_urlsafe(32)}"
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def port(self) -> int | None:
        if self._server is None or not self._server.sockets:
            return None
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def connected_clients(self) -> int:
        return len(self._authenticated)

    @property
    def url(self) -> str:
        assert self._server is not None
        port = self._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}/mcp"

    @property
    def headers(self) -> dict[str, str]:
        """The key, which every request has to bring along. Unlike an address it does not end up in a log."""
        return {"Authorization": self._authorization}

    @property
    def config(self) -> dict[str, Any]:
        return {"mcpServers": {SERVER_NAME: {"type": "http", "url": self.url, "headers": self.headers}}}

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        while self._open:
            tasks = list(self._open)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if server is not None:
            await server.wait_closed()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._open.add(task)
        try:
            await self._serve(reader, writer)
        except TimeoutError:
            writer.transport.abort()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
        finally:
            self._open.discard(task)
            self._authenticated.discard(task)
            self._task_versions.pop(task, None)
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        waiting = self.waiting
        timeout = _READ_TIMEOUT if self._read_timeout is None else self._read_timeout
        async with asyncio.timeout(timeout):
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        first, *lines = head.split("\r\n")
        method, path, _ = first.split(" ", 2)
        headers = {
            name.strip().lower(): value.strip()
            for name, _, value in (line.partition(":") for line in lines if line)
        }

        async def finish(status: str, detail: str | None = None) -> None:
            if detail is None:
                writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
            else:
                payload = json.dumps({"detail": self._scrub_text(detail)}).encode("utf-8")
                writer.write(
                    f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                    + payload
                )
            await writer.drain()

        if path != "/mcp":
            return await finish("404 Not Found")
        if "origin" in headers:
            return await finish("403 Forbidden")
        if (host := headers.get("host")) and _host_name(host) not in _LOCAL_HOSTS:
            return await finish("403 Forbidden")
        if method != "POST":
            return await finish("405 Method Not Allowed")
        if not secrets.compare_digest(headers.get("authorization", "").encode(), self._authorization.encode()):
            return await finish("401 Unauthorized")
        token_version = self._token_version
        current_task = asyncio.current_task()
        if current_task is not None:
            self._task_versions[current_task] = token_version
        if self._check_caller is not None:
            peer = writer.get_extra_info("peername")
            peer_host, peer_port = (
                (str(peer[0]), int(peer[1])) if isinstance(peer, tuple) and len(peer) >= 2 else ("", 0)
            )
            if problem := await self._check_caller(peer_host, peer_port):
                return await finish("403 Forbidden", problem)
        if self._token_version != token_version:
            return await finish("401 Unauthorized")
        async with asyncio.timeout(timeout):
            body = await _read_body(reader, headers)
        if body is None:
            return await finish("413 Content Too Large")
        if self._token_version != token_version:
            return await finish("401 Unauthorized")
        message = json.loads(body)
        if current_task is not None:
            self._authenticated.add(current_task)
        if not isinstance(message, dict) or "id" not in message:
            return await finish("202 Accepted")

        if waiting and message.get("method") == "tools/call":
            return await finish("403 Forbidden")

        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        ctx_token = _REQUEST_TOKEN_VERSION.set(token_version)
        try:
            work = asyncio.create_task(self._reply(message))
        finally:
            _REQUEST_TOKEN_VERSION.reset(ctx_token)
        params = message.get("params")
        watching = message.get("method") == "tools/call" and isinstance(params, dict) and params.get("name") == "wait_events"
        gone = asyncio.create_task(reader.read(1)) if watching else None
        try:
            # A person may need an hour. A sign of life keeps the connection from being given up.
            while not work.done():
                waiting = (work, gone) if gone else (work,)
                ready, _ = await asyncio.wait(waiting, timeout=10, return_when=asyncio.FIRST_COMPLETED)
                if work in ready:
                    break
                if gone in ready:
                    return
                if self._token_version != token_version:
                    return
                writer.write(b": waiting\n\n")
                await writer.drain()
            if self._token_version != token_version:
                return
            if work.cancelled():
                return
            if not work.cancelled() and work.exception():
                result: dict[str, Any] = {
                    "error": {"code": -32603, "message": self._scrub_text(self._error_message)}
                }
            else:
                result = work.result()
            data = json.dumps({"jsonrpc": "2.0", "id": message["id"], **result})
            writer.write(f"event: message\ndata: {data}\n\n".encode())
            await writer.drain()
        finally:
            work.cancel()
            if gone:
                gone.cancel()
                await asyncio.gather(gone, return_exceptions=True)
            await asyncio.gather(work, return_exceptions=True)

    def preview_on(self) -> bool:
        return self._preview_ready is None or self._preview_ready()

    def collaboration_names(self) -> tuple[str, ...]:
        """Limit the adapter and the bridge to this session's advertised tools."""
        if self._helping is None:
            return ()
        return tuple(item["name"] for item in self._helping() if item.get("name") in COLLABORATION_TOOLS)

    def apps_on(self) -> bool:
        return self._computer is not None and self._computer.apps_on()

    def app_tools(self) -> list[dict[str, Any]]:
        if not self.apps_on():
            return []
        tools = []
        for definition in DEFINITIONS:
            tool = definition["function"]
            tools.append({"name": tool["name"], "description": tool["description"], "inputSchema": tool["parameters"]})
        return tools

    def _tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        if self._answer is not None:
            tools.append(
                {
                    "name": TOOL_NAME,
                    "description": "Asks the person whether a step is allowed. Not for direct use.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "tool_name": {"type": "string"},
                            "input": {"type": "object"},
                            "tool_use_id": {"type": "string"},
                        },
                        "required": ["tool_name", "input"],
                    },
                }
            )
        if self._ask_for_key is not None:
            tools.append(
                {
                    "name": KEY_TOOL_NAME,
                    "description": (
                        "Ask the person for a secret or API key. "
                        "The value is saved directly to .env and never shown to you."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "Environment variable name, such as STRIPE_KEY.",
                            },
                            "why": {
                                "type": "string",
                                "description": "Short reason why this key is needed.",
                            },
                        },
                        "required": ["name", "why"],
                    },
                    "annotations": {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "openWorldHint": False,
                    },
                }
            )
        if self._proxy_tool is not None:
            tools.extend(item for item in _proxy_tool_definitions()
                         if item["name"] not in PREVIEW_TOOL_NAMES or self.preview_on())
            if self._helping is not None:
                tools.extend(self._helping())
        for tool in self.app_tools():
            if self._computer and self._computer.live:
                tool["_meta"] = {"anthropic/alwaysLoad": True}
            tools.append(tool)
        return tools

    def _scrub_text(self, text: str) -> str:
        if not text:
            return text
        if self._scrub is not None:
            text = self._scrub(text)
        return redact_secrets(text)

    def _scrub_answer(self, answer: dict[str, Any]) -> dict[str, Any]:
        # Leave updatedInput untouched so approved file edits are never altered.
        return {
            key: self._scrub_text(value)
            if key != "updatedInput" and isinstance(value, str)
            else value
            for key, value in answer.items()
        }

    async def _reply(self, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            return {
                "result": {
                    "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": self._server_name, "version": "1"},
                    "instructions": f"{_ABOUT_PICTURES} {_ABOUT_APPS}" if self.apps_on() else _ABOUT_PICTURES,
                }
            }
        if method == "ping":
            return {"result": {}}
        if method == "tools/list":
            return {"result": {"tools": self._tools()}}
        if method == "tools/call":
            return await self._call_tool(params)
        return {"error": {"code": -32601, "message": "Method not found"}}

    async def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.waiting:
            return {"error": {"code": -32601, "message": "No session"}}
        name = params.get("name")
        asked = params.get("arguments") or {}
        if not isinstance(asked, dict):
            return {"error": {"code": -32602, "message": "Invalid arguments"}}
        if name == TOOL_NAME and self._answer is not None:
            if not isinstance(asked.get("input") or {}, dict):
                return {"error": {"code": -32602, "message": "Invalid input"}}
            try:
                answer = await self._answer(
                    str(asked.get("tool_name") or ""),
                    asked.get("input") or {},
                    str(asked.get("tool_use_id") or ""),
                )
            except asyncio.CancelledError:
                # The approval was taken back because of a stop or a new message.
                answer = {"behavior": "deny", "message": "The person stopped this step."}
            return {"result": {"content": [{"type": "text", "text": json.dumps(self._scrub_answer(answer))}]}}
        if name == KEY_TOOL_NAME and self._ask_for_key is not None:
            key_name = asked.get("name")
            why = asked.get("why", "")
            if not isinstance(key_name, str) or not isinstance(why, str):
                return {"error": {"code": -32602, "message": "Invalid arguments"}}
            try:
                text = await self._ask_for_key(key_name.strip(), why.strip())
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                text = "Stopped before the person answered."
            return {"result": {"content": [{"type": "text", "text": self._scrub_text(text)}]}}
        if isinstance(name, str) and name in COMPUTER_TOOLS and self._computer is not None and self.apps_on():
            if not isinstance(params.get("arguments", {}), dict):
                return {"error": {"code": -32602, "message": f"Invalid arguments for {name}: expected an object."}}
            if not asked.keys() <= APP_INPUTS[name]:
                bad = ", ".join(sorted(str(k) for k in asked.keys() - APP_INPUTS[name]))
                allowed_keys = ", ".join(sorted(APP_INPUTS[name]))
                return {
                    "error": {
                        "code": -32602,
                        "message": f"Unknown argument(s) for {name}: {bad}. Allowed: {allowed_keys}.",
                    }
                }
            try:
                text, failed, picture = await self._computer.in_apps(name, asked)
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                text, failed, picture = "Stopped before this step finished.", True, None
            content = [{"type": "text", "text": self._scrub_text(text)}]
            if picture and not failed:
                content.append({"type": "image", "mimeType": "image/jpeg", "data": picture})
            return {"result": {"content": content, "isError": failed}}
        if (name in PROXY_TOOL_NAMES or name in self.collaboration_names()) and self._proxy_tool is not None:
            if not _valid_proxy_args(name, asked):
                return {"error": {"code": -32602, "message": "Invalid arguments"}}
            try:
                text, is_error = await self._proxy_tool(name, asked)
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                text, is_error = "Stopped before this step finished.", True
            result: dict[str, Any] = {"content": [{"type": "text", "text": self._scrub_text(text)}]}
            if is_error:
                result["isError"] = True
            return {"result": result}
        return {"error": {"code": -32601, "message": "Method not found"}}


def _proxy_tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": WEB_SEARCH_TOOL_NAME,
            "description": here("Search the web when web access is enabled in This Mac, Tools."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search words to send."},
                },
                "required": ["query"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        },
        {
            "name": WEB_FETCH_TOOL_NAME,
            "description": here("Read a web page URL when web access is enabled in This Mac, Tools."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Exact http or https URL to fetch."},
                },
                "required": ["url"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        },
        {
            "name": DESCRIBE_TOOL_NAME,
            "description": here("List, search, or inspect enabled MCP tools configured in This Mac, Tools."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "Optional MCP server name or ID."},
                    "tool": {"type": "string", "description": "Optional exact tool name."},
                    "query": {"type": "string", "description": "Optional search words."},
                },
                "required": [],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": CALL_TOOL_NAME,
            "description": here("Call an enabled tool on an MCP server configured in This Mac, Tools."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "MCP server name or ID."},
                    "tool": {"type": "string", "description": "Tool name on that server."},
                    "arguments": {"type": "object", "description": "Tool arguments object."},
                },
                "required": ["server", "tool"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True},
        },
        {
            "name": USE_SKILL_TOOL_NAME,
            "description": "Search skills, open SKILL.md, or read a file inside a skill folder.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Optional skill name."},
                    "path": {"type": "string", "description": "Optional relative path inside the skill."},
                    "query": {"type": "string", "description": "Optional search words."},
                },
                "required": [],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
        bridge_read_document_definition(),
        *bridge_preview_tool_definitions(),
        {
            "name": SUGGEST_RULE_TOOL_NAME,
            "description": (
                "Propose a draft rule or AGENTS.md/CLAUDE.md line for the person to review. "
                "Read-only: never creates files, edits rules, or turns anything on."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "sentence": {
                        "type": "string",
                        "description": "Plain one-sentence description of the suggested rule.",
                    },
                    "target": {
                        "type": "string",
                        "enum": ["rule", "agents_md", "claude_md"],
                        "description": "Where the suggestion would go after review (default 'rule').",
                    },
                    "draft_content": {
                        "type": "string",
                        "description": "Optional draft TOML rule body or single AGENTS.md/CLAUDE.md line.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Optional short note explaining why this rule helps.",
                    },
                },
                "required": ["sentence"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
    ]


def _opt_str(asked: dict[str, Any], key: str) -> bool:
    return key not in asked or asked[key] is None or isinstance(asked[key], str)


def _valid_suggest_text(value: Any, max_len: int, *, required: bool = False) -> bool:
    if value is None:
        return not required
    if not isinstance(value, str) or len(value) > max_len:
        return False
    if required and not value.strip():
        return False
    if _SUGGEST_CONTROL_RE.search(value) is not None:
        return False
    normalized = value.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return not has_secret(value) and not has_secret(normalized)


def _valid_proxy_args(name: str, asked: dict[str, Any]) -> bool:
    if name == WEB_SEARCH_TOOL_NAME:
        return isinstance(asked.get("query"), str)
    if name == WEB_FETCH_TOOL_NAME:
        return isinstance(asked.get("url"), str)
    if name == DESCRIBE_TOOL_NAME:
        return all(_opt_str(asked, key) for key in ("server", "tool", "query"))
    if name == CALL_TOOL_NAME:
        raw_args = asked.get("arguments")
        return (
            isinstance(asked.get("server"), str)
            and isinstance(asked.get("tool"), str)
            and (raw_args is None or isinstance(raw_args, dict))
        )
    if name == USE_SKILL_TOOL_NAME:
        return all(_opt_str(asked, key) for key in ("name", "path", "query"))
    if name == SUGGEST_RULE_TOOL_NAME:
        target = asked.get("target")
        return (
            _valid_suggest_text(asked.get("sentence"), 1000, required=True)
            and (target is None or (isinstance(target, str) and target in _SUGGEST_RULE_TARGETS))
            and _valid_suggest_text(asked.get("draft_content"), 16000)
            and _valid_suggest_text(asked.get("reason"), 500)
        )
    if name == READ_DOCUMENT_TOOL_NAME:
        try:
            validate_doc_tool_arguments(name, asked)
        except ValueError:
            return False
        return True
    if name in PREVIEW_TOOL_NAMES:
        try:
            validate_preview_tool_arguments(name, asked)
        except ValueError:
            return False
        return True
    if name in TEAM_TOOLS:
        if name != "team_message":
            return not asked
        return (
            set(asked) == {"to", "message"} and asked["to"] in ("1", "2", "3")
            and isinstance(asked["message"], str) and 0 < len(asked["message"].strip())
            and len(asked["message"]) <= 1600
        )
    if name in HELPING_TOOLS:
        needed = ("agent", "task") if name == ASK_AGENT else ("id",)
        return (
            asked.keys() <= HELPING_INPUTS[name]
            and all(isinstance(asked.get(key), str) and asked[key].strip() for key in needed)
            and all(_opt_str(asked, key) for key in ("model", "effort"))
            and isinstance(asked.get("changes_files", True), bool)
        )
    return False


def _host_name(header: str) -> str:
    host = header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end >= 0 else host
    return host.split(":", 1)[0]


async def _read_body(reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes | None:
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = bytearray()
        while True:
            line = await reader.readuntil(b"\r\n")
            size = int(line.split(b";", 1)[0].strip(), 16)
            if size < 0 or len(body) + size > _LARGEST_BODY:
                return None
            if size == 0:
                while await reader.readuntil(b"\r\n") != b"\r\n":
                    pass
                return bytes(body)
            body += await reader.readexactly(size)
            if await reader.readexactly(2) != b"\r\n":
                raise ValueError("Invalid chunk ending")
    size = int(headers.get("content-length") or 0)
    if size < 0 or size > _LARGEST_BODY:
        return None
    return await reader.readexactly(size)
