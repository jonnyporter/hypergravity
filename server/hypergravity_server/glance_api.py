"""HTTP routes for glance snapshots, agent widgets, and WebSocket-free session messages."""

from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import words
from .agent import AgentRunner
from .clients import is_this_mac
from .db import Database
from .delivery import Delivery, WorkerMessage
from .glance import (
    MAX_WIDGET_BYTES,
    MAX_WIDGET_SLOTS,
    WidgetError,
    WidgetScrubber,
    build_glance,
    safe_caller_by,
    save_widget,
    validate_slot,
)
from .rights import allow

Guard = Callable[..., Awaitable[None]]

_NO_STORE = {"Cache-Control": "no-store"}
_SEND_OBSERVER: ContextVar[dict[str, Any] | None] = ContextVar("glance_send_observer", default=None)


def _ensure_send_observer(broadcaster: Any) -> None:
    current = broadcaster.broadcast
    if getattr(current, "__hg_glance_observed__", False):
        return

    async def broadcast(session_id: str, event: dict[str, Any]) -> None:
        ctx = _SEND_OBSERVER.get()
        if (
            ctx is not None
            and ctx["active"]
            and session_id == ctx["session_id"]
            and isinstance(event, dict)
        ):
            kind = event.get("type")
            if kind == "message_created":
                msg = event.get("message")
                if (
                    isinstance(msg, dict)
                    and msg.get("role") == "user"
                    and isinstance(msg.get("id"), str)
                    and msg["id"]
                ):
                    ctx["message_id"] = msg["id"]
            elif kind == "error" and ctx["error"] is None:
                message = event.get("message")
                if isinstance(message, str) and message:
                    ctx["error"] = message
        await current(session_id, event)

    broadcast.__hg_glance_observed__ = True  # type: ignore[attr-defined]
    broadcaster.broadcast = broadcast


class SendMessageRequest(BaseModel):
    worker_message: WorkerMessage | None = None
    content: str = ""
    images: list[str] = Field(default_factory=list)


def _ok(content: dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=content, headers=_NO_STORE)


def _error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=_NO_STORE)


async def _check_remote_project(request: Request, raw_project: str) -> str:
    is_remote = "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )
    if not is_remote:
        return raw_project
    candidate = Path(raw_project).expanduser()
    if not candidate.is_absolute():
        raise WidgetError(403, words.NO_KNOWN_PROJECT)
    state = request.app.state
    sessions = await state.db.list_sessions(include_archived=True)
    known = {os.path.realpath(state.work.project_of(s)) for s in sessions}
    copies = {os.path.realpath(s.workspace_path) for s in sessions if s.is_in_copy}
    resolved = Path(os.path.realpath(candidate))
    if not any(resolved.is_relative_to(Path(allowed)) for allowed in known | copies):
        raise WidgetError(403, words.NO_KNOWN_PROJECT)
    return str(resolved)


def _caller_by(request: Request) -> tuple[str | None, str]:
    if "phone" in request.scope:
        device_id = request.scope["phone"]
        record = request.app.state.config.devices.get(device_id, {})
        raw_name = record.get("name") if isinstance(record, dict) else None
        return safe_caller_by(raw_name, fallback="Phone"), "Phone"
    return None, "hyg"


def register_glance_routes(app: FastAPI, require_auth: Guard) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]

    @app.get("/api/glance", dependencies=look_guards)
    async def get_glance(request: Request) -> JSONResponse:
        state = request.app.state
        snapshot = await build_glance(
            db=state.db,
            agent=state.agent,
            work_keeper=state.work,
            scrubber=state.glance_scrubber,
        )
        return _ok(snapshot)

    @app.get("/api/widgets", dependencies=look_guards)
    async def list_widgets(request: Request) -> JSONResponse:
        widgets = (await request.app.state.db.list_agent_widgets())[:MAX_WIDGET_SLOTS]
        return _ok({"widgets": widgets})

    @app.put("/api/widgets/{slot}", dependencies=all_guards)
    async def put_widget(slot: str, request: Request) -> JSONResponse:
        raw_body = await request.body()
        if not raw_body or len(raw_body) > MAX_WIDGET_BYTES:
            return _error(422, words.WIDGET_BAD_FORM)
        try:
            data = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError):
            return _error(422, words.WIDGET_BAD_FORM)

        state = request.app.state
        scrubber: WidgetScrubber = state.glance_scrubber
        caller_by, default_by = _caller_by(request)
        if sid := request.scope.get("widget_session"):
            session = await state.db.get_session(sid)
            if not session or not isinstance(data, dict) or data.get("session_id", sid) != sid:
                return _error(403, words.NO_KNOWN_PROJECT)
            if "project" in data:
                project = data["project"]
                if not isinstance(project, str) or project not in (session.workspace_path, state.work.project_of(session)):
                    return _error(403, words.NO_KNOWN_PROJECT)
            data["session_id"] = sid
            caller_by = session.agent_id

        async def check_project(path: str) -> str:
            return await _check_remote_project(request, path)

        try:
            saved = await save_widget(
                state.db,
                scrubber,
                slot,
                data,
                caller_by=caller_by,
                default_by=default_by,
                check_project=check_project,
            )
        except WidgetError as exc:
            return _error(exc.status, exc.detail)
        return _ok(saved)

    @app.delete("/api/widgets/{slot}", dependencies=all_guards)
    async def delete_widget(slot: str, request: Request) -> JSONResponse:
        try:
            slot_id = validate_slot(slot)
        except WidgetError as exc:
            return _error(exc.status, exc.detail)
        deleted = await request.app.state.db.delete_agent_widget(slot_id)
        if not deleted:
            return _error(404, "Widget not found.")  # words: draft
        return _ok({"deleted": True, "slot": slot_id})

    @app.post("/api/sessions/{session_id}/outbox", dependencies=all_guards)
    async def deliver(session_id: str, body: Delivery, request: Request) -> JSONResponse:
        state = request.app.state
        if body.server_id != state.config.server_id:
            return _ok({"state": "wrong"})
        async with state.work.step_lock(session_id):
            async with state.db._connect() as conn:
                result = await body.status(conn, session_id)
            if result["state"] != "ready":
                return _ok(result)
            agent: AgentRunner = state.agent
            session = await state.db.get_session(session_id)
            if not session:
                return _ok({"state": "gone"})
            if state.work.move_lock_reason(session_id):
                return _ok({"state": "changed"})
            if (agent.is_running(session_id) or agent._rt(session_id).stopping_run_id or any(not s.paused for s in agent.get_queued_steers(session_id))
                    or session.has_pending_approval or session.has_pending_question or state.work.live(session_id).pending_send):
                return _ok({"state": "busy"})
            content = body.content
            images: list[str] = []
            worker = body.worker_message.worker if body.worker_message else None
            files: list[dict[str, Any]] = []
            if with_files := body.file_message:
                if content is not None or not all(
                    image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")) for image in with_files.images
                ):
                    return _ok({"state": "blocked"})
                content, images, worker = with_files.content, with_files.images, with_files.worker
                files = [{"kind": "file", **one.model_dump()} for one in with_files.files]
            if picture := body.picture_message:
                if content is not None or not all(
                    image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")) for image in picture.images
                ):
                    return _ok({"state": "blocked"})
                content, images = picture.caption, picture.images
            if directed := body.worker_message:
                if content is not None or not all(
                    image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")) for image in directed.images
                ):
                    return _ok({"state": "blocked"})
                content, images = directed.content, directed.images
            if content is None:
                return _ok(result)
            if not content.strip() and not images and not files:
                return _ok({"state": "blocked"})
            await agent.handle_user_message(session_id, content, images, delivery=body, worker=worker, attachments=files)
            async with state.db._connect() as conn:
                result = await body.status(conn, session_id)
            if result["state"] != "ready":
                return _ok(result)
            if worker:
                current = await agent.turn_worker(session_id, worker)
                if not current or current.blocked:
                    return _ok({"state": "blocked", "blocked": current.blocked if current else words.NOT_OFFERED})
            return _ok({"state": "blocked"})

    @app.post("/api/sessions/{session_id}/messages", dependencies=all_guards)
    async def send_session_message(
        session_id: str,
        body: SendMessageRequest,
        request: Request,
    ) -> JSONResponse:
        db: Database = request.app.state.db
        agent: AgentRunner = request.app.state.agent

        session = await db.get_session(session_id)
        if session is None:
            return _error(404, "Session not found")

        directed = body.worker_message
        if directed:
            if body.content or body.images:
                return _error(400, words.NOT_OFFERED)
            body.content, body.images = directed.content, directed.images
        cleaned_images = [img for img in body.images if isinstance(img, str) and img]
        if not body.content.strip() and not cleaned_images:
            return _error(400, "Message can’t be empty.")

        rt = agent._rt(session_id)
        if agent.is_running(session_id) or rt.stopping_run_id is not None:
            return _error(
                409,
                "This session is already working. Queue a message or interrupt the session.",
            )

        _ensure_send_observer(agent.broadcaster)
        ctx: dict[str, Any] = {
            "active": True,
            "session_id": session_id,
            "message_id": None,
            "error": None,
        }
        content = body.content if body.content.strip() else ""
        token = _SEND_OBSERVER.set(ctx)
        try:
            await agent.handle_user_message(session_id, content, cleaned_images, worker=directed.worker if directed else None)
        finally:
            # Mark inactive before resetting so spawned `_run_loop` tasks with a copied context cannot mutate ctx.
            ctx["active"] = False
            _SEND_OBSERVER.reset(token)

        if ctx["message_id"] is not None:
            return _ok({"status": "started", "message_id": ctx["message_id"]}, status_code=202)
        if ctx["error"] == "Session not found.":
            return _error(404, "Session not found")
        if ctx["error"] is not None:
            return _error(409, ctx["error"])
        if await db.get_session(session_id) is None:
            return _error(404, "Session not found")
        return _error(409, "Could not start the session.")
