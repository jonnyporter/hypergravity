"""Pack complete tool records a few at a time. Leave active writers alone."""

from __future__ import annotations

import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

from . import disk_space

_TAG = b"HGZ1"
_MAX = 2 << 20
_BATCH = 64
_OLD = "updated_at < strftime('%Y-%m-%dT%H:%M:%SZ','now','-7 days') AND run_outcome IS NOT 'running'"


def unpack(raw: str | bytes) -> str | bytes:
    if not isinstance(raw, bytes) or not raw.startswith(_TAG):
        return raw
    reader = zlib.decompressobj()
    data = reader.decompress(raw[len(_TAG):], _MAX + 1)
    if not reader.eof or reader.unused_data or len(data) > _MAX:
        raise ValueError("Incomplete or oversized tool record")
    return data


def batch(path: Path, after: int | None = None) -> int | None:
    """Return the next cursor, or None at the end. Scheduled passes resume across restarts."""
    disk_space.require_room(path)
    with closing(sqlite3.connect(path, timeout=0)) as conn:
        conn.execute("PRAGMA journal_size_limit = 4194304")
        scheduled = after is None
        if scheduled:
            saved = conn.execute("SELECT last_row FROM packing_progress WHERE id=1").fetchone()
            after = saved[0] if saved else 0
        rows = conn.execute(
            """SELECT rowid FROM messages WHERE rowid > ? ORDER BY rowid LIMIT ?""",
            (after, _BATCH),
        ).fetchall()
        if rows:
            end = rows[-1][0]
            changes = []
            scanned = 0
            for row, raw in conn.execute(
                f"""SELECT m.rowid, m.tool_calls_json FROM messages m JOIN sessions s ON s.id=m.session_id
                    WHERE m.rowid > ? AND m.rowid <= ? AND {_OLD}
                    AND typeof(m.tool_calls_json)='text'
                    AND length(CAST(m.tool_calls_json AS blob)) BETWEEN 2048 AND ? ORDER BY m.rowid""",
                (after, end, _MAX),
            ):
                data = raw.encode()
                packed = _TAG + zlib.compress(data, 3)
                if len(packed) < len(data) * 0.8 and unpack(packed) == data:
                    changes.append((packed, row, raw))
                scanned += len(data)
                if scanned >= _MAX:
                    end = row
                    break
            # The reader has closed. Recheck both the content and the session under the write lock.
            with conn:
                conn.executemany(
                    f"""UPDATE messages SET tool_calls_json=? WHERE rowid=? AND tool_calls_json=?
                        AND EXISTS (SELECT 1 FROM sessions WHERE id=messages.session_id AND {_OLD})""",
                    changes,
                )
                if scheduled:
                    conn.execute("INSERT OR REPLACE INTO packing_progress VALUES(1, ?)", (end,))
        # Older files without a pointer map reuse their free pages on the next write.
        more = False
        if conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2:
            free = conn.execute("PRAGMA freelist_count").fetchone()[0]
            if free:
                conn.execute("PRAGMA incremental_vacuum(128)").fetchall()
                more = 0 < conn.execute("PRAGMA freelist_count").fetchone()[0] < free
        if scheduled and not rows and not more and after:
            with conn:
                conn.execute("DELETE FROM packing_progress")
        if Path(f"{path}-wal").stat().st_size > 4 << 20:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        return end if rows else after if more else None
