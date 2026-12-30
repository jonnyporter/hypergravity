"""FastAPI application for Hypergravity Mac agent daemon."""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import platform
import shutil
import socket
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnected
from fastapi.requests import HTTPConnection
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from . import __version__, branch_store, branches, disk_space, no_project, update_activity, words
from . import i18n
from .agent import (
    MAX_WS_FRAME_BYTES,
    AgentRunner,
    ApprovalManager,
    QuestionManager,
    SessionBroadcaster,
    check_frame_size,
    parse_audio_clip,
)
from .agents import LOCAL_AGENT
from .agents.leftovers import remove_leftovers
from .before import Before, RoomBefore
from .callers import Callers
from .clients import is_this_mac
from .computer.computer import Computer
from .computer.record import arrival
from .config import (
    DEFAULT_WORKSPACE,
    GIB,
    ServerConfig,
    async_get_network_urls,
    decode_key,
    derive_key,
    encode_key,
    get_cors_origins,
    get_hostname,
    get_memory_telemetry,
    normalize_wormhole_url,
    resolve_effective_wormhole_url,
)
from .db import Database, drop_old_kept_before, utc_now
from .devices import Devices
from .docs.tools import attach_doc_diffs
from .door import Door
from .paired_lan import PairedLAN
from .engine import Engine
from .files import env
from .files.api import register_file_routes
from .files.asked import Asked
from .files.disk import clear_workshop
from .files.finding import Finder
from .files.hiding import without_secrets
from .files.keys import Keys
from .files.losses import Losses
from .files.pages import Files
from .glance import WidgetScrubber
from .hardware import get_hardware_telemetry, normalize_arch, normalize_os
from .imports.store import ImportStore
from .guests import Guests, register_guest_routes
from .git_work import (
    GitProblem,
    forget_snapshots,
    is_our_copy,
    make_copy,
    only_in_copy,
    remove_copy,
    why_keep_copy,
)
from .lmstudio import LMStudioClient
from .localmodels.service import installed, models_for
from .local_api import register_local_routes, register_overview_routes, require_this_mac
from .model_memory import ModelMemory
from .models import (
    WorkerChoice,
    NEW_SESSION_TITLE,
    ApprovalDecisionRequest,
    CreateSessionRequest,
    LoadModelRequest,
    QuestionAnswerRequest,
    SessionDetail,
    SessionSummary,
    UpdateSessionRequest,
    Work,
)
from .notifications import Notifications
from .night_api import (
    ApiNightRunner,
    public_shift,
    recover_night_on_startup,
    register_night_routes,
)
from .night_power import PowerProbe
from .night_runner import NightRunner
from .night_store import NightStore
from .pairing import identity, new_pairing_code, pairing_places
from .preview import proof as preview_proof
from .preview.api import register_preview_routes
from .preview.browser_tools import browser_commands
from .preview.proxy import create_proxy_client
from .preview.simulators import SimulatorConflictError, SimulatorInputError, SimulatorService
from .places.move import MoveManager
from .places.registry import PlaceRegistry
from .places.tunnels import TunnelManager
from .diagnostics import Diagnostics, Failure, SupportReport
from .projects import Projects
from .races import Races
from .relay import Relay
from .rights import is_widget_update
from .rights import (
    MAC_VERIFIED_SCOPE_KEY,
    SINGLE_SHOT_APPROVAL_DECISIONS,
    allow,
    caller_rights,
    extract_bearer,
    is_known_key,
    problem_with_peer,
    has_rights,
    require_rights,
    token_matches,
    verify_route_scopes,
)
from .rule_learn import scan_and_offer
from .rules_api import held_rule_decisions, record_agent_suggestion, register_rules_routes, visible_suggestions
from .rules_runner import RulesRunner
from .rules_store import RulesStore
from .rules_triggers import RulesTriggers
from .search import SearchIndex, register_search_routes
from .sure.api import Confirm, register_sure_routes
from .terminal import TerminalManager
from .terminal_api import TerminalSocketHub, register_terminal_routes
from .tools import (
    BinaryFileError,
    FileTooLargeError,
    WorkspaceSecurityError,
    read_workspace_file_raw,
)
from .tools_api import prune_allowed_tools, register_tools_routes
from .tools_store import ToolsStore
from .voices.service import Voices
from .work_api import _asked_of_app, register_work_routes
from .host_api import register_host_routes
from .host_keys import keys as host_keys
from .work_keeper import WorkKeeper
from . import change_ranges, doctor, git_multi, git_run, git_work, request_page, storage, work_multi_api
from .work import RepoRecord
from .work_review import changes_for
from .work_steps import WorkSteps

logger = logging.getLogger(__name__)

UNDO_DELETE_SECONDS = 10.0
UNDO_PURGE_RETRY_SECONDS = 1.0
ARCHIVED_PAGE_SIZE = 50


def _parse_later(raw: str) -> str | None:
    value = raw.strip()
    if value == "off":
        return None
    if value == "needs_you":
        return "needs_you"
    if "T" not in value and "t" not in value:
        raise HTTPException(status_code=400, detail=words.BAD_LATER_TIME)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=words.BAD_LATER_TIME) from exc
    if parsed.tzinfo is None:
        raise HTTPException(status_code=400, detail=words.BAD_LATER_TIME)
    utc = parsed.astimezone(UTC)
    if utc <= datetime.now(UTC):
        raise HTTPException(status_code=400, detail=words.BAD_LATER_TIME)
    if utc.microsecond:
        utc = utc.replace(microsecond=0) + timedelta(seconds=1)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


async def _precheck_copy(session: SessionSummary) -> tuple[str | None, str | None]:
    if session.without_project and no_project.has_files(session.workspace_path):
        return None, words.files_stay(no_project.shown(session.workspace_path))
    if not (session.copy_of and is_our_copy(session.workspace_path)):
        return None, None
    try:
        if reason := await why_keep_copy(session.workspace_path):
            return f"The copy was kept at {session.workspace_path} because {reason}.", None
        if only_there := await only_in_copy(session.workspace_path):
            return None, words.copy_in_trash(only_there)
    except (GitProblem, OSError):
        return None, None
    return None, None


async def _remove_session_files(
    session: SessionSummary,
    agent: AgentRunner,
    *,
    project_root: str | None = None,
    projects: Projects | None = None,
    repos: list[RepoRecord] | None = None,
) -> tuple[str | None, str | None]:
    kept: str | None = None
    note: str | None = None
    if repos and len(repos) >= 2:
        if session.is_in_copy:
            try:
                removed = await git_multi.remove_multi_copy(session.workspace_path, repos)
                if removed is None or removed.kept:
                    kept = session.workspace_path
            except (GitProblem, OSError):
                kept = session.workspace_path
        await git_multi.forget_multi_snapshots(repos, session.id)
    elif session.copy_of and is_our_copy(session.workspace_path) and Path(session.workspace_path).is_dir():
        try:
            await agent.closed()
            if reason := await why_keep_copy(session.workspace_path):
                kept = f"The copy was kept at {session.workspace_path} because {reason}."
            else:
                root = project_root or session.copy_of
                approved_layout = (
                    projects.of(os.path.realpath(root)).approved_layout
                    if projects is not None
                    else None
                )
                removed = await remove_copy(
                    session.workspace_path,
                    project_root=root,
                    approved_layout=approved_layout,
                )
                if removed is None:
                    # words: draft
                    kept = f"Couldn’t remove the copy. It’s still at {session.workspace_path}."
                else:
                    if removed.only_there and removed.in_trash:
                        note = words.copy_in_trash(removed.only_there)
                    if removed.layout_warning:
                        note = f"{note} {removed.layout_warning}" if note else removed.layout_warning
        except (GitProblem, OSError):
            if Path(session.workspace_path).exists():
                # words: draft
                kept = f"Couldn’t remove the copy. It’s still at {session.workspace_path}."
    try:
        await forget_snapshots(session.copy_of or session.workspace_path, session.id)
    except (GitProblem, OSError):
        pass  # The session is gone, which is what was asked for.
    try:
        await asyncio.to_thread(preview_proof.delete_session, session.id)
    except ValueError:
        logger.warning("Skipped proof cleanup for invalid session ID")
    except OSError:
        pass  # The session is gone, which is what was asked for.
    return kept, note


async def _let_folder_go(agent: AgentRunner, session: SessionSummary) -> str | None:
    """After a session. What came along with its messages goes, and without a project its folder when it is empty.
    Nobody's files ever do."""
    try:
        await agent.given.sweep()
    except OSError:
        pass  # The next start looks again.
    if no_project.is_question(agent.db.db_path, session.workspace_path):
        no_project.leave_nothing(session.workspace_path)
    elif session.without_project and (folder := await agent.own_folders.let_go(session.workspace_path)):
        return words.files_stay(no_project.shown(folder))
    return None


async def _purge_session(
    app: FastAPI,
    session_id: str,
    *,
    pre_kept: str | None = None,
    pre_note: str | None = None,
    broadcast: bool = True,
    files_started: list[bool] | None = None,
    row_deleted: list[bool] | None = None,
    defer_guest_revokes: list[str] | None = None,
    only_deleted: bool = True,
) -> tuple[str | None, str | None]:
    database: Database = app.state.db
    agent: AgentRunner = app.state.agent
    work: WorkKeeper = app.state.work
    if only_deleted and not await database.is_soft_deleted(session_id):
        return None, None
    session = await database.get_session(session_id, include_deleted=True)
    if session is None:
        return None, None
    if files_started is not None:
        files_started.append(True)
    # Remove copy and snapshots before dropping the row so a crash retries on next startup.
    await app.state.terminal_sockets.close_session(session_id)
    await app.state.terminals.close_session(session_id, remove_logs=True)
    await database.delete_session_terminals(session_id)
    await work.cancel_setup(session_id, session.workspace_path if session.is_in_copy else None)
    kept, note = await _remove_session_files(
        session,
        agent,
        project_root=work.project_of(session),
        projects=app.state.projects,
        repos=record.repos if (record := work.record_of(session_id)) else None,
    )
    guests = getattr(app.state, "guests", None)
    guest_proof_hashes = (
        await guests.collect_session_proof_hashes(session_id) if guests is not None else []
    )
    deleted = await database.delete_session(session_id, only_deleted=only_deleted)
    if not deleted:
        return None, None
    if row_deleted is not None:
        row_deleted.append(True)
    if isinstance(tokens := getattr(app.state, "delete_tokens", None), dict):
        tokens.pop(session_id, None)
    note = await _let_folder_go(agent, session) or note
    await app.state.computer.forget(session_id)
    work.forget(session_id)
    if (simulators := getattr(app.state, "simulators", None)) is not None:
        simulators.release_session(session_id)
    if (tunnels := getattr(app.state, "tunnels", None)) is not None:
        await tunnels.close_for_session(session_id)
    await app.state.notifications.on_session_deleted(session_id)
    if guests is not None:
        dropped = await guests.on_session_deleted(
            session_id,
            proof_hashes=guest_proof_hashes,
            revoke_now=defer_guest_revokes is None,
        )
        if defer_guest_revokes is not None:
            defer_guest_revokes.extend(dropped)
    agent.forget(session_id)
    await app.state.lmstudio.forget(session_id)
    if broadcast and ((kept and kept != pre_kept) or (note and note != pre_note)):
        event: dict[str, Any] = {"type": "session_purged", "session_id": session_id}
        if kept:
            event["kept"] = kept
        if note:
            event["note"] = note
        await app.state.events.broadcast(event)
        await agent.broadcaster.broadcast_all(event)
    return kept, note


class LiveStart(BaseModel):
    ticket: uuid.UUID
    session: CreateSessionRequest
    content: str
    live_times: dict[str, Any] | None = None
    strict: bool | None = None


class ChangeContextRequest(BaseModel, extra="forbid"):
    action: Literal["compact", "restore"]
    revision: str


class MoveSteerRequest(BaseModel, extra="forbid"):
    group: Literal["turn", "following", "paused"]
    order: list[str]
    target: str


class ChangeSteerRequest(BaseModel):
    original: str
    content: str | None = None
    interrupt: bool = False


class PairingRequest(BaseModel):
    kind: Literal["phone", "mac"] = "phone"
    rights: Literal["look", "answer", "all"]


class _ScopedInvite:
    def __init__(self, devices: Devices, *, kind: str, rights: str) -> None:
        self._devices = devices
        self._kind = kind
        self._rights = rights

    @property
    def public_key(self) -> str:
        return self._devices.public_key

    def invite(self) -> str:
        return self._devices.invite(kind=self._kind, rights=self._rights)


_token_matches = token_matches
_extract_bearer = extract_bearer


def _memory_of(in_use: dict[str, Any] | None) -> dict[str, float | None]:
    """For a model of our own engines it is known exactly, and nothing of it is on the disk."""
    if not in_use or in_use["engine"] == "lmstudio" or not in_use.get("memory_bytes"):
        return {}
    return {"model_memory_gb": round(in_use["memory_bytes"] / GIB, 2), "model_moved_out_gb": None}


async def default_model_of(agent_id: str, app: FastAPI) -> str:
    if agent_id != LOCAL_AGENT:
        return "default"
    lm: LMStudioClient = app.state.lmstudio
    return await lm.default_model(app.state.config.default_model)


def _as_it_is_now(session: SessionSummary, request: Request) -> SessionSummary:
    """With what it does at this moment, and the state of its work."""
    agent: AgentRunner = request.app.state.agent
    work: WorkKeeper = request.app.state.work
    shown = work.with_work(agent.with_status(session))
    races: Races | None = getattr(request.app.state, "races", None)
    return races.attach_work(shown) if races is not None else shown


class _EventSubscriber:
    """Bounded queue for one `/ws/events` socket so slow clients cannot block others."""

    def __init__(
        self,
        ws: WebSocket,
        on_dead: Callable[[WebSocket], None],
        *,
        is_remote: bool = False,
        maxsize: int = 256,
    ) -> None:
        self.ws = ws
        self.on_dead = on_dead
        self.is_remote = is_remote
        self.watches_sessions = False
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        self.closed = False
        self._task = asyncio.create_task(self._pump(), name="hg-ws-events")

    async def _pump(self) -> None:
        try:
            while not self.closed:
                event = await self.queue.get()
                try:
                    await asyncio.wait_for(self.ws.send_json(event), timeout=5.0)
                except Exception:
                    self.closed = True
                    self.on_dead(self.ws)
                    with suppress(Exception):
                        await self.ws.close(code=1013)
                    return
        except asyncio.CancelledError:
            return

    def enqueue(self, event: dict[str, Any]) -> bool:
        if self.closed:
            return False
        try:
            self.queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            self.closed = True
            self._task.cancel()
            return False

    def stop(self) -> None:
        self.closed = True
        if not self._task.done():
            self._task.cancel()


class EventHub:
    """Broadcasts helper-wide events such as `race_updated` and `group_updated` on `/ws/events`."""

    def __init__(self) -> None:
        self._subscribers: dict[WebSocket, _EventSubscriber] = {}
        self._notice: asyncio.TimerHandle | None = None
        self._closing: set[asyncio.Task[None]] = set()
        self.known_projects: Callable[[], Awaitable[set[str]]] | None = None

    def connect(self, ws: WebSocket, *, is_remote: bool = False) -> None:
        existing = self._subscribers.pop(ws, None)
        if existing is not None:
            existing.stop()
        self._subscribers[ws] = _EventSubscriber(ws, self.disconnect, is_remote=is_remote)

    def disconnect(self, ws: WebSocket) -> None:
        sub = self._subscribers.pop(ws, None)
        if sub is not None:
            sub.stop()

    def watch_sessions(self, ws: WebSocket) -> None:
        sub = self._subscribers.get(ws)
        if sub and not sub.is_remote:
            sub.watches_sessions = True
            # Also catches changes between the last read and the subscription.
            sub.enqueue({"type": "sessions_changed"})

    def changed(self) -> None:
        if self._notice is None and any(sub.watches_sessions for sub in self._subscribers.values()):
            self._notice = asyncio.get_running_loop().call_later(1, self._notify)

    def _notify(self) -> None:
        self._notice = None
        for sub in tuple(self._subscribers.values()):
            if sub.watches_sessions and not sub.enqueue({"type": "sessions_changed"}):
                self.disconnect(sub.ws)
                task = asyncio.create_task(self._close_ws(sub.ws))
                self._closing.add(task)
                task.add_done_callback(self._closing.discard)

    @staticmethod
    async def _close_ws(ws: WebSocket) -> None:
        with suppress(Exception):
            await ws.close(code=1013)

    async def send_pong(self, ws: WebSocket) -> None:
        sub = self._subscribers.get(ws)
        if sub is not None and not sub.enqueue({"type": "pong"}):
            self.disconnect(ws)
            with suppress(Exception):
                await ws.close(code=1013)
        elif sub is not None:
            await asyncio.sleep(0)

    async def broadcast(self, event: dict[str, Any]) -> None:
        if event.get("type") == "rule_offer_updated" and isinstance(event.get("suggestion"), dict):
            await self.rule_offer_updated(event["suggestion"])
            return
        dead: list[WebSocket] = []
        for sub in list(self._subscribers.values()):
            if not sub.enqueue(event):
                dead.append(sub.ws)
        for ws in dead:
            self.disconnect(ws)
            with suppress(Exception):
                await ws.close(code=1013)
        if self._subscribers:
            await asyncio.sleep(0)

    async def rule_offer_updated(self, suggestion: dict[str, Any]) -> None:
        full_event = {"type": "rule_offer_updated", "suggestion": suggestion}
        subs = list(self._subscribers.values())
        remote_subs = [sub for sub in subs if sub.is_remote]
        known: set[str] | None = None
        if remote_subs and self.known_projects is not None:
            with suppress(Exception):
                known = await self.known_projects()
        project_path = str(suggestion.get("project_path") or "")
        canonical = os.path.realpath(project_path) if project_path else ""
        minimal_event = {
            "type": "rule_offer_updated",
            "id": str(suggestion.get("id") or ""),
            "status": str(suggestion.get("status") or ""),
        }
        dead: list[WebSocket] = []
        for sub in subs:
            if sub.is_remote:
                if known is None or not canonical or canonical not in known:
                    continue
                if not sub.enqueue(minimal_event):
                    dead.append(sub.ws)
            else:
                if not sub.enqueue(full_event):
                    dead.append(sub.ws)
        for ws in dead:
            self.disconnect(ws)
            with suppress(Exception):
                await ws.close(code=1013)
        if subs:
            await asyncio.sleep(0)

    async def race_updated(self, race: dict[str, Any]) -> None:
        await self.broadcast({"type": "race_updated", "race": race})

    async def group_updated(self, group: dict[str, Any]) -> None:
        await self.broadcast({"type": "group_updated", "group": group})

    async def night_updated(self, shift: dict[str, Any]) -> None:
        await self.broadcast({"type": "night_updated", "shift": public_shift(shift)})

    def close_all(self) -> None:
        if self._notice:
            self._notice.cancel()
            self._notice = None
        for task in list(self._closing):
            task.cancel()
        self._closing.clear()
        for sub in list(self._subscribers.values()):
            sub.stop()
        self._subscribers.clear()


def _build_quick_paths(default_workspace: str) -> list[dict[str, str]]:
    home = Path.home()
    default = Path(default_workspace).expanduser()
    candidates = [
        ("Home" if default == home else default.name or "/", default),
        ("Developer", home / "Developer"),
        ("Home", home),
    ]
    seen: set[str] = set()
    quick: list[dict[str, str]] = []
    for name, path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        key = str(resolved)
        if key in seen or not resolved.is_dir():
            continue
        seen.add(key)
        quick.append({"name": name, "path": key})
    return quick


def _no_folder(path: Path, typed: str) -> str:
    return f"Not a folder: {typed}." if path.exists() else f"Folder doesn’t exist: {typed}."


class WaitForRoutes:
    def __init__(self, app: ASGIApp, ready: Callable[[], asyncio.Task[None]]) -> None:
        self.app = app
        self.ready = ready

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            task = self.ready()
            early = scope.get("method") == "GET" and scope["path"] in {
                "/health", "/api/sessions", "/api/projects", "/api/pending", "/api/status",
            }
            if not early or task.done():
                await asyncio.shield(task)
        await self.app(scope, receive, send)


class ReaderLanguage:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        with i18n.locale(Headers(scope=scope).get("accept-language")):
            await self.app(scope, receive, send)


async def dispatch_ws_client_event(
    *,
    session_id: str,
    payload: Any,
    agent: AgentRunner,
    send_json: Callable[[dict[str, Any]], Awaitable[None]],
    rights: str | None,
    websocket: Any | None = None,
    is_phone: bool = False,
    change_mode: Callable[[UpdateSessionRequest, str | None], Awaitable[None]] | None = None,
) -> None:
    """Does what came over the WebSocket of a session."""
    if not isinstance(payload, dict):
        return
    msg_type = payload.get("type")
    ws_scope = getattr(websocket, "scope", None)
    caller_is_phone = is_phone or (
        isinstance(ws_scope, dict) and ("phone" in ws_scope or "guest" in ws_scope)
    )

    async def deny() -> None:
        await send_json({"type": "error", "message": words.INSUFFICIENT_RIGHTS})

    async def blocked_by_move() -> bool:
        checker = getattr(agent.keeper, "move_lock_reason", None)
        reason = checker(session_id) if callable(checker) else None
        if reason:
            await send_json({"type": "error", "message": reason})
            return True
        return False

    if msg_type == "ping":
        if not has_rights(rights, "look"):
            await deny()
            return
        # Only clients asking about language understand the extra field.
        if payload.get("locale") and callable(getattr(agent.broadcaster, "set_locale", None)):
            await send_json({"type": "pong", "supports_set_locale": True})
        else:
            await send_json({"type": "pong"})
    elif msg_type == "preview_attached":
        if caller_is_phone or not has_rights(rights, "mac_only"):
            await send_json({"type": "error", "message": words.MAC_ONLY})
            return
        if websocket is not None:
            hub = agent.keeper.browser_commands if agent.keeper is not None else browser_commands
            if hub.attach(session_id, websocket) and payload.get("preview_rpc") is True:
                asyncio.create_task(hub.verify(session_id, websocket))
    elif msg_type == "preview_detached":
        if caller_is_phone or not has_rights(rights, "mac_only"):
            await send_json({"type": "error", "message": words.MAC_ONLY})
            return
        if websocket is not None:
            hub = agent.keeper.browser_commands if agent.keeper is not None else browser_commands
            hub.detach(session_id, websocket)
    elif msg_type == "send_message":
        if not has_rights(rights, "all"):
            await deny()
            return
        if await blocked_by_move():
            return
        try:
            check_frame_size(payload)
        except ValueError as exc:
            await send_json({"type": "error", "message": str(exc)})
            return
        content = str(payload.get("content") or "")
        images = payload.get("images") or []
        if not isinstance(images, list):
            images = []
        raw_pins = payload.get("pins")
        if raw_pins is not None and not isinstance(raw_pins, list):
            await send_json({"type": "error", "message": "Invalid preview pin."})  # words: draft
            return
        raw_attachments = payload.get("attachments")
        if raw_attachments is not None and not isinstance(raw_attachments, list):
            await send_json({"type": "error", "message": "Invalid message attachment."})  # words: draft
            return
        audio = payload.get("audio")
        audio_input = None
        if audio is not None:
            try:
                audio_input = parse_audio_clip(audio)
            except ValueError as exc:
                await send_json({"type": "error", "message": str(exc)})
                return
        extra: dict[str, Any] = {}
        if payload.get("worker") is not None:
            try:
                extra["worker"] = WorkerChoice.model_validate(payload["worker"])
            except ValidationError:
                await send_json({"type": "error", "message": words.NOT_OFFERED})
                return
        if raw_pins:
            extra["pins"] = raw_pins
        if raw_attachments:
            extra["attachments"] = raw_attachments
        if isinstance(agent, AgentRunner):
            await agent._handle_user_message_validated(
                session_id,
                content,
                images,
                audio_input=audio_input,
                live_times=None if caller_is_phone else payload.get("live_times"),
                **extra,
            )
        else:
            if audio is not None:
                extra["audio"] = audio
            await agent.handle_user_message(session_id, content, images, **extra)
    elif msg_type == "steer":
        if not has_rights(rights, "all"):
            await deny()
            return
        if await blocked_by_move():
            return
        try:
            check_frame_size(payload)
        except ValueError as exc:
            await send_json({"type": "error", "message": str(exc)})
            return
        content = str(payload.get("content") or "")
        mode = str(payload.get("mode") or "queue")
        images = payload.get("images") or []
        if not isinstance(images, list):
            images = []
        raw_pins = payload.get("pins")
        if raw_pins is not None and not isinstance(raw_pins, list):
            await send_json({"type": "error", "message": "Invalid preview pin."})  # words: draft
            return
        raw_attachments = payload.get("attachments")
        if raw_attachments is not None and not isinstance(raw_attachments, list):
            await send_json({"type": "error", "message": "Invalid message attachment."})  # words: draft
            return
        audio = payload.get("audio")
        audio_input = None
        if audio is not None:
            try:
                audio_input = parse_audio_clip(audio)
            except ValueError as exc:
                await send_json({"type": "error", "message": str(exc)})
                return
        extra = {}
        if payload.get("worker") is not None:
            try:
                extra["worker"] = WorkerChoice.model_validate(payload["worker"])
            except ValidationError:
                await send_json({"type": "error", "message": words.NOT_OFFERED})
                return
        if raw_pins:
            extra["pins"] = raw_pins
        if raw_attachments:
            extra["attachments"] = raw_attachments
        if isinstance(agent, AgentRunner):
            await agent._handle_steer_validated(
                session_id,
                content,
                mode=mode,
                images=images,
                audio_input=audio_input,
                live_times=None if caller_is_phone else payload.get("live_times"),
                **extra,
            )
        else:
            if audio is not None:
                extra["audio"] = audio
            await agent.handle_steer(session_id, content, mode=mode, images=images, **extra)
    elif msg_type == "cancel_steer":
        if not has_rights(rights, "all"):
            await deny()
            return
        if await blocked_by_move():
            return
        steer_id = str(payload.get("steer_id") or "")
        removed = await agent.cancel_steer(session_id, steer_id)
        if not removed:
            await send_json(
                {
                    "type": "error",
                    "message": f"Queued steer not found: {steer_id}",
                }
            )
    elif msg_type == "approval_decision":
        if not has_rights(rights, "answer"):
            await deny()
            return
        if await blocked_by_move():
            return
        approval_id = str(payload.get("approval_id") or "")
        decision = str(payload.get("decision") or "")
        if decision not in ("approve", "reject", "approve_session", "approve_always", "approve_hook", "allow_site"):
            await send_json(
                {
                    "type": "error",
                    "message": f"Invalid approval decision: {decision}",
                }
            )
            return
        if decision not in SINGLE_SHOT_APPROVAL_DECISIONS and not has_rights(rights, "all"):
            await deny()
            return
        if decision in ("approve_always", "approve_hook", "allow_site") and (
            ws_scope and b"x-hypergravity-sure" in dict(ws_scope.get("headers", []))
        ):
            # Lasting grants from new clients go through the HTTP approval route.
            await deny()
            return
        outcome = await agent.resolve_approval(
            approval_id,
            decision,
            expected_session_id=session_id,
            **({"hook_sha256": payload["hook_sha256"]} if "hook_sha256" in payload else {}),
        )
        if not outcome.ok:
            await send_json(
                {
                    "type": "error",
                    "message": outcome.detail
                    or f"Approval rejected: {approval_id}",
                }
            )
    elif msg_type == "question_answer":
        if not has_rights(rights, "answer"):
            await deny()
            return
        if await blocked_by_move():
            return
        question_id = str(payload.get("question_id") or "")
        answer = str(payload.get("answer") or "")
        outcome = await agent.resolve_question(
            question_id,
            answer,
            expected_session_id=session_id,
        )
        if not outcome.ok:
            await send_json(
                {
                    "type": "error",
                    "message": outcome.detail
                    or f"Question rejected: {question_id}",
                }
            )
    elif msg_type == "set_mode":
        if not has_rights(rights, "all") or change_mode is None:
            await deny()
            return
        try:
            mode = payload.get("agent_mode")
            bypass = payload.get("bypass")
            code = payload.get("code")
            if (mode is None and bypass is None) or (code is not None and (not isinstance(code, str) or not code.isascii())):
                raise ValueError()
            await change_mode(UpdateSessionRequest(agent_mode=mode, bypass=bypass), code)
        except (ValueError, Confirm, HTTPException) as exc:
            message = exc.detail if isinstance(exc, HTTPException) else words.SURE_NEEDS_YES if isinstance(exc, Confirm) else words.NOT_OFFERED
            await send_json({"type": "error", "message": message})
    elif msg_type == "load_model":
        if not has_rights(rights, "all"):
            await deny()
            return
        if await blocked_by_move():
            return
        try:
            req = LoadModelRequest.model_validate(
                {
                    "model_id": payload.get("model_id"),
                    "context_length": payload.get("context_length") or 0,
                }
            )
        except (ValidationError, ValueError, TypeError) as exc:
            await send_json(
                {
                    "type": "error",
                    "message": f"Invalid load_model payload: {exc}",
                }
            )
            return
        await agent.handle_load_model(
            session_id,
            req.model_id,
            context_length=req.context_length,
        )
    elif msg_type == "stop_generation":
        if not has_rights(rights, "answer"):
            await deny()
            return
        await agent.stop(session_id)
    else:
        if not has_rights(rights, "look"):
            await deny()
            return
        await send_json(
            {
                "type": "error",
                "message": f"Unknown event type: {msg_type}",
            }
        )


class RelayControl:
    """Starts and stops the way in through the relay while the helper keeps running."""

    def __init__(
        self, app: FastAPI, config: ServerConfig, devices: Devices, before: Before, *, enabled: bool | None
    ) -> None:
        self._app, self._config, self._devices, self._before = app, config, devices, before
        self._enabled = enabled
        self._relay: Relay | None = None
        self._room_before: RoomBefore | None = None
        self._room_id = config.wormhole_room_id
        self._mac_key = config.mac_key
        # Where phones find it. `None` while it is switched off.
        self.url: str | None = None

    @property
    def enabled(self) -> bool:
        return self._relay is not None

    @property
    def active_relay(self) -> Relay | None:
        return self._relay

    @property
    def connected(self) -> bool:
        return self._relay is not None and self._relay.connected

    @property
    def apns_configured(self) -> bool:
        return self._relay is not None and self._relay.apns_configured

    @property
    def apns_probed(self) -> bool:
        return self._relay is not None and self._relay.apns_probed

    @property
    def host_auth(self) -> str:
        if self._relay is not None:
            return self._relay.host_auth
        host = derive_key(
            decode_key(self._config.wormhole_host_secret),
            f"hypergravity-wormhole-host-v1:{self._config.wormhole_room_id}",
        )
        return encode_key(host)

    async def probe_health(self) -> bool:
        return await self._relay.probe_health() if self._relay is not None else False

    async def reconnect(self, timeout: float = 10.0) -> bool:
        return await self._relay.reconnect(timeout=timeout) if self._relay is not None else False

    async def register_guest_proof(self, proof_hash: str, *, expires_at: int) -> str:
        if self._relay is None:
            return "unavailable"
        return await self._relay.register_guest_proof(proof_hash, expires_at=expires_at)

    async def revoke_guest_proof(self, proof_hash: str) -> bool:
        if self._relay is None:
            return False
        return await self._relay.revoke_guest_proof(proof_hash)

    def start(self) -> None:
        self._room_id = self._config.wormhole_room_id
        self._mac_key = self._config.mac_key
        if self._enabled is True:
            self.url = normalize_wormhole_url(self._config.wormhole_url)
        else:
            self.url = resolve_effective_wormhole_url(self._config.wormhole_url)
        if self.url and self._enabled is not False:
            self._relay = Relay(self._app, self._devices, self._config, self.url)
            if (triggers := getattr(self._app.state, "rules_triggers", None)) is not None:
                triggers.attach(relay=self._relay)
            self._relay.start()
            if "room" in (self._before.kept or {}):
                self._room_before = RoomBefore(self._before, self.url)
                self._room_before.start()

    async def stop(self) -> None:
        rooms, self._relay, self._room_before = (self._relay, self._room_before), None, None
        for room in rooms:
            if room is not None:
                await room.stop()

    async def restart(self) -> None:
        rotated = (
            self._config.wormhole_room_id != self._room_id
            or self._config.mac_key != self._mac_key
        )
        if rotated and (guests := getattr(self._app.state, "guests", None)) is not None:
            await guests.revoke_all(relay=self._relay)
        await self.stop()
        self.start()


class MdnsController:
    """Starts `dns-sd -R` once when a phone can look for this Mac, and stops it on shutdown."""

    def __init__(self, port: int, *, enabled: bool) -> None:
        self._port = port
        self._enabled = enabled
        self._lock = asyncio.Lock()
        self._proc: asyncio.subprocess.Process | None = None
        self._closed = False

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def ensure_started(self) -> bool:
        async with self._lock:
            if self._closed or not self._enabled:
                return False
            if self._proc is not None and self._proc.returncode is None:
                return True
            if not shutil.which("dns-sd"):
                return False
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    "dns-sd",
                    "-R",
                    "Hypergravity",
                    "_hypergravity._tcp",
                    "local",
                    str(self._port),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError:
                self._proc = None
                return False
            return True

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except (asyncio.TimeoutError, ProcessLookupError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except (asyncio.TimeoutError, ProcessLookupError):
                    pass


def create_app(
    *,
    config: ServerConfig,
    db: Database | None = None,
    lmstudio: LMStudioClient | None = None,
    enable_mdns: bool | None = None,
    enable_wormhole: bool | None = None,
    network: socket.socket | Sequence[socket.socket] | None = None,
    callers: Callers | None = None,
    mac_app_secret: str | None = None,
    app_key: str | None = None,
    update_committed: threading.Event | None = None,
    simulators: SimulatorService | None = None,
    warm_routes: bool = False,
    paired_lan: bool = False,
) -> FastAPI:
    """The helper. What serves it over HTTP must listen on 127.0.0.1 alone. Phones come in through
    `network` and the relay, and only over their own channel (door.py). `callers` sends away
    programs that the helper has started itself."""
    devices, before = Devices(config), Before(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg = config
        database = db or Database()
        await asyncio.gather(
            asyncio.to_thread(host_keys.load),
            database.init(),
        )
        lm_client = lmstudio or models_for(cfg)
        await lm_client.start()
        broadcaster = SessionBroadcaster()
        approvals = ApprovalManager()
        questions = QuestionManager()
        agent = AgentRunner(
            db=database,
            lmstudio=lm_client,
            broadcaster=broadcaster,
            approvals=approvals,
            questions=questions,
        )
        # Reconcile stale pending approvals/questions from any prior crashed process (H03).
        await agent.reconcile_startup()

        async def _startup_housekeeping() -> None:
            from .screen_stream import recover_screen_record

            await asyncio.to_thread(drop_old_kept_before, database.db_path.parent)
            await agent.given.sweep()
            await asyncio.to_thread(remove_leftovers)
            await asyncio.to_thread(clear_workshop)
            await asyncio.to_thread(recover_screen_record, database.db_path)

        sweep = asyncio.create_task(
            _startup_housekeeping(),
            name="hg-startup-housekeeping",
        )

        def _on_sweep_done(task: asyncio.Task[Any]) -> None:
            if not task.cancelled() and (exc := task.exception()) is not None:
                logger.warning("Startup housekeeping failed: %s", type(exc).__name__)

        sweep.add_done_callback(_on_sweep_done)
        app.state.preview_proxy_client = create_proxy_client()
        projects = Projects(database)
        await asyncio.gather(
            agent.own_folders.start(),
            agent.agents.load(database),
            projects.start(),
        )
        agent.guard_settings_provider = lambda: cfg.workers.get("guards")
        work = WorkKeeper(agent, Engine(), projects)
        work.worker_settings_provider = lambda: cfg.workers
        await work.start()
        steps = WorkSteps(agent, work, lambda agent_id: default_model_of(agent_id, app))
        await steps.start()
        agent.helping.default_model_of = lambda agent_id: default_model_of(agent_id, app)
        await agent.helping.recover()
        events = EventHub()
        database.on_change = events.changed
        prior_work_for = work.work_for
        prior_tell = work.tell
        races = Races(
            agent,
            work,
            lambda agent_id: default_model_of(agent_id, app),
            on_event=events.race_updated,
            session_lock=steps.lock_for,
            on_work_changed=prior_tell,
        )
        work.is_racing = races.is_racing

        def _work_for_with_race(session: SessionSummary) -> Work:
            return races.attach_work_to(session.id, prior_work_for(session))

        def _tell_with_race(session_id: str) -> None:
            prior_tell(session_id)
            races.hear_work(session_id)
            events.changed()

        work.work_for = _work_for_with_race  # type: ignore[method-assign]
        work.tell = _tell_with_race  # type: ignore[method-assign]
        prior_on_event = agent.broadcaster.on_event

        def _on_session_event(session_id: str, event: dict[str, Any]) -> None:
            prior_on_event(session_id, event)
            races.hear(session_id, event)

        agent.broadcaster.on_event = _on_session_event
        files = Files(agent, work)

        app.state.config = cfg
        app.state.db = database
        app.state.lmstudio = lm_client
        app.state.voices = voices = Voices(database.db_path.parent / "voices", installed())
        app.state.broadcaster = broadcaster
        app.state.approvals = approvals
        app.state.questions = questions
        agent.widget_port = cfg.port
        app.state.agent = agent
        app.state.projects = projects
        app.state.work = work
        app.state.why = work.origins
        app.state.steps = steps
        sim_service = simulators or getattr(app.state, "simulators", None) or SimulatorService()
        if sim_service._in_use_by is None:
            def _combined_owners() -> dict[str, str]:
                owners = dict(sim_service._claims)
                for sid, rec in work.records.items():
                    if rec.simulator_udid:
                        owners[rec.simulator_udid] = sid
                return owners

            sim_service._in_use_by = _combined_owners
        for sid, rec in work.records.items():
            if rec.simulator_udid:
                with suppress(SimulatorConflictError, SimulatorInputError):
                    sim_service.claim(rec.simulator_udid, sid)
        app.state.simulators = sim_service
        app.state.events = events
        app.state.races = races
        app.state.files = files
        app.state.finder = finder = Finder(files, work)
        app.state.keys = keys = Keys(files, database)
        app.state.losses = losses = Losses(database, keys, files)
        agent.losses = losses
        app.state.asked = asked = Asked(agent, keys)
        agent.asked = asked
        app.state.search = search = SearchIndex(database, work=work, agent=agent)
        app.state.glance_scrubber = glance_scrubber = WidgetScrubber(database, work=work, agent=agent)
        work.external_mcp.widget_scrubber = glance_scrubber

        async def on_keys_change(full: str, before: env.Env, now: env.Env) -> None:
            try:
                await losses.by_person(full, before, now)
            finally:
                try:
                    await search.on_keys_change(full, before, now)
                finally:
                    await glance_scrubber.on_keys_change(full, before, now)

        keys.on_change = on_keys_change
        app.state.imports = ImportStore(database)
        app.state.live_sockets = set()
        app.state.model_memory = ModelMemory()
        computer = app.state.computer = agent.computer = Computer(database.db_path.parent / "computer")
        computer.broadcast, computer.stop_session = broadcaster.broadcast, agent.stop
        computer.end_live = agent.early.discard
        computer.scrub = agent.nets.out_of
        places = PlaceRegistry(config=cfg, lmstudio=lm_client, database=database)
        agent.places = places
        tunnels = TunnelManager(places, own_port=cfg.port)
        moves = MoveManager(
            database=database,
            agent=agent,
            work=work,
            projects=projects,
            registry=places,
            config=cfg,
        )
        work.moves = moves
        app.state.places = places
        app.state.tunnels = tunnels
        app.state.moves = moves
        tools_store = ToolsStore(
            on_prune_tools=lambda server_id, names: prune_allowed_tools(database, projects, server_id, names)
        )
        agent.tools = tools_store
        app.state.tools = tools_store
        lm_client.tell_everyone(broadcaster.broadcast_all)

        should_mdns = (
            enable_mdns
            if enable_mdns is not None
            else os.environ.get("HYPERGRAVITY_DISABLE_MDNS", "").lower()
            not in ("1", "true", "yes")
        )
        relay = RelayControl(app, cfg, devices, before, enabled=enable_wormhole)
        notifications = Notifications(
            config=cfg,
            db=database,
            agent=agent,
            work=work,
            devices=devices,
            relay=relay,
            scrubber=glance_scrubber,
        )
        guests = Guests(
            db=database,
            config=cfg,
            devices=devices,
            relay=relay,
            agent=agent,
            work=work,
        )
        rules_store = RulesStore(database)
        rules_store.on_rule_run = work.note_rule_run

        _, _, _, _, _, _, _, _, _, _, _, unattended_ids, push_rows = await asyncio.gather(
            races.start(),
            files.start(),
            voices.start(),
            losses.start(),
            search.start(),
            places.start(),
            moves.start(),
            tools_store.start(),
            notifications.start(),
            guests.start(),
            rules_store.start(),
            database.unattended(),
            database.list_device_pushes(),
        )
        # Also those from before work in apps was on for everybody.
        computer.keep_out(*unattended_ids)
        computer.start()
        abort_retry_task: asyncio.Task[int] | None = (
            asyncio.create_task(moves.retry_pending_aborts())
            if any(rec.pending_abort_move_id for rec in moves._cache.values())
            else None
        )
        devices.on_rights_downgraded = notifications._handle_device_removed
        for row in push_rows:
            dev_id = str(row["device_id"])
            if devices.rights_of(dev_id) not in ("answer", "all"):
                await notifications.clear_device(dev_id)
        app.state.relay = relay
        app.state.notifications = notifications
        night_store = NightStore(database, nets=agent.nets)
        night_probe = PowerProbe()
        night_runner = ApiNightRunner(
            agent=agent,
            keeper=work,
            store=night_store,
            projects=projects,
            probe=night_probe,
            notifications=notifications,
            default_model_of=lambda agent_id: default_model_of(agent_id, app),
            on_update=events.night_updated,
        )
        app.state.night_store = night_store
        app.state.night_probe = night_probe
        app.state.night_runner = night_runner
        app.state.agent.night_tracks = night_runner.tracks
        app.state.night_lock = asyncio.Lock()
        app.state.night_task = None
        recovery_task = asyncio.create_task(
            recover_night_on_startup(app), name="hg-night-recover"
        )
        app.state.night_recovery_task = recovery_task

        def _clear_recovery(done: asyncio.Task[Any]) -> None:
            if getattr(app.state, "night_recovery_task", None) is done:
                app.state.night_recovery_task = None

        recovery_task.add_done_callback(_clear_recovery)
        app.state.guests = guests
        prior_on_guest_event = agent.broadcaster.on_event

        def _on_session_event_with_guests(session_id: str, event: dict[str, Any]) -> None:
            prior_on_guest_event(session_id, event)
            guests.hear(session_id, event)

        agent.broadcaster.on_event = _on_session_event_with_guests

        async def propose_rule(project: str, arguments: dict[str, Any]) -> str:
            offer = await record_agent_suggestion(rules_store, project, arguments, emit=events.broadcast)
            # The preview may include existing project files. Only the person needs it.
            return json.dumps({"id": offer["id"], "status": offer["status"]})

        agent.propose_rule = propose_rule
        rules_runner = RulesRunner(
            rules_store,
            agent=agent,
            keeper=work,
            power_probe=night_probe,
            on_event=events.broadcast,
            default_model_of=lambda agent_id: default_model_of(agent_id, app),
        )
        rules_triggers = RulesTriggers(
            rules_store,
            rules_runner,
            projects=projects,
            engine=work._engine,
            pacer=agent.agents.pacer,
            mac_key=cfg.mac_key,
        )
        rules_triggers.attach(keeper=work, checker=work.checker)
        async def _known_session_projects() -> set[str]:
            return {
                os.path.realpath(work.project_of(session))
                for session in await database.list_sessions()
            }

        events.known_projects = _known_session_projects

        async def offer_correction(project: str) -> None:
            suggestion = await scan_and_offer(
                database, rules_store, project_path=project, nets=agent.nets,
                project_resolver=work.project_of,
            )
            if suggestion is not None:
                for offer in await visible_suggestions(rules_store, project_path=project):
                    if offer["id"] == suggestion["id"]:
                        await events.rule_offer_updated(offer)
                        break

        work.on_user_turn = offer_correction

        async def _decision_rule_steps(request: Request | None = None) -> list[dict[str, Any]]:
            if request is not None and (
                "phone" in request.scope
                or not is_this_mac(request.client.host if request.client else None)
            ):
                return await held_rule_decisions(
                    rules_store, known_projects=await _known_session_projects()
                )
            return await held_rule_decisions(rules_store)

        app.state.rules_store = rules_store
        app.state.rules_runner = rules_runner
        app.state.rules_triggers = rules_triggers
        app.state.decision_rule_steps = _decision_rule_steps
        rules_recovery_task = asyncio.create_task(
            rules_runner.recover_runs(resume=True), name="hg-rules-recover"
        )
        app.state.rules_recovery_task = rules_recovery_task

        def _clear_rules_recovery(done: asyncio.Task[Any]) -> None:
            if getattr(app.state, "rules_recovery_task", None) is done:
                app.state.rules_recovery_task = None

        rules_recovery_task.add_done_callback(_clear_rules_recovery)
        await rules_triggers.start()
        app.state.pending_purges = {}
        app.state.delete_tokens = {}
        app.state.purging_sessions = set()
        app.state.active_purges = set()
        terminals = TerminalManager(logs_dir=None if db is None else database.db_path.parent / "terminals")
        work.terminals = terminals
        terminal_sockets = TerminalSocketHub()
        previous_terminal_revoke = devices.on_terminal_revoke

        def _on_terminal_revoke(device_id: str) -> None:
            terminal_sockets.revoke_device(device_id)
            previous_terminal_revoke(device_id)

        devices.on_terminal_revoke = _on_terminal_revoke
        app.state.terminals = terminals
        agent.own_folders.is_open = terminals.is_open_in
        app.state.terminal_sockets = terminal_sockets
        app.state.terminals_closing = False
        startup_guest_revokes: list[str] = []
        for deleted in await database.list_deleted_sessions():
            await _purge_session(
                app,
                deleted.id,
                broadcast=False,
                defer_guest_revokes=startup_guest_revokes,
            )
        relay.start()
        if startup_guest_revokes:
            guests.schedule_revoke_proof_hashes(startup_guest_revokes)
        door = Door(app, devices, before)
        if network is not None:
            await door.open(network)
        local_devices = PairedLAN(door, lambda: bool(config.devices or devices.has_invitations)) if paired_lan and network is None else None
        app.state.paired_lan = local_devices
        lan_task = None
        if local_devices:
            await local_devices.refresh()
            lan_task = asyncio.create_task(local_devices.watch(), name="paired-lan")

        mdns = MdnsController(cfg.port, enabled=should_mdns and network is not None)
        app.state.mdns = mdns
        # Only advertise when a phone is paired, expected from before, or holding a live code.
        mdns_start_task: asyncio.Task[bool] | None = (
            asyncio.create_task(mdns.ensure_started(), name="hg-mdns-start")
            if (devices.summary() or before.kept or devices.has_invitations)
            else None
        )

        diagnostics = Diagnostics(database.db_path)
        app.state.diagnostics = diagnostics
        logging.getLogger(__package__).addHandler(diagnostics)
        sampling = asyncio.create_task(diagnostics.collect())
        if warm_routes:
            warm()
        try:
            yield
        finally:
            if warming:
                await asyncio.gather(warming, return_exceptions=True)
            if not sweep.done():
                sweep.cancel()
            await asyncio.gather(sweep, return_exceptions=True)
            logging.getLogger(__package__).removeHandler(diagnostics)
            sampling.cancel()
            await asyncio.gather(sampling, return_exceptions=True)
            if lan_task:
                lan_task.cancel()
                await asyncio.gather(lan_task, return_exceptions=True)
            door.close()
            pending = list(app.state.pending_purges.values())
            app.state.pending_purges.clear()
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            active = list(app.state.active_purges)
            if active:
                await asyncio.gather(*active, return_exceptions=True)
            recovery_task_now: asyncio.Task[Any] | None = app.state.night_recovery_task
            app.state.night_recovery_task = None
            if recovery_task_now is not None and not recovery_task_now.done():
                recovery_task_now.cancel()
                with suppress(asyncio.CancelledError):
                    await recovery_task_now
            night_task: asyncio.Task[Any] | None = app.state.night_task
            app.state.night_task = None
            if night_task is not None and not night_task.done():
                night_task.cancel()
                with suppress(asyncio.CancelledError):
                    await night_task
            rules_recovery_now: asyncio.Task[Any] | None = app.state.rules_recovery_task
            app.state.rules_recovery_task = None
            if rules_recovery_now is not None and not rules_recovery_now.done():
                rules_recovery_now.cancel()
                with suppress(asyncio.CancelledError):
                    await rules_recovery_now
            await rules_triggers.close()
            await night_runner.close()
            app.state.terminals_closing = True
            await notifications.close()
            await relay.stop()
            await guests.close()
            await devices.close()
            if abort_retry_task is not None:
                if not abort_retry_task.done():
                    abort_retry_task.cancel()
                await asyncio.gather(abort_retry_task, return_exceptions=True)
            await tunnels.close_all()
            await places.close()
            await terminal_sockets.close_all()
            await terminals.close_all()
            devices.on_terminal_revoke = previous_terminal_revoke
            await search.close()
            await losses.close()
            await keys.close()
            await finder.close()
            await files.close()
            await steps.close()
            await close_host_sign_ins()
            await tools_store.close()
            await agent.shutdown()
            await computer.close()
            await races.close()
            database.on_change = None
            events.close_all()
            await asked.close()
            await work.close()
            await voices.close()
            await lm_client.close()
            await app.state.preview_proxy_client.aclose()
            await app.state.model_memory.close()
            if mdns_start_task is not None:
                if not mdns_start_task.done():
                    mdns_start_task.cancel()
                await asyncio.gather(mdns_start_task, return_exceptions=True)
            await mdns.close()

    app = FastAPI(title="Hypergravity", version=__version__, lifespan=lifespan, openapi_url=None)
    if update_committed is not None:
        app.add_middleware(update_activity.Trial, committed=update_committed)
    app.add_middleware(ReaderLanguage)

    @app.exception_handler(HTTPException)
    @app.exception_handler(RuntimeError)
    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def disk_error(request: Request | WebSocket, exc: Exception) -> Response | None:
        if history := getattr(request.app.state, "diagnostics", None):
            if isinstance(exc, HTTPException):
                history.errors.append(Failure(utc=int(time.time()), kind="http", status=exc.status_code))
            else:
                history.errors.append(Failure(
                    utc=int(time.time()), kind="storage" if isinstance(exc, (OSError, sqlite3.Error)) else "runtime",
                ))
        database: Database | None = getattr(request.app.state, "db", db)
        path = database.db_path if database else None
        if not disk_space.is_disk_full_error(exc, path):
            # Older routes passed system errors, including absolute paths, straight through.
            cause = exc.__cause__
            if (isinstance(exc, HTTPException) and isinstance(cause, OSError)
                    and cause.errno is not None and exc.detail == str(cause)):
                exc = cause
            if isinstance(exc, HTTPException):
                if isinstance(exc.detail, i18n.Word) and exc.detail.key in {"NOT_OFFERED", "CHECKS_ARE_RUNNING"}:
                    return JSONResponse({"detail": exc.detail, "code": exc.detail.key.lower()},
                                        status_code=exc.status_code, headers=exc.headers)
                return await http_exception_handler(request, exc)
            if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
                status, detail = 404, words.PATH_GONE
            elif isinstance(exc, PermissionError):
                status, detail = 403, words.PATH_DENIED
            elif isinstance(exc, OSError) and exc.errno in {errno.ENODEV, errno.ENXIO, errno.EIO, errno.ESTALE}:
                status, detail = 503, words.DRIVE_UNAVAILABLE
            elif isinstance(exc, OSError) and exc is cause:
                status, detail = 409, words.PATH_TROUBLE
            else:
                raise exc
        else:
            if database:
                database.disk_warning = True
            status, detail = 507, words.disk_full(disk_space.free_bytes(path))
        if isinstance(request, WebSocket):
            await request.close(code=4000 + status, reason=str(detail).encode()[:123].decode(errors="ignore"))
            return None
        return JSONResponse({"detail": detail}, status_code=status, headers={"Cache-Control": "no-store"})

    app.state.devices, app.state.before, app.state.callers = devices, before, callers
    app.state.mac_app_secret = mac_app_secret
    app.state.app_key = app_key
    if simulators is not None:
        app.state.simulators = simulators

    # C02: No wildcard CORS by default; opt-in via HYPERGRAVITY_CORS_ORIGINS.
    cors_origins = get_cors_origins()
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    async def require_auth(connection: HTTPConnection) -> None:
        if "guest" in connection.scope:
            raise HTTPException(status_code=403, detail=words.GUEST_NO_ACCESS)
        # Only the channel can put a phone in the scope.
        if "phone" in connection.scope:
            return
        if connection.scope.get(MAC_VERIFIED_SCOPE_KEY):
            return
        token = extract_bearer(connection.headers.get("authorization"))
        if (token and token.startswith("hg_widget_") and connection.client
                and connection.client.host == "127.0.0.1" and is_widget_update(connection)):
            sid = connection.app.state.agent.widget_session(token)
            if sid:
                connection.scope["widget_session"] = sid
                return
        if not is_known_key(token, connection.app.state):
            raise HTTPException(status_code=401, detail="Unauthorized")
        if problem := await problem_with_peer(connection, token):
            raise HTTPException(status_code=403, detail=problem)
        connection.scope[MAC_VERIFIED_SCOPE_KEY] = True

    async def socket_is_allowed(websocket: WebSocket) -> bool:
        try:
            await require_auth(websocket)
            return True
        except HTTPException as exc:
            await websocket.close(code=4000 + exc.status_code)
            return False

    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    def more_routes(app: FastAPI) -> None:
        from .actions_api import register_actions_routes
        from .agents_api import register_agent_routes
        from .computer.api import register_computer_routes
        from .permissions import MacFolders, register_permissions
        from .docs.api import register_docs_routes
        from .first_start import register_first_start_routes
        from .git_api import register_git_routes
        from .glance_api import register_glance_routes
        from .imports.api import register_import_routes
        from .keys_api import register_keys_routes
        from .localmodels.routes import register_model_routes
        from .phone_import import register_phone_import_routes
        from .places.api import register_places_routes
        from .places.cloud import register_cloud_routes
        from .project_api import register_project_routes
        from .screen import register_screen_routes
        from .speaking_api import register_speaking_routes
        from .voices.routes import register_voice_routes
        from .workers_api import register_worker_routes

        register_actions_routes(app, require_auth)
        register_agent_routes(app, require_auth, require_this_mac)
        register_computer_routes(app, require_auth)
        register_permissions(app, require_auth, MacFolders())
        register_screen_routes(app, require_auth)
        register_docs_routes(app, require_auth)
        register_first_start_routes(app, require_auth)
        register_git_routes(app, require_auth)
        register_glance_routes(app, require_auth)
        register_model_routes(app, require_auth, require_this_mac)
        register_keys_routes(app, require_auth, require_this_mac)
        register_phone_import_routes(app, require_auth)
        register_cloud_routes(app, require_auth)
        register_places_routes(app, require_auth, require_this_mac, socket_is_allowed)
        register_speaking_routes(app, require_auth)
        register_voice_routes(app, require_auth)
        register_worker_routes(app, require_auth, require_this_mac)
        register_project_routes(app, require_auth)
        register_import_routes(
            app,
            require_auth,
            require_this_mac,
            default_model_of=default_model_of,
            as_it_is_now=_as_it_is_now,
        )

    async def prepare_routes() -> None:
        # Build privately. Only the event loop publishes the verified table.
        def build() -> FastAPI:
            extra = FastAPI(openapi_url=None)
            extra.state = app.state
            more_routes(extra)
            verify_route_scopes(extra)
            return extra

        extra = await asyncio.to_thread(build)
        app.router.routes = [*extra.routes, *app.routes]

    warming: asyncio.Task[None] | None = None

    def warm() -> asyncio.Task[None]:
        nonlocal warming
        if warming is None:
            warming = asyncio.create_task(prepare_routes())
        return warming

    if warm_routes:
        app.add_middleware(WaitForRoutes, ready=warm)
    else:
        more_routes(app)

    register_local_routes(app, require_auth)
    register_overview_routes(app, require_auth)
    register_search_routes(app, require_auth)
    register_sure_routes(app, require_auth)
    register_work_routes(app, require_auth)
    work_multi_api.register_multi_routes(app, require_auth)
    close_host_sign_ins = register_host_routes(app, require_auth)
    register_preview_routes(app, require_auth, require_this_mac, socket_is_allowed)
    register_file_routes(app, require_auth, socket_is_allowed)
    register_tools_routes(app, require_auth, require_this_mac)
    register_night_routes(app, require_auth, require_this_mac)
    register_rules_routes(app, require_auth, require_this_mac)
    register_terminal_routes(app, require_auth)
    register_guest_routes(app, require_auth)

    @app.get("/health", dependencies=[allow("public")])
    async def health(request: Request) -> dict[str, str | int]:
        return identity(request.app.state.config)

    async def _places(request: Request) -> dict[str, str | None]:
        cfg: ServerConfig = request.app.state.config
        local_devices = getattr(request.app.state, "paired_lan", None)
        if local_devices:
            lan_url = await local_devices.refresh(inviting=request.method == "POST")
            tailscale_url = None
            if request.method == "POST" and not lan_url and not request.app.state.relay.url:
                raise HTTPException(409, "Connect to a private network and try pairing again.")  # words: draft
        else:
            lan_url, tailscale_url = await async_get_network_urls(cfg.port)
        return pairing_places(
            cfg, lan_url=lan_url, tailscale_url=tailscale_url, relay_url=request.app.state.relay.url
        )

    @app.get("/api/updates/activity", dependencies=mac_guards)
    async def update_status(request: Request) -> dict[str, object]:
        return await update_activity.activity(request.app.state)

    @app.get("/api/pairing", dependencies=mac_guards)
    async def get_pairing(request: Request) -> dict[str, str | None]:
        return await _places(request)

    @app.post("/api/pairing", dependencies=mac_guards)
    async def make_pairing_code(
        request: Request,
        response: Response,
        body: PairingRequest | None = None,
    ) -> dict[str, Any]:
        """A new code, for one device and for `seconds`. The codes made before still work too."""
        response.headers["Cache-Control"] = "no-store"
        await request.app.state.mdns.ensure_started()
        kind = body.kind if body is not None else "phone"
        rights = body.rights if body is not None else "all"
        scoped = _ScopedInvite(request.app.state.devices, kind=kind, rights=rights)
        code = new_pairing_code(request.app.state.config, scoped, await _places(request))  # type: ignore[arg-type]
        return {**code, "kind": kind, "rights": rights}

    @app.delete("/api/pairing", dependencies=mac_guards)
    async def forget_pairing_codes(request: Request) -> dict[str, str]:
        """When the window with the code is closed. Nobody can use a picture of it any more."""
        devices.forget_invitations()
        if local_devices := getattr(request.app.state, "paired_lan", None):
            await local_devices.refresh()
        return {"status": "forgotten"}

    @app.get("/api/doctor", dependencies=mac_guards)
    async def check_mac(request: Request, response: Response) -> list[doctor.Line]:
        response.headers["Cache-Control"] = "no-store"
        return await doctor.inspect(request.app.state)

    @app.post("/api/doctor", dependencies=mac_guards)
    async def repair_mac(request: Request, response: Response, body: doctor.Repair) -> list[doctor.Line]:
        response.headers["Cache-Control"] = "no-store"
        if body.action == "processes":
            if not body.confirm or not hasattr(request.state, "receipt"):
                raise HTTPException(409, words.SURE_CHANGED)
            await doctor.stop(request.state.leftovers)
        return await doctor.inspect(request.app.state, refresh=body.action == "safe")

    @app.get("/api/storage", dependencies=mac_guards)
    async def measure_storage(request: Request, response: Response) -> storage.Storage:
        response.headers["Cache-Control"] = "no-store"
        state = request.app.state
        return await storage.measure(state.db, state.work.projects, state.lmstudio)

    @app.post("/api/storage", dependencies=mac_guards)
    async def reduce_storage(request: Request, body: storage.MakeRoom) -> dict[str, bool]:
        state = request.app.state
        if body.kind != "conversations" and not hasattr(request.state, "receipt"):
            raise HTTPException(409, words.SURE_CHANGED)
        try:
            await storage.make_room(body, state.db, state.work.projects, state.lmstudio)
        except (sqlite3.Error, OSError, git_run.GitProblem):
            raise HTTPException(409, "Couldn’t finish making space. Try again when the computer is quiet.") from None  # words: draft
        return {"done": True}

    @app.get("/api/diagnostics", dependencies=all_guards)
    async def support_report(request: Request, response: Response) -> SupportReport:
        response.headers["Cache-Control"] = "no-store"
        state = request.app.state
        report = await state.diagnostics.report(state.work.projects)
        report.checks = [doctor.Finding(part=row.part, result=row.result) for row in await doctor.inspect(state)]
        return report

    @app.get("/api/status", dependencies=look_guards)
    async def get_status(request: Request) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        relay: RelayControl = request.app.state.relay
        lm: LMStudioClient = request.app.state.lmstudio
        model_memory: ModelMemory = request.app.state.model_memory
        (
            online,
            loaded_models,
            mem,
            (lan_url, tailscale_url),
            in_use,
        ) = await asyncio.gather(
            lm.is_online(),
            lm.get_loaded_models(),
            asyncio.to_thread(get_memory_telemetry),
            async_get_network_urls(cfg.port),
            lm.about_loaded(),
        )
        if local_devices := getattr(request.app.state, "paired_lan", None):
            lan_url, tailscale_url = local_devices.url, None
        hw = await asyncio.to_thread(get_hardware_telemetry, mem=mem)
        model_mem = await model_memory.read(cfg.lm_studio_url) if loaded_models else {}
        night_runner: NightRunner | None = getattr(request.app.state, "night_runner", None)
        return {
            "hostname": get_hostname(),
            "os": normalize_os(),
            "arch": normalize_arch(),
            "hardware": hw,
            "bypass_modes": True,
            "work_without_project": True,
            "starts_agents_early": True,
            "starts_live": True,
            "takes_files": True,
            "server_id": cfg.server_id,
            "lan_url": lan_url,
            "tailscale_url": tailscale_url,
            "wormhole_url": relay.url,
            "wormhole_connected": relay.connected,
            "push_ready": request.app.state.notifications.is_push_ready(),
            "push_devices": request.app.state.notifications.push_device_count(),
            "lm_studio_online": online,
            "loaded_models": loaded_models,
            "default_workspace": cfg.default_workspace,
            "memory_total_gb": mem["memory_total_gb"],
            "memory_used_gb": mem["memory_used_gb"],
            "memory_available_gb": mem["memory_available_gb"],
            "swap_used_gb": mem["swap_used_gb"],
            "night_keep_awake": bool(night_runner.keep_awake) if night_runner is not None else False,
            **(model_mem if loaded_models else {}),
            "model": in_use,
            "last_model": None if in_use else lm.went,
            **_memory_of(in_use),
        }


    @app.get("/api/workspaces", dependencies=all_guards)
    async def list_workspaces(
        request: Request,
        path: str | None = Query(default=None),
    ) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        target = Path(path).expanduser() if path else Path(cfg.default_workspace or Path.home()).expanduser()
        if not target.exists():
            if path is None:
                target = Path.home()
            else:
                raise HTTPException(status_code=404, detail=f"Path not found: {target}.")
        try:
            current = target.resolve()
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid path: {exc}") from exc

        if not current.exists():
            raise HTTPException(status_code=404, detail=f"Path not found: {current}.")
        if not current.is_dir():
            raise HTTPException(status_code=400, detail=f"Not a folder: {current}.")

        parent = str(current.parent) if current.parent != current else None
        entries: list[dict[str, Any]] = []
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except PermissionError as exc:
            raise HTTPException(
                status_code=403, detail=f"Permission denied: {current}."
            ) from exc

        for child in children:
            if child.name.startswith("."):
                continue
            try:
                if child.is_dir():
                    entries.append(
                        {
                            "name": child.name,
                            "path": str(child.resolve()),
                            "is_dir": True,
                        }
                    )
            except OSError:
                continue

        return {
            "current_path": str(current),
            "parent_path": parent,
            "quick_paths": _build_quick_paths(
                cfg.default_workspace or DEFAULT_WORKSPACE
            ),
            "entries": entries,
        }

    @app.get("/api/sessions", dependencies=look_guards)
    async def list_sessions(
        request: Request,
        include_archived: bool = Query(default=False),
        archived_only: bool = Query(default=False),
        limit: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        if database.disk_warning:
            disk_space.require_room(database.db_path)
        await database.flush_messages()
        database.disk_warning = False
        archived_count = await database.count_archived_sessions()
        if archived_only:
            page_limit = limit if limit is not None else ARCHIVED_PAGE_SIZE
            rows = await database.list_sessions(
                archived_only=True, limit=page_limit + 1, offset=offset
            )
            has_more = len(rows) > page_limit
            return {
                "sessions": [_as_it_is_now(s, request).model_dump() for s in rows[:page_limit]],
                "archived_count": archived_count,
                "has_more": has_more,
            }
        if limit is not None:
            rows = await database.list_sessions(
                include_archived=include_archived, limit=limit + 1, offset=offset
            )
            has_more = len(rows) > limit
            return {
                "sessions": [_as_it_is_now(s, request).model_dump() for s in rows[:limit]],
                "archived_count": archived_count,
                "has_more": has_more,
            }
        sessions = await database.list_sessions(
            include_archived=include_archived, offset=offset
        )
        return {
            "sessions": [
                _as_it_is_now(s, request).model_dump() for s in sessions
            ],
            "archived_count": archived_count,
        }

    @app.post("/api/sessions", dependencies=all_guards)
    async def create_session(
        body: CreateSessionRequest, request: Request
    ) -> SessionSummary:
        cfg: ServerConfig = request.app.state.config
        database: Database = request.app.state.db

        session_id = str(uuid.uuid4())
        if body.bypass:
            await request.app.state.sure.guard(request, again=True)
        if body.fast:
            catalog = request.app.state.agent.agents
            await catalog.settled()
            if not catalog.fast_description(body.agent_id, body.model_id or "default"):
                raise HTTPException(409, words.NOT_OFFERED)
        # A non-directory identifier keeps old helpers from silently using the default project.
        standalone = body.workspace_path in (no_project.QUESTION, no_project.WORK)
        workspace = body.workspace_path or cfg.default_workspace
        if standalone and (body.own_copy or body.repos is not None or body.issue_number is not None):
            raise HTTPException(409, words.NOT_OFFERED)
        reserved = await request.app.state.agent.early.claim(body) if body.ready_id else None
        if reserved is not None:
            session_id, workspace = reserved.id, reserved.workspace_path
        elif workspace == no_project.WORK:
            own_folders = request.app.state.agent.own_folders
            said = request.app.state.agent.nets.out_of("", without_secrets(body.first_words or body.title or ""))
            try:
                workspace = await own_folders.make(said)
            except GitProblem as exc:
                raise HTTPException(409, str(exc)) from exc
        elif standalone:
            parent = database.db_path.absolute().parent / "Questions"
            try:
                parent.mkdir(mode=0o700, exist_ok=True)
                if parent.is_symlink():
                    raise OSError
                workspace = str(parent / session_id)
                Path(workspace).mkdir(mode=0o700)
            except OSError:
                raise HTTPException(409, "Couldn’t make an empty folder for this question.") from None  # words: draft
            body = body.model_copy(update={"agent_mode": "ask", "sandbox_policy": "read_only", "auto_approve": False})
        ws_path = Path(workspace).expanduser()
        if not ws_path.is_dir():
            raise HTTPException(status_code=400, detail=_no_folder(ws_path, workspace))

        folder = str(ws_path.resolve())
        issue_source = None
        copy_target = None
        if body.issue_number is not None:
            try:
                issue_source = await request.app.state.work.requests.issue_source(folder, body.issue_number, body.tracker)
            except GitProblem as exc:
                raise HTTPException(409, str(exc)) from exc
        copy_of: str | None = None
        repos: list[RepoRecord] = []
        keeper: WorkKeeper = request.app.state.work
        configured = keeper._chosen.of(folder).repos
        if body.repos is not None and not configured:
            raise HTTPException(409, words.NOT_OFFERED)
        if len(configured) >= 2 or body.repos is not None:
            copy_of = folder
            try:
                folder, repos, copy_of = await keeper.multi.copies(folder, session_id, body.repos)
            except GitProblem as exc:
                raise HTTPException(409, words.NOT_OFFERED) from exc
        elif body.own_copy:
            copy_of = folder
            try:
                base = None
                project = await git_work.project_of(folder)
                if keeper._chosen.of(project).fetch_before_merge:
                    copy_target, base = await git_work.copy_source(folder)
                folder = await make_copy(folder, session_id, base_commit=base)
            except GitProblem as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            await request.app.state.work.setup_copy(
                copy_of, folder, session_id=session_id, allow_missing=True
            )

        try:
            session = await database.create_session(
                session_id=session_id,
                title=(body.title or "").strip() or NEW_SESSION_TITLE,
                title_key="custom" if (body.title or "").strip() else "new_session",
                workspace_path=folder,
                copy_of=copy_of,
                agent_id=body.agent_id,
                model_id=body.model_id or await default_model_of(body.agent_id, request.app),
                reasoning_effort=body.reasoning_effort,
                fast=body.fast,
                agent_mode=body.agent_mode,
                bypass=body.bypass,
                sandbox_policy=body.sandbox_policy,
                context_length=body.context_length,
                auto_approve=body.auto_approve,
            )
        except BaseException:
            if reserved:
                await request.app.state.agent.early.discard(session_id)
            if body.workspace_path == no_project.WORK:
                await request.app.state.agent.own_folders.let_go(folder)
            elif standalone:
                no_project.leave_nothing(folder)
            elif repos:
                await git_multi.remove_multi_copy(folder, repos)
            elif copy_of is not None:
                await request.app.state.work.cancel_setup(session_id, folder)
            raise
        await keeper.created(session, target=copy_target)
        if repos:
            record = keeper.records[session_id]
            record.repos, record.project = repos, copy_of
            await keeper.refresh_repos(session_id, record)
            keeper._watch()
        if issue_source:
            await request.app.state.work.taint(session.id, issue_source)
        return _as_it_is_now(session, request)

    # The Mac can stop a start before it knows the helper's session ID.
    launches: dict[uuid.UUID, str | None] = {}

    @app.delete("/api/slingshot/{ticket}", dependencies=mac_guards)
    async def cancel_start(ticket: uuid.UUID, request: Request) -> dict[str, bool]:
        if ticket not in launches:
            asyncio.get_running_loop().call_later(120, launches.pop, ticket, None)
        sid = launches.get(ticket)
        launches[ticket] = None
        computer: Computer = request.app.state.computer
        if sid and sid in computer.live:
            computer.take_over(sid, None)
            await computer.stop_session(sid)
        return {"stopped": True}

    @app.post("/api/slingshot", dependencies=mac_guards)
    async def start_live(body: LiveStart, request: Request) -> SessionSummary:
        arrived = arrival(body.live_times)
        options, ticket = body.session, body.ticket
        computer: Computer = request.app.state.computer
        agent: AgentRunner = request.app.state.agent
        if (ticket in launches or not body.content.strip() or options.workspace_path != no_project.WORK
                or options.bypass or options.auto_approve or options.agent_mode != "auto"
                or options.sandbox_policy != "workspace" or not computer.is_on("")):
            raise HTTPException(409, words.NOT_OFFERED)
        try:
            check_frame_size(body.model_dump(mode="json", exclude_none=True))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        stops = computer.stops
        launches[ticket] = ""
        try:
            session = await create_session(options, request)
            sid = session.id
            arrived["session"] = time.time()
            if (await request.is_disconnected() or launches.get(ticket) is None
                    or stops != computer.stops or not computer.is_on(sid)):
                await agent.early.discard(sid)
                await _purge_session(request.app, sid, broadcast=False, only_deleted=False)
                raise HTTPException(409, words.NOT_OFFERED)
            launches[ticket] = sid
            computer.take_over(sid, "", live=True, idle=False, strict=body.strict)
            try:
                await agent._handle_user_message_validated(sid, body.content, arrived=arrived)
                if await request.is_disconnected() or sid not in computer.live:
                    raise HTTPException(409, words.NOT_OFFERED)
                current = await agent.db.get_session(sid)
                if not current or not await agent.db.list_messages(sid):
                    raise HTTPException(409, words.NOT_OFFERED)
                return _as_it_is_now(current, request)
            except BaseException:
                await cancel_start(ticket, request)
                raise
        finally:
            asyncio.get_running_loop().call_later(120, launches.pop, ticket, None)

    @app.get("/api/sessions/{session_id}", dependencies=look_guards)
    async def get_session(session_id: str, request: Request) -> dict[str, Any]:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        session = _as_it_is_now(session, request)
        history = await branch_store.details(database, session_id, request.app.state.config.server_id)
        messages = await database.list_messages(session_id)
        pending_approvals = await database.list_pending_approvals(session_id)
        pending_questions = await database.list_pending_questions(session_id)
        queued_steers = agent.get_queued_steers(session_id)
        detail = SessionDetail(
            session=session,
            messages=messages,
            pending_approvals=pending_approvals,
            pending_questions=pending_questions,
            queued_steers=queued_steers,
            is_active=session.is_active,
            active_state=session.active_state,
            active_detail=agent.get_runtime_detail(session_id),
            active_started_at=session.active_started_at,
        )
        suggestions = await request.app.state.guests.list_suggestions(session_id)
        return {**detail.model_dump(), "suggestions": suggestions, **history}

    @app.get("/api/sessions/{session_id}/context", dependencies=look_guards)
    async def session_context(session_id: str, request: Request) -> dict[str, Any]:
        session = await request.app.state.db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return await request.app.state.agent.session_context(session)

    @app.post("/api/sessions/{session_id}/context", dependencies=all_guards)
    async def change_context(session_id: str, body: ChangeContextRequest, request: Request) -> dict[str, Any]:
        session = await request.app.state.db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        result = await request.app.state.agent.session_context(session, action=body.action, revision=body.revision)
        if result is None:
            raise HTTPException(status_code=409, detail="The session changed. Check its context again.")  # words: draft
        return result

    @app.post("/api/sessions/{session_id}/fork", dependencies=all_guards)
    async def fork_session(session_id: str, body: branches.Point, request: Request) -> dict[str, Any]:
        return await branches.split(request, session_id, body)

    @app.post("/api/sessions/{session_id}/rewind", dependencies=all_guards)
    async def rewind_session(session_id: str, body: branches.Rewind, request: Request) -> dict[str, Any]:
        return await branches.split(request, session_id, body)

    @app.patch("/api/sessions/{session_id}/steers/{steer_id}", dependencies=all_guards)
    async def change_steer(
        session_id: str, steer_id: str, body: ChangeSteerRequest | MoveSteerRequest, request: Request
    ) -> dict[str, bool]:
        agent: AgentRunner = request.app.state.agent
        if isinstance(body, MoveSteerRequest):
            changed = await agent.move_steer(session_id, steer_id, body.group, body.order, body.target)
        else:
            changed = await agent.change_steer(session_id, steer_id, body.original, body.content, body.interrupt)
        if not changed:
            raise HTTPException(status_code=409, detail="Could not change the queued message.")  # words: draft
        return {"changed": True}

    @app.post("/api/sessions/{session_id}/steps/{call_id}/put-back", dependencies=all_guards)
    async def put_back(session_id: str, call_id: str, request: Request) -> dict[str, bool]:
        agent: AgentRunner = request.app.state.agent
        if await request.app.state.db.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if why := await agent.put_back(session_id, call_id):
            raise HTTPException(status_code=409, detail=why)
        return {"put_back": True}

    @app.patch("/api/sessions/{session_id}", dependencies=all_guards)
    async def update_session(
        session_id: str,
        body: UpdateSessionRequest,
        request: Request,
    ) -> SessionSummary:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent
        work: WorkKeeper = request.app.state.work
        steps: WorkSteps = request.app.state.steps

        if lock_reason := work.move_lock_reason(session_id):
            raise HTTPException(status_code=409, detail=lock_reason)

        async with steps.lock_for(session_id):
            existing = await database.get_session(session_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="Session not found")
            if lock_reason := work.move_lock_reason(session_id):
                raise HTTPException(status_code=409, detail=lock_reason)

            if body.bypass:
                await request.app.state.sure.guard(request, again=True)
            updates = body.model_dump(exclude_none=True)
            later_changed = "later" in updates
            if later_changed:
                updates["later_until"] = _parse_later(updates.pop("later"))
            want_archived: bool | None = updates.pop("archived", None)
            if updates.get("agent_id", existing.agent_id) != existing.agent_id:
                if agent.is_running(session_id):
                    raise HTTPException(
                        status_code=409,
                        detail="The agent is still working. Stop it or wait for it to finish before switching.",
                    )
                # The names of one agent's models mean nothing to another.
                updates.setdefault(
                    "model_id",
                    await default_model_of(updates["agent_id"], request.app),
                )
            if updates.get("fast"):
                if agent.is_running(session_id) or await agent.is_rule_session(session_id) or agent.night_tracks(session_id):
                    raise HTTPException(409, words.NOT_OFFERED)
                if not agent.agents.fast_description(
                    updates.get("agent_id", existing.agent_id), updates.get("model_id", existing.model_id)
                ):
                    raise HTTPException(409, words.NOT_OFFERED)
            workspace_changed = False
            if "workspace_path" in updates:
                ws_path = Path(updates["workspace_path"]).expanduser()
                if not ws_path.is_dir():
                    raise HTTPException(status_code=400, detail=_no_folder(ws_path, updates["workspace_path"]))
                resolved_ws = str(ws_path.resolve())
                if existing.copy_of and resolved_ws != existing.workspace_path:
                    raise HTTPException(
                        status_code=409,
                        detail="This session uses its own copy. Start a new session for another folder.",
                    )
                updates["workspace_path"] = resolved_ws
                if resolved_ws != existing.workspace_path:
                    workspace_changed = True
                    updates.setdefault("bypass", False)
                    # Never carry implicit session auto-approve across workspace changes (H04).
                    if "auto_approve" not in updates:
                        updates["auto_approve"] = False

            if want_archived is True:
                current = _as_it_is_now(existing, request)
                live = work.live(session_id)
                if (
                    current.is_active
                    or agent.is_running(session_id)
                    or live.checking is not None
                    or live.landing is not None
                    or (current.work is not None and current.work.state == "working")
                ):
                    raise HTTPException(status_code=409, detail=words.STOP_BEFORE_ARCHIVE)
                updates["archived_at"] = existing.archived_at or utc_now()
            elif want_archived is False:
                updates["archived_at"] = None

            mode_changed_to_readonly = (
                "agent_mode" in updates
                and updates["agent_mode"] in ("ask", "plan")
                and updates["agent_mode"] != existing.agent_mode
            )
            sandbox_policy_changed = (
                "sandbox_policy" in updates
                and updates["sandbox_policy"] != existing.sandbox_policy
            )

            later_primed = False
            previous_later: tuple[str | None, str | None, bool] | None = None
            if later_changed and updates["later_until"] is not None:
                # Prime baseline before commit so an in-flight tell() does not clear the new snooze.
                previous_later = work.later_snapshot(session_id)
                current = _as_it_is_now(existing, request)
                work.note_later(
                    existing.model_copy(update={"later_until": updates["later_until"]}),
                    current.work,
                )
                later_primed = True

            try:
                updated = await database.update_session(session_id, **updates)
            except BaseException:
                if later_primed and previous_later is not None:
                    work.restore_later(session_id, *previous_later)
                raise
            if updated is None:
                if later_primed and previous_later is not None:
                    work.restore_later(session_id, *previous_later)
                raise HTTPException(status_code=404, detail="Session not found")
            if workspace_changed:
                await _let_folder_go(agent, existing)

            model_or_agent_changed = (
                updated.model_id != existing.model_id
                or updated.agent_id != existing.agent_id
            )
            if (
                mode_changed_to_readonly
                or workspace_changed
                or sandbox_policy_changed
                or model_or_agent_changed
            ):
                await agent.notify_session_updated(
                    session_id,
                    mode_changed_to_readonly=mode_changed_to_readonly,
                    workspace_changed=workspace_changed,
                    sandbox_policy_changed=sandbox_policy_changed,
                    model_or_agent_changed=model_or_agent_changed,
                )

            if (existing.agent_mode, existing.bypass) != (updated.agent_mode, updated.bypass):
                if agent.early.pending(session_id):
                    await agent.early.discard(session_id)
                if not existing.bypass:
                    await agent.mode_changed(updated)
                else:
                    agent.notify_settings_changed(session_id)
                work.tell(session_id)
            elif (
                existing.sandbox_policy != updated.sandbox_policy
                or existing.reasoning_effort != updated.reasoning_effort
                or existing.fast != updated.fast
                or existing.context_length != updated.context_length
                or existing.auto_approve != updated.auto_approve
            ):
                if agent.early.pending(session_id):
                    await agent.early.discard(session_id)
                agent.notify_settings_changed(session_id)
            shown = _as_it_is_now(updated, request)
            if later_primed:
                if updated.later_until is not None:
                    work.track_later(session_id)
            elif later_changed:
                work.note_later(updated, shown.work)
            return shown

    @app.post("/api/sessions/{session_id}/project", dependencies=all_guards)
    async def make_project(session_id: str, request: Request) -> SessionSummary:
        """The folder of work without a project becomes one, where it is. So the conversation and its agent notice nothing."""
        database: Database = request.app.state.db
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if session.without_project:
            await request.app.state.agent.own_folders.make_project(session.workspace_path)
            await request.app.state.agent.given.keep(session_id)
            session = await database.get_session(session_id) or session
            request.app.state.work.tell(session_id)
        return _as_it_is_now(session, request)

    @app.delete("/api/sessions/{session_id}", dependencies=all_guards)
    async def delete_session(
        session_id: str,
        request: Request,
        undo: bool = Query(default=False),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent
        work: WorkKeeper = request.app.state.work
        steps: WorkSteps = request.app.state.steps
        if not undo:
            async with steps.lock_for(session_id):
                await request.app.state.sure.guard(request, again=True)
                session = await database.get_session(session_id)
                if session is None:
                    raise HTTPException(status_code=404, detail="Session not found")
                if lock_reason := work.move_lock_reason(session_id):
                    raise HTTPException(status_code=409, detail=lock_reason)
                if work.is_landing_to_end(session_id) or session_id in work.multi.tasks:
                    raise HTTPException(409, words.MERGE_IN_PROGRESS)
                repos = record.repos if (record := work.record_of(session_id)) else None
                await agent.stop(session_id)
                guest_proof_hashes = await request.app.state.guests.collect_session_proof_hashes(session_id)
                deleted = await database.delete_session(session_id, only_live=True)
                if not deleted:
                    raise HTTPException(status_code=404, detail="Session not found")
            project_root = work.project_of(session)
            await work.cancel_setup(
                session_id, session.workspace_path if session.is_in_copy else None
            )
            await request.app.state.computer.forget(session_id)
            work.forget(session_id)
            if (simulators := getattr(request.app.state, "simulators", None)) is not None:
                simulators.release_session(session_id)
            await request.app.state.tunnels.close_for_session(session_id)
            await request.app.state.notifications.on_session_deleted(session_id)
            await request.app.state.guests.on_session_deleted(
                session_id, proof_hashes=guest_proof_hashes
            )
            agent.forget(session_id)
            await request.app.state.lmstudio.forget(session_id)
            await request.app.state.terminal_sockets.close_session(session_id)
            await request.app.state.terminals.close_session(session_id, remove_logs=True)
            await database.delete_session_terminals(session_id)
            kept, note = await _remove_session_files(
                session,
                agent,
                project_root=project_root,
                projects=request.app.state.projects,
                repos=repos,
            )
            note = await _let_folder_go(agent, session) or note
            return {
                "deleted": True,
                **({"kept": kept} if kept else {}),
                **({"note": note} if note else {}),
            }

        delete_tokens: dict[str, str] = request.app.state.delete_tokens
        pending_purges: dict[str, asyncio.Task[None]] = request.app.state.pending_purges
        purging: set[str] = request.app.state.purging_sessions
        active_purges: set[asyncio.Task[None]] = request.app.state.active_purges

        async with steps.lock_for(session_id):
            session = await database.get_session(session_id)
            if session is None:
                raise HTTPException(status_code=404, detail="Session not found")
            if lock_reason := work.move_lock_reason(session_id):
                raise HTTPException(status_code=409, detail=lock_reason)
            if work.is_landing_to_end(session_id) or session_id in work.multi.tasks:
                raise HTTPException(status_code=409, detail=words.MERGE_IN_PROGRESS)
            await work.lander.stop(session_id)
            if work.is_landing_to_end(session_id):
                raise HTTPException(status_code=409, detail=words.MERGE_IN_PROGRESS)
            work.pause(session_id)
            committed = False
            try:
                await work.checker.stop(session_id)
                if work.is_landing_to_end(session_id):
                    raise HTTPException(status_code=409, detail=words.MERGE_IN_PROGRESS)
                await agent.stop(session_id)
                if work.is_landing_to_end(session_id):
                    raise HTTPException(status_code=409, detail=words.MERGE_IN_PROGRESS)
                delete_token = uuid.uuid4().hex
                delete_tokens[session_id] = delete_token
                deleted_at = utc_now()
                deadline_mono = time.monotonic() + UNDO_DELETE_SECONDS
                undo_until = (
                    datetime.fromisoformat(deleted_at.replace("Z", "+00:00"))
                    + timedelta(seconds=UNDO_DELETE_SECONDS)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                soft = await database.soft_delete_session(session_id, deleted_at)
                if soft is None:
                    if delete_tokens.get(session_id) == delete_token:
                        delete_tokens.pop(session_id, None)
                    raise HTTPException(status_code=404, detail="Session not found")
                # Undo can restore the conversation. It must never restore control of the Mac.
                request.app.state.computer.take_over(session_id, None)
                precheck: dict[str, str | None] = {"kept": None, "note": None}

                async def _delayed_purge() -> None:
                    current = asyncio.current_task()
                    wait = max(0.0, deadline_mono - time.monotonic())
                    while True:
                        try:
                            await asyncio.sleep(wait)
                        except asyncio.CancelledError:
                            if pending_purges.get(session_id) is current:
                                pending_purges.pop(session_id, None)
                            raise
                        if (
                            pending_purges.get(session_id) is not current
                            or delete_tokens.get(session_id) != delete_token
                        ):
                            return
                        purging.add(session_id)
                        if current is not None:
                            active_purges.add(current)
                        files_started: list[bool] = []
                        row_deleted: list[bool] = []
                        try:
                            await _purge_session(
                                request.app,
                                session_id,
                                pre_kept=precheck["kept"],
                                pre_note=precheck["note"],
                                broadcast=True,
                                files_started=files_started,
                                row_deleted=row_deleted,
                            )
                        except asyncio.CancelledError:
                            if not files_started or row_deleted:
                                purging.discard(session_id)
                            if pending_purges.get(session_id) is current:
                                pending_purges.pop(session_id, None)
                            if delete_tokens.get(session_id) == delete_token:
                                delete_tokens.pop(session_id, None)
                            raise
                        except Exception:
                            if not files_started:
                                purging.discard(session_id)
                                logger.exception(
                                    "Retrying purge for deleted session %s", session_id
                                )
                                if (
                                    pending_purges.get(session_id) is current
                                    and delete_tokens.get(session_id) == delete_token
                                ):
                                    wait = UNDO_PURGE_RETRY_SECONDS
                                    continue
                            else:
                                if row_deleted:
                                    purging.discard(session_id)
                                logger.exception(
                                    "Could not purge deleted session %s", session_id
                                )
                            if pending_purges.get(session_id) is current:
                                pending_purges.pop(session_id, None)
                            if delete_tokens.get(session_id) == delete_token:
                                delete_tokens.pop(session_id, None)
                            return
                        else:
                            if pending_purges.get(session_id) is current:
                                pending_purges.pop(session_id, None)
                            purging.discard(session_id)
                            if delete_tokens.get(session_id) == delete_token:
                                delete_tokens.pop(session_id, None)
                            return
                        finally:
                            if current is not None:
                                active_purges.discard(current)

                pending_purges[session_id] = asyncio.create_task(_delayed_purge())
                committed = True
            except BaseException:
                if not committed:
                    work.resume(session_id)
                raise

        kept, note = await _precheck_copy(soft)
        still_deleted = await database.is_soft_deleted(session_id)
        if not still_deleted or delete_tokens.get(session_id) != delete_token:
            raise HTTPException(status_code=409, detail=words.NOT_OFFERED)
        precheck["kept"] = kept
        precheck["note"] = note
        return {
            "deleted": True,
            "undo_until": undo_until,
            **({"kept": kept} if kept else {}),
            **({"note": note} if note else {}),
        }

    @app.post("/api/sessions/{session_id}/undo-delete", dependencies=all_guards)
    async def undo_delete_session(session_id: str, request: Request) -> SessionSummary:
        database: Database = request.app.state.db
        work: WorkKeeper = request.app.state.work
        steps: WorkSteps = request.app.state.steps
        purging: set[str] = request.app.state.purging_sessions
        pending_purges: dict[str, asyncio.Task[None]] = request.app.state.pending_purges
        delete_tokens: dict[str, str] = request.app.state.delete_tokens

        async with steps.lock_for(session_id):
            if lock_reason := work.move_lock_reason(session_id):
                raise HTTPException(status_code=409, detail=lock_reason)
            if session_id in purging:
                raise HTTPException(status_code=404, detail=words.CANNOT_RESTORE_SESSION)
            delete_tokens.pop(session_id, None)
            if task := pending_purges.pop(session_id, None):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            restored = await database.restore_session(session_id)
            if restored is None:
                raise HTTPException(status_code=404, detail=words.CANNOT_RESTORE_SESSION)
            work.resume(session_id)
            await request.app.state.search.on_session_restored(session_id, restored)
            return _as_it_is_now(restored, request)

    @app.get(
        "/api/sessions/{session_id}/changes", dependencies=look_guards
    )
    async def get_session_changes(
        session_id: str,
        request: Request,
        ignore_space: bool = Query(default=False),
        scope: str = "",
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        try:
            keeper = request.app.state.work
            if scope:
                return await change_ranges.ranges(session, keeper, database, scope, ignore_space)
            if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
                return await work_multi_api.changes(keeper, session, record, ignore_space)
            changes = await changes_for(
                session,
                db=database,
                keeper=request.app.state.work,
                ignore_space=ignore_space,
            )
            if not changes["is_git_repo"]:
                return await change_ranges.ranges(session, keeper, database, "session", ignore_space, fallback=changes)
            return await attach_doc_diffs(
                session,
                changes,
                agent=request.app.state.agent,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/page", dependencies=look_guards)
    async def get_session_page(
        session_id: str,
        request: Request,
    ) -> Response:
        database: Database = request.app.state.db
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        try:
            facts = await request_page.facts_of(
                session,
                db=database,
                keeper=request.app.state.work,
                agent=request.app.state.agent,
                asked=_asked_of_app(request.app),
            )
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not facts["files"]:
            raise HTTPException(status_code=409, detail=str(words.PAGE_NO_CHANGES))
        html = request_page.page_of(facts, words.page_words())
        filename = request_page.safe_filename(facts["project"], facts["branch"])
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": request_page.content_security_policy(),
                "Content-Disposition": f'inline; filename="{filename}"',
            },
        )

    @app.get("/api/sessions/{session_id}/file", dependencies=look_guards)
    async def get_session_file(
        session_id: str,
        request: Request,
        path: str = Query(..., min_length=1),
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        try:
            return await asyncio.to_thread(
                read_workspace_file_raw, session.workspace_path, path
            )
        except WorkspaceSecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=words.NO_SUCH_FILE) from exc
        except IsADirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except BinaryFileError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

    @app.post("/api/approvals/{approval_id}", dependencies=answer_guards)
    async def decide_approval(
        approval_id: str,
        body: ApprovalDecisionRequest,
        request: Request,
    ) -> dict[str, str]:
        if body.decision not in SINGLE_SHOT_APPROVAL_DECISIONS:
            require_rights(request, "all")
        agent: AgentRunner = request.app.state.agent
        outcome = await agent.resolve_approval(
            approval_id, body.decision, **({"hook_sha256": body.hook_sha256} if body.hook_sha256 else {})
        )
        if outcome.status == "not_found":
            raise HTTPException(status_code=404, detail=outcome.detail or "Approval not found")
        if outcome.status == "conflict":
            raise HTTPException(status_code=409, detail=outcome.detail or "Approval conflict")
        if outcome.status == "invalid":
            raise HTTPException(status_code=400, detail=outcome.detail or "Invalid approval decision")
        return {"approval_id": approval_id, "decision": body.decision}

    @app.post("/api/questions/{question_id}", dependencies=answer_guards)
    async def answer_question(
        question_id: str,
        body: QuestionAnswerRequest,
        request: Request,
    ) -> dict[str, str]:
        agent: AgentRunner = request.app.state.agent
        outcome = await agent.resolve_question(question_id, body.answer)
        if outcome.status == "not_found":
            raise HTTPException(status_code=404, detail=outcome.detail or "Question not found")
        if outcome.status == "conflict":
            raise HTTPException(status_code=409, detail=outcome.detail or "Question conflict")
        if outcome.status == "invalid":
            raise HTTPException(status_code=400, detail=outcome.detail or "Invalid answer")
        return {"question_id": question_id, "answer": body.answer.strip()}

    @app.websocket("/ws/events", dependencies=[allow("look")])
    async def events_websocket(websocket: WebSocket) -> None:
        if not await socket_is_allowed(websocket):
            return
        events: EventHub = websocket.app.state.events
        live_sockets: set[WebSocket] = websocket.app.state.live_sockets
        await websocket.accept()
        is_remote = (
            "phone" in websocket.scope
            or "guest" in websocket.scope
            or not is_this_mac(websocket.client.host if websocket.client else None)
        )
        events.connect(websocket, is_remote=is_remote)
        live_sockets.add(websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                if isinstance(payload, dict) and payload.get("type") == "ping":
                    await events.send_pong(websocket)
                    if payload.get("watch_sessions") is True:
                        events.watch_sessions(websocket)
        except (WebSocketDisconnect, WebSocketDisconnected, asyncio.CancelledError):
            pass
        finally:
            events.disconnect(websocket)
            live_sockets.discard(websocket)

    @app.websocket("/ws/sessions/{session_id}", dependencies=[allow("look")])
    async def session_websocket(websocket: WebSocket, session_id: str) -> None:
        database: Database = websocket.app.state.db
        broadcaster: SessionBroadcaster = websocket.app.state.broadcaster
        agent: AgentRunner = websocket.app.state.agent

        if not await socket_is_allowed(websocket):
            return

        session = await database.get_session(session_id)
        if session is None:
            await websocket.close(code=4404)
            return

        await websocket.accept()
        broadcaster.connect(session_id, websocket)

        def show_work(current: SessionSummary) -> None:
            if agent.keeper is not None:
                work = agent.keeper.work_for(agent.with_status(current))
                broadcaster.initial_work(session_id, websocket, work.model_dump())

        live_sockets: set[WebSocket] = websocket.app.state.live_sockets
        live_sockets.add(websocket)

        async def change_mode(change: UpdateSessionRequest, code: str | None) -> None:
            # A socket spends the one-use code for the very same PATCH.
            data = change.model_dump_json(exclude_none=True).encode()

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": data}

            headers = [(k, v) for k, v in websocket.scope["headers"] if k != b"x-hypergravity-code"]
            if code:
                headers.append((b"x-hypergravity-code", code.encode("ascii")))
            route = next(r for r in app.routes if r.endpoint is update_session)
            request = Request({**websocket.scope, "type": "http", "method": "PATCH", "route": route,
                               "state": {}, "headers": headers, "query_string": b""}, receive)
            require_rights(request, "all")
            await app.state.sure.guard(request)
            await update_session(session_id, change, request)

        async def send_ws_json(event: dict[str, Any]) -> None:
            await broadcaster.send_to(session_id, websocket, event)

        try:
            shown = i18n.CURRENT_LOCALE.get() if "accept-language" in websocket.headers else None
            if shown:
                show_work(session)
            while True:
                raw_text = await websocket.receive_text()
                try:
                    raw_size = len(raw_text.encode("utf-8"))
                except UnicodeEncodeError:
                    await send_ws_json(
                        {"type": "error", "message": words.MESSAGE_INVALID}
                    )
                    continue
                if raw_size > MAX_WS_FRAME_BYTES:
                    await send_ws_json(
                        {"type": "error", "message": words.MESSAGE_TOO_LARGE}
                    )
                    continue
                try:
                    payload = json.loads(raw_text)
                except ValueError:
                    await send_ws_json(
                        {"type": "error", "message": words.MESSAGE_INVALID}
                    )
                    continue
                if isinstance(payload, dict) and payload.get("type") == "set_locale":
                    tag = payload.get("locale")
                    if isinstance(tag, str) and has_rights(caller_rights(websocket), "look"):
                        chosen = i18n.language(tag)
                        if chosen != shown:
                            shown = chosen
                            i18n.CURRENT_LOCALE.set(chosen)
                            broadcaster.set_locale(session_id, websocket, chosen)
                            if current := await database.get_session(session_id):
                                show_work(current)
                    continue
                await dispatch_ws_client_event(
                    session_id=session_id,
                    payload=payload,
                    agent=agent,
                    send_json=send_ws_json,
                    rights=caller_rights(websocket),
                    websocket=websocket,
                    change_mode=change_mode,
                    is_phone="phone" in websocket.scope or "guest" in websocket.scope,
                )
        except (WebSocketDisconnect, WebSocketDisconnected):
            pass
        finally:
            hub = agent.keeper.browser_commands if agent.keeper is not None else browser_commands
            hub.disconnect(session_id, websocket)
            broadcaster.disconnect(session_id, websocket)
            live_sockets.discard(websocket)

    verify_route_scopes(app)
    return app
