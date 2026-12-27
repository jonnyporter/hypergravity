"""Dispatch agent Preview calls only through the authenticated view for this session."""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from .. import words
from ..db import utc_now
from ..models import ApprovalRequest
from .browser_tools import (
    BROWSER_TOOL_NAMES, PREVIEW_INPUT_TOOL_NAMES, BrowserCommandError, PreviewToolRunner,
    is_project_origin, origin_of_url, validate_preview_tool_arguments,
)
from .proxy import project_ports


async def dispatch(agent: Any, session: Any, run: str, message: Any, tool: Any, args: dict) -> tuple[str, bool]:
    from .api import _blocked_ports, _is_udid_taken_by_other, _simulators_of

    sid = session.id
    keeper = agent.keeper
    hub = keeper.browser_commands if keeper else None
    ws = hub.driver(sid) if hub else None
    if ws is None:
        return words.OPEN_MAC_VIEW, True
    if await agent.is_rule_session(sid):
        return words.PREVIEW_READ_ONLY, True
    name = tool.name
    args = validate_preview_tool_arguments(name, args)
    await agent._wait_pending_taint(sid)
    browser = name in BROWSER_TOOL_NAMES
    service = _simulators_of(ws)

    async def context():
        if hub.driver(sid) is not ws:
            return {}
        ok, data = await hub.send(sid, "preview_context", {}, socket=ws)
        if not ok or not isinstance(data, dict) or data.get("mode") != ("app" if browser else "simulator"):
            return {}
        return data

    async def ports(_):
        return await project_ports(keeper.projects, keeper.project_of(session), session_id=sid,
                                   blocked=_blocked_ports(ws))

    async def mode(_):
        current = await agent.db.get_session(sid)
        if not current or current.workspace_path != session.workspace_path:
            raise BrowserCommandError(words.OPEN_MAC_VIEW)
        if getattr(current, "bypass", False):
            return "auto"
        return "ask" if current.sandbox_policy == "read_only" else current.agent_mode

    async def signed_in(_):
        return await keeper._is_sign_in_active(session)

    async def approve(_, __, arguments, policy):
        if await mode(sid) == "auto":
            return "approve" if await context() == view else "reject"
        approval = ApprovalRequest(
            id=str(uuid.uuid4()), session_id=sid, tool_call_id=tool.id, tool_name=name,
            summary=agent.nets.out_of(sid, policy.summary),
            arguments_json=agent.nets.out_of(sid, json.dumps(arguments)), created_at=utc_now(),
        )
        keeper.note_preview_approval(approval.id, summary=approval.summary, origin=policy.origin,
                                     may_allow_site=policy.may_allow_site, allow_once=not policy.may_allow_site,
                                     already_tainted=bool(agent.tainted_by(sid)))
        try:
            future = await agent.wait_for_approval(approval, run)
            if future.done():
                return "reject"
            tool.status = "pending_approval"
            tool.approval_id = approval.id
            await agent.db.create_approval(approval)
            await agent.db.update_message(message)
            if not future.done():
                await agent.broadcaster.broadcast(sid, {"type": "approval_required", "message_id": message.id,
                                                        "approval": approval.model_dump()})
                await agent._set_status_and_broadcast(sid, "waiting_approval", approval.summary)
            decision = await future
            if decision not in ("approve", "allow_site"):
                return "reject"
            if await context() != view or await agent.is_rule_session(sid):
                return "reject"
            await agent._set_status_and_broadcast(sid, "running_tool", name)
            return decision
        except BaseException:
            await agent.db.cancel_approval(approval.id)
            raise
        finally:
            agent.approvals.cleanup(approval.id)
            keeper.clear_approval(sid, approval.id)
            tool.status = "running"

    try:
        view = await context()
        if not view:
            return words.OPEN_MAC_VIEW, True
        origin = origin_of_url(view.get("origin"))
        udid = view.get("udid")
        if browser:
            target = origin_of_url(args.get("url")) or origin
            if not target or (not is_project_origin(target, await ports(sid)) and not target.startswith("https://")):
                return words.PORT_REFUSED, True
        elif not udid or _is_udid_taken_by_other(keeper, service, udid, sid):
            return words.NO_SIMULATOR, True

        def device(_):
            if hub.driver(sid) is not ws or _is_udid_taken_by_other(keeper, service, udid, sid):
                raise BrowserCommandError(words.OPEN_MAC_VIEW)
            return udid

        runner = PreviewToolRunner(
            commands=hub, project_ports=ports, allowed_origins=keeper.allowed_origins,
            tainted_by=agent.tainted_by, add_taint=keeper.taint, is_sign_in_active=signed_in,
            agent_mode=mode, current_origin=lambda _: origin, simulator_service=service,
            simulator_udid=device, request_approval=approve, allow_origin=keeper.allow_origin,
            scrub=agent.nets.out_of,
        )
        # Page-controlled element labels cannot establish that a click is harmless.
        risk = {"risky_action": name.replace("_", " ")} if name in PREVIEW_INPUT_TOOL_NAMES else None
        text, failed = await runner.execute(sid, name, args, target_info=risk, socket=ws, page=view.get("page"))
        if not failed:
            await keeper.taint(sid, origin or "Preview")
        return text, failed
    except BrowserCommandError as exc:
        return str(exc), True
