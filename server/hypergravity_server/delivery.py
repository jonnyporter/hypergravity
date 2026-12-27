"""A receipt belongs to one Mac and session and survives removal of the conversation."""

from __future__ import annotations

import hashlib
import json
import time
from uuid import UUID

import aiosqlite
from pydantic import BaseModel, Field, FiniteFloat

from .models import MAX_GIVEN_FILES, MAX_MESSAGE_PICTURES, GivenFile, WorkerChoice


async def stamp(conn: aiosqlite.Connection, sid: str) -> str | None:
    rows = await conn.execute_fetchall(
        """SELECT id, created_at, coalesce(copy_of, workspace_path), agent_id, model_id, agent_mode,
           sandbox_policy, auto_approve, history_revision, bypass FROM sessions WHERE id = ? AND deleted_at IS NULL""", (sid,)
    )
    if not rows:
        return None
    # Keep existing outbox stamps valid for ordinary sessions.
    fields = tuple(rows[0])
    return hashlib.sha256(json.dumps(fields if fields[-1] else fields[:-1]).encode()).hexdigest()


class PictureMessage(BaseModel):
    caption: str = Field(max_length=1_000_000)
    images: list[str] = Field(min_length=1, max_length=MAX_MESSAGE_PICTURES)


class WorkerMessage(BaseModel):
    worker: WorkerChoice
    content: str = Field(max_length=1_000_000)
    images: list[str] = Field(default_factory=list, max_length=MAX_MESSAGE_PICTURES)


class FileMessage(BaseModel):
    """Its files have come before it, and it names them. An older helper sees no content and sends nothing without them."""

    content: str = Field(default="", max_length=1_000_000)
    images: list[str] = Field(default_factory=list, max_length=MAX_MESSAGE_PICTURES)
    worker: WorkerChoice | None = None
    files: list[GivenFile] = Field(min_length=1, max_length=MAX_GIVEN_FILES)


class Delivery(BaseModel):
    # Older helpers see no ordinary content and cannot send it to the default agent.
    worker_message: WorkerMessage | None = None
    file_message: FileMessage | None = None
    id: UUID
    server_id: str
    stamp: str
    last_id: str | None = None
    after_id: UUID | None = None
    written_at: FiniteFloat
    content: str | None = Field(default=None, max_length=1_000_000)
    picture_message: PictureMessage | None = None

    async def status(self, conn: aiosqlite.Connection, sid: str) -> dict[str, str]:
        rows = await conn.execute_fetchall(
            "SELECT session_id, message_id FROM deliveries WHERE id = ?", (str(self.id),)
        )
        if rows:
            owner, mid = rows[0]
            if owner != sid:
                return {"state": "wrong"}
            return {"state": "sent", "message_id": mid}

        target = await stamp(conn, sid)
        if target is None:
            return {"state": "gone"}
        if self.stamp != target:
            return {"state": "changed"}
        if not -300 <= time.time() - self.written_at <= 3600:
            return {"state": "old"}
        if self.after_id is not None:
            # The reply to the previous queued message is expected. Another request is not.
            previous = await conn.execute_fetchall(
                "SELECT message_id FROM deliveries WHERE id = ? AND session_id = ?", (str(self.after_id), sid)
            )
            if not previous:
                return {"state": "changed"}
            expected, roles = previous[0][0], "AND role IN ('user', 'steer')"
        else:
            expected, roles = self.last_id, ""
        tail = await conn.execute_fetchall(
            f"SELECT id FROM messages WHERE session_id = ? {roles} ORDER BY seq DESC, rowid DESC LIMIT 1", (sid,)
        )
        if (tail[0][0] if tail else None) != expected:
            return {"state": "changed"}
        return {"state": "ready"}

    async def record(self, conn: aiosqlite.Connection, sid: str, mid: str) -> bool:
        # Called inside the message transaction after BEGIN IMMEDIATE.
        if (await self.status(conn, sid))["state"] != "ready":
            return False
        await conn.execute("INSERT INTO deliveries VALUES (?, ?, ?)", (str(self.id), sid, mid))
        return True
