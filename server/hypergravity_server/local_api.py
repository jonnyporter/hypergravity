"""Calls only the Mac itself may make: settings, a new pairing code, the list of phones.

They need the token like every other call. On top of that they answer only to the loopback
address, so a paired phone cannot change them, neither on the network nor through the relay.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, StrictBool

from . import __version__, words
from .agents.catalog import LOCAL_AGENT
from .before import Before
from .clients import is_this_mac, route_of
from .config import (
    DEFAULT_WORMHOLE_URL,
    ConfigError,
    ServerConfig,
    clean_lm_studio_url,
    get_config_path,
    get_db_path,
    is_wormhole_disabled_by_env,
    rotate_pairing_secrets,
    update_saved_config,
)
from .db import Database, utc_now
from .devices import _device_allow_terminal, _device_kind, _device_rights
from .lmstudio import LMStudioClient, start_local_server
from .models import ModelReadyRequest, SessionSummary
from .notifications import PRESENCE_TTL_SECONDS, Notifications, PresenceRequest, PushRegistrationRequest
from .rights import ALL, RIGHTS_RANK, VALID_DEVICE_RIGHTS, allow, caller_rights
from .work import can_bundle_approval

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper


class UpdateSettingsRequest(BaseModel):
    default_workspace: str | None = None
    default_model: str | None = None
    lm_studio_url: str | None = None
    relay_enabled: bool | None = None
    check_finished_work: Literal["off", "free", "always"] | None = None


class UpdateDeviceRightsRequest(BaseModel, extra="forbid"):
    rights: Literal["look", "answer", "all"] | None = None
    allow_terminal: StrictBool | None = None


def _update_device_atomic(
    devices: Any,
    device_id: str,
    *,
    rights: str | None,
    allow_terminal: bool | None,
) -> dict[str, Any] | None:
    """Validate and save rights and allow_terminal in one config write and one callback pass."""
    record = devices._config.devices.get(device_id)
    if record is None:
        return None
    old_rights = _device_rights(record)
    old_terminal = _device_allow_terminal(record)
    target_rights = rights if rights is not None else old_rights
    if rights is not None and rights not in VALID_DEVICE_RIGHTS:
        raise ValueError(f"Invalid device rights: {rights!r}")
    if allow_terminal is not None and not isinstance(allow_terminal, bool):
        raise ValueError("allow_terminal must be a boolean")
    if allow_terminal is True and target_rights != ALL:
        raise ValueError("Terminal access needs full rights.")
    if target_rights is None:
        # Preserve invalid saved rights when only turning allow_terminal off.
        new_terminal = False
        updated = {**record, "allow_terminal": new_terminal}
        changed = record.get("allow_terminal") is not new_terminal
    else:
        if allow_terminal is not None:
            new_terminal = allow_terminal
        else:
            new_terminal = old_terminal if target_rights == ALL else False
        updated = {
            **record,
            "kind": _device_kind(record),
            "rights": target_rights,
            "allow_terminal": new_terminal,
        }
        cleared_screen = False
        if target_rights != ALL or old_rights != ALL:
            cleared_screen = updated.pop("screen_epoch", None) is not None
        changed = (
            (rights is not None and record.get("rights") != target_rights)
            or (rights is not None and "kind" not in record)
            or record.get("allow_terminal") is not new_terminal
            or cleared_screen
        )
    if changed:
        devices._keep({**devices._config.devices, device_id: updated}, at_once=True)
    if rights is not None and (old_rights is None or RIGHTS_RANK[rights] < RIGHTS_RANK[old_rights]):
        # Downgrading rights revokes screen access and aborts the phone channel immediately (client sees 1006);
        # only revoking allow_terminal on its own keeps the channel open and sends 4403.
        if hasattr(devices, "on_screen_revoke"):
            devices.on_screen_revoke(device_id)
        devices._end(device_id)
    if rights == "look" and old_rights != "look":
        devices.on_rights_downgraded(device_id)
    if old_terminal and not new_terminal:
        devices.on_terminal_revoke(device_id)
    if old_rights != target_rights or old_terminal != new_terminal:
        devices.on_change(device_id)
    return devices._row(device_id, devices._config.devices[device_id], devices.on_push_status())


async def require_this_mac(request: Request) -> None:
    if "phone" in request.scope or not is_this_mac(request.client.host if request.client else None):
        raise HTTPException(status_code=403, detail=words.MAC_ONLY)


def _checked_model_server_url(raw: str) -> str:
    url = clean_lm_studio_url(raw)
    try:
        parsed = urlparse(url)
        valid = parsed.scheme in ("http", "https") and bool(parsed.hostname)
        parsed.port  # noqa: B018  (raises for a port that is not a number)
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(
            status_code=400, detail="Invalid address. Example: http://127.0.0.1:1234."
        )
    return url


def register_local_routes(
    app: FastAPI, require_auth: Callable[..., Awaitable[None]]
) -> None:
    guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]
    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]

    def _settings(request: Request) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        return {
            "version": __version__,
            "pid": os.getpid(),
            "started_by": getattr(request.app.state, "started_by", None),
            "port": cfg.port,
            "default_workspace": cfg.default_workspace,
            "default_model": cfg.default_model,
            "lm_studio_url": request.app.state.lmstudio.base_url,
            "relay_enabled": cfg.wormhole_url is not None,
            "check_finished_work": cfg.check_finished_work,
            "relay_connected": request.app.state.relay.connected,
            "config_path": str(get_config_path()),
            "db_path": str(get_db_path()),
        }

    @app.get("/api/settings", dependencies=guards)
    async def get_settings(request: Request) -> dict[str, Any]:
        return _settings(request)

    @app.patch("/api/settings", dependencies=guards)
    async def update_settings(
        body: UpdateSettingsRequest, request: Request
    ) -> dict[str, Any]:
        cfg: ServerConfig = request.app.state.config
        lm: LMStudioClient = request.app.state.lmstudio
        saved: dict[str, object] = {}

        if body.default_workspace is not None:
            folder = Path(body.default_workspace).expanduser()
            if not folder.is_dir():
                raise HTTPException(status_code=400, detail="That folder doesn’t exist.")
            saved["default_workspace"] = str(folder.resolve())
        if body.default_model is not None and body.default_model.strip():
            saved["default_model"] = body.default_model.strip()
        if body.lm_studio_url is not None:
            saved["lm_studio_url"] = _checked_model_server_url(body.lm_studio_url)
        if body.relay_enabled is not None:
            if body.relay_enabled and is_wormhole_disabled_by_env():
                raise HTTPException(
                    status_code=409,
                    detail="The relay is turned off by HYPERGRAVITY_DISABLE_WORMHOLE.",
                )
            saved["wormhole_url"] = (
                (cfg.wormhole_url or DEFAULT_WORMHOLE_URL) if body.relay_enabled else None
            )

        if body.check_finished_work is not None:
            saved["check_finished_work"] = body.check_finished_work

        if saved:
            try:
                await asyncio.to_thread(update_saved_config, saved)
            except (ConfigError, OSError) as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc

        if "check_finished_work" in saved:
            cfg.check_finished_work = str(saved["check_finished_work"])
        if "default_workspace" in saved:
            cfg.default_workspace = str(saved["default_workspace"])
        if "default_model" in saved:
            cfg.default_model = str(saved["default_model"])
        if "lm_studio_url" in saved:
            cfg.lm_studio_url = str(saved["lm_studio_url"])
            lm.base_url = cfg.lm_studio_url
        if body.relay_enabled is not None and body.relay_enabled != (
            cfg.wormhole_url is not None
        ):
            url = saved["wormhole_url"]
            cfg.wormhole_url = str(url) if url else None
            await request.app.state.relay.restart()
        return _settings(request)

    @app.post("/api/pairing/rotate", dependencies=guards)
    async def rotate_pairing(request: Request) -> dict[str, str]:
        """Start over: every phone, every code that was not used, and the token for programs on
        this Mac stop working."""
        cfg: ServerConfig = request.app.state.config
        try:
            rotate_pairing_secrets(cfg)
        except (ConfigError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        request.app.state.screen.reset()
        request.app.state.devices.end_all()
        await request.app.state.notifications.clear_all_devices()
        await request.app.state.relay.restart()
        for websocket in list(request.app.state.live_sockets):
            try:
                await websocket.close(code=4401)
            except Exception:
                pass
        return {"status": "rotated"}

    @app.get("/api/devices", dependencies=guards)
    async def get_devices(request: Request) -> dict[str, Any]:
        """`paired_before` is true after the update to version 3, until a phone is paired: there may
        be one from before, which has to scan the code once more. `old_phone_here` is true once
        such a phone has called at home. Its person is here then and needs the code."""
        before: Before = request.app.state.before
        paired_before = before.kept is not None
        return {
            "devices": request.app.state.devices.summary(),
            "paired_before": paired_before,
            "old_phone_here": paired_before and before.is_here,
        }

    @app.get("/api/devices/me", dependencies=look_guards)
    async def get_device_me(request: Request) -> dict[str, Any]:
        """The calling device's identity, kind, rights, and route."""
        if "phone" not in request.scope:
            return {
                "id": "mac",
                "kind": "mac",
                "rights": caller_rights(request),
                "route": None,
            }
        phone_id = request.scope["phone"]
        info = request.app.state.devices.describe(phone_id)
        if info is None:
            raise HTTPException(status_code=404, detail="This device isn’t paired.")  # words: draft
        return {
            "id": phone_id,
            "kind": info["kind"],
            "rights": info["rights"],
            "route": route_of(request.client.host if request.client else None),
        }

    @app.put("/api/devices/me/push", dependencies=answer_guards)
    async def register_push(body: PushRegistrationRequest, request: Request) -> dict[str, Any]:
        if "phone" not in request.scope:
            raise HTTPException(
                status_code=403, detail="Only a paired iPhone can register for push alerts."
            )  # words: draft
        phone_id = request.scope["phone"]
        notifications: Notifications = request.app.state.notifications
        try:
            result = await notifications.register(phone_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if request.app.state.devices.rights_of(phone_id) not in ("answer", "all"):
            await notifications.clear_device(phone_id)
            raise HTTPException(status_code=403, detail=words.INSUFFICIENT_RIGHTS)
        return result

    @app.delete("/api/devices/me/push", dependencies=answer_guards)
    async def clear_push(request: Request) -> dict[str, bool]:
        if "phone" not in request.scope:
            raise HTTPException(
                status_code=403, detail="Only a paired iPhone can clear push alerts."
            )  # words: draft
        notifications: Notifications = request.app.state.notifications
        await notifications.clear_device(request.scope["phone"])
        return {"cleared": True}

    @app.post("/api/presence", dependencies=answer_guards)
    async def report_presence(body: PresenceRequest, request: Request) -> dict[str, Any]:
        who = str(request.scope.get("phone") or "mac")
        notifications: Notifications = request.app.state.notifications
        notifications.report_presence(
            who, active=body.active, session_id=body.session_id, idle_seconds=body.idle_seconds
        )
        if body.active and body.session_id:
            request.app.state.work.is_in_front(body.session_id)
        return {"ok": True, "ttl_seconds": PRESENCE_TTL_SECONDS}

    @app.delete("/api/devices/me", dependencies=look_guards)
    async def leave(request: Request) -> None:
        """A phone that pairs anew, or forgets this Mac, takes itself off the list. Its connections
        end with that, so the end is the answer."""
        if "phone" not in request.scope:
            raise HTTPException(status_code=404, detail="This device isn’t paired.")  # words: draft
        phone_id = request.scope["phone"]
        request.app.state.devices.remove(phone_id)
        await request.app.state.notifications.clear_device(phone_id)

    @app.patch("/api/devices/{device_id}", dependencies=guards)
    async def update_device(
        device_id: str, body: UpdateDeviceRightsRequest, request: Request
    ) -> dict[str, Any]:
        if body.rights is None and body.allow_terminal is None:
            raise HTTPException(status_code=422, detail="Choose rights or terminal access.")
        if body.rights is not None and body.rights != "all" and body.allow_terminal is True:
            raise HTTPException(status_code=422, detail="Terminal access needs full rights.")
        devices = request.app.state.devices
        try:
            updated = _update_device_atomic(
                devices,
                device_id,
                rights=body.rights,
                allow_terminal=body.allow_terminal,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (ConfigError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="That device isn’t paired.")  # words: draft
        if body.rights == "look":
            await request.app.state.notifications.clear_device(device_id)
            updated["has_push"] = False
        return updated

    @app.delete("/api/devices/{device_id}", dependencies=guards)
    async def remove_device(device_id: str, request: Request) -> dict[str, str]:
        try:
            known = request.app.state.devices.remove(device_id)
        except (ConfigError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if not known:
            raise HTTPException(status_code=404, detail="That device isn’t paired.")  # words: draft
        await request.app.state.notifications.clear_device(device_id)
        return {"status": "removed"}

    @app.post("/api/lmstudio/start", dependencies=guards)
    async def start_lm_studio(request: Request) -> dict[str, str]:
        lm: LMStudioClient = request.app.state.lmstudio
        return {"status": await asyncio.to_thread(start_local_server, lm.base_url)}


def register_overview_routes(
    app: FastAPI, require_auth: Callable[..., Awaitable[None]]
) -> None:
    @app.get("/api/models/loading", dependencies=[Depends(require_auth), allow("look")])
    async def get_loading(request: Request) -> dict[str, Any]:
        return {"loading": request.app.state.lmstudio.loading}

    @app.post("/api/models/load/cancel", dependencies=[Depends(require_auth), allow("all")])
    async def cancel_load(request: Request) -> dict[str, bool]:
        return {"stopped": request.app.state.lmstudio.cancel_load()}

    @app.post("/api/models/ready", dependencies=[Depends(require_auth), allow("all")])
    async def get_model_ready(body: ModelReadyRequest, request: Request) -> dict[str, str]:
        """Somebody types a message. No part of it is needed here."""
        agent: AgentRunner = request.app.state.agent
        if body.live and caller_rights(request) != "mac_only":
            raise HTTPException(403, words.MAC_ONLY)
        if body.cancel:
            await agent.early.cancel(body.ready_id)
            return {"state": ""}
        if body.agent_id != LOCAL_AGENT:
            return {"state": await agent.early.start(body)}
        if body.session_id:
            session = await request.app.state.db.get_session(body.session_id)
            if session is None:
                raise HTTPException(404, "Session not found")
            return {"state": await agent.get_ready(session)}
        folder = (
            Path(body.workspace_path).expanduser()
            if (body.workspace_path.startswith(("/", "~")) or os.path.isabs(body.workspace_path))
            else None
        )
        if folder is not None and not await asyncio.to_thread(folder.is_dir):
            return {"state": ""}
        lm: LMStudioClient = request.app.state.lmstudio
        now = utc_now()
        session = SessionSummary(
            id=str(uuid.uuid4()), title="", agent_id=LOCAL_AGENT,
            workspace_path=str(await asyncio.to_thread(folder.resolve)) if folder else "", without_project=folder is None,
            model_id=body.model_id or await lm.default_model(request.app.state.config.default_model),
            agent_mode=body.agent_mode, reasoning_effort=body.reasoning_effort, context_length=body.context_length,
            created_at=now, updated_at=now,
        )
        return {"state": await agent.get_ready(session, is_new=True, live=body.live)}

    @app.get("/api/pending", dependencies=[Depends(require_auth), allow("look")])
    async def get_pending(request: Request) -> dict[str, Any]:
        """Everything that waits for an answer, over all sessions, without their messages."""
        database: Database = request.app.state.db
        work: WorkKeeper = request.app.state.work
        approvals_mgr = request.app.state.agent.approvals
        approvals = []
        questions = []
        meta: dict[str, tuple[str, str, str]] = {}
        for session in await database.list_sessions():
            if session.has_pending_approval:
                meta[session.id] = (work.project_of(session), session.title, session.sandbox_policy)
                approvals.extend(await database.list_pending_approvals(session.id))
            if session.has_pending_question:
                questions.extend(await database.list_pending_questions(session.id))
        groups: dict[tuple[str, str, str], list[dict[str, str]]] = {}
        for approval in approvals:
            if approval.serious or not can_bundle_approval(approval.tool_name, approval.command, approval.sandboxed):
                continue
            if work.is_paused(approval.session_id):
                continue
            if not approvals_mgr.has_live_waiter(approval.id, session_id=approval.session_id)[0]:
                continue
            digest = work.bundle_digest(approval.id, approval.session_id, approval.command)
            if digest is None:
                continue
            project, title, sandbox_policy = meta[approval.session_id]
            groups.setdefault((project, sandbox_policy, digest), []).append(
                {"id": approval.id, "session_id": approval.session_id, "title": title}
            )
        same_in_project: dict[str, list[dict[str, str]]] = {}
        for members in groups.values():
            for entry in members:
                seen_sessions = {entry["session_id"]}
                siblings: list[dict[str, str]] = []
                for member in members:
                    sid = member["session_id"]
                    if sid in seen_sessions:
                        continue
                    seen_sessions.add(sid)
                    siblings.append(member)
                if siblings:
                    same_in_project[entry["id"]] = siblings
        external_requests = await database.list_pending_external_mcp_requests()
        return {
            "approvals": [a.model_dump() for a in approvals],
            "questions": [q.model_dump() for q in questions],
            "same_in_project": same_in_project,
            "external_requests": external_requests,
        }
