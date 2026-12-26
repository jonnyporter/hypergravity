"""Read-only SQLite reader for T3 Code local conversation stores."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .readers import (
    ConversationRecord,
    RefusedPath,
    SourceScan,
    build_excerpt,
    build_summary,
    derive_title,
    extract_text_blocks,
    format_timestamp,
    is_allowed_t3_db_filename,
    match_allowlist,
    open_dir_chain,
    open_safe_file,
    parse_timestamp,
)

T3CODE_UNREADABLE_ERROR = "Couldn’t read T3 Code’s local store on this Mac."  # words: draft
_SQLITE_MAGIC = b"SQLite format 3\x00"
_IS_ELSEWHERE = 0x40000000
_SQLITE_TIMEOUT_S = 0.5
_MAX_THREADS = 20_000
_MAX_MESSAGES_PER_THREAD = 5000

_THREAD_TABLES = ("threads", "projection_threads")
_MESSAGE_TABLES = ("messages", "thread_messages", "projection_thread_messages")
_FORBIDDEN_TABLE_WORDS = (
    "auth",
    "token",
    "account",
    "credential",
    "secret",
    "password",
    "setting",
    "preference",
    "cookie",
    "oauth",
    "key",
)
_THREAD_ID_COLS = ("id", "thread_id")
_THREAD_TITLE_COLS = ("title", "name")
_THREAD_PROJECT_COLS = ("cwd", "workspace_path", "project_path", "project")
_THREAD_UPDATED_COLS = ("updated_at", "created_at")

_MSG_THREAD_COLS = ("thread_id", "conversation_id", "session_id")
_MSG_ROLE_COLS = ("role", "sender", "author", "type")
_MSG_CONTENT_COLS = ("content", "text", "body", "payload_json", "message_json")
_MSG_TIME_COLS = ("created_at", "timestamp", "updated_at")
_MSG_ORDER_COLS = ("seq", "position", "sort_order", "created_at", "timestamp", "id")
_JSON_CONTENT_COLS = frozenset({"payload_json", "message_json"})
_ALLOWED_ROLES = frozenset({"user", "human", "assistant", "model"})
_ALLOWED_JSON_TYPES = frozenset({"message", "text", "input_text", "output_text"})
_TEXT_BLOCK_TYPES = ("text", "input_text", "output_text")
# Distinct high bit so a DB with a -wal sidecar never shares a size key with one without.
_WAL_MARK_TAG = 1 << 62


def _ro_uri(real_path: str) -> str:
    # Omit the immutable flag so live WAL commits stay visible.
    return f"file://{quote(real_path, safe='/')}?mode=ro"


def _is_strictly_inside(target_real: str, allow_real: str) -> bool:
    prefix = allow_real if allow_real.endswith(os.sep) else allow_real + os.sep
    return target_real.startswith(prefix) and target_real != allow_real


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _first_present(columns: dict[str, str], candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if candidate in columns:
            return columns[candidate]
    return None


def _check_sidecars(dir_fd: int, base: Path, rel_parts: tuple[str, ...], allow_real: str) -> tuple[int, int]:
    """Refuse symlink or escaping SQLite sidecars and return `(max_wal_mtime_ns, wal_size)`."""
    db_name = rel_parts[-1]
    wal_mtime_ns = 0
    wal_size = 0
    for suffix in ("-wal", "-shm", "-journal"):
        side_name = db_name + suffix
        try:
            st = os.lstat(side_name, dir_fd=dir_fd)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise RefusedPath(f"Refused symlink or non-regular SQLite sidecar: {side_name!r}")
        if getattr(st, "st_flags", 0) & _IS_ELSEWHERE:
            raise RefusedPath(f"Skipped cloud-only SQLite sidecar: {side_name!r}")
        side_real = os.path.realpath(base.joinpath(*rel_parts[:-1], side_name))
        if not _is_strictly_inside(side_real, allow_real):
            raise RefusedPath(f"SQLite sidecar escapes allowlist: {side_name!r}")
        if suffix == "-wal":
            wal_mtime_ns = st.st_mtime_ns
            wal_size = st.st_size
    return wal_mtime_ns, wal_size


def _table_columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    rows = conn.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()
    return {str(row[1]).lower(): str(row[1]) for row in rows if len(row) > 1 and isinstance(row[1], str)}


def _find_schema(
    conn: sqlite3.Connection,
) -> tuple[str, dict[str, str], str, dict[str, str]] | None:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    tables: dict[str, str] = {}
    for (name,) in rows:
        if not isinstance(name, str):
            continue
        lowered = name.lower()
        if any(word in lowered for word in _FORBIDDEN_TABLE_WORDS):
            continue
        tables[lowered] = name

    thread_table = next((tables[name] for name in _THREAD_TABLES if name in tables), None)
    message_table = next((tables[name] for name in _MESSAGE_TABLES if name in tables), None)
    if thread_table is None or message_table is None:
        return None

    t_cols = _table_columns(conn, thread_table)
    m_cols = _table_columns(conn, message_table)
    if _first_present(t_cols, _THREAD_ID_COLS) is None:
        return None
    if not any(col in t_cols for col in (*_THREAD_TITLE_COLS, *_THREAD_PROJECT_COLS, *_THREAD_UPDATED_COLS)):
        return None
    if (
        _first_present(m_cols, _MSG_THREAD_COLS) is None
        or _first_present(m_cols, _MSG_ROLE_COLS) is None
        or _first_present(m_cols, _MSG_CONTENT_COLS) is None
    ):
        return None
    return thread_table, t_cols, message_table, m_cols


def _db_mark(db_st: os.stat_result, wal_mtime_ns: int, wal_size: int) -> tuple[int, int]:
    """Build a 2-int `(mtime_ns, size)` mark that changes on same-size older WAL edits."""
    if wal_mtime_ns == 0 and wal_size == 0:
        return db_st.st_mtime_ns, db_st.st_size
    payload = f"{db_st.st_mtime_ns}:{db_st.st_size}:{wal_mtime_ns}:{wal_size}".encode()
    digest = int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")
    tagged = _WAL_MARK_TAG | (digest & (_WAL_MARK_TAG - 1))
    return max(db_st.st_mtime_ns, wal_mtime_ns), tagged


def _is_typed_block_list(items: list[Any]) -> bool:
    return bool(items) and all(isinstance(item, dict) and isinstance(item.get("type"), str) for item in items)


def _extract_message_text(raw: Any, column_name: str) -> str:
    if not isinstance(raw, str):
        return ""
    stripped = raw.strip()
    if not stripped:
        return ""
    if column_name.lower() in _JSON_CONTENT_COLS:
        try:
            parsed = json.loads(stripped)
        except (ValueError, RecursionError):
            return ""
        if isinstance(parsed, list):
            return extract_text_blocks(parsed, allowed_types=_TEXT_BLOCK_TYPES)
        if isinstance(parsed, dict):
            raw_role = parsed.get("role")
            if raw_role is not None and str(raw_role).lower() not in _ALLOWED_ROLES:
                return ""
            raw_type = parsed.get("type")
            if raw_type is not None and str(raw_type).lower() not in _ALLOWED_JSON_TYPES:
                return ""
            inner = parsed.get("content")
            if inner is None:
                inner = parsed.get("text", "")
            return extract_text_blocks(inner, allowed_types=_TEXT_BLOCK_TYPES)
        return ""
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except RecursionError:
            return ""
        except ValueError:
            return stripped
        if isinstance(parsed, list) and _is_typed_block_list(parsed):
            return extract_text_blocks(parsed, allowed_types=_TEXT_BLOCK_TYPES)
    return stripped


def _parse_message_row(
    m_row: tuple[Any, ...],
    m_content_col: str,
    m_time_col: str | None,
) -> tuple[str, str, str | None]:
    raw_role = str(m_row[0] or "").lower()
    role = "user" if raw_role in ("user", "human") else "assistant"
    text = _extract_message_text(m_row[1], m_content_col)
    candidate_ts = parse_timestamp(m_row[2]) if m_time_col is not None and m_row[2] is not None else None
    return role, text, candidate_ts


def _read_records_from_conn(
    conn: sqlite3.Connection,
    *,
    target_real: str,
    mtime_ns: int,
    size: int,
) -> tuple[ConversationRecord, ...] | None:
    schema = _find_schema(conn)
    if schema is None:
        return None
    thread_table, t_cols, message_table, m_cols = schema

    t_id = _first_present(t_cols, _THREAD_ID_COLS)
    assert t_id is not None
    t_title = _first_present(t_cols, _THREAD_TITLE_COLS)
    t_project = _first_present(t_cols, _THREAD_PROJECT_COLS)
    t_updated = _first_present(t_cols, _THREAD_UPDATED_COLS)

    # Select only allowlisted columns so sensitive columns are never fetched.
    t_select = [t_id, *(col for col in (t_title, t_project, t_updated) if col is not None)]
    t_sql = f"SELECT {', '.join(_quote_ident(col) for col in t_select)} FROM {_quote_ident(thread_table)} LIMIT {_MAX_THREADS}"

    m_thread = _first_present(m_cols, _MSG_THREAD_COLS)
    m_role = _first_present(m_cols, _MSG_ROLE_COLS)
    m_content = _first_present(m_cols, _MSG_CONTENT_COLS)
    assert m_thread is not None and m_role is not None and m_content is not None
    m_time = _first_present(m_cols, _MSG_TIME_COLS)
    m_order = _first_present(m_cols, _MSG_ORDER_COLS)

    role_filter = f"lower({_quote_ident(m_role)}) IN ('user', 'human', 'assistant', 'model')"
    m_select = [m_role, m_content, *(col for col in (m_time,) if col is not None)]
    m_cols_sql = ", ".join(_quote_ident(col) for col in m_select)
    if m_order is not None:
        # Read the newest rows after filtering roles so long threads keep their end.
        m_tail_sql = (
            f"SELECT {m_cols_sql} FROM {_quote_ident(message_table)} "
            f"WHERE {_quote_ident(m_thread)} = ? AND {role_filter} "
            f"ORDER BY {_quote_ident(m_order)} DESC LIMIT {_MAX_MESSAGES_PER_THREAD}"
        )
        m_first_user_sql: str | None = (
            f"SELECT {m_cols_sql} FROM {_quote_ident(message_table)} "
            f"WHERE {_quote_ident(m_thread)} = ? AND lower({_quote_ident(m_role)}) IN ('user', 'human') "
            f"ORDER BY {_quote_ident(m_order)} ASC LIMIT 10"
        )
    else:
        m_tail_sql = (
            f"SELECT {m_cols_sql} FROM {_quote_ident(message_table)} "
            f"WHERE {_quote_ident(m_thread)} = ? AND {role_filter} "
            f"LIMIT {_MAX_MESSAGES_PER_THREAD}"
        )
        m_first_user_sql = None
    m_count_sql = (
        f"SELECT COUNT(*) FROM {_quote_ident(message_table)} "
        f"WHERE {_quote_ident(m_thread)} = ? AND {role_filter}"
    )

    records: list[ConversationRecord] = []
    for row in conn.execute(t_sql).fetchall():
        idx = 0
        raw_id = row[idx]
        idx += 1
        if raw_id is None or not str(raw_id):
            continue
        source_id = str(raw_id)
        explicit_title: str | None = None
        if t_title is not None:
            explicit_title = str(row[idx]) if row[idx] is not None else None
            idx += 1
        project = ""
        if t_project is not None:
            project = str(row[idx]) if row[idx] is not None else ""
            idx += 1
        thread_updated: Any = None
        if t_updated is not None:
            thread_updated = row[idx]

        raw_rows = conn.execute(m_tail_sql, (raw_id,)).fetchall()
        if m_order is not None:
            raw_rows.reverse()

        latest_ts = parse_timestamp(thread_updated) or ""
        messages: list[tuple[str, str]] = []
        for m_row in raw_rows:
            role, text, candidate_ts = _parse_message_row(m_row, m_content, m_time)
            if not text:
                continue
            messages.append((role, text))
            if candidate_ts is not None and candidate_ts > latest_ts:
                latest_ts = candidate_ts

        message_count = len(messages)
        if len(raw_rows) == _MAX_MESSAGES_PER_THREAD:
            total_row = conn.execute(m_count_sql, (raw_id,)).fetchone()
            total_matching = int(total_row[0]) if total_row and total_row[0] is not None else len(raw_rows)
            if total_matching > len(raw_rows):
                message_count = max(total_matching, len(messages))
                if m_first_user_sql is not None:
                    for u_row in conn.execute(m_first_user_sql, (raw_id,)).fetchall():
                        u_role, u_text, u_ts = _parse_message_row(u_row, m_content, m_time)
                        if u_text:
                            messages.insert(0, (u_role, u_text))
                            if u_ts is not None and u_ts > latest_ts:
                                latest_ts = u_ts
                            break

        if not messages and not (explicit_title and explicit_title.strip()):
            continue
        updated_at = latest_ts or format_timestamp(None, mtime_ns)
        records.append(
            ConversationRecord(
                source="t3code",
                source_id=source_id,
                project=project,
                title=derive_title(explicit_title, messages, source_id),
                updated_at=updated_at,
                message_count=message_count,
                resume_kind="summary",
                summary=build_summary(messages, []),
                excerpt=build_excerpt(messages),
                source_path=target_real,
                source_mtime_ns=mtime_ns,
                source_size=size,
            )
        )
    return tuple(records)


def read_t3code_db(
    path: str | Path,
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> tuple[ConversationRecord, ...] | None:
    """Read one allowlisted unencrypted T3 Code SQLite store via `?mode=ro`.

    Returns `()` when unchanged relative to `skip`, and `None` when the DB is valid
    SQLite with an unrecognized schema. Raises `RefusedPath` on symlink/allowlist escapes
    and `sqlite3.Error` on locked, encrypted, or corrupt stores.
    """
    base = Path.home() if home is None else home
    allow_parts, rel_parts = match_allowlist("t3code", Path(path), base)
    with open_safe_file(base, allow_parts, rel_parts) as (file_fd, fst, target_real, dir_fd):
        # Compute realpath only after open_dir_chain has rejected symlink segments.
        allow_real = os.path.realpath(base.joinpath(*allow_parts))
        wal_mtime_ns, wal_size = _check_sidecars(dir_fd, base, rel_parts, allow_real)
        header = os.pread(file_fd, len(_SQLITE_MAGIC), 0)
        if header != _SQLITE_MAGIC:
            raise sqlite3.DatabaseError("Not an unencrypted SQLite database.")
        effective_mtime_ns, effective_size = _db_mark(fst, wal_mtime_ns, wal_size)
        if skip is not None and skip.get(target_real) == (effective_mtime_ns, effective_size):
            return ()

    # Re-check inode, flags, and sidecars immediately before SQLite opens the URI.
    dir_fd = open_dir_chain(base, rel_parts[:-1])
    if dir_fd is None:
        raise FileNotFoundError(target_real)
    try:
        lst = os.lstat(rel_parts[-1], dir_fd=dir_fd)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            raise RefusedPath("Refused symlink or non-regular SQLite database.")
        if getattr(lst, "st_flags", 0) & _IS_ELSEWHERE:
            raise RefusedPath("Skipped cloud-only SQLite database.")
        if (lst.st_dev, lst.st_ino) != (fst.st_dev, fst.st_ino):
            raise RefusedPath("SQLite database changed while opening.")
        wal_mtime_ns, wal_size = _check_sidecars(dir_fd, base, rel_parts, allow_real)
    finally:
        os.close(dir_fd)
    effective_mtime_ns, effective_size = _db_mark(lst, wal_mtime_ns, wal_size)
    if skip is not None and skip.get(target_real) == (effective_mtime_ns, effective_size):
        return ()

    conn = sqlite3.connect(_ro_uri(target_real), uri=True, timeout=_SQLITE_TIMEOUT_S)
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute(f"PRAGMA busy_timeout = {int(_SQLITE_TIMEOUT_S * 1000)}")
        return _read_records_from_conn(
            conn,
            target_real=target_real,
            mtime_ns=effective_mtime_ns,
            size=effective_size,
        )
    finally:
        conn.close()


def _candidate_db_paths(base: Path) -> tuple[list[Path], int, str | None]:
    candidates: list[Path] = []
    skipped = 0
    error: str | None = None

    userdata_rel = (".t3", "userdata")
    try:
        userdata_fd = open_dir_chain(base, userdata_rel)
    except RefusedPath:
        userdata_fd = None
        skipped += 1
        error = T3CODE_UNREADABLE_ERROR
    if userdata_fd is not None:
        os.close(userdata_fd)
        candidates.append(base.joinpath(*userdata_rel, "state.sqlite"))

    app_support_rel = ("Library", "Application Support", "T3 Code")
    try:
        app_fd = open_dir_chain(base, app_support_rel)
    except RefusedPath:
        app_fd = None
        skipped += 1
        error = T3CODE_UNREADABLE_ERROR
    if app_fd is not None:
        try:
            with os.scandir(app_fd) as entries:
                for entry in entries:
                    if is_allowed_t3_db_filename(entry.name):
                        candidates.append(base.joinpath(*app_support_rel, entry.name))
        finally:
            os.close(app_fd)
    return candidates, skipped, error


def read_t3code_conversations(
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> SourceScan:
    """Read allowlisted unencrypted T3 Code SQLite stores, skipping safely on failure."""
    base = Path.home() if home is None else home
    candidates, skipped, error = _candidate_db_paths(base)
    by_id: dict[str, ConversationRecord] = {}

    for db_path in candidates:
        try:
            records = read_t3code_db(db_path, home=base, skip=skip)
        except FileNotFoundError:
            continue
        except (RefusedPath, sqlite3.Error, OSError):
            skipped += 1
            error = T3CODE_UNREADABLE_ERROR
            continue
        if records is None:
            skipped += 1
            continue
        for record in records:
            existing = by_id.get(record.source_id)
            if existing is None or (record.updated_at, record.source_mtime_ns) > (
                existing.updated_at,
                existing.source_mtime_ns,
            ):
                by_id[record.source_id] = record

    items = sorted(by_id.values(), key=lambda item: item.updated_at, reverse=True)
    return SourceScan("t3code", tuple(items), error=error, skipped=skipped)
