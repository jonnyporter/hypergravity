"""A fork owns its messages. A rewind moves the tail, never deletes it."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from typing import Any

import aiosqlite

from .db import Database, utc_now
from .models import SessionSummary


def blob(data: bytes) -> str:
    """Git's blob ID. On repositories with a different object format the edit stays put."""
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


async def remember_edit(db: Database, sid: str, path: str, before: bytes, after: bytes) -> None:
    async def save() -> None:
        async with db._connect() as conn:
            await db._configure_conn(conn)
            await conn.execute(
                """INSERT INTO message_edits(message, path, prior, written)
                   SELECT id, ?, ?, ? FROM messages WHERE session_id = ? AND role IN ('user', 'steer')
                   ORDER BY seq DESC, rowid DESC LIMIT 1""",
                (path, blob(before), blob(after), sid),
            )
            await conn.commit()

    await db._run_write(save)


async def edits_since(db: Database, sid: str, mid: str) -> dict[str, list[tuple[str, str]]]:
    edits: dict[str, list[tuple[str, str]]] = {}
    async with db._connect() as conn:
        async with conn.execute(
            """SELECT path, prior, written FROM message_edits e JOIN messages m ON e.message = m.id
               WHERE m.session_id = ? AND m.seq >= (SELECT seq FROM messages WHERE id = ? AND session_id = ?)
               ORDER BY m.seq, e.rowid""",
            (sid, mid, sid),
        ) as rows:
            async for path, prior, written in rows:
                edits.setdefault(path, []).append((prior, written))
    return edits


async def links(db: Database, sid: str) -> list[dict[str, Any]]:
    async with db._connect() as conn:
        rows = await conn.execute_fetchall(
            """SELECT s.id, s.title, CASE WHEN parent = ? THEN anchor ELSE point END,
                      child = ?, saved
               FROM session_forks JOIN sessions s ON s.id = CASE WHEN parent = ? THEN child ELSE parent END
               WHERE (parent = ? OR child = ?) AND s.deleted_at IS NULL ORDER BY session_forks.rowid""",
            (sid,) * 5,
        )
    return [
        dict(session_id=other, title=title, message_id=mid, parent=bool(parent), saved=bool(saved))
        for other, title, mid, parent, saved in rows
    ]


async def message_ids(db: Database, sid: str) -> list[tuple[str, str]]:
    async with db._connect() as conn:
        return await conn.execute_fetchall(
            "SELECT id, role FROM messages WHERE session_id = ? ORDER BY seq, rowid", (sid,)
        )


async def _copy_prefix(conn: aiosqlite.Connection, sid: str, child: str, pairs: Sequence[tuple[str, str]]) -> None:
    await conn.execute("CREATE TEMP TABLE prefix(old TEXT PRIMARY KEY, fresh TEXT NOT NULL)")
    if not pairs:
        return
    await conn.executemany("INSERT INTO prefix VALUES (?, ?)", pairs)
    # Keep every field of a stored message, including tool results, instructions and images.
    await conn.execute(
        """CREATE TEMP TABLE copies AS SELECT * FROM messages WHERE id IN (SELECT old FROM prefix)
           ORDER BY seq, rowid"""
    )
    await conn.execute("UPDATE copies SET session_id = ?, id = (SELECT fresh FROM prefix WHERE old = copies.id)", (child,))
    await conn.execute("INSERT INTO messages SELECT * FROM copies ORDER BY rowid")
    await conn.execute(
        """INSERT INTO line_comments(id, session_id, path, line, side, excerpt, body, created_at, sent_in_message_id)
           SELECT lower(hex(randomblob(16))), ?, path, line, side, excerpt, body, created_at, fresh
           FROM line_comments JOIN prefix ON old = sent_in_message_id ORDER BY line_comments.rowid""",
        (child,),
    )
    # Copy only the already scrubbed text used by search.
    last = await conn.execute_fetchall("SELECT COALESCE(MAX(rowid), 0) FROM search_index")
    await conn.execute(
        """INSERT INTO search_index(session_id, kind, source_id, title, meta, body)
           SELECT ?, m.kind, fresh, title, meta, body FROM prefix JOIN search_index_map m ON old = m.source_id
           JOIN search_index s ON s.rowid = m.fts_rowid WHERE m.session_id = ? AND m.kind = 'message'""",
        (child, sid),
    )
    await conn.execute(
        """INSERT INTO search_index_map SELECT session_id, kind, source_id, rowid FROM search_index
           WHERE rowid > ? AND session_id = ? AND kind = 'message'""", (last[0][0], child),
    )


async def branch(
    db: Database, session: SessionSummary, messages: list[tuple[str, str]], index: int,
    *, rewind: bool, title: str, work: str,
) -> str:
    sid, child, now = session.id, str(uuid.uuid4()), utc_now()
    count = index if rewind else index + 1
    prefix = [(mid, str(uuid.uuid4())) for mid, _ in messages[:count]]
    anchor = prefix[-1][0] if prefix else None
    point = messages[index][0] if rewind else prefix[-1][1]

    async def save() -> None:
        async with db._connect() as conn:
            await db._configure_conn(conn)
            await conn.execute("BEGIN IMMEDIATE")
            current = await conn.execute_fetchall(
                "SELECT id, role FROM messages WHERE session_id = ? ORDER BY seq, rowid", (sid,)
            )
            row = await conn.execute_fetchall(
                "SELECT updated_at FROM sessions WHERE id = ? AND deleted_at IS NULL", (sid,)
            )
            if current != messages or not row or row[0][0] != session.updated_at:
                raise Changed()
            await conn.execute(
                """INSERT INTO sessions(id, title, title_key, workspace_path, copy_of, agent_id, model_id,
                   reasoning_effort, context_length, agent_mode, sandbox_policy, created_at, updated_at,
                   imported_summary, imported_source_path, plan_steps_json, current_focus)
                   SELECT ?, ?, 'custom', coalesce(copy_of, workspace_path), copy_of, agent_id, model_id,
                   reasoning_effort, context_length, CASE WHEN agent_mode = 'auto' THEN 'agent' ELSE agent_mode END,
                   CASE WHEN sandbox_policy = 'read_only' THEN 'read_only' ELSE 'workspace' END,
                   ?, ?, imported_summary, imported_source_path,
                   CASE WHEN ? THEN plan_steps_json ELSE '[]' END, CASE WHEN ? THEN current_focus END
                   FROM sessions WHERE id = ?""",
                (child, title, now, now, rewind, rewind, sid),
            )
            await conn.execute("INSERT INTO session_work (session_id, record_json) VALUES (?, ?)", (child, work))
            await _copy_prefix(conn, sid, child, prefix)
            if rewind:
                await conn.execute(
                    "UPDATE messages SET session_id = ? WHERE session_id = ? AND id NOT IN (SELECT old FROM prefix)",
                    (child, sid),
                )
                await conn.execute(
                    """UPDATE line_comments SET session_id = ? WHERE session_id = ? AND sent_in_message_id IN
                       (SELECT id FROM messages WHERE session_id = ?)""", (child, sid, child),
                )
                await conn.execute(
                    """UPDATE session_forks SET parent = ? WHERE parent = ?
                       AND anchor IS NOT NULL AND anchor NOT IN (SELECT old FROM prefix)""", (child, sid),
                )
                await conn.execute(
                    """UPDATE search_index SET session_id = ? WHERE rowid IN
                       (SELECT fts_rowid FROM search_index_map WHERE session_id = ? AND kind = 'message'
                        AND source_id NOT IN (SELECT old FROM prefix))""", (child, sid),
                )
                await conn.execute(
                    """UPDATE search_index_map SET session_id = ? WHERE session_id = ? AND kind = 'message'
                       AND source_id NOT IN (SELECT old FROM prefix)""", (child, sid),
                )
                await conn.execute(
                    """UPDATE sessions SET agent_refs_json = '{}', plan_steps_json = '[]', current_focus = NULL,
                       run_outcome = NULL, run_detail = NULL, run_detail_json = NULL, run_started_at = NULL,
                       run_ended_at = NULL, updated_at = ? WHERE id = ?""", (now, sid),
                )
            await conn.execute(
                "INSERT INTO session_forks(child, parent, anchor, point, saved) VALUES (?, ?, ?, ?, ?)",
                (child, sid, anchor, point, rewind),
            )
            await db._sync_session_search_row(conn, child, record_json=work)
            await conn.commit()

    await db._run_write(save)
    return child


class Changed(Exception):
    """Another write won the race."""
