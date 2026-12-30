"""Tests for read-only external conversation readers, allowlists, symlinks, and T3 Code SQLite."""

from __future__ import annotations

import builtins
import io
import json
import os
import sqlite3
import sys
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.imports import (
    T3CODE_UNREADABLE_ERROR,
    RefusedPath,
    is_allowlisted_path,
    read_claude_conversations,
    read_codex_conversations,
    read_jsonl_conversation,
    read_pi_conversations,
    read_t3code_conversations,
    read_t3code_db,
    scan_all_sources,
)
from hypergravity_server.imports import readers as readers_mod
from hypergravity_server.imports.readers import T3_APP_FOLDER
from hypergravity_server.platform import at


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _track_fs_calls(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, int]], list[str]]:
    """Record paths passed to `os.open`, `builtins.open`, `io.open`, `os.stat`, and `os.lstat`."""
    real_open = os.open
    real_lstat = os.lstat
    real_stat = os.stat
    real_builtin_open = builtins.open
    real_io_open = io.open
    opened: list[tuple[str, int]] = []
    statted: list[str] = []

    def spy_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        opened.append((os.fsdecode(path), flags))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    def spy_lstat(path: Any, *, dir_fd: int | None = None) -> os.stat_result:
        statted.append(os.fsdecode(path))
        return real_lstat(path, dir_fd=dir_fd)

    def spy_stat(path: Any, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> os.stat_result:
        if not isinstance(path, int):
            statted.append(os.fsdecode(path))
        return real_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    def spy_builtin_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if not isinstance(file, int):
            opened.append((os.fsdecode(file), os.O_RDONLY))
        return real_builtin_open(file, *args, **kwargs)

    def spy_io_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if not isinstance(file, int):
            opened.append((os.fsdecode(file), os.O_RDONLY))
        return real_io_open(file, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    if sys.platform == "win32":
        # There the helper opens files itself, as only that can refuse a link.
        real_at_open = at.open

        def spy_at_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
            opened.append((os.fsdecode(path), flags))
            return real_at_open(path, flags, mode, dir_fd=dir_fd)

        monkeypatch.setattr(at, "open", spy_at_open)
    monkeypatch.setattr(os, "lstat", spy_lstat)
    monkeypatch.setattr(os, "stat", spy_stat)
    monkeypatch.setattr(builtins, "open", spy_builtin_open)
    monkeypatch.setattr(io, "open", spy_io_open)
    return opened, statted


def _assert_never_touched(touched: list[str], forbidden: set[str]) -> None:
    basenames = {os.path.basename(entry) for entry in touched}
    overlap = basenames & forbidden
    assert not overlap, f"Forbidden paths touched: {sorted(overlap)}"


def _make_t3_db(db_path: Path, *, wal: bool = False) -> sqlite3.Connection | None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    if wal:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(
        """
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            title TEXT,
            cwd TEXT,
            updated_at TEXT
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT
        );
        CREATE TABLE auth_tokens (
            id TEXT PRIMARY KEY,
            token TEXT NOT NULL
        );
        INSERT INTO auth_tokens VALUES ('tok1', 'super-secret-oauth-token');
        """
    )
    conn.execute(
        "INSERT INTO threads VALUES (?, ?, ?, ?)",
        ("t-1", "Debug OAuth redirect", "/Users/sam/Developer/harbor-api", "2026-12-12T10:00:00Z"),
    )
    conn.executemany(
        "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        [
            ("t-1", "user", "Why does the redirect fail on localhost?", "2026-12-12T09:50:00Z"),
            ("t-1", "tool", "RAW_TOOL_OUTPUT_SHOULD_NOT_APPEAR", "2026-12-12T09:51:00Z"),
            ("t-1", "assistant", "The callback port did not match the state cookie.", "2026-12-12T10:00:00Z"),
        ],
    )
    conn.commit()
    if wal:
        return conn
    conn.close()
    return None


def test_claude_allowlist_and_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    claude_dir = home / ".claude"
    project_dir = claude_dir / "projects" / "-Users-sam-Developer-harbor-api"
    session_id = str(uuid.uuid4())
    session_file = project_dir / f"{session_id}.jsonl"
    _write_jsonl(
        session_file,
        [
            {"type": "summary", "summary": "Fix retry backoff on 429"},
            {
                "type": "user",
                "cwd": "/Users/sam/Developer/harbor-api",
                "timestamp": "2026-12-24T19:00:00Z",
                "message": {"role": "user", "content": "Fix retry backoff on 429 in client.py"},
            },
            {
                "type": "user",
                "timestamp": "2026-12-24T19:01:00Z",
                "isMeta": True,
                "message": {"role": "user", "content": "INJECTED_META_PROMPT"},
            },
            {
                "type": "user",
                "timestamp": "2026-12-24T19:01:30Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "RAW_CLAUDE_TOOL_RESULT"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-24T19:02:00Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "name": "Edit", "input": {"file_path": "/Users/sam/Developer/harbor-api/client.py"}},
                        {"type": "text", "text": "Added exponential backoff with jitter in client.py."},
                    ],
                },
            },
        ],
    )

    forbidden = {
        "settings.json",
        "settings.local.json",
        ".credentials.json",
        ".claude.json",
        "history.jsonl",
        "CLAUDE.md",
        "statsig",
        "todos",
        "ide",
        "plugins",
        "agent-abc123.jsonl",
    }
    for name in ("settings.json", "settings.local.json", ".credentials.json", "history.jsonl", "CLAUDE.md"):
        (claude_dir / name).write_text('{"secret":"nope"}\n', encoding="utf-8")
        (project_dir / name).write_text('{"secret":"nope"}\n', encoding="utf-8")
    (home / ".claude.json").write_text('{"secret":"nope"}\n', encoding="utf-8")
    for folder in ("statsig", "todos", "ide", "plugins"):
        (claude_dir / folder).mkdir()
        (claude_dir / folder / "data.json").write_text("{}", encoding="utf-8")
    (project_dir / "agent-abc123.jsonl").write_text('{"type":"user"}\n', encoding="utf-8")

    opened, statted = _track_fs_calls(monkeypatch)
    scan = read_claude_conversations(home)

    assert scan.source == "claude"
    assert scan.error is None
    assert scan.skipped == 0
    assert len(scan.items) == 1
    item = scan.items[0]
    assert item.source_id == session_id
    assert item.project == "/Users/sam/Developer/harbor-api"
    assert item.title == "Fix retry backoff on 429"
    assert item.updated_at == "2026-12-24T19:02:00Z"
    assert item.message_count == 2
    assert item.resume_kind == "native"
    assert "client.py" in item.summary
    assert "RAW_CLAUDE_TOOL_RESULT" not in item.summary
    assert "RAW_CLAUDE_TOOL_RESULT" not in item.excerpt
    assert "INJECTED_META_PROMPT" not in item.excerpt
    session_opens = [flags for path, flags in opened if os.path.basename(path) == f"{session_id}.jsonl"]
    assert session_opens and all(flags & at.O_NOFOLLOW for flags in session_opens)
    assert f"{session_id}.jsonl" in {os.path.basename(path) for path in statted}
    _assert_never_touched([path for path, _ in opened], forbidden)
    _assert_never_touched(statted, forbidden)


def test_codex_allowlist_and_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    codex_dir = home / ".codex"
    active_file = codex_dir / "sessions" / "2026" / "12" / "21" / "rollout-2026-12-21-abc.jsonl"
    archived_file = codex_dir / "archived_sessions" / "rollout-archived-1.jsonl"
    _write_jsonl(
        active_file,
        [
            {
                "type": "session_meta",
                "timestamp": "2026-12-21T08:00:00Z",
                "payload": {"id": "codex-thread-1", "cwd": "/Users/sam/Developer/harbor-api"},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:01:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "<environment_context>hidden</environment_context>"}],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:02:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Add cursor pagination to /events"}],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:03:00Z",
                "payload": {"type": "function_call", "name": "edit", "arguments": '{"path": "routes/events.py"}'},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:03:30Z",
                "payload": {"type": "function_call_output", "output": "RAW_CODEX_TOOL_OUTPUT"},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-21T08:04:00Z",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Added opaque cursor tokens to /events."}],
                },
            },
            # Duplicate event_msg must not double-count when response_item exists.
            {
                "type": "event_msg",
                "timestamp": "2026-12-21T08:04:01Z",
                "payload": {"type": "user_message", "message": "Add cursor pagination to /events"},
            },
        ],
    )
    _write_jsonl(
        archived_file,
        [
            {"type": "session_meta", "payload": {"id": "codex-archived", "cwd": "/Users/sam/Developer/fieldnotes"}},
            {
                "type": "event_msg",
                "timestamp": "2026-12-10T12:00:00Z",
                "payload": {"type": "user_message", "message": "Clean up date parser"},
            },
            {
                "type": "event_msg",
                "timestamp": "2026-12-10T12:05:00Z",
                "payload": {"type": "agent_message", "message": "Simplified ISO parsing."},
            },
        ],
    )

    forbidden = {"auth.json", "config.toml", "credentials.json", "history.jsonl", "log", "internal_storage.db"}
    for name in ("auth.json", "config.toml", "credentials.json", "history.jsonl", "internal_storage.db"):
        (codex_dir / name).write_text("secret\n", encoding="utf-8")
    (codex_dir / "log").mkdir()
    (codex_dir / "log" / "codex.log").write_text("secret\n", encoding="utf-8")
    (active_file.parent / "auth.json").write_text("secret\n", encoding="utf-8")
    (active_file.parent / "other.jsonl").write_text("secret\n", encoding="utf-8")

    opened, statted = _track_fs_calls(monkeypatch)
    scan = read_codex_conversations(home)

    assert scan.error is None
    assert scan.skipped == 0
    assert [item.source_id for item in scan.items] == ["codex-thread-1", "codex-archived"]
    active = scan.items[0]
    assert active.resume_kind == "native"
    assert active.message_count == 2
    assert active.title == "Add cursor pagination to /events"
    assert "events.py" in active.summary
    assert "RAW_CODEX_TOOL_OUTPUT" not in active.summary
    assert "RAW_CODEX_TOOL_OUTPUT" not in active.excerpt
    assert "<environment_context>" not in active.excerpt
    _assert_never_touched([path for path, _ in opened], forbidden | {"other.jsonl"})
    _assert_never_touched(statted, forbidden | {"other.jsonl"})


def test_pi_allowlist_and_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    pi_agent = home / ".pi" / "agent"
    cwd_dir = pi_agent / "sessions" / "--Users-sam-Developer-harbor-api--"
    session_file = cwd_dir / "2026-12-18T10-00-00Z_pi-1.jsonl"
    _write_jsonl(
        session_file,
        [
            {"type": "session", "id": "pi-session-1", "cwd": "/Users/sam/Developer/harbor-api"},
            {"type": "session_info", "name": "Notes on webhook retries"},
            {
                "type": "message",
                "timestamp": 1766052000000,
                "message": {"role": "user", "content": [{"type": "text", "text": "Summarize webhook retry rules"}]},
            },
            {
                "type": "message",
                "timestamp": 1766052005000,
                "message": {"role": "toolResult", "content": [{"type": "text", "text": "RAW_PI_TOOL_OUTPUT"}]},
            },
            {
                "type": "message",
                "timestamp": 1766052010000,
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "PRIVATE_THINKING"},
                        {"type": "toolCall", "name": "read", "arguments": {"path": "webhooks/retry.py"}},
                        {"type": "text", "text": "Retries back off three times before dead-lettering."},
                    ],
                },
            },
        ],
    )

    forbidden = {"auth.json", "settings.json", "models.json", "notes.txt", "history.jsonl", "HISTORY.JSONL", "History.jsonl"}
    for name in ("auth.json", "settings.json", "models.json"):
        (pi_agent / name).write_text("secret\n", encoding="utf-8")
        (cwd_dir / name).write_text("secret\n", encoding="utf-8")
    (cwd_dir / "notes.txt").write_text("not jsonl\n", encoding="utf-8")
    (cwd_dir / "history.jsonl").write_text('{"secret":"no"}\n', encoding="utf-8")
    (cwd_dir / "HISTORY.JSONL").write_text('{"type":"message","message":{"role":"user","content":"secret"}}\n', encoding="utf-8")
    (cwd_dir / "History.jsonl").write_text('{"type":"message","message":{"role":"user","content":"secret"}}\n', encoding="utf-8")

    opened, statted = _track_fs_calls(monkeypatch)
    scan = read_pi_conversations(home)

    assert scan.error is None
    assert scan.skipped == 0
    assert len(scan.items) == 1
    item = scan.items[0]
    assert item.source_id == "pi-session-1"
    assert item.title == "Notes on webhook retries"
    assert item.resume_kind == "summary"
    assert item.message_count == 2
    assert "retry.py" in item.summary
    assert "RAW_PI_TOOL_OUTPUT" not in item.excerpt
    assert "PRIVATE_THINKING" not in item.excerpt
    _assert_never_touched([path for path, _ in opened], forbidden)
    _assert_never_touched(statted, forbidden)


def test_refuses_symlink_escapes_in_files_and_directories(tmp_path: Path) -> None:
    home = tmp_path / "home"
    outside = tmp_path / "outside"
    outside.mkdir()
    secret_file = outside / "secret.jsonl"
    session_id = str(uuid.uuid4())
    _write_jsonl(
        secret_file,
        [{"type": "user", "message": {"role": "user", "content": "SECRET_OUTSIDE_DATA"}}],
    )

    # Symlinked JSONL file inside allowlisted Claude directory.
    claude_cwd = home / ".claude" / "projects" / "-Users-sam-app"
    claude_cwd.mkdir(parents=True)
    symlink_file = claude_cwd / f"{session_id}.jsonl"
    symlink_file.symlink_to(secret_file)
    with pytest.raises(RefusedPath):
        read_jsonl_conversation("claude", symlink_file, home=home)
    scan = read_claude_conversations(home)
    assert scan.items == ()
    assert scan.skipped == 1

    # Symlinked project directory inside ~/.codex/sessions/2026/12/21.
    codex_month = home / ".codex" / "sessions" / "2026" / "12"
    codex_month.mkdir(parents=True)
    outside_day = outside / "day"
    outside_day.mkdir()
    _write_jsonl(
        outside_day / "rollout-evil.jsonl",
        [{"type": "event_msg", "payload": {"type": "user_message", "message": "EVIL"}}],
    )
    (codex_month / "21").symlink_to(outside_day)
    codex_scan = read_codex_conversations(home)
    assert codex_scan.items == ()
    assert codex_scan.skipped == 1

    # Traversal whose collapsed path would match the allowlist must still be rejected.
    traversal = home / ".claude" / "projects" / "a" / ".." / "b" / f"{session_id}.jsonl"
    assert not is_allowlisted_path("claude", traversal, home=home)
    with pytest.raises(RefusedPath):
        read_jsonl_conversation("claude", traversal, home=home)
    with pytest.raises(RefusedPath):
        read_jsonl_conversation("codex", home / ".codex" / "auth.json", home=home)
    with pytest.raises(RefusedPath):
        read_jsonl_conversation("pi", home / ".pi" / "agent" / "settings.json", home=home)

    # Symlinked parent directories for Claude, Pi, and T3 Code.
    claude_parent_home = tmp_path / "claude_parent_home"
    claude_parent_home.mkdir()
    (claude_parent_home / ".claude").symlink_to(outside)
    assert read_claude_conversations(claude_parent_home).error is not None

    pi_parent_home = tmp_path / "pi_parent_home"
    pi_parent_home.mkdir()
    (pi_parent_home / ".pi").symlink_to(outside)
    assert read_pi_conversations(pi_parent_home).error is not None

    pi_cwd_home = tmp_path / "pi_cwd_home"
    pi_sessions = pi_cwd_home / ".pi" / "agent" / "sessions"
    pi_sessions.mkdir(parents=True)
    (pi_sessions / "--linked--").symlink_to(outside)
    pi_cwd_scan = read_pi_conversations(pi_cwd_home)
    assert pi_cwd_scan.items == ()
    assert pi_cwd_scan.skipped == 1

    app_support_home = tmp_path / "app_support_home"
    app_support_home.joinpath(*T3_APP_FOLDER[:-1]).mkdir(parents=True)
    (app_support_home.joinpath(*T3_APP_FOLDER)).symlink_to(outside)
    assert read_t3code_conversations(app_support_home).error == T3CODE_UNREADABLE_ERROR


def test_t3code_wal_aware_readonly_and_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    db_path = home / ".t3" / "userdata" / "state.sqlite"
    writer = _make_t3_db(db_path, wal=True)
    assert writer is not None
    try:
        # Insert a committed row that lives only in state.sqlite-wal.
        writer.execute(
            "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            ("t-1", "assistant", "Confirmed via live WAL commit.", "2026-12-12T10:05:00Z"),
        )
        writer.commit()

        app_support = home.joinpath(*T3_APP_FOLDER)
        app_support.mkdir(parents=True)
        forbidden_files = (
            "Cookies",
            "Preferences",
            "auth.sqlite",
            "settings.db",
            "config.sqlite",
            "config.db",
            "local-storage.sqlite",
            "localstorage.db",
            "session-store.sqlite",
            "sessionstore.db",
            "creds.sqlite",
            "apikey.db",
            "login.sqlite",
            "oauth.sqlite",
            "vault.db",
        )
        for forbidden_name in forbidden_files:
            (app_support / forbidden_name).write_text("not-sqlite-secret", encoding="utf-8")
        (app_support / "Local Storage").mkdir()
        (app_support / "Local Storage" / "leveldb.log").write_text("secret", encoding="utf-8")

        real_connect = sqlite3.connect
        uris: list[str] = []

        def spy_connect(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
            uris.append(str(database))
            return real_connect(database, *args, **kwargs)

        opened, statted = _track_fs_calls(monkeypatch)
        monkeypatch.setattr(sqlite3, "connect", spy_connect)

        scan = read_t3code_conversations(home)
        assert scan.error is None
        assert len(scan.items) == 1
        item = scan.items[0]
        assert item.source == "t3code"
        assert item.source_id == "t-1"
        assert item.resume_kind == "summary"
        assert item.message_count == 3
        assert "Confirmed via live WAL commit." in item.summary
        assert "RAW_TOOL_OUTPUT_SHOULD_NOT_APPEAR" not in item.excerpt
        assert "super-secret-oauth-token" not in item.excerpt
        assert uris and all("mode=ro" in uri and "immutable=1" not in uri for uri in uris)
        forbidden = set(forbidden_files) | {"Local Storage"}
        _assert_never_touched([path for path, _ in opened], forbidden)
        _assert_never_touched(statted, forbidden)
    finally:
        writer.close()

    # Percent-encoded Application Support path with spaces is also supported.
    alt_db = home.joinpath(*T3_APP_FOLDER) / "conversations.sqlite"
    _make_t3_db(alt_db, wal=False)
    alt_records = read_t3code_db(alt_db, home=home)
    assert alt_records is not None and len(alt_records) == 1
    assert alt_records[0].source_id == "t-1"


def test_t3code_refuses_symlinks_encrypted_locked_and_unknown_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    outside_db = tmp_path / "outside.sqlite"
    _make_t3_db(outside_db)

    # Symlinked ~/.t3 must be refused before realpath resolves the target outside home.
    symlink_home = tmp_path / "symlink_t3_home"
    symlink_home.mkdir()
    outside_t3 = tmp_path / "outside_t3"
    outside_t3.mkdir()
    (symlink_home / ".t3").symlink_to(outside_t3)
    real_realpath = os.path.realpath
    realpath_seen: list[str] = []

    def spy_realpath(path: Any, *, strict: bool = False) -> str:
        realpath_seen.append(os.fsdecode(path))
        return real_realpath(path, strict=strict)

    monkeypatch.setattr(os.path, "realpath", spy_realpath)
    with pytest.raises(RefusedPath):
        read_t3code_db(symlink_home / ".t3" / "userdata" / "state.sqlite", home=symlink_home)
    assert not any(".t3" in entry for entry in realpath_seen)
    monkeypatch.setattr(os.path, "realpath", real_realpath)

    # Symlinked main DB.
    db_path = home / ".t3" / "userdata" / "state.sqlite"
    db_path.parent.mkdir(parents=True)
    db_path.symlink_to(outside_db)
    with pytest.raises(RefusedPath):
        read_t3code_db(db_path, home=home)
    assert read_t3code_conversations(home).error == T3CODE_UNREADABLE_ERROR

    # Symlinked -wal, -shm, and -journal sidecars next to a real DB.
    db_path.unlink()
    _make_t3_db(db_path, wal=False)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = db_path.parent / f"state.sqlite{suffix}"
        sidecar.symlink_to(tmp_path / f"fake{suffix}")
        with pytest.raises(RefusedPath):
            read_t3code_db(db_path, home=home)
        sidecar.unlink()

    # Re-check catches inode swap and cloud-only flag right before sqlite3.connect.
    for swap_kind in ("inode", "dataless"):
        real_lstat = os.lstat
        calls = 0

        def swapped_lstat(path: Any, *, dir_fd: int | None = None) -> os.stat_result:
            nonlocal calls
            res = real_lstat(path, dir_fd=dir_fd)
            if os.fsdecode(path) == "state.sqlite":
                calls += 1
                if calls >= 2:
                    attrs = {name: getattr(res, name) for name in dir(res) if name.startswith("st_")}
                    if swap_kind == "inode":
                        attrs["st_ino"] = res.st_ino + 99999
                    else:
                        attrs["st_flags"] = res.st_flags | 0x40000000 if hasattr(res, "st_flags") else 0x40000000
                    return types.SimpleNamespace(**attrs)  # type: ignore[return-value]
            return res

        monkeypatch.setattr(os, "lstat", swapped_lstat)
        with pytest.raises(RefusedPath):
            read_t3code_db(db_path, home=home)
        monkeypatch.setattr(os, "lstat", real_lstat)

    # Encrypted / non-SQLite file skips cleanly with error.
    db_path.write_bytes(b"encrypted-blob-not-sqlite-header")
    scan_enc = read_t3code_conversations(home)
    assert scan_enc.items == ()
    assert scan_enc.error == T3CODE_UNREADABLE_ERROR

    # Valid SQLite with unrecognized schema skips cleanly without error.
    db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE something_else (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    scan_unknown = read_t3code_conversations(home)
    assert scan_unknown.items == ()
    assert scan_unknown.error is None
    assert scan_unknown.skipped == 1

    # Exclusively locked rollback-journal DB skips cleanly instead of hanging.
    db_path.unlink()
    _make_t3_db(db_path, wal=False)
    locker = sqlite3.connect(db_path, isolation_level=None)
    try:
        locker.execute("BEGIN EXCLUSIVE")
        scan_locked = read_t3code_conversations(home)
        assert scan_locked.items == ()
        assert scan_locked.error == T3CODE_UNREADABLE_ERROR
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_t3code_payload_json_filtering_and_recursion_error(tmp_path: Path) -> None:
    home = tmp_path / "home"
    db_path = home / ".t3" / "userdata" / "state.sqlite"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, updated_at TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT
        );
        """
    )
    conn.execute("INSERT INTO threads VALUES ('t-json', NULL, '2026-01-10T10:00:00Z')")
    conn.executemany(
        "INSERT INTO messages (thread_id, role, payload_json, created_at) VALUES (?, ?, ?, ?)",
        [
            ("t-json", "user", '{"content": null, "text": "Fix login redirect"}', "2026-01-10T09:50:00Z"),
            (
                "t-json",
                "assistant",
                '{"type": "tool_result", "content": [{"type": "text", "text": "RAW_TOOL_JSON"}]}',
                "2026-01-10T09:51:00Z",
            ),
            ("t-json", "assistant", '{"type": "reasoning", "text": "PRIVATE_REASONING"}', "2026-01-10T09:52:00Z"),
            ("t-json", "user", '{"role": "tool", "content": "ROLE_TOOL_LEAK"}', "2026-01-10T09:53:00Z"),
            ("t-json", "assistant", "[" * 10000, "2026-01-10T09:54:00Z"),
            ("t-json", "assistant", '{"type": "message", "content": "Updated callback URI."}', "2026-01-10T09:55:00Z"),
        ],
    )
    conn.commit()
    conn.close()

    records = read_t3code_db(db_path, home=home)
    assert records is not None and len(records) == 1
    item = records[0]
    assert item.message_count == 2
    assert item.title == "Fix login redirect"
    assert "Updated callback URI." in item.summary
    for leaked in ("RAW_TOOL_JSON", "PRIVATE_REASONING", "ROLE_TOOL_LEAK"):
        assert leaked not in item.summary
        assert leaked not in item.excerpt

    # Plain-text content column keeps literal JSON objects verbatim.
    plain_db = home.joinpath(*T3_APP_FOLDER) / "plain.sqlite"
    plain_db.parent.mkdir(parents=True)
    pconn = sqlite3.connect(plain_db)
    pconn.executescript(
        """
        CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, updated_at TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT
        );
        """
    )
    pconn.execute("INSERT INTO threads VALUES ('t-plain', 'Debug 502', NULL)")
    pconn.execute(
        "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        ("t-plain", "user", '{"error": "timeout", "status": 502}', "2026-01-10T10:00:00Z"),
    )
    pconn.execute(
        "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        ("t-plain", "assistant", "Saw gateway timeout.", "2026-01-10T10:01:00Z"),
    )
    pconn.commit()
    pconn.close()
    future_mtime = datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc).timestamp()
    os.utime(plain_db, (future_mtime, future_mtime))

    plain_records = read_t3code_db(plain_db, home=home)
    assert plain_records is not None and len(plain_records) == 1
    assert '{"error": "timeout", "status": 502}' in plain_records[0].excerpt
    assert plain_records[0].updated_at == "2026-01-10T10:01:00Z"


def test_t3code_long_thread_and_bad_timestamps(tmp_path: Path) -> None:
    home = tmp_path / "home"
    db_path = home / ".t3" / "userdata" / "state.sqlite"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, updated_at TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at
        );
        """
    )
    conn.execute("INSERT INTO threads VALUES ('t-mixed', 'Mixed thread', '2026-01-10T10:00:00Z')")
    mixed_rows = [("t-mixed", "tool", "noise", "2026-01-10T09:00:00Z") for _ in range(4500)]
    mixed_rows += [("t-mixed", "user", f"msg {i}", "2026-01-10T09:30:00Z") for i in range(699)]
    mixed_rows.append(("t-mixed", "assistant", "Final mixed reply.", "2026-01-11T12:00:00Z"))
    # Non-NULL unparseable message timestamps must not replace the real thread timestamp.
    conn.execute("INSERT INTO threads VALUES ('t-badts', 'Bad ts', '2026-01-10T10:00:00Z')")
    bad_rows = [
        ("t-badts", "user", "Check dates", ""),
        ("t-badts", "assistant", "Checking.", 0),
        ("t-badts", "assistant", "Still checking.", "1766052000000"),
    ]
    # Thread exceeding 5,000 conversation rows keeps first prompt, full count, and newest reply.
    conn.execute("INSERT INTO threads VALUES ('t-long', NULL, '2026-01-10T10:00:00Z')")
    long_rows = [("t-long", "user", "Original opening prompt", "2026-01-10T08:00:00Z")]
    long_rows += [("t-long", "assistant", f"turn {i}", "2026-01-10T09:00:00Z") for i in range(5198)]
    long_rows.append(("t-long", "assistant", "Very latest long reply.", "2026-01-12T15:00:00Z"))
    conn.executemany(
        "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        mixed_rows + bad_rows + long_rows,
    )
    conn.commit()
    conn.close()
    future_mtime = datetime(2026, 12, 26, 3, 0, tzinfo=timezone.utc).timestamp()
    os.utime(db_path, (future_mtime, future_mtime))

    by_id = {item.source_id: item for item in (read_t3code_db(db_path, home=home) or ())}
    assert by_id["t-mixed"].message_count == 700
    assert "Final mixed reply." in by_id["t-mixed"].summary
    assert by_id["t-mixed"].updated_at == "2026-01-11T12:00:00Z"

    assert by_id["t-badts"].updated_at == "2026-01-10T10:00:00Z"

    assert by_id["t-long"].message_count == 5200
    assert by_id["t-long"].title == "Original opening prompt"
    assert "Original opening prompt" in by_id["t-long"].summary
    assert "Very latest long reply." in by_id["t-long"].summary
    assert by_id["t-long"].updated_at == "2026-01-12T15:00:00Z"


def test_jsonl_oversized_lines_and_recursion_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    sid = str(uuid.uuid4())
    claude_file = home / ".claude" / "projects" / "-Users-sam-big" / f"{sid}.jsonl"
    claude_file.parent.mkdir(parents=True)

    monkeypatch.setattr(readers_mod, "_MAX_FILE_BYTES", 16 * 1024)
    monkeypatch.setattr(readers_mod, "_MAX_LINE_BYTES", 4096)
    monkeypatch.setattr(readers_mod, "_TAIL_READ_BYTES", 8 * 1024)

    big_line = json.dumps({"type": "user", "message": {"role": "user", "content": "x" * 20_000}})
    rows = [
        json.dumps(
            {
                "type": "user",
                "timestamp": "2026-12-20T09:00:00Z",
                "message": {"role": "user", "content": "Opening question"},
            }
        ),
        "[" * 1500,
        big_line,
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-12-20T09:05:00Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "name": "Edit", "input": "[" * 1500},
                        {"type": "text", "text": "Trailing assistant reply."},
                    ],
                },
            }
        ),
        json.dumps({"type": "custom-title", "customTitle": "Fix iOS button", "timestamp": "2026-12-20T09:06:00Z"}),
    ]
    claude_file.write_text("\n".join(rows) + "\n", encoding="utf-8")

    record = read_jsonl_conversation("claude", claude_file, home=home)
    assert record is not None
    assert record.message_count == 2
    assert record.title == "Fix iOS button"
    assert record.updated_at == "2026-12-20T09:06:00Z"
    assert "Trailing assistant reply." in record.summary


def test_skip_unchanged_and_scan_all_sources(tmp_path: Path) -> None:
    home = tmp_path / "home"
    sid = str(uuid.uuid4())
    claude_file = home / ".claude" / "projects" / "-Users-sam-proj" / f"{sid}.jsonl"
    _write_jsonl(
        claude_file,
        [{"type": "user", "message": {"role": "user", "content": "Hello from Claude"}}],
    )
    t3_db = home / ".t3" / "userdata" / "state.sqlite"
    writer = _make_t3_db(t3_db, wal=True)
    assert writer is not None
    try:
        wal_path = t3_db.parent / "state.sqlite-wal"
        writer.execute(
            "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            ("t-1", "assistant", "First WAL message.", "2026-12-12T10:05:00Z"),
        )
        writer.commit()
        # Keep the main DB mtime newer than -wal to verify same-size WAL changes invalidate skip.
        base_wal_st = os.stat(wal_path)
        os.utime(t3_db, ns=(base_wal_st.st_mtime_ns + 5_000_000_000, base_wal_st.st_mtime_ns + 5_000_000_000))

        first = scan_all_sources(home)
        assert set(first) == {"claude", "codex", "pi", "t3code"}
        assert len(first["claude"].items) == 1
        assert len(first["t3code"].items) == 1

        skip = {
            rec.source_path: (rec.source_mtime_ns, rec.source_size)
            for scan in first.values()
            for rec in scan.items
        }
        second = scan_all_sources(home, skip=skip)
        assert second["claude"].items == ()
        assert second["claude"].skipped == 0
        assert second["t3code"].items == ()
        assert second["t3code"].skipped == 0

        # Bump -wal mtime while keeping it older than state.sqlite and the exact same size.
        os.utime(wal_path, ns=(base_wal_st.st_mtime_ns + 1_000_000_000, base_wal_st.st_mtime_ns + 1_000_000_000))
        third = scan_all_sources(home, skip=skip)
        assert len(third["t3code"].items) == 1
    finally:
        writer.close()
