"""FastAPI application for Hypergravity Mac agent daemon."""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import socket
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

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
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import HTTPConnection
from pydantic import ValidationError

from . import __version__, words
from .agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from .agents import LOCAL_AGENT
from .agents.leftovers import remove_leftovers
from .agents_api import register_agent_routes
from .before import Before, RoomBefore
from .callers import Callers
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
from .db import Database
from .devices import Devices
from .door import Door
from .engine import Engine
from .files.api import register_file_routes
from .files.asked import Asked
from .files.disk import clear_workshop
from .files.finding import Finder
from .files.keys import Keys
from .files.losses import Losses
from .files.pages import Files
from .files.where import bring_keys
from .git_api import register_git_routes
from .git_work import (
    GitProblem,
    forget_snapshots,
    is_our_copy,
    make_copy,
    remove_copy,
    why_keep_copy,
)
from .lmstudio import LMStudioClient
from .localmodels.routes import register_model_routes
from .localmodels.service import models_for
from .local_api import register_local_routes, register_overview_routes, require_this_mac
from .model_memory import ModelMemory
from .models import (
    NEW_SESSION_TITLE,
    ApprovalDecisionRequest,
    CreateSessionRequest,
    LoadModelRequest,
    QuestionAnswerRequest,
    SessionDetail,
    SessionSummary,
    UpdateSessionRequest,
)
from .notifications import Notifications
from .pairing import identity, new_pairing_code, pairing_places
from .projects import Projects
from .relay import Relay
from .tools import (
    BinaryFileError,
    FileTooLargeError,
    WorkspaceSecurityError,
    get_workspace_git_changes,
    read_workspace_file_raw,
)
from .work_api import register_work_routes
from .work_keeper import WorkKeeper
from .work_steps import WorkSteps


def _token_matches(provided: str | None, expected: str) -> bool:
    if (
        not isinstance(provided, str)
        or not provided
        or not isinstance(expected, str)
        or not expected
    ):
        return False
    if not provided.isascii() or not expected.isascii():
        return False
    return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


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
    return work.with_work(agent.with_status(session))


def _build_quick_paths(default_workspace: str) -> list[dict[str, str]]:
    home = Path.home()
    default = Path(default_workspace).expanduser()
    candidates = [
        ("Home" if default == home else default.name or "/", default),
        ("Developer", home / "Developer"),
        ("Desktop", home / "Desktop"),
        ("Documents", home / "Documents"),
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


async def dispatch_ws_client_event(
    *,
    session_id: str,
    payload: Any,
    agent: AgentRunner,
    send_json: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    """Does what came over the WebSocket of a session."""
    if not isinstance(payload, dict):
        return
    msg_type = payload.get("type")

    if msg_type == "ping":
        await send_json({"type": "pong"})
    elif msg_type == "send_message":
        content = str(payload.get("content") or "")
        images = payload.get("images") or []
        if not isinstance(images, list):
            images = []
        await agent.handle_user_message(session_id, content, images)
    elif msg_type == "steer":
        content = str(payload.get("content") or "")
        mode = str(payload.get("mode") or "queue")
        images = payload.get("images") or []
        if not isinstance(images, list):
            images = []
        await agent.handle_steer(session_id, content, mode=mode, images=images)
    elif msg_type == "cancel_steer":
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
        approval_id = str(payload.get("approval_id") or "")
        decision = str(payload.get("decision") or "")
        if decision not in ("approve", "reject", "approve_session", "approve_always"):
            await send_json(
                {
                    "type": "error",
                    "message": f"Invalid approval decision: {decision}",
                }
            )
            return
        outcome = await agent.resolve_approval(
            approval_id,
            decision,
            expected_session_id=session_id,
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
    elif msg_type == "load_model":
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
        await agent.stop(session_id)
    else:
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
        # Where phones find it. `None` while it is switched off.
        self.url: str | None = None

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

    def start(self) -> None:
        if self._enabled is True:
            self.url = normalize_wormhole_url(self._config.wormhole_url)
        else:
            self.url = resolve_effective_wormhole_url(self._config.wormhole_url)
        if self.url and self._enabled is not False:
            self._relay = Relay(self._app, self._devices, self._config, self.url)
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
        await self.stop()
        self.start()


def create_app(
    *,
    config: ServerConfig,
    db: Database | None = None,
    lmstudio: LMStudioClient | None = None,
    enable_mdns: bool | None = None,
    enable_wormhole: bool | None = None,
    network: socket.socket | None = None,
    callers: Callers | None = None,
) -> FastAPI:
    """The helper. What serves it over HTTP must listen on 127.0.0.1 alone. Phones come in through
    `network` and the relay, and only over their own channel (door.py). `callers` sends away
    programs that the helper has started itself."""
    devices, before = Devices(config), Before(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg = config
        database = db or Database()
        await database.init()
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
        remove_leftovers()
        projects = Projects(database)
        await projects.start()
        work = WorkKeeper(agent, Engine(), projects)
        await work.start()
        steps = WorkSteps(agent, work, lambda agent_id: default_model_of(agent_id, app))
        await steps.start()
        await asyncio.to_thread(clear_workshop)
        files = Files(agent, work)
        await files.start()

        app.state.config = cfg
        app.state.db = database
        app.state.lmstudio = lm_client
        app.state.broadcaster = broadcaster
        app.state.approvals = approvals
        app.state.questions = questions
        app.state.agent = agent
        app.state.projects = projects
        app.state.work = work
        app.state.steps = steps
        app.state.files = files
        app.state.finder = finder = Finder(files, work)
        app.state.keys = keys = Keys(files, database)
        app.state.losses = losses = Losses(database, keys, files)
        agent.losses = losses
        keys.on_change = losses.by_person
        await losses.start()
        app.state.asked = asked = Asked(agent, keys)
        agent.asked = asked
        app.state.live_sockets = set()
        app.state.model_memory = ModelMemory()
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
        )
        await notifications.start()
        app.state.relay = relay
        app.state.notifications = notifications
        relay.start()
        door = Door(app, devices, before)
        if network is not None:
            await door.open(network)

        mdns_proc: asyncio.subprocess.Process | None = None
        # Only when there is somebody to find.
        if should_mdns and network is not None and shutil.which("dns-sd"):
            try:
                mdns_proc = await asyncio.create_subprocess_exec(
                    "dns-sd",
                    "-R",
                    "Hypergravity",
                    "_hypergravity._tcp",
                    "local",
                    str(cfg.port),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except OSError:
                mdns_proc = None

        try:
            yield
        finally:
            door.close()
            await notifications.close()
            await relay.stop()
            await devices.close()
            await losses.close()
            await keys.close()
            await finder.close()
            await files.close()
            await steps.close()
            await agent.shutdown()
            await asked.close()
            await work.close()
            await lm_client.close()
            await app.state.model_memory.close()
            if mdns_proc is not None and mdns_proc.returncode is None:
                mdns_proc.terminate()
                try:
                    await asyncio.wait_for(mdns_proc.wait(), timeout=2.0)
                except (asyncio.TimeoutError, ProcessLookupError):
                    try:
                        mdns_proc.kill()
                    except ProcessLookupError:
                        pass

    app = FastAPI(title="Hypergravity", version=__version__, lifespan=lifespan, openapi_url=None)

    app.state.devices, app.state.before = devices, before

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
        # Only the channel can put a phone in the scope.
        if "phone" in connection.scope:
            return
        token = _extract_bearer(connection.headers.get("authorization"))
        if not _token_matches(token, connection.app.state.config.token):
            raise HTTPException(status_code=401, detail="Unauthorized")
        if callers and (problem := await callers.problem(*(connection.client or ("", 0)))):
            raise HTTPException(status_code=403, detail=problem)

    async def socket_is_allowed(websocket: WebSocket) -> bool:
        try:
            await require_auth(websocket)
            return True
        except HTTPException as exc:
            await websocket.close(code=4000 + exc.status_code)
            return False

    register_local_routes(app, require_auth)
    register_overview_routes(app, require_auth)
    register_git_routes(app, require_auth)
    register_agent_routes(app, require_auth)
    register_work_routes(app, require_auth)
    register_file_routes(app, require_auth, socket_is_allowed)
    register_model_routes(app, require_auth, require_this_mac)

    @app.get("/health")
    async def health(request: Request) -> dict[str, str]:
        return identity(request.app.state.config)

    async def _places(request: Request) -> dict[str, str | None]:
        cfg: ServerConfig = request.app.state.config
        lan_url, tailscale_url = await async_get_network_urls(cfg.port)
        return pairing_places(
            cfg, lan_url=lan_url, tailscale_url=tailscale_url, relay_url=request.app.state.relay.url
        )

    @app.get("/api/pairing", dependencies=[Depends(require_auth), Depends(require_this_mac)])
    async def get_pairing(request: Request) -> dict[str, str | None]:
        return await _places(request)

    @app.post("/api/pairing", dependencies=[Depends(require_auth), Depends(require_this_mac)])
    async def make_pairing_code(request: Request, response: Response) -> dict[str, Any]:
        """A new code, for one phone and for `seconds`. The codes made before still work too."""
        response.headers["Cache-Control"] = "no-store"
        return new_pairing_code(request.app.state.config, request.app.state.devices, await _places(request))

    @app.delete("/api/pairing", dependencies=[Depends(require_auth), Depends(require_this_mac)])
    async def forget_pairing_codes() -> dict[str, str]:
        """When the window with the code is closed. Nobody can use a picture of it any more."""
        devices.forget_invitations()
        return {"status": "forgotten"}

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    async def get_status(request: Request) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        relay: RelayControl = request.app.state.relay
        lm: LMStudioClient = request.app.state.lmstudio
        model_memory: ModelMemory = request.app.state.model_memory
        (
            online,
            loaded_models,
            mem,
            model_mem,
            (lan_url, tailscale_url),
            in_use,
        ) = await asyncio.gather(
            lm.is_online(),
            lm.get_loaded_models(),
            asyncio.to_thread(get_memory_telemetry),
            model_memory.read(cfg.lm_studio_url),
            async_get_network_urls(cfg.port),
            lm.about_loaded(),
        )
        return {
            "hostname": get_hostname(),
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
            **(model_mem if loaded_models else {}),
            "model": in_use,
            "last_model": None if in_use else lm.went,
            **_memory_of(in_use),
        }


    @app.get("/api/workspaces", dependencies=[Depends(require_auth)])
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

    @app.get("/api/sessions", dependencies=[Depends(require_auth)])
    async def list_sessions(request: Request) -> dict[str, Any]:
        database: Database = request.app.state.db
        sessions = await database.list_sessions()
        return {
            "sessions": [
                _as_it_is_now(s, request).model_dump() for s in sessions
            ]
        }

    @app.post("/api/sessions", dependencies=[Depends(require_auth)])
    async def create_session(
        body: CreateSessionRequest, request: Request
    ) -> SessionSummary:
        cfg: ServerConfig = request.app.state.config
        database: Database = request.app.state.db

        workspace = body.workspace_path or cfg.default_workspace
        ws_path = Path(workspace).expanduser()
        if not ws_path.is_dir():
            raise HTTPException(status_code=400, detail=_no_folder(ws_path, workspace))

        session_id = str(uuid.uuid4())
        folder = str(ws_path.resolve())
        copy_of: str | None = None
        if body.own_copy:
            copy_of = folder
            try:
                folder = await make_copy(folder, session_id)
            except GitProblem as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            await bring_keys(copy_of, folder)

        session = await database.create_session(
            session_id=session_id,
            title=(body.title or "").strip() or NEW_SESSION_TITLE,
            workspace_path=folder,
            copy_of=copy_of,
            agent_id=body.agent_id,
            model_id=body.model_id or await default_model_of(body.agent_id, request.app),
            reasoning_effort=body.reasoning_effort,
            agent_mode=body.agent_mode,
            sandbox_policy=body.sandbox_policy,
            context_length=body.context_length,
            auto_approve=body.auto_approve,
        )
        await request.app.state.work.created(session)
        return _as_it_is_now(session, request)

    @app.get("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
    async def get_session(session_id: str, request: Request) -> SessionDetail:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        session = _as_it_is_now(session, request)
        messages = await database.list_messages(session_id)
        pending_approvals = await database.list_pending_approvals(session_id)
        pending_questions = await database.list_pending_questions(session_id)
        queued_steers = agent.get_queued_steers(session_id)
        return SessionDetail(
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

    @app.patch("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
    async def update_session(
        session_id: str,
        body: UpdateSessionRequest,
        request: Request,
    ) -> SessionSummary:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent

        existing = await database.get_session(session_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Session not found")

        updates = body.model_dump(exclude_none=True)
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
                # Never carry implicit session auto-approve across workspace changes (H04).
                if "auto_approve" not in updates:
                    updates["auto_approve"] = False

        mode_changed_to_readonly = (
            "agent_mode" in updates
            and updates["agent_mode"] in ("ask", "plan")
            and updates["agent_mode"] != existing.agent_mode
        )
        sandbox_policy_changed = (
            "sandbox_policy" in updates
            and updates["sandbox_policy"] != existing.sandbox_policy
        )

        updated = await database.update_session(session_id, **updates)
        if updated is None:
            raise HTTPException(status_code=404, detail="Session not found")

        if mode_changed_to_readonly or workspace_changed or sandbox_policy_changed:
            await agent.notify_session_updated(
                session_id,
                mode_changed_to_readonly=mode_changed_to_readonly,
                workspace_changed=workspace_changed,
                sandbox_policy_changed=sandbox_policy_changed,
            )

        return _as_it_is_now(updated, request)

    @app.delete("/api/sessions/{session_id}", dependencies=[Depends(require_auth)])
    async def delete_session(
        session_id: str, request: Request
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent
        await agent.stop(session_id)
        session = await database.get_session(session_id)
        deleted = await database.delete_session(session_id)
        if session is None or not deleted:
            raise HTTPException(status_code=404, detail="Session not found")
        request.app.state.work.forget(session_id)
        await request.app.state.notifications.on_session_deleted(session_id)
        agent.nets.forget(session_id)
        await request.app.state.lmstudio.forget(session_id)
        kept: str | None = None
        note: str | None = None
        try:
            if session.copy_of and is_our_copy(session.workspace_path):
                await agent.closed()
                if reason := await why_keep_copy(session.workspace_path):
                    kept = f"The copy was kept at {session.workspace_path} because {reason}."
                elif (removed := await remove_copy(session.workspace_path)) is None:
                    # words: draft
                    kept = f"The copy couldn’t be removed. It’s still at {session.workspace_path}."
                elif removed.only_there:
                    note = words.copy_in_trash(removed.only_there)
            await forget_snapshots(session.copy_of or session.workspace_path, session_id)
        except (GitProblem, OSError):
            pass  # The session is gone, which is what was asked for.
        return {"deleted": True, **({"kept": kept} if kept else {}), **({"note": note} if note else {})}

    @app.get(
        "/api/sessions/{session_id}/changes", dependencies=[Depends(require_auth)]
    )
    async def get_session_changes(
        session_id: str, request: Request
    ) -> dict[str, Any]:
        database: Database = request.app.state.db
        session = await database.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        try:
            changes = await get_workspace_git_changes(session.workspace_path)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        for file in changes["files"]:
            # `None` when nobody took notes, as in a session from before there were any.
            file["is_own"] = request.app.state.work.is_own(session, file["path"])
        return changes

    @app.get("/api/sessions/{session_id}/file", dependencies=[Depends(require_auth)])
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
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except IsADirectoryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except BinaryFileError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

    @app.post("/api/approvals/{approval_id}", dependencies=[Depends(require_auth)])
    async def decide_approval(
        approval_id: str,
        body: ApprovalDecisionRequest,
        request: Request,
    ) -> dict[str, str]:
        agent: AgentRunner = request.app.state.agent
        outcome = await agent.resolve_approval(approval_id, body.decision)
        if outcome.status == "not_found":
            raise HTTPException(status_code=404, detail=outcome.detail or "Approval not found")
        if outcome.status == "conflict":
            raise HTTPException(status_code=409, detail=outcome.detail or "Approval conflict")
        if outcome.status == "invalid":
            raise HTTPException(status_code=400, detail=outcome.detail or "Invalid approval decision")
        return {"approval_id": approval_id, "decision": body.decision}

    @app.post("/api/questions/{question_id}", dependencies=[Depends(require_auth)])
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

    @app.websocket("/ws/sessions/{session_id}")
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
        live_sockets: set[WebSocket] = websocket.app.state.live_sockets
        live_sockets.add(websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                await dispatch_ws_client_event(
                    session_id=session_id,
                    payload=payload,
                    agent=agent,
                    send_json=websocket.send_json,
                )
        except WebSocketDisconnect:
            pass
        finally:
            broadcaster.disconnect(session_id, websocket)
            live_sockets.discard(websocket)

    return app
