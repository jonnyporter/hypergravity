"""Loopback MCP server for external agents started outside Hypergravity.

Uses a separate access key (`mcp-token`) and discovery file (`mcp.json`) stored with mode `0600`
next to `config.json`. Hypergravity's own child agents are blocked both by `Callers` and by deny
rules in `claude_code.py`.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from .. import platform, words
from ..callers import Callers
from ..config import _write_private_file, get_config_path
from ..engine import Engine, EngineProblem
from ..files.hiding import looks_secret, without_secrets
from ..files.net import Nets
from ..git_run import GitProblem
from ..git_work import _main_branch, current_branch, project_of
from ..glance import MAX_WIDGET_BYTES, WidgetError, WidgetScrubber, save_widget
from ..platform.names import here
from ..tools import WorkspaceSecurityError, _quoted, _write_only_here, command_profile
from ..work_agreed import _fresh_values, _merge_net_values
from ..work_checkpoints import CheckpointConflict, CheckpointNotFound
from ..work_checks import CheckProblem
from ..work_events import RESOURCE, EventWait
from .bridge import CallerCheck, PermissionBridge, request_token_version

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..models import SessionSummary
    from ..work_keeper import WorkKeeper

EXTERNAL_SERVER_NAME = "hypergravity-external"
MCP_TOKEN_NAME = "mcp-token"
MCP_JSON_NAME = "mcp.json"
EXTERNAL_MCP_TOOLS: tuple[str, ...] = (
    "check_clash",
    "run_checks",
    "make_checkpoint",
    "ask_person",
    "bring_in",
    "update_widget",
    "wait_events",
)
_CHECK_TEXT_FIELDS = {"output", "first_failure", "failures", "name"}
_START_MERGE_FAILED = "Could not start the merge."

CallerFactory = Callable[[int], CallerCheck | None]
LandStarter = Callable[[str, str | None], Awaitable[None]]
Scrubber = Callable[[str], str]


class ExternalMcpError(RuntimeError):
    """A tool or route error with an HTTP-aligned status code and plain detail."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def mcp_token_path() -> Path:
    return get_config_path().parent / MCP_TOKEN_NAME


def mcp_json_path() -> Path:
    return get_config_path().parent / MCP_JSON_NAME


def config_snippet() -> str:
    start: dict[str, Any] = {"command": "hyg", "args": ["mcp"]}
    if platform.IS_WINDOWS:
        # It is a command file there, which not every agent can start by its name alone.
        start = {"command": "cmd", "args": ["/c", "hyg", "mcp"]}
    return json.dumps(
        {"mcpServers": {"hypergravity": start}},
        indent=2,
    )


def _mcp_deny_rules() -> str:
    places = dict.fromkeys(
        item
        for path in (mcp_token_path(), mcp_json_path())
        for item in (str(path), str(path.resolve()))
    )
    return "(deny file-read* file-write*\n" + "\n".join(f"    (literal {_quoted(p)})" for p in places) + ")\n"


def _check_mcp_links() -> None:
    if sys.platform != "darwin":
        return
    for path in (mcp_token_path(), mcp_json_path()):
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ExternalMcpError(409, here("This Mac can’t check the permissions of its pairing key, so the command didn’t run.")) from exc
        if st.st_nlink > 1:
            raise ExternalMcpError(409, here("This Mac can’t protect its pairing key, so the command didn’t run."))


def _check_sandbox(policy: str) -> str | None:
    _check_mcp_links()
    try:
        profile = command_profile(policy)
    except WorkspaceSecurityError as exc:
        raise ExternalMcpError(409, str(exc)) from exc
    if profile is None:
        return None
    if policy == "read_only":
        profile = _write_only_here([])
    return profile + _mcp_deny_rules()


def _is_place(text: str) -> bool:
    """A folder, not the name of a branch."""
    return text.startswith(("/", "~", ".")) or os.path.isabs(text)


def _valid_token(text: str) -> bool:
    return len(text) >= 16 and text.isascii() and not any(ch.isspace() for ch in text)


def load_or_create_mcp_token() -> str:
    path = mcp_token_path()
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        raw = ""
    if _valid_token(raw):
        with suppress(OSError):
            os.chmod(path, 0o600)
        return raw
    return rotate_mcp_token()


def rotate_mcp_token() -> str:
    token = secrets.token_urlsafe(32)
    _write_private_file(mcp_token_path(), token)
    return token


def write_mcp_json(port: int) -> None:
    _write_private_file(mcp_json_path(), json.dumps({"port": int(port)}) + "\n")


def remove_mcp_json() -> None:
    with suppress(OSError):
        mcp_json_path().unlink(missing_ok=True)


def _scrub_value(value: Any, scrub: Scrubber) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, list):
        return [_scrub_value(item, scrub) for item in value]
    if isinstance(value, dict):
        return {key: _scrub_value(val, scrub) for key, val in value.items()}
    return value


def _scrub_check_result(
    answer: dict[str, Any], net_scrub: Scrubber, full_scrub: Scrubber
) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, val in answer.items():
        if key in _CHECK_TEXT_FIELDS:
            cleaned[key] = _scrub_value(val, full_scrub)
        elif isinstance(val, str):
            cleaned[key] = net_scrub(val)
        else:
            cleaned[key] = val
    return cleaned


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "check_clash",
            "description": "Check whether a project folder clashes with a branch or another project folder.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path inside one of your projects."},
                    "other": {"type": "string", "description": "Optional branch name or project folder path to compare against."},
                },
                "required": ["path"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "run_checks",
            "description": "Run the checks a person has chosen for a project.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path inside one of your projects."},
                    "check": {"type": "string", "description": "Optional chosen check ID or name."},
                },
                "required": ["path"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "make_checkpoint",
            "description": "Save a secret-safe checkpoint of a project.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path inside one of your projects."},
                    "label": {"type": "string", "description": "Short label for the checkpoint."},
                },
                "required": ["path", "label"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "ask_person",
            "description": "Ask the person a question through Hypergravity and wait for their answer.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path inside one of your projects."},
                    "question": {"type": "string", "description": "Question for the person."},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional suggested answers.",
                    },
                },
                "required": ["path", "question"],
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "bring_in",
            "description": "Ask the person to approve merging an existing session copy into its target branch.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path of an existing session or copy."},
                    "message": {"type": "string", "description": "Optional commit message if changes are open."},
                },
                "required": ["path"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "update_widget",
            "description": "Update one of up to 6 agent status widgets shown in Hypergravity.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "slot": {"type": "string", "description": "Widget slot ID (lowercase letters, digits, hyphens, or underscores, up to 32 chars)."},
                    "form": {"type": "string", "enum": ["metric", "progress", "list", "status"]},
                    "title": {"type": "string", "description": "Short widget title (up to 40 chars)."},
                    "value": {"type": "string", "description": "Value text for metric (up to 16 chars) or progress (up to 20 chars)."},
                    "progress": {"type": "number", "description": "Progress fraction from 0.0 to 1.0 for the progress form."},
                    "note": {"type": "string", "description": "Optional note (up to 60 chars) for metric, progress, or status."},
                    "status": {"type": "string", "enum": ["waiting", "ready", "working", "done", "failed"]},
                    "items": {
                        "type": "array",
                        "description": "Up to 4 label/value rows for the list form.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "value": {"type": "string"},
                            },
                            "required": ["label", "value"],
                        },
                    },
                    "by": {"type": "string", "description": "Optional author check; derived from the caller identity."},
                    "path": {"type": "string", "description": "Optional project folder path for secret scrubbing."},
                    "project": {"type": "string", "description": "Optional project folder path for secret scrubbing."},
                    "session_id": {"type": "string", "description": "Optional session ID for secret scrubbing."},
                    "expires_in_seconds": {"type": "integer", "description": "Seconds until the widget counts as out of date (default 21600)."},
                },
                "required": ["slot", "form", "title"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        },
        {
            "name": "wait_events",
            # words: draft
            "description": (
                "Wait up to 60 seconds for session events since a cursor. Omit since to start now. "
                "Filter by kind or absolute project folder. Use the returned cursor for the next call. "
                "If missed is true, the history has a gap. Only a person can answer a question or approve a step."
            ),
            "inputSchema": EventWait.model_json_schema(),
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        },
    ]


class ExternalMcpBridge(PermissionBridge):
    """Streamable HTTP MCP listener reusing `PermissionBridge` framing and auth checks."""

    def __init__(self, service: ExternalMcpServer, *, token: str) -> None:
        super().__init__(
            authorization=token,
            server_name=EXTERNAL_SERVER_NAME,
            error_message="Could not complete the request.",
        )
        self._service = service

    def _tools(self) -> list[dict[str, Any]]:
        return _tool_definitions()

    async def _reply(self, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method")
        params = message.get("params")
        resource = {"uri": RESOURCE, "mimeType": "application/json"}
        if method == "resources/list":
            return {"result": {"resources": [{**resource, "name": "Session events"}]}}  # words: draft
        if method == "resources/templates/list":
            return {"result": {"resourceTemplates": []}}
        if method == "resources/read":
            if not isinstance(params, dict) or params.get("uri") != RESOURCE or params.keys() - {"uri", "_meta"}:
                return {"error": {"code": -32002, "message": "Resource not found"}}
            page = await self._service.events(EventWait(since=0, timeout=0))
            return {"result": {"contents": [{**resource, "text": json.dumps(page)}]}}
        reply = await super()._reply(message)
        if method == "initialize" and isinstance(params, dict) and params.get("protocolVersion"):
            reply["result"]["capabilities"]["resources"] = {}
        return reply

    async def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if name not in EXTERNAL_MCP_TOOLS:
            return {"error": {"code": -32601, "message": "Method not found"}}
        asked = params.get("arguments")
        if asked is None:
            asked = {}
        if not isinstance(asked, dict):
            return {"error": {"code": -32602, "message": "Invalid arguments"}}
        try:
            payload = await self._service.call_tool(name, asked)
        except ExternalMcpError as exc:
            return {
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"status": exc.status, "detail": exc.detail})}],
                    "isError": True,
                }
            }
        except CheckpointNotFound as exc:
            detail = without_secrets(str(exc))
            return {
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"status": 404, "detail": detail})}],
                    "isError": True,
                }
            }
        except (EngineProblem, GitProblem, CheckProblem, CheckpointConflict) as exc:
            detail = without_secrets(str(exc))
            return {
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"status": 409, "detail": detail})}],
                    "isError": True,
                }
            }
        return {"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class ExternalMcpServer:
    """Manages the external MCP listener lifecycle, six tools, and pending person requests."""

    def __init__(
        self,
        agent: AgentRunner,
        engine: Engine,
        keeper: WorkKeeper,
        *,
        callers_factory: CallerFactory | None = None,
    ) -> None:
        self._agent = agent
        self._db = agent.db
        self._engine = engine
        self._keeper = keeper
        self._callers_factory = callers_factory
        self.widget_scrubber: WidgetScrubber | None = None
        self._started_by_app = False
        self._bridge: ExternalMcpBridge | None = None
        self._bridge_started_by_app: bool | None = None
        self._wrote_discovery = False
        self._lock = asyncio.Lock()
        self._waiters: dict[str, tuple[asyncio.Future[dict[str, Any]], int]] = {}
        self._request_folders: dict[str, str] = {}
        self._cleanups: set[asyncio.Task[Any]] = set()
        self._project_nets = Nets()

    def set_started_by_app(self, started_by_app: bool) -> None:
        self._started_by_app = bool(started_by_app)
        self._sync_caller_check()

    def _sync_caller_check(self) -> None:
        bridge = self._bridge
        if (
            bridge is not None
            and bridge.is_running
            and bridge.port is not None
            and self._bridge_started_by_app != self._started_by_app
        ):
            bridge.set_caller_check(self._make_caller_check(bridge.port))
            self._bridge_started_by_app = self._started_by_app

    def status(self) -> dict[str, Any]:
        bridge = self._bridge
        running = bridge is not None and bridge.is_running
        return {
            "enabled": running,
            "port": bridge.port if running and bridge is not None else None,
            "connected_clients": bridge.connected_clients if running and bridge is not None else 0,
            "tools": list(EXTERNAL_MCP_TOOLS),
        }

    async def start(self) -> None:
        async with self._lock:
            await self._db.cancel_pending_external_mcp_requests()
            if await self._db.get_mcp_enabled():
                await self._start_listener()

    async def set_enabled(self, enabled: bool) -> dict[str, Any]:
        async with self._lock:
            if enabled:
                started_now = self._bridge is None or not self._bridge.is_running
                if started_now:
                    await self._start_listener()
                else:
                    self._sync_caller_check()
                try:
                    await self._db.set_mcp_enabled(True)
                except BaseException:
                    if started_now:
                        await self._stop_listener()
                    raise
            else:
                await self._db.set_mcp_enabled(False)
                await self._stop_listener()
                remove_mcp_json()
            return {**self.status(), "config_snippet": config_snippet()}

    async def rotate_token(self) -> None:
        async with self._lock:
            token = await asyncio.to_thread(rotate_mcp_token)
            bridge = self._bridge
            if bridge is not None:
                bridge.set_token(token)
                current_ver = bridge.token_version
                stale_ids = [rid for rid, (_, ver) in self._waiters.items() if ver != current_ver]
                await bridge.cancel_stale()
                for req_id in stale_ids:
                    entry = self._waiters.pop(req_id, None)
                    if entry is not None and not entry[0].done():
                        entry[0].cancel()
                    await self._db.cancel_external_mcp_request(req_id)
                if self._cleanups:
                    await asyncio.gather(*list(self._cleanups), return_exceptions=True)

    async def close(self) -> None:
        async with self._lock:
            await self._stop_listener()

    def _make_caller_check(self, port: int) -> CallerCheck | None:
        if self._callers_factory is not None:
            return self._callers_factory(port)
        callers = Callers.when_possible(port, started_by_app=self._started_by_app)
        return callers.problem if callers is not None else None

    async def _start_listener(self) -> None:
        if self._bridge is not None and self._bridge.is_running:
            return
        token = await asyncio.to_thread(load_or_create_mcp_token)
        bridge = ExternalMcpBridge(self, token=token)
        await bridge.start()
        try:
            port = bridge.port
            assert port is not None
            # Attach Callers before writing mcp.json so no client discovers an unguarded port.
            bridge.set_caller_check(self._make_caller_check(port))
            await asyncio.to_thread(write_mcp_json, port)
        except BaseException:
            await bridge.close()
            remove_mcp_json()
            raise
        self._bridge = bridge
        self._bridge_started_by_app = self._started_by_app
        self._wrote_discovery = True

    async def _stop_listener(self) -> None:
        bridge, self._bridge = self._bridge, None
        self._bridge_started_by_app = None
        wrote, self._wrote_discovery = self._wrote_discovery, False
        if wrote:
            remove_mcp_json()
        pending_ids = list(self._waiters)
        if bridge is not None:
            await bridge.close()
        for req_id in pending_ids:
            entry = self._waiters.pop(req_id, None)
            self._request_folders.pop(req_id, None)
            if entry is not None and not entry[0].done():
                entry[0].cancel()
            await self._db.cancel_external_mcp_request(req_id)
        if self._cleanups:
            await asyncio.gather(*list(self._cleanups), return_exceptions=True)

    def _track_cleanup(self, task: asyncio.Task[Any]) -> None:
        self._cleanups.add(task)
        task.add_done_callback(self._cleanups.discard)

    def _schedule_cancel(self, request_id: str) -> None:
        self._track_cleanup(asyncio.create_task(self._db.cancel_external_mcp_request(request_id)))

    def _schedule_fail(self, request_id: str, detail: str) -> None:
        self._track_cleanup(
            asyncio.create_task(
                self._db.update_external_mcp_request_status(
                    request_id, status="failed", expected_status="approved", answer=detail
                )
            )
        )

    async def _scrubber(
        self, session: SessionSummary | None, *folders: str
    ) -> tuple[Scrubber, Scrubber]:
        places = tuple(dict.fromkeys(os.path.realpath(path) for path in folders if path))
        if session is not None:
            nets, key = self._agent.nets, session.id
        else:
            nets, key = self._project_nets, places[-1] if places else ""
        existing = nets._of.get(key)
        if existing is None or any(place not in existing.folders for place in places):
            await nets.begin(key, *places)
        else:
            existing.look(now=True)
        merged = await _fresh_values(places)
        _merge_net_values(merged, nets, key)

        def net_scrub(text: str) -> str:
            return str(nets.out_of(key, merged.out_of(text)))

        def full_scrub(text: str) -> str:
            return without_secrets(net_scrub(text))

        return net_scrub, full_scrub

    async def _scrub_error_for(self, args: dict[str, Any], message: str) -> str:
        try:
            folder, root, sessions = await self._resolve_project(args.get("path"))
            folders = [folder, root]
            other = args.get("other")
            if isinstance(other, str) and _is_place(other.strip()):
                with suppress(ExternalMcpError):
                    other_folder, other_root, _ = await self._resolve_project(other.strip())
                    folders.extend([other_folder, other_root])
            session = self._matching_session(folder, sessions, prefer_copy=True)
            _, full_scrub = await self._scrubber(session, *folders)
            return full_scrub(message)
        except Exception:
            return without_secrets(message)

    # Tool dispatch

    async def events(self, query: EventWait) -> dict[str, Any]:
        return await self._keeper.feed.wait(query)

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            match name:
                case "wait_events":
                    try:
                        query = EventWait.model_validate(args, strict=True)
                    except ValidationError:
                        raise ExternalMcpError(422, "Invalid event filter.") from None  # words: draft
                    return await self.events(query)
                case "check_clash":
                    return await self._check_clash(args)
                case "run_checks":
                    return await self._run_checks(args)
                case "make_checkpoint":
                    return await self._make_checkpoint(args)
                case "ask_person":
                    return await self._ask_person(args)
                case "bring_in":
                    return await self._bring_in(args)
                case "update_widget":
                    return await self._update_widget(args)
        except CheckpointNotFound as exc:
            raise ExternalMcpError(404, await self._scrub_error_for(args, str(exc))) from exc
        except (EngineProblem, GitProblem, CheckProblem, CheckpointConflict) as exc:
            raise ExternalMcpError(409, await self._scrub_error_for(args, str(exc))) from exc
        raise ExternalMcpError(404, "Method not found")

    async def _resolve_project(self, raw_path: Any) -> tuple[str, str, list[SessionSummary]]:
        if not isinstance(raw_path, str) or not raw_path.strip() or "\0" in raw_path:
            raise ExternalMcpError(403, words.NO_KNOWN_PROJECT)
        folder = Path(raw_path).expanduser()
        if not folder.is_absolute():
            raise ExternalMcpError(403, words.NO_KNOWN_PROJECT)
        sessions = await self._db.list_sessions()
        known_projects = {os.path.realpath(self._keeper.project_of(s)) for s in sessions}
        known_copies = {os.path.realpath(s.workspace_path) for s in sessions if s.is_in_copy}
        allowed = known_projects | known_copies
        resolved = Path(os.path.realpath(folder))
        if not any(resolved.is_relative_to(Path(item)) for item in allowed):
            raise ExternalMcpError(403, words.NO_KNOWN_PROJECT)
        if not resolved.is_dir():
            raise ExternalMcpError(404, words.NO_SUCH_FOLDER)
        root = os.path.realpath(await project_of(str(resolved)))
        if root not in known_projects:
            raise ExternalMcpError(403, words.NO_KNOWN_PROJECT)
        return str(resolved), root, sessions

    def _matching_session(
        self,
        folder: str,
        sessions: list[SessionSummary],
        *,
        prefer_copy: bool = False,
    ) -> SessionSummary | None:
        target = Path(folder)
        exact = [
            s
            for s in sessions
            if not self._keeper.is_paused(s.id)
            and os.path.realpath(s.workspace_path) == folder
        ]
        if exact:
            if prefer_copy:
                copies = [s for s in exact if s.is_in_copy]
                if copies:
                    return copies[0]
            return exact[0]
        inside_copy = [
            s
            for s in sessions
            if not self._keeper.is_paused(s.id)
            and s.is_in_copy
            and target.is_relative_to(Path(os.path.realpath(s.workspace_path)))
        ]
        if inside_copy:
            return inside_copy[0]
        return None

    def _default_target(self, folder: str, sessions: list[SessionSummary]) -> str | None:
        session = self._matching_session(folder, sessions, prefer_copy=True)
        if session is None:
            return None
        record = self._keeper.record_of(session.id)
        if record is None:
            return None
        if record.facts is not None and record.facts.target:
            return record.facts.target
        return record.target

    async def _check_clash(self, args: dict[str, Any]) -> dict[str, Any]:
        folder, root, sessions = await self._resolve_project(args.get("path"))
        raw_other = args.get("other")
        other_root: str | None = None
        if raw_other is None:
            other = self._default_target(folder, sessions) or await _main_branch(root) or "main"
        elif not isinstance(raw_other, str) or not raw_other.strip() or "\0" in raw_other:
            raise ExternalMcpError(400, "Invalid comparison target.")  # words: draft
        else:
            candidate = raw_other.strip()
            if _is_place(candidate):
                other, other_root, _ = await self._resolve_project(candidate)
            elif candidate.startswith("-"):
                raise ExternalMcpError(400, "Invalid comparison target.")  # words: draft
            else:
                other = candidate
        scrub_folders = [folder, root]
        if other_root is not None:
            scrub_folders.extend([other, other_root])
        session = self._matching_session(folder, sessions, prefer_copy=True)
        net_scrub, full_scrub = await self._scrubber(session, *scrub_folders)
        answer = await self._engine.ask("clash", path=folder, other=other)
        raw_places = answer.get("places", [])
        places: list[Any] = []
        for place in raw_places if isinstance(raw_places, list) else []:
            if isinstance(place, dict):
                cleaned = dict(place)
                path_val = cleaned.get("path")
                if isinstance(path_val, str) and looks_secret(path_val):
                    for field in ("before", "base", "first", "second", "after"):
                        if field in cleaned:
                            cleaned[field] = []
                places.append(_scrub_value(cleaned, full_scrub))
            else:
                places.append(_scrub_value(place, full_scrub))
        raw_whole = answer.get("whole_files", [])
        whole_files = _scrub_value(raw_whole if isinstance(raw_whole, list) else [], net_scrub)
        return {
            "path": folder,
            "other": net_scrub(other),
            "places": places,
            "whole_files": whole_files,
        }

    async def _run_checks(self, args: dict[str, Any]) -> dict[str, Any]:
        folder, root, sessions = await self._resolve_project(args.get("path"))
        check_name = args.get("check")
        if check_name is not None and not isinstance(check_name, str):
            raise ExternalMcpError(400, words.NO_SUCH_CHECK)
        chosen = self._keeper.chosen_checks(root)
        if not chosen:
            raise ExternalMcpError(409, words.CHOOSE_IN_A_TERMINAL)
        if check_name is not None:
            wanted = check_name.strip()
            if not wanted:
                raise ExternalMcpError(400, words.NO_SUCH_CHECK)
            by_id = [item for item in chosen if item.id == wanted]
            selected = by_id or [item for item in chosen if item.name == wanted]
            if not selected:
                raise ExternalMcpError(403, words.NO_SUCH_CHECK)
            if len(selected) > 1:
                raise ExternalMcpError(409, words.names_many_checks(wanted))
        else:
            selected = list(chosen)
        session = self._matching_session(folder, sessions)
        net_scrub, full_scrub = await self._scrubber(session, folder, root)
        policy = "read_only" if session is not None and session.sandbox_policy == "read_only" else "workspace"
        sandbox = _check_sandbox(policy)
        results: list[dict[str, Any]] = []
        for item in selected:
            answer = await self._engine.ask(
                "run_check",
                limit=None,
                path=folder,
                check=item.id,
                name=item.name,
                command=item.command,
                folder=item.folder,
                sandbox=sandbox,
            )
            results.append(_scrub_check_result(answer, net_scrub, full_scrub))
        return {"path": folder, "project": root, "results": results}

    async def _make_checkpoint(self, args: dict[str, Any]) -> dict[str, Any]:
        folder, root, sessions = await self._resolve_project(args.get("path"))
        raw_label = args.get("label")
        if not isinstance(raw_label, str):
            raise ExternalMcpError(400, "Checkpoint label must be text.")  # words: draft
        if len(raw_label) > 120:
            raise ExternalMcpError(400, "Checkpoint label must be at most 120 characters.")  # words: draft
        session = self._matching_session(folder, sessions, prefer_copy=True)
        _, full_scrub = await self._scrubber(session, folder, root)
        label = full_scrub(raw_label)
        checkpoint = await self._keeper.checkpoints.save(folder, label)
        data = checkpoint.model_dump()
        if isinstance(data.get("title"), str):
            data["title"] = full_scrub(data["title"])
        return data

    async def _ask_person(self, args: dict[str, Any]) -> dict[str, Any]:
        folder, root, sessions = await self._resolve_project(args.get("path"))
        raw_question = args.get("question")
        if not isinstance(raw_question, str) or not raw_question.strip():
            raise ExternalMcpError(400, "Question is required.")  # words: draft
        if len(raw_question) > 4000:
            raise ExternalMcpError(400, "Question must be at most 4,000 characters.")  # words: draft
        raw_options = args.get("options", [])
        if raw_options is None:
            raw_options = []
        if (
            not isinstance(raw_options, list)
            or len(raw_options) > 20
            or not all(isinstance(item, str) and len(item) <= 200 for item in raw_options)
        ):
            raise ExternalMcpError(400, "Options must be a list of up to 20 text items, up to 200 characters each.")  # words: draft
        session = self._matching_session(folder, sessions, prefer_copy=True)
        _, full_scrub = await self._scrubber(session, folder, root)
        prompt = full_scrub(raw_question.strip())
        options = [full_scrub(item.strip()) for item in raw_options if item.strip()]
        request_id = str(uuid.uuid4())
        return await self._create_and_await(
            request_id=request_id,
            project_path=root,
            session_id=None,
            kind="ask_person",
            prompt=prompt,
            options=options,
            message=None,
            folder=folder,
        )

    async def _bring_in(self, args: dict[str, Any]) -> dict[str, Any]:
        folder, root, sessions = await self._resolve_project(args.get("path"))
        raw_message = args.get("message")
        if raw_message is not None and (not isinstance(raw_message, str) or len(raw_message) > 20_000):
            raise ExternalMcpError(400, "Message must be text, at most 20,000 characters.")  # words: draft
        session = self._matching_session(folder, sessions, prefer_copy=True)
        if session is None or self._keeper.is_paused(session.id):
            raise ExternalMcpError(409, words.NO_SESSION_FOR_COPY)
        if problem := await self._keeper.external_bring_in_problem(session):
            raise ExternalMcpError(409, problem)
        record = self._keeper.record_of(session.id)
        branch = (
            await current_branch(folder)
            or (record.facts.branch if record is not None and record.facts is not None and record.facts.branch else None)
            or session.title
        )
        _, full_scrub = await self._scrubber(session, folder, root)
        message = full_scrub(raw_message.strip()) or None if raw_message is not None and raw_message.strip() else None
        prompt = full_scrub(words.external_bring_in(branch))
        request_id = str(uuid.uuid4())
        return await self._create_and_await(
            request_id=request_id,
            project_path=root,
            session_id=session.id,
            kind="bring_in",
            prompt=prompt,
            options=["approve", "reject"],
            message=message,
            folder=folder,
        )

    async def _update_widget(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            raw_bytes = len(json.dumps(args, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ExternalMcpError(422, words.WIDGET_BAD_FORM) from exc
        if raw_bytes > MAX_WIDGET_BYTES:
            raise ExternalMcpError(422, words.WIDGET_BAD_FORM)
        slot = args.get("slot")
        if not isinstance(slot, str):
            raise ExternalMcpError(422, words.WIDGET_BAD_FORM)
        raw_path = args.get("path")
        raw_project = args.get("project")
        if raw_path is not None and raw_project is not None and raw_path != raw_project:
            raise ExternalMcpError(422, words.WIDGET_BAD_FORM)
        project_arg = raw_project if raw_project is not None else raw_path
        resolved_project: str | None = None
        if project_arg is not None:
            _, resolved_project, _ = await self._resolve_project(project_arg)
        payload = {k: v for k, v in args.items() if k not in ("slot", "path")}
        if resolved_project is not None:
            payload["project"] = resolved_project
        scrubber = self.widget_scrubber
        if scrubber is None:
            scrubber = WidgetScrubber(self._db, work=self._keeper, agent=self._agent)
            self.widget_scrubber = scrubber
        try:
            return await save_widget(
                self._db,
                scrubber,
                slot,
                payload,
                caller_by="External agent",
                default_by="External agent",
            )
        except WidgetError as exc:
            raise ExternalMcpError(exc.status, exc.detail) from exc

    async def _create_and_await(
        self,
        *,
        request_id: str,
        project_path: str,
        session_id: str | None,
        kind: str,
        prompt: str,
        options: list[str] | None = None,
        message: str | None = None,
        folder: str | None = None,
    ) -> dict[str, Any]:
        # Register the waiter before inserting into SQLite so early resolution or shutdown cannot miss it.
        waiter: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        version = request_token_version()
        if version is None:
            version = self._bridge.token_version if self._bridge is not None else 0
        self._waiters[request_id] = (waiter, version)
        if folder:
            self._request_folders[request_id] = folder
        try:
            await self._db.create_external_mcp_request(
                request_id=request_id,
                project_path=project_path,
                session_id=session_id,
                kind=kind,
                prompt=prompt,
                options=options,
                message=message,
                status="pending",
            )
            return await waiter
        except ExternalMcpError:
            raise
        except BaseException:
            self._waiters.pop(request_id, None)
            self._request_folders.pop(request_id, None)
            self._schedule_cancel(request_id)
            raise
        finally:
            self._waiters.pop(request_id, None)
            self._request_folders.pop(request_id, None)

    def _wake(self, request_id: str, result: dict[str, Any]) -> None:
        entry = self._waiters.pop(request_id, None)
        if entry is not None and not entry[0].done():
            entry[0].set_result(result)

    def _wake_error(self, request_id: str, status: int, detail: str) -> None:
        entry = self._waiters.pop(request_id, None)
        if entry is not None and not entry[0].done():
            entry[0].set_exception(ExternalMcpError(status, detail))

    async def _fail_approved(self, request_id: str, status: int, detail: str) -> None:
        try:
            await self._db.update_external_mcp_request_status(
                request_id, status="failed", expected_status="approved", answer=detail
            )
        finally:
            self._wake_error(request_id, status, detail)

    async def _row_scrubber(self, row: dict[str, Any], request_id: str) -> Scrubber:
        session_id = row.get("session_id")
        session = await self._db.get_session(session_id) if session_id else None
        folders = [
            path
            for path in (
                self._request_folders.get(request_id),
                session.workspace_path if session is not None else None,
                row.get("project_path"),
            )
            if path
        ]
        _, full_scrub = await self._scrubber(session, *folders)
        return full_scrub

    async def resolve_request(
        self,
        request_id: str,
        *,
        decision: str | None = None,
        answer: str | None = None,
        start_land: LandStarter | None = None,
    ) -> dict[str, Any]:
        """Resolve an open `ask_person` or `bring_in` request and wake any waiting MCP call."""
        row = await self._db.get_external_mcp_request(request_id)
        if row is None:
            raise ExternalMcpError(404, words.NO_SUCH_EXTERNAL_REQUEST)
        if row["status"] != "pending":
            raise ExternalMcpError(409, words.NO_SUCH_EXTERNAL_REQUEST)

        kind = row["kind"]
        if kind == "ask_person":
            if decision is not None or answer is None or not answer.strip():
                raise ExternalMcpError(400, words.EMPTY_EXTERNAL_ANSWER)
            full_scrub = await self._row_scrubber(row, request_id)
            cleaned = full_scrub(answer.strip())
            claimed = await self._db.claim_external_mcp_request(
                request_id, status="answered", answer=cleaned
            )
            if claimed is None:
                raise ExternalMcpError(409, words.NO_SUCH_EXTERNAL_REQUEST)
            result = {
                "id": request_id,
                "kind": "ask_person",
                "status": "answered",
                "answered": True,
                "answer": cleaned,
            }
            self._wake(request_id, result)
            return result

        if kind == "bring_in":
            if answer is not None or decision not in ("approve", "reject"):
                raise ExternalMcpError(400, words.BAD_EXTERNAL_DECISION)
            if decision == "reject":
                claimed = await self._db.claim_external_mcp_request(
                    request_id, status="rejected", answer="reject"
                )
                if claimed is None:
                    raise ExternalMcpError(409, words.NO_SUCH_EXTERNAL_REQUEST)
                result = {
                    "id": request_id,
                    "kind": "bring_in",
                    "status": "rejected",
                    "approved": False,
                    "decision": "reject",
                    "started": False,
                }
                self._wake(request_id, result)
                return result

            claimed = await self._db.claim_external_mcp_request(
                request_id, status="approved", answer="approve"
            )
            if claimed is None:
                raise ExternalMcpError(409, words.NO_SUCH_EXTERNAL_REQUEST)
            session_id = row.get("session_id")
            if not session_id:
                await self._fail_approved(request_id, 409, words.NO_SESSION_FOR_COPY)
                raise ExternalMcpError(409, words.NO_SESSION_FOR_COPY)
            try:
                if start_land is not None:
                    await start_land(session_id, row.get("message"))
                else:
                    session = await self._db.get_session(session_id)
                    if session is None:
                        raise GitProblem(words.NOT_OFFERED)
                    if problem := await self._keeper.external_bring_in_problem(session):
                        raise GitProblem(problem)
                    await self._keeper.lander.start(session, row.get("message"))
            except GitProblem as exc:
                full_scrub = await self._row_scrubber(row, request_id)
                detail = full_scrub(str(exc))
                await self._fail_approved(request_id, 409, detail)
                raise ExternalMcpError(409, detail) from exc
            except asyncio.CancelledError:
                self._schedule_fail(request_id, _START_MERGE_FAILED)
                self._wake_error(request_id, 500, _START_MERGE_FAILED)
                raise
            except BaseException:
                await self._fail_approved(request_id, 500, _START_MERGE_FAILED)
                raise
            result = {
                "id": request_id,
                "kind": "bring_in",
                "status": "approved",
                "approved": True,
                "decision": "approve",
                "started": True,
                "session_id": session_id,
            }
            self._wake(request_id, result)
            return result

        raise ExternalMcpError(409, words.NO_SUCH_EXTERNAL_REQUEST)
