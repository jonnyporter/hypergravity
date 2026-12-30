"""Work directly on a paired computer. Only the local desktop may use these routes.

Keep the host's session, file paths and permissions on its side of the connection.
No relay fallback, arbitrary paths, credentials returned to clients or replay of writes.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .. import no_project, words
from .client import MacChannelError, MacClient
from .registry import PeerRecord, PlaceRegistry

IDENTIFIER = r"^[a-zA-Z0-9_-]{1,128}$"
Identifier = Annotated[str, Field(pattern=IDENTIFIER)]
Model = Annotated[str, Field(min_length=1, max_length=512)]


class Start(BaseModel, extra="forbid"):
    action: Literal["start"]
    model: Model
    project: str = Field(default="", max_length=4096)


class Send(BaseModel, extra="forbid"):
    action: Literal["send"]
    model: Model
    id: Identifier
    content: str = Field(min_length=1, max_length=64000)


class Stop(BaseModel, extra="forbid"):
    action: Literal["stop"]
    model: Model
    id: Identifier


@asynccontextmanager
async def direct(places: PlaceRegistry, place_id: str) -> AsyncIterator[tuple[PeerRecord, MacClient]]:
    peer = places.get_peer(place_id)
    if peer is None:
        raise HTTPException(404, words.PLACE_NOT_FOUND)
    if not peer.lan_url:
        raise HTTPException(409, "Connect both computers to the same network.")  # words: draft
    try:
        async with MacClient.for_peer(
            own_key=peer.own_key, mac_key=peer.mac_key, secret=peer.secret, lan_url=peer.lan_url,
        ) as client:
            me = await client.get("/api/devices/me", timeout=6)
            if me.status != 200 or me.json().get("rights") != "all" or client.route != "lan":
                raise HTTPException(403, "Choose Everything on the paired computer.")  # words: draft
            yield peer, client
    except (MacChannelError, OSError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(502, "Check the other computer before trying again.") from exc  # words: draft


async def exchange(client: MacClient, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    reply = (await client.get(path, timeout=12) if body is None
             else await client.request("POST", path, json_body=body, timeout=30))
    if reply.status not in (200, 201, 202):
        raise HTTPException(reply.status if reply.status in (403, 404, 409) else 502, words.NOT_OFFERED)
    data = reply.json()
    if not isinstance(data, dict):
        raise HTTPException(502, words.NOT_OFFERED)
    return data


def summary(peer: PeerRecord, session: dict[str, Any]) -> dict[str, Any] | None:
    name = session.get("model_id")
    if (session.get("agent_id") != "local" or session.get("helper_of") or session.get("archived_at")
            or session.get("bypass") or session.get("auto_approve") or session.get("agent_mode") == "auto"
            or not re.fullmatch(IDENTIFIER, session.get("id", ""))
            or not any(m["id"] == name for m in peer.offers)):
        return None
    return dict(id=session["id"], model=peer.borrowed_id(name), title=session["title"],
                active=bool(session.get("is_active")), mode=session.get("agent_mode", "ask"),
                needs=bool(session.get("has_pending_approval") or session.get("has_pending_question")),
                project="" if session.get("without_project") else session.get("workspace_path", ""))


async def projects(client: MacClient) -> list[str]:
    choices = await exchange(client, "/api/projects")
    return [p["path"] for p in choices.get("projects", []) if isinstance(p, dict) and p.get("path") and not p.get("missing")]


async def detail(peer: PeerRecord, client: MacClient, session_id: str) -> dict[str, Any]:
    data = await exchange(client, f"/api/sessions/{session_id}")
    current = summary(peer, data["session"])
    if current is None or current["id"] != session_id:
        raise HTTPException(409, words.NOT_OFFERED)
    lines = [
        {"id": m["id"], "role": m["role"], "content": m["content"]}
        for m in data.get("messages", [])
        if m.get("role") in ("user", "steer", "assistant") and m.get("content")
    ]
    return dict(session=current, messages=lines[-80:], earlier=max(0, len(lines) - 80))


async def read(places: PlaceRegistry, place_id: str, session_id: str | None) -> dict[str, Any]:
    async with direct(places, place_id) as (peer, client):
        if session_id:
            return await detail(peer, client, session_id)
        rows = await exchange(client, "/api/sessions")
        sessions = [s for row in rows["sessions"] if (s := summary(peer, row))]
        return dict(sessions=sessions, projects=await projects(client))


async def change(places: PlaceRegistry, place_id: str, body: Start | Send | Stop) -> dict[str, str]:
    async with direct(places, place_id) as (peer, client):
        model = next((m for m in peer.offers if peer.borrowed_id(m["id"]) == body.model), None)
        if model is None:
            raise HTTPException(409, words.NOT_OFFERED)
        if isinstance(body, Start):
            if body.project and body.project not in await projects(client):
                raise HTTPException(409, words.NOT_OFFERED)
            created = await exchange(client, "/api/sessions", {
                "model_id": model["id"], "agent_id": "local", "workspace_path": body.project or no_project.QUESTION,
                "agent_mode": "agent" if body.project else "ask", "auto_approve": False, "bypass": False,
            })
            if not summary(peer, created):
                raise HTTPException(409, words.NOT_OFFERED)
            return {"id": created["id"]}
        current = (await detail(peer, client, body.id))["session"]
        if current["model"] != body.model:
            raise HTTPException(409, words.NOT_OFFERED)
        if isinstance(body, Stop):
            await exchange(client, f"/api/sessions/{body.id}/do", {"do": "stop"})
        else:
            if current["active"] or current["needs"] or not body.content.strip():
                raise HTTPException(409, words.NOT_OFFERED)
            await exchange(client, f"/api/sessions/{body.id}/messages", {"content": body.content})
        return {"id": body.id}
