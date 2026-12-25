"""FastAPI application for Hypergravity Mac agent daemon."""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from . import __version__
from .agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from .agents import LOCAL_AGENT
from .channel import Listener
from .devices import Devices
from .clients import RELAY_HOST, ClientTracker
from .config import (
    DEFAULT_WORKSPACE,
    ServerConfig,
    async_get_network_urls,
    get_cors_origins,
    get_hostname,
    get_memory_telemetry,
    load_or_create_config,
    normalize_wormhole_url,
    resolve_effective_wormhole_url,
)
from .db import Database
from .engine import Engine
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
from .pairing import pairing_info_from_config, render_qr_png
from .projects import Projects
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
from .phone_relay import PhoneRelay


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


def default_model_of(agent_id: str, config: ServerConfig) -> str:
    return config.default_model if agent_id == LOCAL_AGENT else "default"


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


async def dispatch_ws_client_event(
    *,
    session_id: str,
    payload: Any,
    agent: AgentRunner,
    send_json: Callable[[dict[str, Any]], Awaitable[None]],
) -> None:
    """Shared session client-event dispatcher for direct WebSockets and Wormhole channels."""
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
                    "context_length": payload.get("context_length", 32768),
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
    """Starts and stops the bridge to the relay while the helper keeps running."""

    def __init__(self, app: FastAPI, config: ServerConfig, *, enabled: bool | None) -> None:
        self._app = app
        self._config = config
        self._enabled = enabled

    @property
    def connected(self) -> bool:
        bridge: PhoneRelay | None = self._app.state.wormhole
        return bridge is not None and bridge.connected

    async def _dispatch(self, **event: Any) -> None:
        self._app.state.clients.note(RELAY_HOST)
        await dispatch_ws_client_event(**event)

    def start(self) -> None:
        if self._enabled is True:
            url = normalize_wormhole_url(self._config.wormhole_url)
        else:
            url = resolve_effective_wormhole_url(self._config.wormhole_url)
        self._app.state.wormhole_url = url
        if not url or self._enabled is False:
            return
        bridge = PhoneRelay(
            app=self._app,
            config=self._config,
            dispatch_client_event=self._dispatch,
            wormhole_url=url,
        )
        self._app.state.wormhole = bridge
        bridge.start()

    async def stop(self) -> None:
        bridge: PhoneRelay | None = self._app.state.wormhole
        self._app.state.wormhole = None
        if bridge is not None:
            await bridge.stop()

    async def restart(self) -> None:
        await self.stop()
        self.start()


def create_app(
    *,
    config: ServerConfig | None = None,
    db: Database | None = None,
    lmstudio: LMStudioClient | None = None,
    enable_mdns: bool | None = None,
    enable_wormhole: bool | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg = config or load_or_create_config()
        database = db or Database()
        await database.init()
        lm_client = lmstudio or LMStudioClient(base_url=cfg.lm_studio_url)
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
        projects = Projects(database)
        await projects.start()
        work = WorkKeeper(agent, Engine(), projects)
        await work.start()
        steps = WorkSteps(agent, work, lambda agent_id: default_model_of(agent_id, cfg))
        await steps.start()

        app.state.config = cfg
        if config is None:
            app.state.devices = Devices(cfg)
        app.state.db = database
        app.state.lmstudio = lm_client
        app.state.broadcaster = broadcaster
        app.state.approvals = approvals
        app.state.questions = questions
        app.state.agent = agent
        app.state.projects = projects
        app.state.work = work
        app.state.steps = steps
        app.state.wormhole = None
        app.state.clients = ClientTracker()
        app.state.live_sockets = set()
        app.state.model_memory = ModelMemory()

        should_mdns = (
            enable_mdns
            if enable_mdns is not None
            else os.environ.get("HYPERGRAVITY_DISABLE_MDNS", "").lower()
            not in ("1", "true", "yes")
        )
        mdns_proc: asyncio.subprocess.Process | None = None
        if should_mdns and shutil.which("dns-sd"):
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

        relay = RelayControl(app, cfg, enabled=enable_wormhole)
        app.state.relay = relay
        relay.start()

        try:
            yield
        finally:
            app.state.devices.disconnect_all()
            await relay.stop()
            await steps.close()
            await agent.shutdown()
            await work.close()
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

    app = FastAPI(title="Hypergravity", version=__version__, lifespan=lifespan)

    if config is not None:
        app.state.devices = Devices(config)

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

    async def require_auth(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> None:
        cfg: ServerConfig = request.app.state.config
        if request.scope.get("phone") and request.url.path.startswith("/api/pairing"):
            raise HTTPException(status_code=403, detail="Only the Mac itself can do this.")
        token = _extract_bearer(authorization)
        if not request.scope.get("phone") and not _token_matches(token, cfg.token):
            raise HTTPException(status_code=401, detail="Unauthorized")
        request.app.state.clients.note(request.client.host if request.client else None)

    register_local_routes(app, require_auth)
    register_overview_routes(app, require_auth)
    register_git_routes(app, require_auth)
    register_work_routes(app, require_auth)

    @app.get("/health")
    async def health(request: Request) -> dict[str, str]:
        cfg: ServerConfig = request.app.state.config
        return {
            "status": "ok",
            "app": "Hypergravity",
            "server_id": cfg.server_id,
            "hostname": get_hostname(),
            "version": __version__,
        }

    @app.post("/api/pairing", dependencies=[Depends(require_auth), Depends(require_this_mac)])
    async def invite_phone(request: Request, response: Response) -> dict[str, str | None]:
        cfg: ServerConfig = request.app.state.config
        lan, tailscale = await async_get_network_urls(cfg.port)
        response.headers["Cache-Control"] = "no-store"
        return pairing_info_from_config(
            cfg, lan_url=lan, tailscale_url=tailscale, use_precomputed_urls=True,
            invitation=request.app.state.devices.invite(),
            wormhole_url=request.app.state.wormhole_url, use_precomputed_wormhole_url=True,
        )

    @app.get("/api/pairing", dependencies=[Depends(require_auth)])
    async def get_pairing(request: Request) -> dict[str, str | None]:
        cfg: ServerConfig = request.app.state.config
        effective_wormhole_url = getattr(
            request.app.state, "wormhole_url", cfg.wormhole_url
        )
        lan_url, tailscale_url = await async_get_network_urls(cfg.port)
        # Never export the Wormhole E2EE master key (ekey) over network endpoints;
        # full Wormhole QR pairing stays strictly in the local Mac CLI/terminal flow.
        return pairing_info_from_config(
            cfg,
            lan_url=lan_url,
            tailscale_url=tailscale_url,
            use_precomputed_urls=True,
            wormhole_url=effective_wormhole_url,
            use_precomputed_wormhole_url=True,
            include_wormhole_secret=False,
            invitation=request.app.state.devices.invite(),
        )

    @app.get("/api/pairing/qr.png", dependencies=[Depends(require_auth)])
    async def get_pairing_qr_png(request: Request) -> Response:
        cfg: ServerConfig = request.app.state.config
        effective_wormhole_url = getattr(
            request.app.state, "wormhole_url", cfg.wormhole_url
        )
        lan_url, tailscale_url = await async_get_network_urls(cfg.port)
        info = pairing_info_from_config(
            cfg,
            lan_url=lan_url,
            tailscale_url=tailscale_url,
            use_precomputed_urls=True,
            wormhole_url=effective_wormhole_url,
            use_precomputed_wormhole_url=True,
            include_wormhole_secret=False,
            invitation=request.app.state.devices.invite(),
        )
        uri = info["pairing_uri"]
        assert uri is not None
        png_bytes = await asyncio.to_thread(render_qr_png, uri)
        return Response(content=png_bytes, media_type="image/png")

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    async def get_status(request: Request) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        effective_wormhole_url = getattr(
            request.app.state, "wormhole_url", cfg.wormhole_url
        )
        lm: LMStudioClient = request.app.state.lmstudio
        model_memory: ModelMemory = request.app.state.model_memory
        (
            online,
            loaded_models,
            mem,
            model_mem,
            (lan_url, tailscale_url),
        ) = await asyncio.gather(
            lm.is_online(),
            lm.get_loaded_models(),
            asyncio.to_thread(get_memory_telemetry),
            model_memory.read(cfg.lm_studio_url),
            async_get_network_urls(cfg.port),
        )
        wormhole_bridge: PhoneRelay | None = getattr(
            request.app.state, "wormhole", None
        )
        return {
            "hostname": get_hostname(),
            "server_id": cfg.server_id,
            "lan_url": lan_url,
            "tailscale_url": tailscale_url,
            "wormhole_url": effective_wormhole_url,
            "wormhole_connected": bool(wormhole_bridge and wormhole_bridge.connected),
            "lm_studio_online": online,
            "loaded_models": loaded_models,
            "default_workspace": cfg.default_workspace,
            "memory_total_gb": mem["memory_total_gb"],
            "memory_used_gb": mem["memory_used_gb"],
            "memory_available_gb": mem["memory_available_gb"],
            "swap_used_gb": mem["swap_used_gb"],
            **(model_mem if loaded_models else {}),
        }

    @app.get("/api/agents", dependencies=[Depends(require_auth)])
    async def list_agents(request: Request, again: bool = False) -> dict[str, Any]:
        """The other agents on this Mac. Answers at once, and says which it still looks at."""
        agent: AgentRunner = request.app.state.agent
        return {"agents": [info.model_dump() for info in agent.agents.infos(again=again)]}

    @app.get("/api/models", dependencies=[Depends(require_auth)])
    async def get_models(request: Request) -> dict[str, Any]:
        lm: LMStudioClient = request.app.state.lmstudio
        models = await lm.list_models()
        return {"models": [m.model_dump() for m in models]}

    @app.post("/api/models/load", dependencies=[Depends(require_auth)])
    async def load_model(
        body: LoadModelRequest, request: Request
    ) -> dict[str, Any]:
        lm: LMStudioClient = request.app.state.lmstudio
        try:
            await lm.load_model_streaming(
                body.model_id, context_length=body.context_length
            )
            request.app.state.model_memory.forget()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "status": "loaded",
            "model_id": body.model_id,
            "context_length": body.context_length,
        }

    @app.post("/api/models/unload", dependencies=[Depends(require_auth)])
    async def unload_models(request: Request) -> dict[str, str]:
        lm: LMStudioClient = request.app.state.lmstudio
        try:
            await lm.unload_all()
            request.app.state.model_memory.forget()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"status": "unloaded"}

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
                raise HTTPException(status_code=404, detail=f"Path not found: {target}")
        try:
            current = target.resolve()
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid path: {exc}") from exc

        if not current.exists():
            raise HTTPException(status_code=404, detail=f"Path not found: {current}")
        if not current.is_dir():
            raise HTTPException(status_code=400, detail=f"Not a directory: {current}")

        parent = str(current.parent) if current.parent != current else None
        entries: list[dict[str, Any]] = []
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except PermissionError as exc:
            raise HTTPException(
                status_code=403, detail=f"Permission denied: {current}"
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
        if not ws_path.exists() or not ws_path.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"Workspace directory does not exist: {workspace}",
            )

        session_id = str(uuid.uuid4())
        folder = str(ws_path.resolve())
        copy_of: str | None = None
        if body.own_copy:
            copy_of = folder
            try:
                folder = await make_copy(folder, session_id)
            except GitProblem as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        session = await database.create_session(
            session_id=session_id,
            title=(body.title or "").strip() or NEW_SESSION_TITLE,
            workspace_path=folder,
            copy_of=copy_of,
            agent_id=body.agent_id,
            model_id=body.model_id or default_model_of(body.agent_id, cfg),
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
                    detail="Another agent can take over once the work that is under way has ended.",
                )
            # The names of one agent's models mean nothing to another.
            updates.setdefault(
                "model_id",
                default_model_of(updates["agent_id"], request.app.state.config),
            )
        workspace_changed = False
        if "workspace_path" in updates:
            ws_path = Path(updates["workspace_path"]).expanduser()
            if not ws_path.exists() or not ws_path.is_dir():
                raise HTTPException(
                    status_code=400,
                    detail=f"Workspace directory does not exist: {updates['workspace_path']}",
                )
            resolved_ws = str(ws_path.resolve())
            if existing.copy_of and resolved_ws != existing.workspace_path:
                raise HTTPException(
                    status_code=409,
                    detail="This session works in a copy of its own. Start a new one for another folder.",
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
        kept: str | None = None
        try:
            if session.copy_of and is_our_copy(session.workspace_path):
                await agent.closed()
                if reason := await why_keep_copy(session.workspace_path):
                    kept = f"Its copy stays in {session.workspace_path}, because {reason}."
                elif not await remove_copy(session.workspace_path):
                    kept = f"Its copy stays in {session.workspace_path}."
            await forget_snapshots(session.copy_of or session.workspace_path, session_id)
        except (GitProblem, OSError):
            pass  # The session is gone, which is what was asked for.
        return {"deleted": True, "kept": kept} if kept else {"deleted": True}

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
        cfg: ServerConfig = websocket.app.state.config
        database: Database = websocket.app.state.db
        broadcaster: SessionBroadcaster = websocket.app.state.broadcaster
        agent: AgentRunner = websocket.app.state.agent

        token = _extract_bearer(websocket.headers.get("authorization"))
        if not websocket.scope.get("phone") and not _token_matches(token, cfg.token):
            await websocket.close(code=4401)
            return

        session = await database.get_session(session_id)
        if session is None:
            await websocket.close(code=4404)
            return

        await websocket.accept()
        broadcaster.connect(session_id, websocket)
        client_host = websocket.client.host if websocket.client else None
        live_sockets: set[WebSocket] = websocket.app.state.live_sockets
        live_sockets.add(websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                websocket.app.state.clients.note(client_host)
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


app = Listener(create_app())
