"""SQLite persistence layer for Hypergravity."""

from __future__ import annotations

import asyncio
import time
import shutil
import json
import os
import re
import sqlite3
import stat
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeVar

import aiosqlite
from pydantic import ValidationError

from . import disk_space, git_run, packing, platform, project_icons
from . import i18n
from .config import get_db_path, is_config_file
from .delivery import Delivery
from .conversation import is_secret_path
from .files import text as texts
from .files.hiding import Values, looks_secret, without_secrets
from .files.where import LARGEST, files_with_keys
from .models import (
    MAX_ATTACHMENT_TEXT_BYTES,
    MAX_ATTACHMENT_TITLE_CHARS,
    Asked,
    AgentMode,
    ApprovalRequest,
    AudioClip,
    CatalogSnapshot,
    ChatMessage,
    TurnWorker,
    CommentSide,
    Instructions,
    LastRun,
    LineComment,
    MessageAttachment,
    PlanStep,
    ReasoningEffort,
    RunOutcome,
    SessionSummary,
    SandboxPolicy,
    ToolCallItem,
    UserQuestion,
    clamp_utf8_bytes,
    within_limits,
)
from .platform import is_elsewhere
from .preview.store import decode_pins, encode_pins, merge_pins_json

T = TypeVar("T")

BUSY_TIMEOUT_MS = 5000
MAX_WRITE_RETRIES = 5
_SYNCHRONOUS_MODES = frozenset({"OFF", "NORMAL", "FULL", "EXTRA"})


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp string (second precision, Z suffix)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA auto_vacuum = INCREMENTAL;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS cloud_receipts (
    id TEXT PRIMARY KEY,
    folder TEXT NOT NULL,
    repository TEXT NOT NULL,
    receipt TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    model_id TEXT NOT NULL,
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    agent_mode TEXT NOT NULL DEFAULT 'agent',
    bypass INTEGER NOT NULL DEFAULT 0,
    sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
    context_length INTEGER NOT NULL DEFAULT 32768,
    auto_approve INTEGER NOT NULL DEFAULT 0,
    plan_steps_json TEXT NOT NULL DEFAULT '[]',
    current_focus TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_context (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    first_kept TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS packing_progress (
    id INTEGER PRIMARY KEY CHECK(id=1),
    last_row INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    reasoning_content TEXT,
    thinking_seconds REAL,
    image_data_urls_json TEXT NOT NULL DEFAULT '[]',
    audio_clips_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    seq INTEGER NOT NULL,
    asked_json TEXT,
    instructions_json TEXT,
    catalog_json TEXT,
    by_hand_json TEXT,
    pins_json TEXT,
    attachments_json TEXT,
    worker_json TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS deliveries (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    message_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_forks (
    child TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    parent TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    anchor TEXT,
    point TEXT NOT NULL,
    saved INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_forks_parent ON session_forks(parent);

CREATE TABLE IF NOT EXISTS message_edits (
    message TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    prior TEXT NOT NULL,
    written TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_message_edits ON message_edits(message);

-- Messages that a Stop left unsent. A recording is kept in memory only.
CREATE TABLE IF NOT EXISTS held_messages (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS line_comments (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    path TEXT NOT NULL,
    line INTEGER,
    side TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    sent_in_message_id TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_line_comments_session_sent
    ON line_comments(session_id, sent_in_message_id);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    diff_preview TEXT,
    command TEXT,
    sandboxed INTEGER,
    hook_name TEXT,
    hook_summary TEXT,
    hook_sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    decision TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_approvals_session_status
    ON approvals(session_id, status);

CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    question TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    allow_custom INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    answer TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_questions_session_status
    ON questions(session_id, status);

-- What is known about the work of a session: which files are its own, and how the folder was when
-- somebody looked last. See `WorkRecord`.
CREATE TABLE IF NOT EXISTS session_work (
    session_id TEXT PRIMARY KEY,
    record_json TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

-- What a person has chosen for a project. See `Project`.
CREATE TABLE IF NOT EXISTS projects (
    path TEXT PRIMARY KEY,
    project_json TEXT NOT NULL
);

-- Folders that were made for work without a project. See `OwnFolders`.
CREATE TABLE IF NOT EXISTS own_folders (
    path TEXT PRIMARY KEY,
    is_home INTEGER NOT NULL DEFAULT 0,
    made_at TEXT NOT NULL
);

-- What people typed into files by hand, packed. Never files with keys.
CREATE TABLE IF NOT EXISTS typed_by_hand (
    file TEXT PRIMARY KEY,
    kept BLOB NOT NULL
);

-- What an agent changed or deleted in files with keys, and runs still under way. Names only, never values.
CREATE TABLE IF NOT EXISTS kept_keys (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    kept_id TEXT NOT NULL,
    file TEXT NOT NULL,
    names_json TEXT NOT NULL,
    who TEXT,
    at TEXT NOT NULL,
    is_gone INTEGER NOT NULL DEFAULT 0,
    is_open INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_kept_keys_open
    ON kept_keys(is_open, session_id, run_id);

-- Active and resolving batch merges so queue state survives restarts.
CREATE TABLE IF NOT EXISTS merge_batches (
    batch_id TEXT PRIMARY KEY,
    project TEXT,
    target TEXT,
    auto_resolve INTEGER,
    state TEXT,
    queue_json TEXT,
    updated_at TEXT
);

-- Active and finished multi-repository landings so recovery state survives restarts.
CREATE TABLE IF NOT EXISTS multi_landings (
    landing_id TEXT PRIMARY KEY,
    session_id TEXT,
    project TEXT,
    phase TEXT,
    state_json TEXT,
    updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_multi_landings_session
    ON multi_landings(session_id);

CREATE TABLE IF NOT EXISTS agent_accounts (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    env_dir TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_acp (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    command TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_endpoints (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL,
    base_url TEXT NOT NULL,
    default_model TEXT NOT NULL,
    extra_models_json TEXT NOT NULL DEFAULT '[]',
    keychain_ref TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_push (
    device_id TEXT PRIMARY KEY,
    apns_token TEXT,
    live_activity_token TEXT,
    live_activity_start_token TEXT,
    environment TEXT NOT NULL DEFAULT 'production',
    level TEXT NOT NULL DEFAULT 'needs_you',
    locale TEXT NOT NULL DEFAULT 'en',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notification_events (
    event_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    why TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_notification_events_sent_at
    ON notification_events(sent_at);

CREATE INDEX IF NOT EXISTS idx_notification_events_session
    ON notification_events(session_id, resolved_at);

CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    session_id UNINDEXED,
    kind UNINDEXED,
    source_id UNINDEXED,
    title,
    meta,
    body,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS search_index_map (
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    fts_rowid INTEGER NOT NULL,
    PRIMARY KEY (session_id, kind, source_id)
);

CREATE INDEX IF NOT EXISTS idx_search_index_map_session
    ON search_index_map(session_id);

CREATE TABLE IF NOT EXISTS project_icons (path TEXT PRIMARY KEY, picture TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS snippets (name TEXT PRIMARY KEY COLLATE NOCASE, body TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS search_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_backfilled (
    session_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS imported_conversations (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    resume_kind TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    excerpt TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL,
    source_mtime_ns INTEGER NOT NULL,
    source_size INTEGER NOT NULL,
    UNIQUE(source, source_id)
);

CREATE INDEX IF NOT EXISTS idx_imported_conversations_updated
    ON imported_conversations(updated_at DESC, id ASC);

CREATE INDEX IF NOT EXISTS idx_imported_conversations_source_path
    ON imported_conversations(source_path);

CREATE TABLE IF NOT EXISTS import_scan_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS import_search USING fts5(
    import_id UNINDEXED,
    project,
    title,
    excerpt,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS import_search_map (
    import_id TEXT PRIMARY KEY,
    fts_rowid INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS event_clock (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    next_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS external_mcp_requests (
    id TEXT PRIMARY KEY,
    project_path TEXT NOT NULL,
    session_id TEXT,
    kind TEXT NOT NULL,
    prompt TEXT NOT NULL,
    options_json TEXT NOT NULL,
    message TEXT,
    status TEXT NOT NULL,
    answer TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_external_mcp_requests_status
    ON external_mcp_requests(status);

CREATE TABLE IF NOT EXISTS agent_widgets (
    slot TEXT PRIMARY KEY,
    form TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    by TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    expires_at INTEGER
);

-- No ON DELETE CASCADE: deleting an imported session keeps a tombstone so re-imports never resurrect it.
CREATE TABLE IF NOT EXISTS imported_phone_sessions (
    phone_id TEXT NOT NULL,
    client_session_id TEXT NOT NULL,
    session_id TEXT,
    model_label TEXT,
    deleted_at TEXT,
    PRIMARY KEY (phone_id, client_session_id)
);

CREATE INDEX IF NOT EXISTS idx_imported_phone_sessions_session
    ON imported_phone_sessions(session_id);

CREATE TABLE IF NOT EXISTS imported_phone_messages (
    phone_id TEXT NOT NULL,
    client_session_id TEXT NOT NULL,
    client_message_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    PRIMARY KEY (phone_id, client_session_id, client_message_id)
);

-- Durable rules and night-shift tables shared by `rules.md` (r7) and `night.md` (g7).
CREATE TABLE IF NOT EXISTS rule_globals (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    paused_all INTEGER NOT NULL DEFAULT 0,
    disk_paused INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rules_state (
    id TEXT PRIMARY KEY,
    project_path TEXT NOT NULL,
    file_path TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    enabled_hash TEXT,
    hook_id TEXT,
    last_cursor TEXT,
    next_due_at TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    alerted_stop INTEGER NOT NULL DEFAULT 0,
    paused_reason TEXT,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_rules_state_hook_id
    ON rules_state(hook_id)
    WHERE hook_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS rule_runs (
    run_id TEXT PRIMARY KEY,
    owner_kind TEXT NOT NULL DEFAULT 'rule',
    owner_id TEXT NOT NULL,
    rule_id TEXT,
    trigger_kind TEXT NOT NULL,
    slot_key TEXT,
    session_id TEXT,
    copy_path TEXT,
    state TEXT NOT NULL,
    has_result INTEGER NOT NULL DEFAULT 0,
    summary TEXT,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    UNIQUE(owner_kind, owner_id, slot_key)
);

CREATE INDEX IF NOT EXISTS idx_rule_runs_owner_state
    ON rule_runs(owner_kind, state, started_at);

CREATE INDEX IF NOT EXISTS idx_rule_runs_rule_started
    ON rule_runs(rule_id, started_at DESC);

CREATE TABLE IF NOT EXISTS rule_step_runs (
    step_run_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    owner_kind TEXT NOT NULL DEFAULT 'rule',
    owner_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    idempotency_key TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    effect TEXT NOT NULL,
    state TEXT NOT NULL,
    side_effect_done INTEGER NOT NULL DEFAULT 0,
    checkpoint_ref TEXT,
    payload_sha256 TEXT,
    result_json TEXT,
    error TEXT,
    started_at TEXT,
    ended_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_rule_step_runs_external_once
    ON rule_step_runs(run_id, step_id)
    WHERE effect = 'external_once';

CREATE INDEX IF NOT EXISTS idx_rule_step_runs_run
    ON rule_step_runs(run_id, started_at);

CREATE TABLE IF NOT EXISTS rule_journal_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    owner_kind TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    step_run_id TEXT,
    event_kind TEXT NOT NULL,
    detail_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rule_journal_events_run_seq
    ON rule_journal_events(run_id, seq);

CREATE INDEX IF NOT EXISTS idx_rule_journal_events_owner_seq
    ON rule_journal_events(owner_kind, owner_id, seq);

CREATE TABLE IF NOT EXISTS rule_deliveries (
    hook_id TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    PRIMARY KEY(hook_id, delivery_id)
);

CREATE TABLE IF NOT EXISTS rule_pending_events (
    id TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL,
    source TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    received_at TEXT NOT NULL,
    flush_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rule_pending_events_rule_flush
    ON rule_pending_events(rule_id, flush_at);

CREATE TABLE IF NOT EXISTS rule_suggestions (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    project_path TEXT NOT NULL,
    fingerprint TEXT,
    target TEXT NOT NULL,
    sentence TEXT NOT NULL,
    draft_content TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    last_offered_at TEXT,
    snooze_until TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rule_suggestions_project_status
    ON rule_suggestions(project_path, status, created_at);

CREATE TABLE IF NOT EXISTS rule_dismissals (
    project_path TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    pattern_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    snooze_until TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (project_path, fingerprint)
);

CREATE TABLE IF NOT EXISTS terminals (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    cwd TEXT NOT NULL,
    title TEXT NOT NULL,
    cols INTEGER NOT NULL DEFAULT 80,
    rows INTEGER NOT NULL DEFAULT 24,
    status TEXT NOT NULL DEFAULT 'running',
    exit_code INTEGER,
    log_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_terminals_session
    ON terminals(session_id, created_at);

CREATE TABLE IF NOT EXISTS running_actions (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    session_id TEXT,
    folder TEXT NOT NULL,
    action_id TEXT NOT NULL,
    name TEXT NOT NULL,
    command TEXT NOT NULL,
    preview_url TEXT,
    pid INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_running_actions_project
    ON running_actions(project);

CREATE INDEX IF NOT EXISTS idx_running_actions_pid_started
    ON running_actions(pid, started_at);

CREATE TABLE IF NOT EXISTS copy_setup_runs (
    copy_path TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'idle',
    step TEXT,
    line TEXT NOT NULL DEFAULT '',
    missing_json TEXT NOT NULL DEFAULT '[]',
    settled_tip TEXT,
    terminal_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_copy_setup_runs_session
    ON copy_setup_runs(session_id);
"""


def _keep_new_fields(table: str, key: str, column: str, old_fields: str) -> str:
    """The previous helper updates a whole JSON object and omits defaults. We replace the row
    instead, so only older writes need this trigger. Keep what that version could never edit."""
    known = ", ".join(f"'{field}'" for field in old_fields.split())
    missing = f"key NOT IN ({known}) AND (NEW.{column} -> key) IS NULL"
    return f"""
    CREATE TRIGGER IF NOT EXISTS keep_{table}_fields AFTER UPDATE OF {column} ON {table}
    WHEN json_valid(OLD.{column}) AND json_valid(NEW.{column})
         AND EXISTS (SELECT 1 FROM json_each(OLD.{column}) WHERE {missing})
    BEGIN
        UPDATE {table} SET {column} = (
            SELECT json_group_object(key, json(raw)) FROM (
                SELECT key, NEW.{column} -> key AS raw FROM json_each(NEW.{column})
                UNION ALL
                SELECT key, OLD.{column} -> key AS raw FROM json_each(OLD.{column}) WHERE {missing}
            )
        ) WHERE {key} = NEW.{key};
    END;
    """


# Fields written by Project and WorkRecord in the installed release (fcc08ae).
SCHEMA_SQL += _keep_new_fields("projects", "path", "project_json", "always_allowed lands_by checks checks_by_itself")
SCHEMA_SQL += _keep_new_fields(
    "session_work", "session_id", "record_json",
    "folder is_copy root project target start touched run_files seen facts limit not_landed landing_pending "
    "others request can_go_back proven in_trash sorted_out by_hand",
)


_SESSION_MIGRATIONS: list[tuple[str, str]] = [
    ("title_key", "TEXT"),
    ("fast", "INTEGER NOT NULL DEFAULT 0"),
    ("agent_mode", "TEXT NOT NULL DEFAULT 'agent'"),
    ("bypass", "INTEGER NOT NULL DEFAULT 0"),
    ("sandbox_policy", "TEXT NOT NULL DEFAULT 'workspace'"),
    ("context_length", "INTEGER NOT NULL DEFAULT 32768"),
    ("plan_steps_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("current_focus", "TEXT"),
    ("run_outcome", "TEXT"),
    ("run_detail", "TEXT"),
    ("run_detail_json", "TEXT"),
    ("run_started_at", "TEXT"),
    ("run_ended_at", "TEXT"),
    ("agent_id", "TEXT NOT NULL DEFAULT 'local'"),
    # What each other agent calls this conversation, and the last message it knows of.
    ("agent_refs_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("history_revision", "INTEGER NOT NULL DEFAULT 0"),
    ("quote_ids_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("copy_of", "TEXT"),
    ("pinned", "INTEGER NOT NULL DEFAULT 0"),
    ("later_until", "TEXT"),
    ("archived_at", "TEXT"),
    ("deleted_at", "TEXT"),
    ("imported_from", "TEXT"),
    ("imported_summary", "TEXT"),
    ("imported_source_path", "TEXT"),
    ("helper_of", "TEXT"),
]

_ORG_FIELDS = {"pinned", "later_until", "archived_at"}
_NULLABLE_FIELDS = {"later_until", "archived_at"}

# Stands in `run_outcome` while a run is under way. No client ever sees it.
RUNNING = "running"

# A session with what the lists show about it, all in one question to the database.
_SESSIONS = """
SELECT sessions.*,
    (SELECT first_kept FROM session_context WHERE session_id = sessions.id) AS context_cut,
    (SELECT COUNT(*) FROM messages WHERE session_id = sessions.id) AS message_count,
    EXISTS (
        SELECT 1 FROM approvals WHERE session_id = sessions.id AND status = 'pending'
    ) AS has_approval,
    EXISTS (
        SELECT 1 FROM questions WHERE session_id = sessions.id AND status = 'pending'
    ) AS has_question,
    (
        SELECT model_label FROM imported_phone_sessions
        WHERE imported_phone_sessions.session_id = sessions.id
          AND imported_phone_sessions.deleted_at IS NULL
        LIMIT 1
    ) AS origin_label,
    EXISTS (
        SELECT 1 FROM own_folders WHERE path = sessions.workspace_path AND NOT is_home
    ) AS without_project
FROM sessions
"""

_MESSAGE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("thinking_seconds", "REAL"),
    ("agent_mode", "TEXT"),
    ("asked_json", "TEXT"),
    ("instructions_json", "TEXT"),
    ("catalog_json", "TEXT"),
    ("by_hand_json", "TEXT"),
    ("pins_json", "TEXT"),
    ("attachments_json", "TEXT"),
    ("worker_json", "TEXT"),
    ("audio_clips_json", "TEXT NOT NULL DEFAULT '[]'"),
)

_APPROVAL_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("sandboxed", "INTEGER"),
    ("serious", "INTEGER NOT NULL DEFAULT 0"),
    ("hook_name", "TEXT"),
    ("hook_summary", "TEXT"),
    ("hook_sha256", "TEXT"),
)

_COPY_SETUP_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("settled_tip", "TEXT"),
)

_UNSET: Any = object()

_MAX_SECRET_FOLDERS = 40
_MAX_SECRET_FILES = 60

_URL_USERINFO_PASSWORD = re.compile(r"(://[^/\s:@]*:)([^/\s?#,;\"'`<>]+)(@)", re.ASCII)
_SECRET_QUERY_NAMES = (
    r"(?:password|passwd|pwd|passphrase|secret|token|key|api_?key|access_?token"
    r"|auth(?:orization)?|sig(?:nature)?|jwt|credential|oauth_verifier)"
)
_SECRET_QUERY_PARAM = re.compile(
    rf"([?&;](?:[\w.-]*[_-])?{_SECRET_QUERY_NAMES}=)([^&#;\s\"'`<>()]+)",
    re.IGNORECASE | re.ASCII,
)
_SECRET_QUERY_PARAM_URL = re.compile(
    rf"([?&;](?:[\w.-]*[_-])?{_SECRET_QUERY_NAMES}=)([^&#;\s\"'`<>]+)",
    re.IGNORECASE | re.ASCII,
)
_REDACTED_USERINFO = re.compile(r"(://[^/\s:@]*):\.\.\.@")


def _scrub_url_secrets(text: str, *, is_url: bool = False) -> str:
    text = _URL_USERINFO_PASSWORD.sub(r"\1...\3", text)
    pattern = _SECRET_QUERY_PARAM_URL if is_url else _SECRET_QUERY_PARAM
    return pattern.sub(r"\1...", text)


def _without_secrets_keeping_redacted_userinfo(text: str) -> str:
    if ":...@" not in text:
        return without_secrets(text)
    marker = "\x00"
    while marker in text:
        marker += "\x00"
    # Shield the already-redacted placeholder so without_secrets does not swallow the whole URL.
    protected = _REDACTED_USERINFO.sub(lambda m: f"{m.group(1)}{marker}@", text)
    return without_secrets(protected).replace(marker, ":...")


def _learn_folder_secrets(
    values: Values, direct_dirs: Sequence[str], paths: Sequence[str]
) -> None:
    candidates: list[str] = list(paths)
    for folder in direct_dirs:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if looks_secret(entry.name):
                        candidates.append(entry.path)
        except OSError:
            continue
    seen: set[str] = set()
    for path in candidates:
        if len(seen) >= _MAX_SECRET_FILES:
            break
        try:
            real = os.path.realpath(path)
            if real in seen:
                continue
            if platform.IS_WINDOWS and platform.is_reparse_point(real):
                continue
            fd = os.open(real, os.O_RDONLY | platform.O_NONBLOCK | platform.O_NOFOLLOW | platform.O_BINARY)
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size > LARGEST
                or is_elsewhere(st)
                or is_config_file(fd)
            ):
                continue
            seen.add(real)
            pieces: list[bytes] = []
            left = LARGEST + 1
            while left > 0 and (chunk := os.read(fd, min(left, 65536))):
                pieces.append(chunk)
                left -= len(chunk)
            data = b"".join(pieces)
            if len(data) > LARGEST:
                continue
            values.learn(real, texts.read(data)[0])
        except (OSError, texts.NotText):
            continue
        finally:
            os.close(fd)


def _instructions(stored: str | None) -> Instructions | None:
    return Instructions.model_validate_json(stored) if stored else None


def _folders_from_work_json(record_json: str | None) -> tuple[str, ...]:
    if not record_json:
        return ()
    try:
        record = json.loads(record_json)
    except ValueError:
        return ()
    if not isinstance(record, dict):
        return ()
    found: list[str] = []
    for key in ("project", "folder"):
        value = record.get(key)
        if isinstance(value, str) and value and value not in found:
            found.append(value)
    return tuple(found)


def _meta_parts_from_work_json(
    workspace_path: str, copy_of: str | None, record_json: str | None
) -> list[str]:
    record: dict[str, Any] = {}
    if record_json:
        try:
            loaded = json.loads(record_json)
            if isinstance(loaded, dict):
                record = loaded
        except ValueError:
            record = {}
    parts: list[str] = []
    seen: set[str] = set()

    def add(value: str | None) -> None:
        if value and value not in seen:
            seen.add(value)
            parts.append(value)

    project = record.get("project") if isinstance(record.get("project"), str) else None
    project_name = Path(project or copy_of or workspace_path).name
    add(project_name)
    facts = record.get("facts") if isinstance(record.get("facts"), dict) else {}
    branch = facts.get("branch") if isinstance(facts.get("branch"), str) else None
    target = facts.get("target") if isinstance(facts.get("target"), str) else None
    if not target and isinstance(record.get("target"), str):
        target = record.get("target")
    add(branch)
    add(target)
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    number = request.get("number")
    if isinstance(number, int) and not isinstance(number, bool):
        add(f"#{number}")
    for key, source in (("touched", record), ("paths", facts)):
        raw_paths = source.get(key)
        if not isinstance(raw_paths, list):
            continue
        for path in raw_paths:
            if isinstance(path, str) and path and not looks_secret(path):
                add(path)
    return parts


async def _delete_search_row(
    conn: aiosqlite.Connection, session_id: str, kind: str, source_id: str
) -> None:
    async with conn.execute(
        "SELECT fts_rowid FROM search_index_map WHERE session_id = ? AND kind = ? AND source_id = ?",
        (session_id, kind, source_id),
    ) as cur:
        row = await cur.fetchone()
    if row is None:
        return
    await conn.execute("DELETE FROM search_index WHERE rowid = ?", (int(row[0]),))
    await conn.execute(
        "DELETE FROM search_index_map WHERE session_id = ? AND kind = ? AND source_id = ?",
        (session_id, kind, source_id),
    )


async def _delete_session_search_rows(
    conn: aiosqlite.Connection, session_id: str
) -> None:
    async with conn.execute(
        "SELECT fts_rowid FROM search_index_map WHERE session_id = ?",
        (session_id,),
    ) as cur:
        rowids = [int(row[0]) for row in await cur.fetchall()]
    for rowid in rowids:
        await conn.execute("DELETE FROM search_index WHERE rowid = ?", (rowid,))
    await conn.execute("DELETE FROM search_index_map WHERE session_id = ?", (session_id,))
    await conn.execute("DELETE FROM search_backfilled WHERE session_id = ?", (session_id,))


async def _upsert_search_row(
    conn: aiosqlite.Connection,
    session_id: str,
    kind: str,
    source_id: str,
    title: str,
    meta: str,
    body: str,
) -> None:
    await _delete_search_row(conn, session_id, kind, source_id)
    cur = await conn.execute(
        "INSERT INTO search_index (session_id, kind, source_id, title, meta, body) VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, kind, source_id, title, meta, body),
    )
    fts_rowid = int(cur.lastrowid)
    await conn.execute(
        "INSERT OR REPLACE INTO search_index_map (session_id, kind, source_id, fts_rowid) VALUES (?, ?, ?, ?)",
        (session_id, kind, source_id, fts_rowid),
    )


def _index_sessions_sync(
    db_path: Path,
    session_ids: list[str],
    scrub: Callable[[str, str], str],
    *,
    only_unindexed: bool,
) -> int:
    if not session_ids:
        return 0
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("BEGIN IMMEDIATE")
        indexed = 0
        try:
            for session_id in session_ids:
                row = conn.execute(
                    "SELECT title, workspace_path, copy_of, deleted_at FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if row is None or row[3] is not None:
                    continue
                if only_unindexed:
                    exists = conn.execute(
                        "SELECT 1 FROM search_backfilled WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()
                    if exists is not None:
                        continue
                old_rowids = conn.execute(
                    "SELECT fts_rowid FROM search_index_map WHERE session_id = ?",
                    (session_id,),
                ).fetchall()
                for (old_rowid,) in old_rowids:
                    conn.execute("DELETE FROM search_index WHERE rowid = ?", (int(old_rowid),))
                conn.execute("DELETE FROM search_index_map WHERE session_id = ?", (session_id,))

                work_row = conn.execute(
                    "SELECT record_json FROM session_work WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                record_json = str(work_row[0]) if work_row is not None else None
                title = scrub(session_id, str(row[0] or ""))
                meta_parts = _meta_parts_from_work_json(str(row[1] or ""), row[2], record_json)
                meta = "\n".join(scrub(session_id, part) for part in meta_parts if part)
                cur = conn.execute(
                    "INSERT INTO search_index (session_id, kind, source_id, title, meta, body) VALUES (?, 'session', ?, ?, ?, '')",
                    (session_id, session_id, title, meta),
                )
                conn.execute(
                    "INSERT INTO search_index_map (session_id, kind, source_id, fts_rowid) VALUES (?, 'session', ?, ?)",
                    (session_id, session_id, int(cur.lastrowid)),
                )
                messages = conn.execute(
                    "SELECT id, content FROM messages WHERE session_id = ? AND role IN ('user', 'assistant')",
                    (session_id,),
                ).fetchall()
                for msg_id, content in messages:
                    body = scrub(session_id, str(content or ""))
                    if not body.strip():
                        continue
                    msg_cur = conn.execute(
                        "INSERT INTO search_index (session_id, kind, source_id, title, meta, body) VALUES (?, 'message', ?, '', '', ?)",
                        (session_id, str(msg_id), body),
                    )
                    conn.execute(
                        "INSERT INTO search_index_map (session_id, kind, source_id, fts_rowid) VALUES (?, 'message', ?, ?)",
                        (session_id, str(msg_id), int(msg_cur.lastrowid)),
                    )
                conn.execute(
                    "INSERT OR IGNORE INTO search_backfilled (session_id) VALUES (?)",
                    (session_id,),
                )
                indexed += 1
            conn.execute("COMMIT")
            return indexed
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def _catalog(stored: str | None) -> CatalogSnapshot | None:
    return CatalogSnapshot.model_validate_json(stored) if stored else None


_ATTACHMENT_SCHEMA_KEYS = frozenset({"kind", "title", "source", "text", "size", "id"})


def _scrub_attachment_node(value: Any, scrub: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, list):
        return [_scrub_attachment_node(item, scrub) for item in value]
    if isinstance(value, dict):
        return {
            (
                scrub(key)
                if isinstance(key, str) and key not in _ATTACHMENT_SCHEMA_KEYS
                else key
            ): _scrub_attachment_node(item, scrub)
            for key, item in value.items()
        }
    return value


def _scrub_attachment_entry(item: MessageAttachment, scrub: Callable[[str], str]) -> dict[str, Any]:
    # Preserve literal `kind` on valid entries and clamp only after scrubbing full strings.
    return {
        "kind": item.kind,
        "title": scrub(item.title)[:MAX_ATTACHMENT_TITLE_CHARS] if item.title else "",
        "source": scrub(item.source)[:item.longest_source] if item.source else "",
        "text": clamp_utf8_bytes(scrub(item.text), MAX_ATTACHMENT_TEXT_BYTES) if item.text else "",
        **({"size": item.size, "id": item.id} if item.kind == "file" else {}),
    }


def _encode_attachments(
    attachments: list[MessageAttachment],
    *,
    scrub: Callable[[str], str],
) -> str | None:
    if not attachments:
        return None
    cleaned = [
        _scrub_attachment_entry(item, scrub)
        for item in within_limits(attachments)
    ]
    return json.dumps(cleaned)


def _decode_attachments(raw: str | None) -> list[MessageAttachment]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[MessageAttachment] = []
    for entry in parsed:
        try:
            item = (
                entry
                if isinstance(entry, MessageAttachment)
                else MessageAttachment.model_validate(entry)
            )
        except ValidationError:
            continue
        out.append(
            item.model_copy(
                update={
                    "title": item.title[:MAX_ATTACHMENT_TITLE_CHARS],
                    "source": item.source[:item.longest_source],
                    "text": clamp_utf8_bytes(item.text, MAX_ATTACHMENT_TEXT_BYTES),
                }
            )
        )
    return within_limits(out)


def _merge_attachments_json(
    existing_raw: str | None,
    attachments: list[MessageAttachment],
    *,
    scrub: Callable[[str], str],
) -> str | None:
    new_dicts = [
        _scrub_attachment_entry(item, scrub)
        for item in within_limits(attachments)
    ]
    if not existing_raw:
        return json.dumps(new_dicts) if new_dicts else None
    try:
        parsed = json.loads(existing_raw)
    except ValueError:
        return json.dumps(new_dicts) if new_dicts else None
    if not isinstance(parsed, list):
        return json.dumps(new_dicts) if new_dicts else None
    merged: list[Any] = []
    next_idx = 0
    for entry in parsed:
        try:
            entry if isinstance(entry, MessageAttachment) else MessageAttachment.model_validate(entry)
        except ValidationError:
            merged.append(_scrub_attachment_node(entry, scrub))
            continue
        if next_idx < len(new_dicts):
            merged.append(new_dicts[next_idx])
            next_idx += 1
    merged.extend(new_dicts[next_idx:])
    return json.dumps(merged) if merged else None


def _encode_audio_clips(
    clips: list[AudioClip],
    *,
    scrub: Callable[[str], str],
) -> str:
    if not clips:
        return "[]"
    return json.dumps([clip.model_dump() for clip in clips])


def _decode_audio_clips(raw: str | None) -> list[AudioClip]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[AudioClip] = []
    for entry in parsed:
        try:
            clip = entry if isinstance(entry, AudioClip) else AudioClip.model_validate(entry)
        except ValidationError:
            continue
        out.append(clip)
    return out


def _row_to_line_comment(row: aiosqlite.Row) -> LineComment:
    raw_line = row["line"]
    return LineComment(
        id=str(row["id"]),
        path=str(row["path"]),
        line=int(raw_line) if raw_line is not None else None,
        side=row["side"],
        excerpt=str(row["excerpt"]),
        body=str(row["body"]),
        created_at=str(row["created_at"]),
    )


@dataclass
class AgentAccount:
    id: str
    kind: str
    label: str
    env_dir: str
    created_at: str


@dataclass
class AgentAcp:
    id: str
    name: str
    command: str
    args: list[str]
    created_at: str


@dataclass
class AgentEndpoint:
    id: str
    name: str
    protocol: str
    base_url: str
    default_model: str
    extra_models: list[str]
    keychain_ref: str
    created_at: str


@dataclass
class TerminalRecord:
    id: str
    session_id: str
    cwd: str
    title: str
    cols: int
    rows: int
    status: str
    exit_code: int | None
    log_path: str
    created_at: str
    updated_at: str


@dataclass
class RunningActionRecord:
    id: str
    project: str
    session_id: str | None
    folder: str
    action_id: str
    name: str
    command: str
    preview_url: str | None
    pid: int
    started_at: str
    created_at: str


@dataclass
class CopySetupRunRecord:
    copy_path: str
    session_id: str
    state: str
    step: str | None
    line: str
    missing: list[str]
    settled_tip: str | None
    terminal_id: str | None
    updated_at: str


def _decode_str_list(raw: str | None) -> list[str]:
    parsed = json.loads(raw or "[]")
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _row_to_agent_account(row: aiosqlite.Row) -> AgentAccount:
    return AgentAccount(
        id=str(row["id"]),
        kind=str(row["kind"]),
        label=str(row["label"]),
        env_dir=str(row["env_dir"]),
        created_at=str(row["created_at"]),
    )


def _row_to_agent_acp(row: aiosqlite.Row) -> AgentAcp:
    return AgentAcp(
        id=str(row["id"]),
        name=str(row["name"]),
        command=str(row["command"]),
        args=_decode_str_list(row["args_json"]),
        created_at=str(row["created_at"]),
    )


def _row_to_agent_endpoint(row: aiosqlite.Row) -> AgentEndpoint:
    return AgentEndpoint(
        id=str(row["id"]),
        name=str(row["name"]),
        protocol=str(row["protocol"]),
        base_url=str(row["base_url"]),
        default_model=str(row["default_model"]),
        extra_models=_decode_str_list(row["extra_models_json"]),
        keychain_ref=str(row["keychain_ref"]),
        created_at=str(row["created_at"]),
    )


def _row_to_terminal(row: aiosqlite.Row) -> TerminalRecord:
    raw_exit = row["exit_code"]
    return TerminalRecord(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        cwd=str(row["cwd"]),
        title=str(row["title"]),
        cols=int(row["cols"]),
        rows=int(row["rows"]),
        status=str(row["status"]),
        exit_code=int(raw_exit) if raw_exit is not None else None,
        log_path=str(row["log_path"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_running_action(row: aiosqlite.Row) -> RunningActionRecord:
    return RunningActionRecord(
        id=str(row["id"]),
        project=str(row["project"]),
        session_id=str(row["session_id"]) if row["session_id"] is not None else None,
        folder=str(row["folder"]),
        action_id=str(row["action_id"]),
        name=str(row["name"]),
        command=str(row["command"]),
        preview_url=str(row["preview_url"]) if row["preview_url"] is not None else None,
        pid=int(row["pid"]),
        started_at=str(row["started_at"]),
        created_at=str(row["created_at"]),
    )


def _row_to_copy_setup_run(row: aiosqlite.Row) -> CopySetupRunRecord:
    return CopySetupRunRecord(
        copy_path=str(row["copy_path"]),
        session_id=str(row["session_id"]),
        state=str(row["state"]),
        step=str(row["step"]) if row["step"] is not None else None,
        line=str(row["line"]),
        missing=_decode_str_list(row["missing_json"]),
        settled_tip=str(row["settled_tip"]) if row["settled_tip"] is not None else None,
        terminal_id=str(row["terminal_id"]) if row["terminal_id"] is not None else None,
        updated_at=str(row["updated_at"]),
    )


@dataclass
class KeptKey:
    """One file whose keys changed during a run, or an open run still under way. Names only, never values."""

    id: str
    session_id: str
    run_id: str
    kept_id: str
    file: str
    names: list[str]
    who: str | None
    at: str
    is_gone: bool = False
    is_open: bool = False
    ignored: dict[str, list[str]] = field(default_factory=dict)
    roots: list[str] = field(default_factory=list)


def _row_to_kept_key(row: aiosqlite.Row) -> KeptKey:
    is_open = bool(row["is_open"])
    raw = json.loads(row["names_json"] or ("{}" if is_open else "[]"))
    names = [str(name) for name in raw] if not is_open and isinstance(raw, list) else []
    ignored = (
        {str(path): [str(name) for name in items] for path, items in raw.items() if isinstance(items, list)}
        if is_open and isinstance(raw, dict)
        else {}
    )
    roots: list[str] = []
    file_col = str(row["file"])
    if is_open and file_col:
        try:
            parsed_roots = json.loads(file_col)
            if isinstance(parsed_roots, list):
                roots = [str(item) for item in parsed_roots]
        except ValueError:
            pass
    return KeptKey(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        run_id=str(row["run_id"]),
        kept_id=str(row["kept_id"]),
        file="" if is_open else file_col,
        names=names,
        who=row["who"],
        at=str(row["at"]),
        is_gone=bool(row["is_gone"]),
        is_open=is_open,
        ignored=ignored,
        roots=roots,
    )


@dataclass(frozen=True)
class _PendingMessage:
    message: ChatMessage
    insert: bool = False
    attach_comments: bool = False
    scrub: Callable[[str], str] | None = None


# How long the text a file had before it was emptied stays beside the database.
KEPT_BEFORE_DAYS = 30


def drop_kept_before(data_folder: Path, session_id: str) -> None:
    """Takes away the copies of emptied files that belong to one session."""
    if Path(session_id).name == session_id and session_id not in ("", ".."):
        shutil.rmtree(data_folder / "kept_before" / session_id, ignore_errors=True)


def drop_old_kept_before(data_folder: Path, now: float | None = None) -> None:
    """Takes away the copies older than `KEPT_BEFORE_DAYS`, and the folders left empty."""
    oldest = (time.time() if now is None else now) - KEPT_BEFORE_DAYS * 24 * 3600
    for folder in (data_folder / "kept_before").glob("*"):
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            for copy in folder.iterdir():
                if copy.lstat().st_mtime < oldest:
                    copy.unlink()
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            continue  # Looked at again at the next start.


def _given_part(session_id: str) -> str:
    """The part of a path that names the folder of a session, as it stands in the JSON of a message."""
    return json.dumps(os.path.join(os.sep, "given", session_id, ""))[1:-1]


class Database:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_db_path()
        self.on_change: Callable[[], None] | None = None
        self.write_revision = 0
        self._write_lock_loop: asyncio.AbstractEventLoop | None = None
        self._write_lock = asyncio.Lock()
        self._flush_lock_loop: asyncio.AbstractEventLoop | None = None
        self._flush_lock = asyncio.Lock()
        self.disk_paused: set[str] = set()
        self.disk_warning = False
        self._unsaved: dict[str, _PendingMessage] = {}
        # Takes the values of `.env` out of what is kept for a session, when there is somebody who knows them.
        self.without_values: Callable[..., Any] = lambda session_id, thing, key="": thing
        # Takes secrets out of strings indexed for full-text search (including user messages).
        self.scrub_search: Callable[[str, str], str] = (
            lambda session_id, text: without_secrets(str(self.without_values(session_id, text)))
            if text
            else text
        )
        # Loads and refreshes project `.env` values before synchronous scrubbing inside a write.
        self.prepare_search: Callable[..., Awaitable[None]] | None = None

    def _connect(self, *, isolation_level: str | None = "") -> aiosqlite.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return aiosqlite.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=isolation_level,
        )

    async def _configure_conn(
        self,
        conn: aiosqlite.Connection,
        synchronous: str | None = None,
    ) -> None:
        level = synchronous.upper() if synchronous is not None else None
        if level is not None and level not in _SYNCHRONOUS_MODES:
            raise ValueError(f"Unsupported SQLite synchronous mode: {synchronous!r}")
        # The last connection that closes holds the whole file for a moment. On a busy Mac that took longer than
        # the timeout, and a night task ended with it. The read at the end opens the file, so later ones can't meet it.
        script = f"""
            PRAGMA busy_timeout = {BUSY_TIMEOUT_MS};
            PRAGMA journal_size_limit = 4194304;
            PRAGMA foreign_keys = ON;
            {f"PRAGMA synchronous = {level};" if level else ""}
            SELECT 1 FROM sqlite_schema LIMIT 1;
        """
        for tries_left in (2, 1, 0):
            try:
                await conn.executescript(script)
                return
            except sqlite3.OperationalError as exc:
                if not tries_left or "locked" not in str(exc).lower():
                    raise
                await asyncio.sleep(0.05)

    def _current_write_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._write_lock_loop is not loop:
            self._write_lock = asyncio.Lock()
            self._write_lock_loop = loop
        return self._write_lock

    async def _run_write(self, fn: Callable[[], Awaitable[T]]) -> T:
        async with self._current_write_lock():
            for attempt in range(MAX_WRITE_RETRIES):
                try:
                    return await fn()
                except sqlite3.OperationalError as exc:
                    msg = str(exc).lower()
                    if ("locked" in msg or "busy" in msg) and attempt < MAX_WRITE_RETRIES - 1:
                        await asyncio.sleep(0.02 * (attempt + 1))
                        continue
                    raise
                finally:
                    # A cancelled caller may already have committed.
                    self.write_revision += 1
                    if self.on_change is not None:
                        self.on_change()
            raise RuntimeError("Exceeded SQLite write retry budget")

    async def init(self) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await conn.executescript(SCHEMA_SQL)
                await self._configure_conn(conn)

                # Safely add new columns if upgrading an existing database.
                for table, column, kind in (
                    ("project_icons", "source", "TEXT NOT NULL DEFAULT 'legacy'"),
                    ("project_icons", "original", "TEXT"),
                    ("device_push", "locale", "TEXT NOT NULL DEFAULT 'en'"),
                    ("questions", "purpose", "TEXT"),
                    ("rule_runs", "summary_json", "TEXT"),
                    ("rule_step_runs", "error_json", "TEXT"),
                    ("rule_journal_events", "labels_json", "TEXT"),
                ):
                    async with conn.execute(f"PRAGMA table_info({table})") as cur:
                        columns = {row[1] for row in await cur.fetchall()}
                    if column not in columns:
                        await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

                async with conn.execute("PRAGMA table_info(sessions)") as cur:
                    cols = {row[1] for row in await cur.fetchall()}
                for col_name, col_def in _SESSION_MIGRATIONS:
                    if col_name not in cols:
                        await conn.execute(
                            f"ALTER TABLE sessions ADD COLUMN {col_name} {col_def}"
                        )

                # Scanning backwards also gives the newest row first for equal timestamps.
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_recent ON sessions(updated_at) "
                    "WHERE deleted_at IS NULL AND archived_at IS NULL"
                )
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_archive ON sessions(archived_at, updated_at) "
                    "WHERE deleted_at IS NULL AND archived_at IS NOT NULL"
                )
                async with conn.execute("PRAGMA table_info(messages)") as cur:
                    msg_cols = {row[1] for row in await cur.fetchall()}
                for col_name, col_def in _MESSAGE_MIGRATIONS:
                    if col_name not in msg_cols:
                        await conn.execute(
                            f"ALTER TABLE messages ADD COLUMN {col_name} {col_def}"
                        )

                async with conn.execute("PRAGMA table_info(approvals)") as cur:
                    approval_cols = {row[1] for row in await cur.fetchall()}
                for col_name, col_def in _APPROVAL_MIGRATIONS:
                    if col_name not in approval_cols:
                        await conn.execute(
                            f"ALTER TABLE approvals ADD COLUMN {col_name} {col_def}"
                        )

                async with conn.execute("PRAGMA table_info(copy_setup_runs)") as cur:
                    setup_cols = {row[1] for row in await cur.fetchall()}
                for col_name, col_def in _COPY_SETUP_MIGRATIONS:
                    if col_name not in setup_cols:
                        await conn.execute(
                            f"ALTER TABLE copy_setup_runs ADD COLUMN {col_name} {col_def}"
                        )

                async with conn.execute("PRAGMA index_list(messages)") as cur:
                    unique = any(row[1] == "uq_messages_session_seq" and row[2] for row in await cur.fetchall())
                if not unique:
                    # Repair any existing duplicate (session_id, seq) ties in stable rowid order
                    # before enforcing UNIQUE(session_id, seq).
                    async with conn.execute(
                        """
                        SELECT DISTINCT session_id FROM messages
                        GROUP BY session_id, seq
                        HAVING COUNT(*) > 1
                        """
                    ) as cur:
                        dup_sessions = [row[0] for row in await cur.fetchall()]

                    for sid in dup_sessions:
                        async with conn.execute(
                            """
                            SELECT id FROM messages
                            WHERE session_id = ?
                            ORDER BY seq ASC, rowid ASC
                            """,
                            (sid,),
                        ) as cur:
                            msg_ids = [row[0] for row in await cur.fetchall()]
                        # Shift to negative temporary values first to avoid transient collisions.
                        for idx, mid in enumerate(msg_ids, start=1):
                            await conn.execute(
                                "UPDATE messages SET seq = ? WHERE id = ?",
                                (-idx, mid),
                            )
                        for idx, mid in enumerate(msg_ids, start=1):
                            await conn.execute(
                                "UPDATE messages SET seq = ? WHERE id = ?",
                                (idx, mid),
                            )

                    await conn.execute(
                        """
                        CREATE UNIQUE INDEX IF NOT EXISTS uq_messages_session_seq
                            ON messages(session_id, seq)
                        """
                    )
                await conn.execute("DROP INDEX IF EXISTS idx_messages_session_seq")
                await conn.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_imported_from
                        ON sessions(imported_from)
                        WHERE imported_from IS NOT NULL AND deleted_at IS NULL
                    """
                )
                await conn.commit()

        await self._run_write(_op)

    @staticmethod
    async def _find_session(
        conn: aiosqlite.Connection,
        session_id: str,
        *,
        include_deleted: bool = False,
    ) -> SessionSummary | None:
        where = "WHERE id = ?" if include_deleted else "WHERE id = ? AND deleted_at IS NULL"
        async with conn.execute(f"{_SESSIONS} {where}", (session_id,)) as cur:
            row = await cur.fetchone()
        return Database._row_to_session_summary(row) if row is not None else None

    @staticmethod
    def _row_to_session_summary(row: aiosqlite.Row) -> SessionSummary:
        raw_plan = json.loads(row["plan_steps_json"] or "[]")
        plan_steps = [PlanStep.model_validate(step) for step in raw_plan]

        return SessionSummary(
            id=row["id"],
            title=row["title"],
            title_key=row["title_key"],
            workspace_path=row["workspace_path"],
            agent_id=row["agent_id"] or "local",
            origin_label=row["origin_label"],
            copy_of=row["copy_of"],
            model_id=row["model_id"],
            reasoning_effort=row["reasoning_effort"],
            fast=bool(row["fast"]),
            agent_mode=row["agent_mode"] or "agent",
            bypass=row["agent_mode"] == "auto" and bool(row["bypass"]),
            sandbox_policy=row["sandbox_policy"] or "workspace",
            context_length=int(row["context_length"]),
            auto_approve=bool(row["auto_approve"]),
            plan_steps=plan_steps,
            current_focus=row["current_focus"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            message_count=row["message_count"],
            context_cut=row["context_cut"],
            has_pending_approval=bool(row["has_approval"]),
            has_pending_question=bool(row["has_question"]),
            last_run=Database._row_to_last_run(row),
            pinned=bool(row["pinned"]),
            later_until=row["later_until"],
            archived_at=row["archived_at"],
            without_project=bool(row["without_project"]),
            helper_of=row["helper_of"],
        )

    @staticmethod
    def _row_to_last_run(row: aiosqlite.Row) -> LastRun | None:
        outcome = row["run_outcome"]
        if not outcome or outcome == RUNNING:
            return None
        data = None
        if row["run_detail_json"]:
            try:
                data = json.loads(row["run_detail_json"])
            except ValueError:
                pass
        return LastRun(
            outcome=outcome,
            detail=row["run_detail"],
            detail_copy=data if isinstance(data, dict) else None,
            started_at=row["run_started_at"],
            ended_at=row["run_ended_at"],
        )

    async def begin_run(self, session_id: str, started_at: str) -> bool:
        """Notes that it works, so that a helper that ends in the middle of it leaves a trace."""

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE sessions SET run_outcome = ?, run_detail = NULL, run_detail_json = NULL,
                        run_started_at = ?, run_ended_at = NULL
                    WHERE id = ? AND deleted_at IS NULL
                    """,
                    (RUNNING, started_at, session_id),
                )
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    async def end_run(
        self, session_id: str, outcome: RunOutcome, detail: str | None = None
    ) -> LastRun | None:
        """Notes how a run ended. Returns `None` when no run was under way, so the reason that
        came first stays."""
        original = detail
        detail = self.without_values(session_id, detail)
        saved = i18n.recipe(original, detail)
        if saved and detail:
            with i18n.locale("en"):
                detail = self.without_values(session_id, i18n.render(saved, detail))

        async def _op() -> LastRun | None:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE sessions SET run_outcome = ?, run_detail = ?, run_detail_json = ?, run_ended_at = ?
                    WHERE id = ? AND run_outcome = ?
                    """,
                    (outcome, detail, json.dumps(saved) if saved else None, utc_now(), session_id, RUNNING),
                )
                await conn.commit()
                if not cur.rowcount:
                    return None
                async with conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (session_id,)
                ) as found:
                    row = await found.fetchone()
                return self._row_to_last_run(row) if row is not None else None

        return await self._run_write(_op)

    async def close_open_runs(self) -> None:
        """At the start nothing works yet. Whatever still says so was interrupted."""

        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    UPDATE sessions SET run_outcome = 'interrupted', run_ended_at = updated_at
                    WHERE run_outcome = ?
                    """,
                    (RUNNING,),
                )
                await conn.commit()

        await self._run_write(_op)

    async def list_sessions(
        self,
        *,
        include_archived: bool = True,
        archived_only: bool = False,
        include_deleted: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[SessionSummary]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if archived_only:
            # One that helped another agent is opened from the step that asked for it.
            clauses.append("archived_at IS NOT NULL AND helper_of IS NULL")
        elif not include_archived:
            clauses.append("archived_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = (
            "ORDER BY archived_at DESC, updated_at DESC, rowid DESC"
            if archived_only
            else "ORDER BY updated_at DESC, rowid DESC"
        )
        tail = ""
        if limit is not None:
            tail = "LIMIT ? OFFSET ?"
            params.extend((int(limit), max(0, int(offset))))
        elif offset:
            tail = "LIMIT -1 OFFSET ?"
            params.append(max(0, int(offset)))
        sql = f"{_SESSIONS} {where} {order} {tail}"
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(sql, params) as cur:
                rows = await cur.fetchall()
            return [self._row_to_session_summary(row) for row in rows]

    async def list_deleted_sessions(self) -> list[SessionSummary]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                f"{_SESSIONS} WHERE deleted_at IS NOT NULL ORDER BY updated_at DESC, rowid DESC"
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_session_summary(row) for row in rows]

    async def count_archived_sessions(self) -> int:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT COUNT(*) FROM sessions WHERE deleted_at IS NULL AND archived_at IS NOT NULL AND helper_of IS NULL"
            ) as cur:
                row = await cur.fetchone()
                return int(row[0]) if row else 0

    async def sessions_waiting_later(self) -> list[tuple[str, str]]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT id, later_until FROM sessions
                WHERE deleted_at IS NULL AND later_until IS NOT NULL AND later_until != 'needs_you'
                """
            ) as cur:
                return [(str(row[0]), str(row[1])) for row in await cur.fetchall()]

    async def create_session(
        self,
        *,
        title: str,
        title_key: str | None = None,
        workspace_path: str,
        model_id: str,
        reasoning_effort: ReasoningEffort = "medium",
        fast: bool = False,
        agent_mode: AgentMode = "agent",
        bypass: bool = False,
        sandbox_policy: SandboxPolicy = "workspace",
        context_length: int = 0,
        auto_approve: bool = False,
        session_id: str | None = None,
        agent_id: str = "local",
        copy_of: str | None = None,
        imported_from: str | None = None,
        imported_summary: str | None = None,
        imported_source_path: str | None = None,
        agent_refs: dict[str, dict[str, str | None]] | None = None,
        helper_of: str | None = None,
    ) -> SessionSummary:
        sid = session_id or str(uuid.uuid4())
        now = utc_now()
        if self.prepare_search is not None:
            folders = tuple(p for p in (workspace_path, copy_of) if p)
            await self.prepare_search(sid, folders, replace=True)
        cleaned_summary = (
            self.without_values(sid, imported_summary)
            if imported_summary is not None
            else None
        )
        refs_json = json.dumps(agent_refs) if agent_refs else "{}"

        async def _op() -> SessionSummary:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        INSERT INTO sessions (
                            id, title, title_key, workspace_path, agent_id, copy_of, model_id,
                            reasoning_effort, fast, agent_mode, bypass, sandbox_policy, context_length,
                            auto_approve, plan_steps_json, current_focus,
                            created_at, updated_at, agent_refs_json,
                            imported_from, imported_summary, imported_source_path, helper_of
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', NULL, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sid,
                            title,
                            title_key,
                            workspace_path,
                            agent_id,
                            copy_of,
                            model_id,
                            reasoning_effort,
                            int(fast),
                            agent_mode,
                            int(agent_mode == "auto" and bypass),
                            sandbox_policy,
                            int(context_length),
                            int(auto_approve),
                            now,
                            now,
                            refs_json,
                            imported_from,
                            cleaned_summary,
                            imported_source_path,
                            helper_of,
                        ),
                    )
                    await self._sync_session_search_row(conn, sid, record_json=None)
                    await conn.execute(
                        "INSERT OR IGNORE INTO search_backfilled (session_id) VALUES (?)",
                        (sid,),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise
                made = await self._find_session(conn, sid)
                assert made is not None
                return made

        return await self._run_write(_op)

    async def get_session_by_imported_from(
        self, imported_from: str
    ) -> SessionSummary | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                f"{_SESSIONS} WHERE imported_from = ? AND deleted_at IS NULL LIMIT 1",
                (imported_from,),
            ) as cur:
                row = await cur.fetchone()
        return self._row_to_session_summary(row) if row is not None else None

    async def get_imported_context(
        self, session_id: str
    ) -> tuple[str | None, str | None, str | None]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT imported_from, imported_summary, imported_source_path
                FROM sessions
                WHERE id = ? AND deleted_at IS NULL
                """,
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None, None, None
        return (
            str(row[0]) if row[0] is not None else None,
            str(row[1]) if row[1] is not None else None,
            str(row[2]) if row[2] is not None else None,
        )

    async def get_session(
        self, session_id: str, *, include_deleted: bool = False
    ) -> SessionSummary | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            return await self._find_session(conn, session_id, include_deleted=include_deleted)

    async def set_context_cut(self, session: SessionSummary, last_id: str, cut: str | None) -> bool:
        """Keep a pointer only. Recheck both the transcript and previous choice in the write transaction."""
        async def _op() -> bool:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                current = await self._find_session(conn, session.id)
                if (current is None or current.context_cut != session.context_cut or current.archived_at
                        or current.model_id != session.model_id or current.agent_id != session.agent_id
                        or current.message_count != session.message_count):
                    return False
                async with conn.execute(
                    "SELECT id FROM messages WHERE session_id = ? ORDER BY seq DESC LIMIT 1", (session.id,)
                ) as cursor:
                    tail = await cursor.fetchone()
                if not tail or tail[0] != last_id:
                    return False
                await conn.execute("DELETE FROM session_context WHERE session_id = ?", (session.id,))
                if cut is not None:
                    await conn.execute("INSERT INTO session_context(session_id, first_kept) VALUES (?, ?)",
                                       (session.id, cut))
                await conn.commit()
                return True

        return await self._run_write(_op)

    async def get_agent_ref(self, session_id: str, agent_id: str) -> tuple[str | None, str | None]:
        """What another agent calls this conversation, and the last message it knows of."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT agent_refs_json FROM sessions WHERE id = ?", (session_id,)
            ) as cur:
                row = await cur.fetchone()
        known = json.loads(row[0] or "{}").get(agent_id) if row else None
        return (known.get("ref"), known.get("seen")) if known else (None, None)

    async def set_agent_ref(
        self, session_id: str, agent_id: str, ref: str, seen: str | None
    ) -> None:
        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT agent_refs_json FROM sessions WHERE id = ?",
                        (session_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        return
                    try:
                        parsed = json.loads(row[0] or "{}")
                    except ValueError:
                        parsed = {}
                    # Read-modify-write in Python because SQLite rejects ':' and '-' in unquoted JSON paths.
                    refs = parsed if isinstance(parsed, dict) else {}
                    refs[agent_id] = {"ref": ref, "seen": seen}
                    await conn.execute(
                        "UPDATE sessions SET agent_refs_json = ? WHERE id = ?",
                        (json.dumps(refs), session_id),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def clear_agent_ref(self, session_id: str, agent_id: str | None = None) -> None:
        """Clears the stored conversation ref for one agent, or all agents when `agent_id` is None."""

        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    if agent_id is None:
                        await conn.execute(
                            "UPDATE sessions SET agent_refs_json = '{}' WHERE id = ?",
                            (session_id,),
                        )
                    else:
                        async with conn.execute(
                            "SELECT agent_refs_json FROM sessions WHERE id = ?",
                            (session_id,),
                        ) as cur:
                            row = await cur.fetchone()
                        if row is not None:
                            known = json.loads(row[0] or "{}")
                            if isinstance(known, dict) and agent_id in known:
                                known.pop(agent_id, None)
                                await conn.execute(
                                    "UPDATE sessions SET agent_refs_json = ? WHERE id = ?",
                                    (json.dumps(known), session_id),
                                )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def unattended(self) -> list[str]:
        """Sessions of rules, of the night and of helping agents."""
        async with self._connect() as conn:
            return [str(row[0]) for row in await conn.execute_fetchall(
                """SELECT session_id FROM rule_runs WHERE owner_kind IN ('night', 'rule') AND session_id IS NOT NULL
                   UNION SELECT id FROM sessions WHERE helper_of IS NOT NULL"""
            )]

    async def unattended_or_handed_over(self, sid: str) -> bool:
        async with self._connect() as conn:
            return bool(await conn.execute_fetchall(
                """SELECT 1 FROM rule_runs WHERE session_id = ? AND owner_kind IN ('night', 'rule')
                   UNION ALL SELECT 1 FROM messages WHERE session_id = ? AND role = 'user'
                   AND json_extract(asked_json, '$.do') = 'hand_over' LIMIT 1""", (sid, sid)
            ))

    async def update_session(
        self, session_id: str, **updates: Any
    ) -> SessionSummary | None:
        allowed = {
            "title",
            "agent_id",
            "model_id",
            "reasoning_effort",
            "fast",
            "agent_mode",
            "bypass",
            "sandbox_policy",
            "context_length",
            "auto_approve",
            "workspace_path",
            "current_focus",
            "pinned",
            "later_until",
            "archived_at",
        }
        fields: dict[str, Any] = {}
        for k, v in updates.items():
            if k == "plan_steps" and v is not None:
                fields["plan_steps_json"] = json.dumps(
                    [
                        s.model_dump() if isinstance(s, PlanStep) else s
                        for s in v
                    ]
                )
            elif k in _NULLABLE_FIELDS:
                fields[k] = v
            elif k in allowed and v is not None:
                if k in ("auto_approve", "bypass", "pinned", "context_length"):
                    fields[k] = int(v)
                else:
                    fields[k] = v
        if "agent_id" in fields or "model_id" in fields:
            fields.setdefault("fast", False)
        if "title" in fields:
            fields["title_key"] = "custom"
        if self.prepare_search is not None and ("title" in fields or "workspace_path" in fields):
            extra = (str(fields["workspace_path"]),) if "workspace_path" in fields else None
            await self.prepare_search(session_id, extra, replace="workspace_path" in fields)
        told = {name: fields[name] for name in ("title", "current_focus", "plan_steps_json") if name in fields}
        fields.update(self.without_values(session_id, told))
        reindex_meta = "title" in fields or "workspace_path" in fields

        async def _op() -> SessionSummary | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT * FROM sessions WHERE id = ? AND deleted_at IS NULL", (session_id,)
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        await conn.execute("ROLLBACK")
                        return None

                    # An explicit choice from an older client means ordinary Auto, too.
                    if fields.get("agent_mode", existing["agent_mode"]) != "auto" and fields.get("bypass"):
                        raise ValueError("Bypass requires Auto.")
                    if "agent_mode" in fields or fields.get("agent_id", existing["agent_id"]) != existing["agent_id"]:
                        fields.setdefault("bypass", 0)
                    if not fields:
                        await conn.execute("ROLLBACK")
                        return await self._find_session(conn, session_id)
                    if any(k not in _ORG_FIELDS for k in fields):
                        fields["updated_at"] = utc_now()
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    values = list(fields.values()) + [session_id]
                    await conn.execute(
                        f"UPDATE sessions SET {set_clause} WHERE id = ? AND deleted_at IS NULL", values
                    )
                    if reindex_meta:
                        await self._sync_session_search_row(conn, session_id, load_work=True)
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise
                return await self._find_session(conn, session_id)

        return await self._run_write(_op)

    async def clear_later(
        self, session_id: str, *, expected_until: str
    ) -> SessionSummary | None:
        async def _op() -> SessionSummary | None:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE sessions SET later_until = NULL
                    WHERE id = ? AND later_until = ? AND deleted_at IS NULL
                    """,
                    (session_id, expected_until),
                )
                await conn.commit()
                if not cur.rowcount:
                    return None
                return await self._find_session(conn, session_id)

        return await self._run_write(_op)

    async def soft_delete_session(
        self, session_id: str, deleted_at: str
    ) -> SessionSummary | None:
        async def _op() -> SessionSummary | None:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "UPDATE sessions SET deleted_at = ?, history_revision = history_revision + 1 WHERE id = ? AND deleted_at IS NULL",
                    (deleted_at, session_id),
                )
                await conn.commit()
                if not cur.rowcount:
                    return None
                return await self._find_session(conn, session_id, include_deleted=True)

        return await self._run_write(_op)

    async def restore_session(self, session_id: str) -> SessionSummary | None:
        async def _op() -> SessionSummary | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT imported_from FROM sessions WHERE id = ? AND deleted_at IS NOT NULL",
                        (session_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        return None
                    imported_from = row["imported_from"]
                    drop_import_link = False
                    if imported_from is not None:
                        async with conn.execute(
                            """
                            SELECT 1 FROM sessions
                            WHERE imported_from = ? AND deleted_at IS NULL AND id != ?
                            LIMIT 1
                            """,
                            (imported_from, session_id),
                        ) as cur:
                            drop_import_link = await cur.fetchone() is not None
                    # Keep both sessions when the import was re-continued during the undo window.
                    if drop_import_link:
                        await conn.execute(
                            """
                            UPDATE sessions SET deleted_at = NULL, imported_from = NULL
                            WHERE id = ? AND deleted_at IS NOT NULL
                            """,
                            (session_id,),
                        )
                    else:
                        await conn.execute(
                            "UPDATE sessions SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                            (session_id,),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise
                return await self._find_session(conn, session_id)

        return await self._run_write(_op)

    async def is_soft_deleted(self, session_id: str) -> bool:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT 1 FROM sessions WHERE id = ? AND deleted_at IS NOT NULL",
                (session_id,),
            ) as cur:
                return await cur.fetchone() is not None

    async def update_plan(
        self, session_id: str, steps: list[PlanStep]
    ) -> SessionSummary | None:
        return await self.update_session(session_id, plan_steps=steps)

    async def update_focus(
        self, session_id: str, focus: str | None
    ) -> SessionSummary | None:
        focus = self.without_values(session_id, focus)

        async def _op() -> SessionSummary | None:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                async with conn.execute(
                    "SELECT * FROM sessions WHERE id = ? AND deleted_at IS NULL", (session_id,)
                ) as cur:
                    existing = await cur.fetchone()
                if existing is None:
                    return None

                await conn.execute(
                    "UPDATE sessions SET current_focus = ?, updated_at = ? WHERE id = ? AND deleted_at IS NULL",
                    (focus, utc_now(), session_id),
                )
                await conn.commit()
                return await self._find_session(conn, session_id)

        return await self._run_write(_op)

    async def load_work(self) -> dict[str, str]:
        return await self._load_pairs("SELECT session_id, record_json FROM session_work")

    async def save_work(self, session_id: str, record_json: str) -> None:
        cleaned = self.without_values(session_id, record_json, "record_json")
        if self.prepare_search is not None:
            await self.prepare_search(session_id, _folders_from_work_json(cleaned) or None)

        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        "INSERT OR REPLACE INTO session_work (session_id, record_json) VALUES (?, ?)",
                        (session_id, cleaned),
                    )
                    await self._sync_session_search_row(conn, session_id, record_json=cleaned)
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def load_projects(self) -> dict[str, str]:
        return await self._load_pairs("SELECT path, project_json FROM projects")

    async def save_project(self, path: str, project_json: str) -> None:
        await self._save_pair(
            "INSERT OR REPLACE INTO projects (path, project_json) VALUES (?, ?)",
            (path, project_json),
        )

    async def own_folders(self, *, homes: bool = False) -> set[str]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute("SELECT path FROM own_folders WHERE is_home = ?", (int(homes),)) as cur:
                return {str(row[0]) for row in await cur.fetchall()}

    async def add_own_folder(self, path: str, *, is_home: bool = False) -> None:
        await self._save_pair(
            f"INSERT OR REPLACE INTO own_folders (path, is_home, made_at) VALUES (?, {int(is_home)}, ?)", (path, utc_now())
        )

    async def forget_own_folder(self, path: str) -> None:
        await self._save_pair("DELETE FROM own_folders WHERE path = ?", (path,))

    async def has_session_in(self, folder: str) -> bool:
        """Also one that was deleted a moment ago and can still be brought back."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute("SELECT 1 FROM sessions WHERE workspace_path = ? LIMIT 1", (folder,)) as cur:
                return await cur.fetchone() is not None

    async def needs_given(self, session_id: str) -> bool:
        """Whether the files that came along with messages of this session are needed still: by itself, or by one that went
        on from it and names them."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT EXISTS(SELECT 1 FROM sessions WHERE id = ?) OR EXISTS("
                "SELECT 1 FROM messages WHERE attachments_json IS NOT NULL AND instr(attachments_json, ?) > 0)",
                (session_id, _given_part(session_id)),
            ) as cur:
                row = await cur.fetchone()
        return bool(row and row[0])

    async def given_moved(self, session_id: str, other: str) -> None:
        """The messages of the other session name its own copies."""
        await self._save_pair(
            "UPDATE messages SET attachments_json = replace(attachments_json, ?, ?) WHERE session_id = ? AND attachments_json IS NOT NULL",
            (_given_part(session_id), _given_part(other), other),
        )

    async def load_typed(self) -> dict[str, bytes]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute("SELECT file, kept FROM typed_by_hand ORDER BY rowid") as cur:
                return {str(row[0]): bytes(row[1]) for row in await cur.fetchall()}

    async def save_typed(self, file: str, kept: bytes | None) -> None:
        if kept is None:
            await self._save_pair("DELETE FROM typed_by_hand WHERE file = ?", (file,))
        else:
            await self._save_pair("INSERT OR REPLACE INTO typed_by_hand (file, kept) VALUES (?, ?)", (file, kept))

    async def save_open_kept_run(
        self, session_id: str, run_id: str, kept_id: str, at: str, roots: list[str] | None = None
    ) -> str:
        row_id = uuid.uuid4().hex
        roots_json = json.dumps(roots or [])

        async def _op() -> str:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        "DELETE FROM kept_keys WHERE is_open = 1 AND session_id = ? AND run_id = ?",
                        (session_id, run_id),
                    )
                    await conn.execute(
                        """
                        INSERT INTO kept_keys (
                            id, session_id, run_id, kept_id, file, names_json, who, at, is_gone, is_open
                        ) VALUES (?, ?, ?, ?, ?, '{}', NULL, ?, 0, 1)
                        """,
                        (row_id, session_id, run_id, kept_id, roots_json, at),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise
            return row_id

        return await self._run_write(_op)

    async def load_open_kept_runs(self) -> list[KeptKey]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute("SELECT * FROM kept_keys WHERE is_open = 1 ORDER BY rowid ASC") as cur:
                return [_row_to_kept_key(row) for row in await cur.fetchall()]

    async def get_open_kept_run(self, session_id: str, run_id: str) -> KeptKey | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM kept_keys WHERE is_open = 1 AND session_id = ? AND run_id = ? LIMIT 1",
                (session_id, run_id),
            ) as cur:
                row = await cur.fetchone()
            return _row_to_kept_key(row) if row is not None else None

    async def update_open_kept_run(
        self, row_id: str, kept_id: str, ignored: dict[str, list[str]] | None = None
    ) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                if ignored is None:
                    await conn.execute(
                        "UPDATE kept_keys SET kept_id = ? WHERE id = ? AND is_open = 1",
                        (kept_id, row_id),
                    )
                else:
                    await conn.execute(
                        "UPDATE kept_keys SET kept_id = ?, names_json = ? WHERE id = ? AND is_open = 1",
                        (kept_id, json.dumps(ignored), row_id),
                    )
                await conn.commit()

        await self._run_write(_op)

    async def finish_open_kept_run(self, open_id: str, losses: list[KeptKey]) -> None:
        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute("DELETE FROM kept_keys WHERE id = ? AND is_open = 1", (open_id,))
                    for loss in losses:
                        await conn.execute(
                            """
                            INSERT INTO kept_keys (
                                id, session_id, run_id, kept_id, file, names_json, who, at, is_gone, is_open
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                            """,
                            (
                                loss.id,
                                loss.session_id,
                                loss.run_id,
                                loss.kept_id,
                                loss.file,
                                json.dumps(loss.names),
                                loss.who,
                                loss.at,
                                int(loss.is_gone),
                            ),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def add_kept_keys(self, losses: list[KeptKey]) -> None:
        if not losses:
            return

        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    for loss in losses:
                        await conn.execute(
                            """
                            INSERT INTO kept_keys (
                                id, session_id, run_id, kept_id, file, names_json, who, at, is_gone, is_open
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                            """,
                            (
                                loss.id,
                                loss.session_id,
                                loss.run_id,
                                loss.kept_id,
                                loss.file,
                                json.dumps(loss.names),
                                loss.who,
                                loss.at,
                                int(loss.is_gone),
                            ),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def list_kept_keys(self) -> list[KeptKey]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM kept_keys WHERE is_open = 0 ORDER BY at DESC, rowid DESC"
            ) as cur:
                return [_row_to_kept_key(row) for row in await cur.fetchall()]

    async def get_kept_key(self, loss_id: str) -> KeptKey | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute("SELECT * FROM kept_keys WHERE id = ?", (loss_id,)) as cur:
                row = await cur.fetchone()
            return _row_to_kept_key(row) if row is not None else None

    async def update_kept_key(self, loss_id: str, names: list[str], *, is_gone: bool) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    "UPDATE kept_keys SET names_json = ?, is_gone = ? WHERE id = ? AND is_open = 0",
                    (json.dumps(names), int(is_gone), loss_id),
                )
                await conn.commit()

        await self._run_write(_op)

    async def delete_kept_key(self, loss_id: str) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute("DELETE FROM kept_keys WHERE id = ?", (loss_id,))
                await conn.commit()

        await self._run_write(_op)

    async def delete_kept_keys(self, loss_ids: list[str]) -> None:
        if not loss_ids:
            return

        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                placeholders = ", ".join("?" for _ in loss_ids)
                await conn.execute(f"DELETE FROM kept_keys WHERE id IN ({placeholders})", loss_ids)
                await conn.commit()

        await self._run_write(_op)

    async def prune_kept_keys(self, before_at: str) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute("DELETE FROM kept_keys WHERE is_open = 0 AND at < ?", (before_at,))
                await conn.commit()

        await self._run_write(_op)

    async def project_icon(self, path: str) -> project_icons.Icon:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute("SELECT picture, source, original FROM project_icons WHERE path=?", (path,)) as cur:
                row = await cur.fetchone()
                if not row:
                    return project_icons.Icon()
                if row[1] == "legacy":
                    # Older helpers stored only the bytes. Empty meant an explicit removal.
                    return project_icons.Icon(row[0], "automatic" if row[0] else "hidden", row[0])
                return project_icons.Icon(row[0], row[1], row[2] or "")

    async def remember_icon(self, path: str, picture: str) -> None:
        # A scan that finished after an edit must never overwrite the user's choice.
        await self._save_pair("""
            INSERT INTO project_icons(path, picture, source) VALUES (?, ?, 'automatic')
            ON CONFLICT(path) DO UPDATE SET picture=excluded.picture, source='automatic',
                original=CASE WHEN source='legacy' THEN picture ELSE original END
            WHERE source='automatic' OR (source='legacy' AND picture!='')
        """, (path, picture))

    async def save_icon(self, path: str, icon: project_icons.Icon) -> None:
        await self._save_pair("INSERT OR REPLACE INTO project_icons(path, picture, source) VALUES (?, ?, ?)",
                              (path, icon.picture, icon.source))

    async def snippets(self) -> dict[str, str]:
        return await self._load_pairs("SELECT name, body FROM snippets ORDER BY name COLLATE NOCASE")

    async def change_snippet(self, name: str, text: str, remove: bool) -> bool:
        if remove:
            await self._save_pair("DELETE FROM snippets WHERE name=? AND body=?", (name, text))
            return True
        if without_secrets(name) != name or without_secrets(text) != text:
            return False
        folders = [path for _, paths in await self.all_session_folders() for path in paths]
        values = await self._load_values_for_folders(folders)
        if values.out_of(text) != text or values.out_of(name) != name:
            return False
        await self._save_pair("INSERT OR IGNORE INTO snippets VALUES (?, ?)", (name, text))
        return (await self.snippets()).get(name) == text

    async def _load_pairs(self, question: str) -> dict[str, str]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(question) as cur:
                return {str(row[0]): str(row[1]) for row in await cur.fetchall()}

    async def _save_pair(self, statement: str, values: tuple[Any, ...]) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(statement, values)
                await conn.commit()

        await self._run_write(_op)

    async def delete_session(
        self,
        session_id: str,
        *,
        only_deleted: bool = False,
        only_live: bool = False,
    ) -> bool:
        if only_deleted and only_live:
            raise ValueError("Cannot set both only_deleted and only_live")
        if only_deleted:
            where = "id = ? AND deleted_at IS NOT NULL"
        elif only_live:
            where = "id = ? AND deleted_at IS NULL"
        else:
            where = "id = ?"

        async def _op() -> bool:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        f"SELECT 1 FROM sessions WHERE {where}", (session_id,)
                    ) as cur:
                        if await cur.fetchone() is None:
                            await conn.execute("COMMIT")
                            return False
                    await conn.execute(
                        "DELETE FROM imported_phone_messages "
                        "WHERE message_id IN (SELECT id FROM messages WHERE session_id = ?)",
                        (session_id,),
                    )
                    await conn.execute(
                        "UPDATE imported_phone_sessions "
                        "SET deleted_at = COALESCE(deleted_at, ?), session_id = NULL "
                        "WHERE session_id = ?",
                        (utc_now(), session_id),
                    )
                    cur = await conn.execute(f"DELETE FROM sessions WHERE {where}", (session_id,))
                    removed = cur.rowcount > 0
                    if removed:
                        async with conn.execute("SELECT id FROM sessions WHERE helper_of = ?", (session_id,)) as helped:
                            helpers = [str(row[0]) for row in await helped.fetchall()]
                        for helper in helpers:
                            await _delete_session_search_rows(conn, helper)
                        await conn.execute("DELETE FROM sessions WHERE helper_of = ?", (session_id,))
                        await _delete_session_search_rows(conn, session_id)
                        await conn.execute(
                            "DELETE FROM copy_setup_runs WHERE session_id = ?",
                            (session_id,),
                        )
                    await conn.execute("COMMIT")
                    if removed:
                        await asyncio.to_thread(drop_kept_before, self.db_path.parent, session_id)
                        self.disk_paused.discard(session_id)
                        for mid, item in list(self._unsaved.items()):
                            if item.message.session_id == session_id:
                                del self._unsaved[mid]
                    return removed
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def find_imported_phone_session(
        self, phone_id: str, client_session_id: str
    ) -> tuple[str, str, str] | None:
        """Return `(session_id, agent_id, workspace_path)` for a live imported phone session."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT s.id, s.agent_id, s.workspace_path
                FROM imported_phone_sessions i
                JOIN sessions s ON s.id = i.session_id
                WHERE i.phone_id = ?
                  AND i.client_session_id = ?
                  AND i.deleted_at IS NULL
                  AND s.deleted_at IS NULL
                """,
                (phone_id, client_session_id),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None
        return str(row[0]), str(row[1] or "local"), str(row[2])

    async def import_phone_session(
        self,
        *,
        phone_id: str,
        client_session_id: str,
        title: str,
        workspace_path: str,
        model_id: str,
        model_label: str | None,
        created_at: str,
        updated_at: str,
        messages: list[tuple[str, Literal["user", "assistant"], str, str]],
    ) -> tuple[
        str | None,
        Literal["created", "updated", "existing", "deleted", "conflict"],
        int,
        list[ChatMessage],
    ]:
        """Idempotently import a phone session and its new messages, respecting tombstones and agent switches."""
        if self.prepare_search is not None:
            found = await self.find_imported_phone_session(phone_id, client_session_id)
            if found is not None:
                existing_sid, existing_agent_id, existing_workspace = found
                if (
                    existing_agent_id == "phone"
                    and Path(existing_workspace).resolve() != Path(workspace_path).resolve()
                ):
                    await self.prepare_search(existing_sid)

        async def _op() -> tuple[
            str | None,
            Literal["created", "updated", "existing", "deleted", "conflict"],
            int,
            list[ChatMessage],
        ]:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT session_id, deleted_at FROM imported_phone_sessions "
                        "WHERE phone_id = ? AND client_session_id = ?",
                        (phone_id, client_session_id),
                    ) as cur:
                        existing = await cur.fetchone()

                    status: Literal["created", "updated", "existing", "deleted", "conflict"]
                    if existing is not None:
                        if existing["deleted_at"] is not None:
                            await conn.execute("COMMIT")
                            return None, "deleted", 0, []
                        sid = str(existing["session_id"]) if existing["session_id"] else None
                        if sid is None:
                            await conn.execute(
                                "UPDATE imported_phone_sessions SET deleted_at = ?, session_id = NULL "
                                "WHERE phone_id = ? AND client_session_id = ?",
                                (utc_now(), phone_id, client_session_id),
                            )
                            await conn.execute("COMMIT")
                            return None, "deleted", 0, []
                        async with conn.execute(
                            "SELECT agent_id, updated_at, deleted_at FROM sessions WHERE id = ?",
                            (sid,),
                        ) as cur:
                            session_row = await cur.fetchone()
                        if session_row is None:
                            await conn.execute(
                                "UPDATE imported_phone_sessions SET deleted_at = ?, session_id = NULL "
                                "WHERE phone_id = ? AND client_session_id = ?",
                                (utc_now(), phone_id, client_session_id),
                            )
                            await conn.execute("COMMIT")
                            return None, "deleted", 0, []
                        if session_row["deleted_at"] is not None:
                            # Soft-deleted: leave intact so undo-delete still works, and never append.
                            await conn.execute("COMMIT")
                            return None, "deleted", 0, []
                        if str(session_row["agent_id"] or "local") != "phone":
                            has_unseen = False
                            for client_message_id, _, _, _ in messages:
                                async with conn.execute(
                                    "SELECT 1 FROM imported_phone_messages "
                                    "WHERE phone_id = ? AND client_session_id = ? AND client_message_id = ?",
                                    (phone_id, client_session_id, client_message_id),
                                ) as cur:
                                    if await cur.fetchone() is None:
                                        has_unseen = True
                                        break
                            await conn.execute("COMMIT")
                            return sid, ("conflict" if has_unseen else "existing"), 0, []
                        existing_updated_at = str(session_row["updated_at"])
                        async with conn.execute(
                            "SELECT COALESCE(MAX(seq), 0) FROM messages WHERE session_id = ?",
                            (sid,),
                        ) as cur:
                            seq_row = await cur.fetchone()
                        next_seq = int(seq_row[0]) if seq_row else 0
                        status = "existing"
                    else:
                        sid = f"s-phone-{uuid.uuid4().hex[:12]}"
                        await conn.execute(
                            """
                            INSERT INTO sessions (
                                id, title, workspace_path, agent_id, copy_of, model_id,
                                reasoning_effort, agent_mode, sandbox_policy, context_length,
                                auto_approve, plan_steps_json, current_focus,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, 'phone', NULL, ?, 'medium', 'agent', 'workspace', 0, 0, '[]', NULL, ?, ?)
                            """,
                            (sid, title, workspace_path, model_id, created_at, updated_at),
                        )
                        await conn.execute(
                            """
                            INSERT INTO imported_phone_sessions (
                                phone_id, client_session_id, session_id, model_label, deleted_at
                            ) VALUES (?, ?, ?, ?, NULL)
                            """,
                            (phone_id, client_session_id, sid, model_label),
                        )
                        await self._sync_session_search_row(conn, sid, record_json=None)
                        await conn.execute(
                            "INSERT OR IGNORE INTO search_backfilled (session_id) VALUES (?)",
                            (sid,),
                        )
                        existing_updated_at = updated_at
                        next_seq = 0
                        status = "created"

                    added = 0
                    created_messages: list[ChatMessage] = []
                    for client_message_id, role, content, msg_created_at in messages:
                        msg_id = str(uuid.uuid4())
                        cur = await conn.execute(
                            "INSERT OR IGNORE INTO imported_phone_messages "
                            "(phone_id, client_session_id, client_message_id, message_id) "
                            "VALUES (?, ?, ?, ?)",
                            (phone_id, client_session_id, client_message_id, msg_id),
                        )
                        if cur.rowcount != 1:
                            continue
                        stored_content = self.scrub_search(sid, content)
                        next_seq += 1
                        await conn.execute(
                            """
                            INSERT INTO messages (
                                id, session_id, role, content, reasoning_content,
                                thinking_seconds, image_data_urls_json, tool_calls_json,
                                agent_mode, created_at, seq, asked_json, instructions_json, catalog_json, by_hand_json
                            ) VALUES (?, ?, ?, ?, NULL, NULL, '[]', '[]', NULL, ?, ?, NULL, NULL, NULL, NULL)
                            """,
                            (msg_id, sid, role, stored_content, msg_created_at, next_seq),
                        )
                        if stored_content.strip():
                            await _upsert_search_row(
                                conn, sid, "message", msg_id, "", "", stored_content
                            )
                        created_messages.append(
                            ChatMessage(
                                id=msg_id,
                                session_id=sid,
                                role=role,
                                content=stored_content,
                                created_at=msg_created_at,
                            )
                        )
                        added += 1

                    if status == "existing" and added > 0:
                        status = "updated"
                        next_updated = (
                            updated_at if updated_at > existing_updated_at else existing_updated_at
                        )
                        if next_updated != existing_updated_at:
                            await conn.execute(
                                "UPDATE sessions SET updated_at = ? WHERE id = ? AND deleted_at IS NULL",
                                (next_updated, sid),
                            )

                    await conn.execute("COMMIT")
                    return sid, status, added, created_messages
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    def _said_body(self, msg: ChatMessage) -> tuple[str, str | None, str]:
        said = [msg.content, msg.reasoning_content, [tc.model_dump() for tc in msg.tool_calls]]
        is_handover = msg.asked is not None and msg.asked.do == "hand_over"
        if msg.role != "user" or is_handover:
            said = self.without_values(msg.session_id, said)
        return said[0], said[1], json.dumps(said[2])

    def _said(self, msg: ChatMessage) -> tuple[str, str | None, str, str | None, str | None]:
        """The words, steps, pins, and attachments as kept. Pins and attachments are scrubbed even on user messages."""
        content, reasoning, tool_calls = self._said_body(msg)
        scrubber = lambda text: self.without_values(msg.session_id, text)
        pins_json = encode_pins(msg.pins, scrub=scrubber)
        attachments_json = _encode_attachments(msg.attachments, scrub=scrubber)
        return content, reasoning, tool_calls, pins_json, attachments_json

    async def add_line_comment(
        self,
        session_id: str,
        *,
        path: str,
        line: int | None = None,
        side: CommentSide = "new",
        excerpt: str = "",
        body: str,
        comment_id: str | None = None,
        created_at: str | None = None,
    ) -> LineComment:
        cid = comment_id or str(uuid.uuid4())
        stamp = created_at or utc_now()
        is_secret = is_secret_path(path)
        clean_path = self.without_values(session_id, path)
        clean_excerpt = "" if is_secret else self.without_values(session_id, excerpt)
        clean_body = self.without_values(session_id, body)
        comment = LineComment(
            id=cid,
            path=clean_path,
            line=line,
            side=side,
            excerpt=clean_excerpt,
            body=clean_body,
            created_at=stamp,
        )

        async def _op() -> LineComment:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO line_comments (
                        id, session_id, path, line, side, excerpt, body, created_at, sent_in_message_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        comment.id,
                        session_id,
                        comment.path,
                        comment.line,
                        comment.side,
                        comment.excerpt,
                        comment.body,
                        comment.created_at,
                    ),
                )
                await conn.commit()
            return comment

        return await self._run_write(_op)

    async def save_held(self, session_id: str, messages: list[dict[str, Any]]) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                if messages:
                    await conn.execute(
                        "INSERT OR REPLACE INTO held_messages (session_id, messages) VALUES (?, ?)",
                        (session_id, json.dumps(messages)),
                    )
                else:
                    await conn.execute("DELETE FROM held_messages WHERE session_id = ?", (session_id,))
                await conn.commit()

        await self._run_write(_op)

    async def all_held(self) -> dict[str, list[dict[str, Any]]]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            # The helper may have ended after committing a message but before clearing its draft.
            async with conn.execute(
                """
                SELECT h.session_id, j.value FROM held_messages h, json_each(h.messages) j
                WHERE NOT EXISTS (SELECT 1 FROM messages WHERE id = json_extract(j.value, '$.id'))
                ORDER BY h.session_id, j.key
                """
            ) as cur:
                held: dict[str, list[dict[str, Any]]] = {}
                async for sid, draft in cur:
                    held.setdefault(sid, []).append(json.loads(draft))
                return held

    async def list_line_comments(
        self, session_id: str, *, pending_only: bool = True
    ) -> list[LineComment]:
        query = (
            """
            SELECT * FROM line_comments
            WHERE session_id = ? AND sent_in_message_id IS NULL
            ORDER BY created_at ASC, rowid ASC
            """
            if pending_only
            else """
            SELECT * FROM line_comments
            WHERE session_id = ?
            ORDER BY created_at ASC, rowid ASC
            """
        )
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(query, (session_id,)) as cur:
                rows = await cur.fetchall()
        return [_row_to_line_comment(row) for row in rows]

    async def get_line_comment_state(
        self, session_id: str, comment_id: str
    ) -> Literal["draft", "sent", "not_found"]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT sent_in_message_id FROM line_comments WHERE id = ? AND session_id = ?",
                (comment_id, session_id),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return "not_found"
        return "sent" if row["sent_in_message_id"] is not None else "draft"

    async def update_line_comment(
        self, session_id: str, comment_id: str, body: str
    ) -> tuple[Literal["updated", "not_found", "sent"], LineComment | None]:
        clean_body = self.without_values(session_id, body)

        async def _op() -> tuple[Literal["updated", "not_found", "sent"], LineComment | None]:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT * FROM line_comments WHERE id = ? AND session_id = ?",
                        (comment_id, session_id),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("COMMIT")
                        return "not_found", None
                    if row["sent_in_message_id"] is not None:
                        await conn.execute("COMMIT")
                        return "sent", None
                    await conn.execute(
                        """
                        UPDATE line_comments
                        SET body = ?
                        WHERE id = ? AND session_id = ? AND sent_in_message_id IS NULL
                        """,
                        (clean_body, comment_id, session_id),
                    )
                    async with conn.execute(
                        "SELECT * FROM line_comments WHERE id = ? AND session_id = ?",
                        (comment_id, session_id),
                    ) as cur:
                        updated = await cur.fetchone()
                    await conn.execute("COMMIT")
                    return ("updated", _row_to_line_comment(updated)) if updated is not None else ("not_found", None)
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def delete_line_comment(
        self, session_id: str, comment_id: str
    ) -> Literal["deleted", "not_found", "sent"]:
        async def _op() -> Literal["deleted", "not_found", "sent"]:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT sent_in_message_id FROM line_comments WHERE id = ? AND session_id = ?",
                        (comment_id, session_id),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("COMMIT")
                        return "not_found"
                    if row["sent_in_message_id"] is not None:
                        await conn.execute("COMMIT")
                        return "sent"
                    await conn.execute(
                        "DELETE FROM line_comments WHERE id = ? AND session_id = ? AND sent_in_message_id IS NULL",
                        (comment_id, session_id),
                    )
                    await conn.execute("COMMIT")
                    return "deleted"
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    def _current_flush_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._flush_lock_loop is not loop:
            self._flush_lock = asyncio.Lock()
            self._flush_lock_loop = loop
        return self._flush_lock

    async def flush_messages(self, session_id: str | None = None) -> None:
        """Retry writes in order. A commit may have succeeded before SQLite reported an error."""
        if not self._unsaved:
            return
        async with self._current_flush_lock():
            for mid, pending in list(self._unsaved.items()):
                msg = pending.message
                if session_id is not None and msg.session_id != session_id:
                    continue
                async with self._connect() as conn:
                    async with conn.execute("SELECT 1 FROM messages WHERE id = ?", (mid,)) as cur:
                        saved = await cur.fetchone()
                if saved:
                    await self._update_message(msg)
                elif pending.insert:
                    await self._add_message(msg, attach_comments=pending.attach_comments, scrub=pending.scrub)
                if self._unsaved.get(mid) is pending:
                    del self._unsaved[mid]

    async def add_message(
        self,
        msg: ChatMessage,
        *,
        delivery: Delivery | None = None,
        attach_comments: bool = False,
        scrub: Callable[[str], str] | None = None,
    ) -> ChatMessage | None:
        try:
            return await self._add_message(msg, attach_comments=attach_comments, scrub=scrub, delivery=delivery)
        except Exception as exc:
            # The sender keeps a durable outbox until its receipt arrives.
            if delivery is None and disk_space.is_disk_full_error(exc, self.db_path) and msg.asked is None:
                self._unsaved[msg.id] = _PendingMessage(msg.model_copy(deep=True), True, attach_comments, scrub)
                self.disk_paused.add(msg.session_id)
            raise

    async def _add_message(
        self,
        msg: ChatMessage,
        *,
        delivery: Delivery | None = None,
        attach_comments: bool = False,
        scrub: Callable[[str], str] | None = None,
    ) -> ChatMessage | None:
        if self.prepare_search is not None and msg.role in ("user", "assistant"):
            await self.prepare_search(msg.session_id)
        is_handover = msg.role == "user" and msg.asked is not None and msg.asked.do == "hand_over"
        content, reasoning, tool_calls, pins_json, attachments_json = self._said(msg)
        scrubbed_audio_clips = [
            clip
            if (clean_id := without_secrets(str(self.without_values(msg.session_id, clip.id))))
            == clip.id
            else clip.model_copy(update={"id": clean_id})
            for clip in msg.audio_clips
        ]
        audio_clips_json = _encode_audio_clips(scrubbed_audio_clips, scrub=lambda s: s)
        catalog_json = (
            json.dumps(
                {
                    **dict(msg.catalog),
                    "text": self.without_values(msg.session_id, msg.catalog.text),
                }
            )
            if msg.catalog is not None
            else None
        )

        async def _op() -> ChatMessage | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT 1 FROM sessions WHERE id = ? AND deleted_at IS NULL",
                        (msg.session_id,),
                    ) as cur:
                        if await cur.fetchone() is None:
                            await conn.execute("ROLLBACK")
                            return None

                    if delivery is not None and not await delivery.record(conn, msg.session_id, msg.id):
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute(
                        "SELECT COALESCE(MAX(seq), 0) FROM messages WHERE session_id = ?",
                        (msg.session_id,),
                    ) as cur:
                        row = await cur.fetchone()
                        next_seq = (int(row[0]) if row else 0) + 1

                    await conn.execute(
                        """
                        INSERT INTO messages (
                            id, session_id, role, content, reasoning_content,
                            thinking_seconds, image_data_urls_json, audio_clips_json, tool_calls_json,
                            agent_mode, created_at, seq, asked_json, instructions_json, catalog_json, by_hand_json, pins_json, attachments_json, worker_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            msg.id,
                            msg.session_id,
                            msg.role,
                            content,
                            reasoning,
                            msg.thinking_seconds,
                            json.dumps(msg.image_data_urls),
                            audio_clips_json,
                            tool_calls,
                            msg.agent_mode,
                            msg.created_at,
                            next_seq,
                            msg.asked.model_dump_json() if msg.asked else None,
                            json.dumps(dict(msg.instructions)) if msg.instructions else None,
                            catalog_json,
                            json.dumps(msg.by_hand) if msg.by_hand else None,
                            pins_json,
                            attachments_json,
                            msg.worker.model_dump_json() if msg.worker else None,
                        ),
                    )
                    attached: list[LineComment] = []
                    if attach_comments:
                        async with conn.execute(
                            """
                            SELECT * FROM line_comments
                            WHERE session_id = ? AND sent_in_message_id IS NULL
                            ORDER BY created_at ASC, rowid ASC
                            """,
                            (msg.session_id,),
                        ) as cur:
                            draft_rows = await cur.fetchall()
                        if draft_rows:
                            scrubber = scrub or (lambda text: self.without_values(msg.session_id, text))
                            updates: list[tuple[str, str, str, str, str, str]] = []
                            for draft in draft_rows:
                                comment = _row_to_line_comment(draft)
                                is_secret = is_secret_path(comment.path)
                                clean_path = scrubber(comment.path)
                                clean_excerpt = "" if is_secret else scrubber(comment.excerpt)
                                clean_body = scrubber(comment.body)
                                attached.append(
                                    comment.model_copy(
                                        update={
                                            "path": clean_path,
                                            "excerpt": clean_excerpt,
                                            "body": clean_body,
                                        }
                                    )
                                )
                                updates.append(
                                    (clean_path, clean_excerpt, clean_body, msg.id, comment.id, msg.session_id)
                                )
                            # Persist redacted text back to SQLite so list_messages and later prompts never see raw secrets.
                            await conn.executemany(
                                """
                                UPDATE line_comments
                                SET path = ?, excerpt = ?, body = ?, sent_in_message_id = ?
                                WHERE id = ? AND session_id = ? AND sent_in_message_id IS NULL
                                """,
                                updates,
                            )
                    if msg.role in ("user", "assistant"):
                        indexed_body = self.scrub_search(
                            msg.session_id, content if is_handover else msg.content
                        )
                        if indexed_body.strip():
                            await _upsert_search_row(
                                conn, msg.session_id, "message", msg.id, "", "", indexed_body
                            )
                    if msg.role == "user":
                        await conn.execute(
                            "UPDATE sessions SET updated_at = ?, later_until = NULL, archived_at = NULL WHERE id = ? AND deleted_at IS NULL",
                            (utc_now(), msg.session_id),
                        )
                    else:
                        await conn.execute(
                            "UPDATE sessions SET updated_at = ? WHERE id = ? AND deleted_at IS NULL",
                            (utc_now(), msg.session_id),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise
            msg_updates: dict[str, Any] = {}
            if attach_comments:
                msg_updates["comments"] = attached
            if is_handover:
                msg_updates["content"] = content
                msg_updates["reasoning_content"] = reasoning
                if msg.tool_calls:
                    msg_updates["tool_calls"] = [
                        ToolCallItem.model_validate(tc) for tc in json.loads(tool_calls)
                    ]
            if pins_json is not None:
                scrubbed_pins = decode_pins(pins_json)
                if scrubbed_pins != msg.pins:
                    msg_updates["pins"] = scrubbed_pins
            if attachments_json is not None:
                scrubbed_attachments = _decode_attachments(attachments_json)
                if scrubbed_attachments != msg.attachments:
                    msg_updates["attachments"] = scrubbed_attachments
            if scrubbed_audio_clips != msg.audio_clips:
                msg_updates["audio_clips"] = scrubbed_audio_clips
            return msg.model_copy(update=msg_updates) if msg_updates else msg

        return await self._run_write(_op)

    async def update_message(self, msg: ChatMessage, *, index_search: bool = True) -> None:
        try:
            await self._update_message(msg, index_search=index_search)
        except Exception as exc:
            if disk_space.is_disk_full_error(exc, self.db_path):
                before = self._unsaved.get(msg.id)
                self._unsaved[msg.id] = _PendingMessage(
                    msg.model_copy(deep=True), before.insert if before else False,
                    before.attach_comments if before else False, before.scrub if before else None,
                )
                self.disk_paused.add(msg.session_id)
            raise

    async def _update_message(self, msg: ChatMessage, *, index_search: bool = True) -> None:
        if index_search and self.prepare_search is not None and msg.role in ("user", "assistant"):
            await self.prepare_search(msg.session_id)
        is_handover = msg.role == "user" and msg.asked is not None and msg.asked.do == "hand_over"
        content, reasoning, tool_calls = self._said_body(msg)

        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT pins_json, attachments_json FROM messages WHERE id = ?", (msg.id,)
                    ) as cur:
                        row = await cur.fetchone()
                    existing_pins_json = row[0] if row is not None else None
                    existing_attachments_json = row[1] if row is not None else None
                    scrubber = lambda text: self.without_values(msg.session_id, text)
                    pins_json = merge_pins_json(
                        existing_pins_json,
                        msg.pins,
                        scrub=scrubber,
                    )
                    attachments_json = _merge_attachments_json(
                        existing_attachments_json,
                        msg.attachments,
                        scrub=scrubber,
                    )
                    await conn.execute(
                        """
                        UPDATE messages
                        SET content = ?, reasoning_content = ?, thinking_seconds = ?, tool_calls_json = ?, pins_json = ?, attachments_json = ?
                        WHERE id = ?
                        """,
                        (content, reasoning, msg.thinking_seconds, tool_calls, pins_json, attachments_json, msg.id),
                    )
                    if index_search and msg.role in ("user", "assistant"):
                        indexed_body = self.scrub_search(
                            msg.session_id, content if is_handover else msg.content
                        )
                        if indexed_body.strip():
                            await _upsert_search_row(
                                conn, msg.session_id, "message", msg.id, "", "", indexed_body
                            )
                        else:
                            await _delete_search_row(conn, msg.session_id, "message", msg.id)
                    await conn.execute(
                        "UPDATE sessions SET updated_at = ? WHERE id = ?",
                        (utc_now(), msg.session_id),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    @staticmethod
    def _row_to_message(
        row: aiosqlite.Row,
        comments: list[LineComment] | None = None,
    ) -> ChatMessage:
        raw_images = json.loads(row["image_data_urls_json"] or "[]")
        audio_clips = _decode_audio_clips(row["audio_clips_json"])
        raw_tools = json.loads(packing.unpack(row["tool_calls_json"] or "[]"))
        raw_thinking = row["thinking_seconds"]
        return ChatMessage(
            id=row["id"],
            session_id=row["session_id"],
            role=row["role"],
            content=row["content"],
            reasoning_content=row["reasoning_content"],
            thinking_seconds=float(raw_thinking) if raw_thinking is not None else None,
            image_data_urls=raw_images,
            audio_clips=audio_clips,
            tool_calls=[ToolCallItem.model_validate(tc) for tc in raw_tools],
            agent_mode=row["agent_mode"],
            created_at=row["created_at"],
            asked=Asked.model_validate_json(row["asked_json"]) if row["asked_json"] else None,
            instructions=_instructions(row["instructions_json"]),
            catalog=_catalog(row["catalog_json"]),
            by_hand=json.loads(row["by_hand_json"] or "[]"),
            comments=list(comments) if comments is not None else [],
            pins=decode_pins(row["pins_json"]),
            attachments=_decode_attachments(row["attachments_json"]),
            worker=TurnWorker.model_validate_json(row["worker_json"]) if row["worker_json"] else None,
        )

    async def last_instructions(self, session_id: str) -> Instructions | None:
        """What the model was told last about how to work in the project."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT instructions_json FROM messages
                WHERE session_id = ? AND instructions_json IS NOT NULL
                ORDER BY seq DESC LIMIT 1
                """,
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
        return _instructions(row[0]) if row else None

    async def last_catalog(self, session_id: str) -> CatalogSnapshot | None:
        """Enabled tools and skills as the model was told last."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT catalog_json FROM messages
                WHERE session_id = ? AND catalog_json IS NOT NULL
                ORDER BY seq DESC LIMIT 1
                """,
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
        return _catalog(row[0]) if row else None

    async def first_user_text(self, session_id: str, *, typed_only: bool = False) -> str:
        """Read the task without decoding the rest of the conversation."""
        sql = "SELECT content FROM messages WHERE session_id = ? AND role = 'user'"
        if typed_only:
            sql += " AND asked_json IS NULL"
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(sql + " ORDER BY seq, rowid", (session_id,)) as cur:
                while row := await cur.fetchone():
                    if text := row[0].strip():
                        return text
        return ""

    async def turn_id(self, session_id: str, *, first: bool = False) -> str:
        order = "ASC" if first else "DESC"
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                f"SELECT id FROM messages WHERE session_id = ? AND role = 'user' ORDER BY seq {order} LIMIT 1",
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
                return row[0] if row else ""

    async def said_by_person(self, session_id: str, most: int = 50, *, steering: bool = False) -> list[str]:
        """Their last messages here, without those that the app wrote for them."""
        async with self._connect() as conn, conn.execute(
            "SELECT content FROM messages WHERE session_id = ? AND (role = 'user' OR (? AND role = 'steer')) "
            "AND asked_json IS NULL ORDER BY seq DESC, rowid DESC LIMIT ?",
            (session_id, steering, most),
        ) as cur:
            return [str(row[0] or "") for row in await cur.fetchall()]

    async def archive_helpers(self, now: str) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await conn.execute(
                    "UPDATE sessions SET archived_at = ? "
                    "WHERE helper_of IS NOT NULL AND archived_at IS NULL AND deleted_at IS NULL", (now,)
                )
                await conn.commit()

        await self._run_write(_op)

    async def last_plain_request(self, session_id: str) -> str | None:
        """Check only the newest turn. A live shortcut must never skip newer or annotated messages."""
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                """SELECT m.*, EXISTS (
                       SELECT 1 FROM line_comments c WHERE c.session_id = m.session_id AND c.sent_in_message_id = m.id
                   ) AS annotated FROM messages m WHERE session_id = ? ORDER BY seq DESC, rowid DESC LIMIT 1""",
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None or row["role"] != "user" or row["annotated"]:
            return None
        last = self._row_to_message(row)
        if last.image_data_urls or last.audio_clips or last.pins or last.attachments or last.asked is not None:
            return None
        return last.content

    async def list_messages(self, session_id: str) -> list[ChatMessage]:
        async with self._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            await conn.execute("BEGIN")
            try:
                async with conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE session_id = ?
                    ORDER BY seq ASC, rowid ASC
                    """,
                    (session_id,),
                ) as cur:
                    rows = await cur.fetchall()
                comments_by_msg: dict[str, list[LineComment]] = {}
                if rows:
                    async with conn.execute(
                        """
                        SELECT * FROM line_comments
                        WHERE session_id = ? AND sent_in_message_id IS NOT NULL
                        ORDER BY created_at ASC, rowid ASC
                        """,
                        (session_id,),
                    ) as cur:
                        for crow in await cur.fetchall():
                            mid = str(crow["sent_in_message_id"])
                            comments_by_msg.setdefault(mid, []).append(_row_to_line_comment(crow))
                await conn.execute("COMMIT")
            except Exception:
                await conn.execute("ROLLBACK")
                raise

        return [
            self._row_to_message(row, comments=comments_by_msg.get(str(row["id"])))
            for row in rows
        ]

    async def find_message_for_step(self, session_id: str, step: str) -> str | None:
        """Return the message containing `step` as a tool call ID, or matching `step` as its ID."""
        if not session_id or not step:
            return None
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT id, tool_calls_json FROM messages WHERE session_id = ? ORDER BY seq ASC, rowid ASC",
                (session_id,),
            ) as cur:
                rows = await cur.fetchall()
        by_id: str | None = None
        for msg_id, raw_tools in rows:
            if str(msg_id) == step:
                by_id = str(msg_id)
            if not raw_tools or raw_tools == "[]":
                continue
            try:
                tools = json.loads(packing.unpack(raw_tools))
            except ValueError:
                continue
            if isinstance(tools, list) and any(
                isinstance(tc, dict) and tc.get("id") == step for tc in tools
            ):
                return str(msg_id)
        return by_id

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    async def create_approval(self, req: ApprovalRequest) -> ApprovalRequest:
        kept = self.without_values(req.session_id, req.model_dump())

        async def _op() -> ApprovalRequest:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO approvals (
                        id, session_id, tool_call_id, tool_name, summary,
                        arguments_json, diff_preview, command, sandboxed, serious,
                        hook_name, hook_summary, hook_sha256, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        req.id,
                        req.session_id,
                        req.tool_call_id,
                        req.tool_name,
                        kept["summary"],
                        kept["arguments_json"],
                        kept["diff_preview"],
                        kept["command"],
                        req.sandboxed,
                        req.serious,
                        kept["hook_name"],
                        kept["hook_summary"],
                        req.hook_sha256,
                        req.created_at,
                    ),
                )
                await conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (utc_now(), req.session_id),
                )
                await conn.commit()
            return req

        return await self._run_write(_op)

    async def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def claim_approval(
        self, approval_id: str, session_id: str, decision: str
    ) -> bool:
        """Atomically transition a pending approval for `session_id` to approved/rejected."""
        new_status = "rejected" if decision == "reject" else "approved"
        now = utc_now()

        async def _op() -> bool:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = await conn.execute(
                        """
                        UPDATE approvals
                        SET status = ?, decision = ?, resolved_at = ?
                        WHERE id = ? AND session_id = ? AND status = 'pending'
                        """,
                        (new_status, decision, now, approval_id, session_id),
                    )
                    won = cur.rowcount == 1
                    await conn.execute("COMMIT")
                    return won
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def resolve_approval(self, approval_id: str, decision: str) -> bool:
        record = await self.get_approval(approval_id)
        if record is None:
            return False
        return await self.claim_approval(approval_id, str(record["session_id"]), decision)

    async def cancel_approval(self, approval_id: str) -> bool:
        now = utc_now()

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE approvals
                    SET status = 'cancelled', decision = 'reject', resolved_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (now, approval_id),
                )
                await conn.commit()
                return cur.rowcount == 1

        return await self._run_write(_op)

    async def approvals_for_command(self, command: str) -> list[tuple[str, str]]:
        """Open questions about exactly this command, each with its session."""
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT id, session_id FROM approvals WHERE status = 'pending' AND tool_name = 'run_command' AND serious = 0 AND command = ?",
                (command,),
            ) as cur:
                return [(str(row[0]), str(row[1])) for row in await cur.fetchall()]

    async def approvals_for_mcp_tool(self, server_id: str, tool_name: str) -> list[tuple[str, str]]:
        """Open questions about `call_tool` matching `server` and `tool` in `arguments_json`."""
        if not server_id or not tool_name:
            return []
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT id, session_id, arguments_json FROM approvals "
                "WHERE status = 'pending' AND tool_name = 'call_tool'"
            ) as cur:
                rows = await cur.fetchall()
        matched: list[tuple[str, str]] = []
        for approval_id, session_id, raw_args in rows:
            try:
                args = json.loads(raw_args)
            except (TypeError, ValueError):
                continue
            if isinstance(args, dict) and args.get("server") == server_id and args.get("tool") == tool_name:
                matched.append((str(approval_id), str(session_id)))
        return matched

    async def cancel_pending_approvals(self, session_id: str) -> list[str]:
        now = utc_now()

        async def _op() -> list[str]:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT id FROM approvals WHERE session_id = ? AND status = 'pending'",
                        (session_id,),
                    ) as cur:
                        ids = [str(row[0]) for row in await cur.fetchall()]
                    if ids:
                        await conn.execute(
                            """
                            UPDATE approvals
                            SET status = 'cancelled', decision = 'reject', resolved_at = ?
                            WHERE session_id = ? AND status = 'pending'
                            """,
                            (now, session_id),
                        )
                    await conn.execute("COMMIT")
                    return ids
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def list_pending_approvals(self, session_id: str) -> list[ApprovalRequest]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT * FROM approvals
                WHERE session_id = ? AND status = 'pending'
                ORDER BY created_at ASC
                """,
                (session_id,),
            ) as cur:
                rows = await cur.fetchall()

        return [
            ApprovalRequest(
                id=row["id"],
                session_id=row["session_id"],
                tool_call_id=row["tool_call_id"],
                tool_name=row["tool_name"],
                summary=row["summary"],
                arguments_json=row["arguments_json"],
                diff_preview=row["diff_preview"],
                command=row["command"],
                # Unknown for a file change and for what an older helper wrote.
                serious=bool(row["serious"]),
                sandboxed=None if row["sandboxed"] is None else bool(row["sandboxed"]),
                hook_name=row["hook_name"],
                hook_summary=row["hook_summary"],
                hook_sha256=row["hook_sha256"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Merge batches
    # ------------------------------------------------------------------

    async def save_merge_batch(
        self,
        batch_id: str,
        project: str,
        target: str,
        auto_resolve: bool,
        state: str,
        queue_json: str,
        updated_at: str | None = None,
    ) -> None:
        stamp = updated_at or utc_now()

        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO merge_batches (
                        batch_id, project, target, auto_resolve, state, queue_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (batch_id) DO UPDATE SET
                        project = excluded.project,
                        target = excluded.target,
                        auto_resolve = excluded.auto_resolve,
                        state = excluded.state,
                        queue_json = excluded.queue_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        batch_id,
                        project,
                        target,
                        int(bool(auto_resolve)),
                        state,
                        queue_json,
                        stamp,
                    ),
                )
                await conn.commit()

        await self._run_write(_op)

    async def get_merge_batch(self, batch_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM merge_batches WHERE batch_id = ?", (batch_id,)
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def load_merge_batches(
        self, project: str | None = None
    ) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            if project is None:
                query = "SELECT * FROM merge_batches ORDER BY updated_at DESC, rowid DESC"
                params: tuple[Any, ...] = ()
            else:
                query = (
                    "SELECT * FROM merge_batches WHERE project = ? "
                    "ORDER BY updated_at DESC, rowid DESC"
                )
                params = (project,)
            async with conn.execute(query, params) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def delete_merge_batch(self, batch_id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM merge_batches WHERE batch_id = ?", (batch_id,)
                )
                await conn.commit()
                return cur.rowcount > 0

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # Multi-repository landings
    # ------------------------------------------------------------------

    async def save_multi_landing(
        self,
        landing_id: str,
        session_id: str,
        project: str,
        phase: str,
        state_json: str,
        updated_at: str | None = None,
    ) -> None:
        stamp = updated_at or utc_now()
        cleaned = self.without_values(session_id, state_json, "state_json")
        if cleaned != state_json:
            raise ValueError("The merge record contains private data.")

        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO multi_landings (
                        landing_id, session_id, project, phase, state_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (landing_id) DO UPDATE SET
                        session_id = excluded.session_id,
                        project = excluded.project,
                        phase = excluded.phase,
                        state_json = excluded.state_json,
                        updated_at = excluded.updated_at
                    """,
                    (landing_id, session_id, project, phase, cleaned, stamp),
                )
                await conn.commit()

        await self._run_write(_op)

    async def get_multi_landing(self, landing_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM multi_landings WHERE landing_id = ?", (landing_id,)
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def load_multi_landings(
        self,
        project: str | None = None,
        *,
        session_id: str | None = None,
        phases: tuple[str, ...] | list[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project is not None:
            clauses.append("project = ?")
            params.append(project)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if phases is not None:
            if not phases:
                return []
            marks = ", ".join("?" for _ in phases)
            clauses.append(f"phase IN ({marks})")
            params.extend(phases)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"SELECT * FROM multi_landings {where} ORDER BY updated_at DESC, rowid DESC"
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(query, params) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def delete_multi_landing(self, landing_id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM multi_landings WHERE landing_id = ?", (landing_id,)
                )
                await conn.commit()
                return cur.rowcount > 0

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # Interactive User Questions (`ask_user`)
    # ------------------------------------------------------------------

    async def create_question(self, req: UserQuestion) -> UserQuestion:
        kept = self.without_values(req.session_id, req.model_dump())

        async def _op() -> UserQuestion:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO questions (
                        id, session_id, tool_call_id, question,
                        options_json, allow_custom, purpose, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        req.id,
                        req.session_id,
                        req.tool_call_id,
                        kept["question"],
                        json.dumps(kept["options"]),
                        int(req.allow_custom),
                        req.purpose,
                        req.created_at,
                    ),
                )
                await conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (utc_now(), req.session_id),
                )
                await conn.commit()
            return req

        return await self._run_write(_op)

    async def get_question(self, question_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM questions WHERE id = ?", (question_id,)
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def claim_question(
        self, question_id: str, session_id: str, answer: str
    ) -> bool:
        """Atomically transition a pending question for `session_id` to answered."""
        now = utc_now()

        async def _op() -> bool:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = await conn.execute(
                        """
                        UPDATE questions
                        SET status = 'answered', answer = ?, resolved_at = ?
                        WHERE id = ? AND session_id = ? AND status = 'pending'
                        """,
                        (answer, now, question_id, session_id),
                    )
                    won = cur.rowcount == 1
                    await conn.execute("COMMIT")
                    return won
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def resolve_question(self, question_id: str, answer: str) -> bool:
        record = await self.get_question(question_id)
        if record is None:
            return False
        return await self.claim_question(question_id, str(record["session_id"]), answer)

    async def cancel_question(self, question_id: str) -> bool:
        now = utc_now()

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE questions
                    SET status = 'cancelled', resolved_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (now, question_id),
                )
                await conn.commit()
                return cur.rowcount == 1

        return await self._run_write(_op)

    async def cancel_pending_questions(self, session_id: str) -> list[str]:
        now = utc_now()

        async def _op() -> list[str]:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT id FROM questions WHERE session_id = ? AND status = 'pending'",
                        (session_id,),
                    ) as cur:
                        ids = [str(row[0]) for row in await cur.fetchall()]
                    if ids:
                        await conn.execute(
                            """
                            UPDATE questions
                            SET status = 'cancelled', resolved_at = ?
                            WHERE session_id = ? AND status = 'pending'
                            """,
                            (now, session_id),
                        )
                    await conn.execute("COMMIT")
                    return ids
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def cancel_all_pending(self) -> tuple[int, int]:
        """Reconcile stale pending approvals and questions left behind by a prior process."""
        now = utc_now()

        async def _op() -> tuple[int, int]:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    c1 = await conn.execute(
                        """
                        UPDATE approvals
                        SET status = 'cancelled', decision = 'reject', resolved_at = ?
                        WHERE status = 'pending'
                        """,
                        (now,),
                    )
                    c2 = await conn.execute(
                        """
                        UPDATE questions
                        SET status = 'cancelled', resolved_at = ?
                        WHERE status = 'pending'
                        """,
                        (now,),
                    )
                    await conn.execute("COMMIT")
                    return (c1.rowcount or 0, c2.rowcount or 0)
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def list_pending_questions(self, session_id: str) -> list[UserQuestion]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT * FROM questions
                WHERE session_id = ? AND status = 'pending'
                ORDER BY created_at ASC
                """,
                (session_id,),
            ) as cur:
                rows = await cur.fetchall()

        return [
            UserQuestion(
                id=row["id"],
                session_id=row["session_id"],
                tool_call_id=row["tool_call_id"],
                question=row["question"],
                options=json.loads(row["options_json"] or "[]"),
                allow_custom=bool(row["allow_custom"]),
                purpose=row["purpose"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Device push tokens and notification event deduplication
    # ------------------------------------------------------------------

    async def upsert_device_push(
        self,
        device_id: str,
        *,
        apns_token: str | None,
        live_activity_token: str | None,
        live_activity_start_token: str | None,
        environment: str,
        level: str,
        locale: str = "en",
    ) -> dict[str, Any]:
        now = utc_now()
        row = {
            "device_id": device_id,
            "apns_token": apns_token,
            "live_activity_token": live_activity_token,
            "live_activity_start_token": live_activity_start_token,
            "environment": environment,
            "level": level,
            "locale": locale,
            "updated_at": now,
        }

        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO device_push (
                        device_id, apns_token, live_activity_token,
                        live_activity_start_token, environment, level, locale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (device_id) DO UPDATE SET
                        apns_token = excluded.apns_token,
                        live_activity_token = excluded.live_activity_token,
                        live_activity_start_token = excluded.live_activity_start_token,
                        environment = excluded.environment,
                        level = excluded.level,
                        locale = excluded.locale,
                        updated_at = excluded.updated_at
                    """,
                    (
                        device_id,
                        apns_token,
                        live_activity_token,
                        live_activity_start_token,
                        environment,
                        level,
                        locale,
                        now,
                    ),
                )
                await conn.commit()

        await self._run_write(_op)
        return row

    async def get_device_push(self, device_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM device_push WHERE device_id = ?", (device_id,)
            ) as cur:
                row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def list_device_pushes(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute("SELECT * FROM device_push ORDER BY device_id") as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def clear_device_push(self, device_id: str) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute("DELETE FROM device_push WHERE device_id = ?", (device_id,))
                await conn.commit()

        await self._run_write(_op)

    async def clear_device_push_token(
        self, device_id: str, field: str, *, expected_token: str | None = None
    ) -> bool:
        statements = {
            "apns_token": (
                "UPDATE device_push SET apns_token = NULL, updated_at = ? WHERE device_id = ?",
                "UPDATE device_push SET apns_token = NULL, updated_at = ? WHERE device_id = ? AND apns_token = ?",
            ),
            "live_activity_token": (
                "UPDATE device_push SET live_activity_token = NULL, updated_at = ? WHERE device_id = ?",
                "UPDATE device_push SET live_activity_token = NULL, updated_at = ? WHERE device_id = ? AND live_activity_token = ?",
            ),
            "live_activity_start_token": (
                "UPDATE device_push SET live_activity_start_token = NULL, updated_at = ? WHERE device_id = ?",
                "UPDATE device_push SET live_activity_start_token = NULL, updated_at = ? WHERE device_id = ? AND live_activity_start_token = ?",
            ),
        }
        pair = statements.get(field)
        if pair is None:
            raise ValueError(f"Unknown push token field: {field}")
        now = utc_now()
        if expected_token is None:
            sql, params = pair[0], (now, device_id)
        else:
            sql, params = pair[1], (now, device_id, expected_token)

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(sql, params)
                await conn.commit()
                return (cur.rowcount or 0) == 1

        return await self._run_write(_op)

    async def clear_all_device_pushes(self) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute("DELETE FROM device_push")
                await conn.commit()

        await self._run_write(_op)

    async def record_notification_event(
        self, event_id: str, session_id: str, why: str, sent_at: str | None = None
    ) -> bool:
        when = sent_at or utc_now()

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    INSERT OR IGNORE INTO notification_events (
                        event_id, session_id, why, sent_at, resolved_at
                    ) VALUES (?, ?, ?, ?, NULL)
                    """,
                    (event_id, session_id, why, when),
                )
                await conn.commit()
                return cur.rowcount == 1

        return await self._run_write(_op)

    async def delete_notification_event(self, event_id: str) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    "DELETE FROM notification_events WHERE event_id = ?", (event_id,)
                )
                await conn.commit()

        await self._run_write(_op)

    async def resolve_notification_events(
        self, event_ids: list[str], resolved_at: str | None = None
    ) -> list[str]:
        if not event_ids:
            return []
        when = resolved_at or utc_now()
        unique = list(dict.fromkeys(event_ids))

        async def _op() -> list[str]:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    marks = ", ".join("?" for _ in unique)
                    async with conn.execute(
                        f"SELECT event_id FROM notification_events WHERE resolved_at IS NULL AND event_id IN ({marks})",
                        unique,
                    ) as cur:
                        open_ids = [str(row[0]) for row in await cur.fetchall()]
                    if open_ids:
                        open_marks = ", ".join("?" for _ in open_ids)
                        await conn.execute(
                            f"UPDATE notification_events SET resolved_at = ? WHERE event_id IN ({open_marks})",
                            [when, *open_ids],
                        )
                    await conn.execute("COMMIT")
                    return open_ids
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def resolve_session_notification_events(
        self,
        session_id: str,
        *,
        keep_event_ids: set[str] | None = None,
        resolved_at: str | None = None,
    ) -> list[str]:
        when = resolved_at or utc_now()

        async def _op() -> list[str]:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT event_id FROM notification_events WHERE session_id = ? AND resolved_at IS NULL",
                        (session_id,),
                    ) as cur:
                        open_ids = [
                            str(row[0])
                            for row in await cur.fetchall()
                            if not keep_event_ids or str(row[0]) not in keep_event_ids
                        ]
                    if open_ids:
                        marks = ", ".join("?" for _ in open_ids)
                        await conn.execute(
                            f"UPDATE notification_events SET resolved_at = ? WHERE event_id IN ({marks})",
                            [when, *open_ids],
                        )
                    await conn.execute("COMMIT")
                    return open_ids
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def list_unresolved_notification_events(self, session_id: str) -> list[str]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT event_id FROM notification_events WHERE session_id = ? AND resolved_at IS NULL",
                (session_id,),
            ) as cur:
                return [str(row[0]) for row in await cur.fetchall()]

    async def prune_notification_events(self, before_at: str) -> int:
        async def _op() -> int:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM notification_events WHERE sent_at < ?", (before_at,)
                )
                await conn.commit()
                return cur.rowcount or 0

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # Full-text search index (FTS5)
    # ------------------------------------------------------------------

    async def _sync_session_search_row(
        self,
        conn: aiosqlite.Connection,
        session_id: str,
        *,
        record_json: str | None = None,
        load_work: bool = False,
    ) -> None:
        async with conn.execute(
            "SELECT title, workspace_path, copy_of, deleted_at FROM sessions WHERE id = ?",
            (session_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or row[3] is not None:
            await _delete_search_row(conn, session_id, "session", session_id)
            return
        if load_work and record_json is None:
            async with conn.execute(
                "SELECT record_json FROM session_work WHERE session_id = ?",
                (session_id,),
            ) as cur:
                work_row = await cur.fetchone()
                record_json = str(work_row[0]) if work_row is not None else None
        title = self.scrub_search(session_id, str(row[0] or ""))
        meta_parts = _meta_parts_from_work_json(str(row[1] or ""), row[2], record_json)
        meta = "\n".join(self.scrub_search(session_id, part) for part in meta_parts if part)
        await _upsert_search_row(conn, session_id, "session", session_id, title, meta, "")

    async def get_search_meta(self, key: str) -> str | None:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT value FROM search_meta WHERE key = ?", (key,)
            ) as cur:
                row = await cur.fetchone()
                return str(row[0]) if row is not None else None

    async def set_search_meta(self, key: str, value: str) -> None:
        await self._save_pair(
            "INSERT INTO search_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def session_folders(self, session_id: str) -> tuple[str, ...]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT s.workspace_path, s.copy_of, sw.record_json
                FROM sessions s
                LEFT JOIN session_work sw ON sw.session_id = s.id
                WHERE s.id = ?
                """,
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return ()
        folders: list[str] = []
        for path in (row[0], row[1], *_folders_from_work_json(row[2])):
            if isinstance(path, str) and path and path not in folders:
                folders.append(path)
        return tuple(folders)

    async def unindexed_session_batch(
        self, *, after_rowid: int = 0, limit: int = 100
    ) -> list[tuple[int, str, tuple[str, ...]]]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT s.rowid, s.id, s.workspace_path, s.copy_of, sw.record_json
                FROM sessions s
                LEFT JOIN session_work sw ON sw.session_id = s.id
                WHERE s.deleted_at IS NULL
                  AND s.rowid > ?
                  AND NOT EXISTS (
                      SELECT 1 FROM search_backfilled b
                      WHERE b.session_id = s.id
                  )
                ORDER BY s.rowid ASC
                LIMIT ?
                """,
                (int(after_rowid), int(limit)),
            ) as cur:
                rows = await cur.fetchall()
        batch: list[tuple[int, str, tuple[str, ...]]] = []
        for rowid, sid, workspace_path, copy_of, record_json in rows:
            folders: list[str] = []
            for path in (workspace_path, copy_of, *_folders_from_work_json(record_json)):
                if isinstance(path, str) and path and path not in folders:
                    folders.append(path)
            batch.append((int(rowid), str(sid), tuple(folders)))
        return batch

    async def all_session_folders(self) -> list[tuple[str, tuple[str, ...]]]:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT s.id, s.workspace_path, s.copy_of, sw.record_json
                FROM sessions s
                LEFT JOIN session_work sw ON sw.session_id = s.id
                WHERE s.deleted_at IS NULL
                """
            ) as cur:
                rows = await cur.fetchall()
        found: list[tuple[str, tuple[str, ...]]] = []
        for sid, workspace_path, copy_of, record_json in rows:
            folders: list[str] = []
            for path in (workspace_path, copy_of, *_folders_from_work_json(record_json)):
                if isinstance(path, str) and path and path not in folders:
                    folders.append(path)
            found.append((str(sid), tuple(folders)))
        return found

    async def index_sessions_batch(
        self,
        session_ids: list[str],
        scrub: Callable[[str, str], str],
        *,
        only_unindexed: bool = False,
    ) -> int:
        if not session_ids:
            return 0
        async with self._current_write_lock():
            for attempt in range(MAX_WRITE_RETRIES):
                try:
                    task = asyncio.create_task(
                        asyncio.to_thread(
                            _index_sessions_sync,
                            self.db_path,
                            session_ids,
                            scrub,
                            only_unindexed=only_unindexed,
                        )
                    )
                    try:
                        return await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await asyncio.gather(task, return_exceptions=True)
                        raise
                except sqlite3.OperationalError as exc:
                    msg = str(exc).lower()
                    if ("locked" in msg or "busy" in msg) and attempt < MAX_WRITE_RETRIES - 1:
                        await asyncio.sleep(0.02 * (attempt + 1))
                        continue
                    raise
            raise RuntimeError("Exceeded SQLite write retry budget")

    async def reindex_session_inline(
        self, session_id: str, scrub: Callable[[str, str], str]
    ) -> None:
        async def _op() -> None:
            async with self._connect(isolation_level=None) as conn:
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT title, workspace_path, copy_of, deleted_at FROM sessions WHERE id = ?",
                        (session_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None or row[3] is not None:
                        if row is None:
                            await _delete_session_search_rows(conn, session_id)
                        await conn.execute("COMMIT")
                        return
                    await _delete_session_search_rows(conn, session_id)
                    async with conn.execute(
                        "SELECT record_json FROM session_work WHERE session_id = ?",
                        (session_id,),
                    ) as cur:
                        work_row = await cur.fetchone()
                        record_json = str(work_row[0]) if work_row is not None else None
                    title = scrub(session_id, str(row[0] or ""))
                    meta_parts = _meta_parts_from_work_json(str(row[1] or ""), row[2], record_json)
                    meta = "\n".join(scrub(session_id, part) for part in meta_parts if part)
                    await _upsert_search_row(conn, session_id, "session", session_id, title, meta, "")
                    async with conn.execute(
                        "SELECT id, content FROM messages WHERE session_id = ? AND role IN ('user', 'assistant')",
                        (session_id,),
                    ) as cur:
                        messages = await cur.fetchall()
                    for msg_id, content in messages:
                        body = scrub(session_id, str(content or ""))
                        if body.strip():
                            await _upsert_search_row(
                                conn, session_id, "message", str(msg_id), "", "", body
                            )
                    await conn.execute(
                        "INSERT OR IGNORE INTO search_backfilled (session_id) VALUES (?)",
                        (session_id,),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._run_write(_op)

    async def iter_search_candidates(
        self,
        fts_query: str,
        *,
        include_archived: bool = True,
        chunk_size: int = 128,
        accepted_sessions: set[str] | None = None,
        project_filter: Callable[[str, str, str | None, str | None], bool] | None = None,
    ) -> AsyncIterator[
        tuple[
            list[tuple[str, str, str, float]],
            dict[str, SessionSummary],
            dict[str, tuple[str, str, str]],
            dict[str, str],
        ]
    ]:
        sql = """
            SELECT
                session_id,
                kind,
                source_id,
                bm25(search_index, 0.0, 0.0, 0.0, 10.0, 6.0, 1.0) AS score
            FROM search_index
            WHERE search_index MATCH ?
            ORDER BY score ASC, session_id ASC
        """
        archived_check = "" if include_archived else "AND archived_at IS NULL"
        step = max(1, min(256, int(chunk_size)))
        skip_sessions = accepted_sessions if accepted_sessions is not None else set()
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(sql, (fts_query,)) as cur:
                while True:
                    raw_rows = await cur.fetchmany(step)
                    if not raw_rows:
                        break
                    chunk = [
                        (str(r[0]), str(r[1]), str(r[2]), float(r[3]))
                        for r in raw_rows
                        if str(r[0]) not in skip_sessions
                    ]
                    if chunk:
                        c_ids = list(dict.fromkeys(item[0] for item in chunk))
                        c_marks = ", ".join("?" for _ in c_ids)
                        work_by_id: dict[str, str] = {}
                        if project_filter is not None:
                            async with conn.execute(
                                f"SELECT session_id, record_json FROM session_work WHERE session_id IN ({c_marks})",
                                c_ids,
                            ) as wcur:
                                work_by_id = {str(r[0]): str(r[1]) for r in await wcur.fetchall()}
                        async with conn.execute(
                            f"SELECT id, workspace_path, copy_of FROM sessions WHERE id IN ({c_marks}) AND deleted_at IS NULL {archived_check}",
                            c_ids,
                        ) as check_cur:
                            valid_ids = {
                                str(row[0])
                                for row in await check_cur.fetchall()
                                if project_filter is None
                                or project_filter(
                                    str(row[0]),
                                    str(row[1] or ""),
                                    row[2],
                                    work_by_id.get(str(row[0])),
                                )
                            }
                        candidates = [item for item in chunk if item[0] in valid_ids]
                        if candidates:
                            session_ids = list(dict.fromkeys(c[0] for c in candidates))
                            s_marks = ", ".join("?" for _ in session_ids)
                            async with conn.execute(
                                f"{_SESSIONS} WHERE id IN ({s_marks}) AND deleted_at IS NULL",
                                session_ids,
                            ) as scur:
                                sessions = {
                                    str(row["id"]): self._row_to_session_summary(row)
                                    for row in await scur.fetchall()
                                }
                            message_ids = list(
                                dict.fromkeys(c[2] for c in candidates if c[1] == "message")
                            )
                            messages: dict[str, tuple[str, str, str]] = {}
                            if message_ids:
                                m_marks = ", ".join("?" for _ in message_ids)
                                async with conn.execute(
                                    f"SELECT id, session_id, role, content FROM messages WHERE id IN ({m_marks})",
                                    message_ids,
                                ) as mcur:
                                    messages = {
                                        str(r[0]): (str(r[1]), str(r[2]), str(r[3] or ""))
                                        for r in await mcur.fetchall()
                                    }
                            if project_filter is None:
                                async with conn.execute(
                                    f"SELECT session_id, record_json FROM session_work WHERE session_id IN ({s_marks})",
                                    session_ids,
                                ) as wcur:
                                    work_by_id = {
                                        str(r[0]): str(r[1]) for r in await wcur.fetchall()
                                    }
                            else:
                                work_by_id = {
                                    sid: work_by_id[sid]
                                    for sid in session_ids
                                    if sid in work_by_id
                                }
                            yield candidates, sessions, messages, work_by_id
                    if len(raw_rows) < step:
                        break

    # ------------------------------------------------------------------
    # Agent accounts, custom ACP agents, and custom endpoints
    # ------------------------------------------------------------------

    async def create_agent_account(
        self,
        id: str,
        kind: str,
        label: str,
        env_dir: str,
        created_at: str | None = None,
    ) -> AgentAccount:
        record = AgentAccount(
            id=id,
            kind=kind,
            label=label,
            env_dir=env_dir,
            created_at=created_at or utc_now(),
        )

        async def _op() -> AgentAccount:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO agent_accounts (id, kind, label, env_dir, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (record.id, record.kind, record.label, record.env_dir, record.created_at),
                )
                await conn.commit()
            return record

        return await self._run_write(_op)

    async def get_agent_account(self, id: str) -> AgentAccount | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_accounts WHERE id = ?", (id,)
            ) as cur:
                row = await cur.fetchone()
            return _row_to_agent_account(row) if row is not None else None

    async def list_agent_accounts(self) -> list[AgentAccount]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_accounts ORDER BY created_at ASC, rowid ASC"
            ) as cur:
                return [_row_to_agent_account(row) for row in await cur.fetchall()]

    async def delete_agent_account(self, id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM agent_accounts WHERE id = ?", (id,))
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    async def create_agent_acp(
        self,
        id: str,
        name: str,
        command: str,
        args: list[str],
        created_at: str | None = None,
    ) -> AgentAcp:
        record = AgentAcp(
            id=id,
            name=name,
            command=command,
            args=list(args),
            created_at=created_at or utc_now(),
        )

        async def _op() -> AgentAcp:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO agent_acp (id, name, command, args_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        record.id,
                        record.name,
                        record.command,
                        json.dumps(record.args),
                        record.created_at,
                    ),
                )
                await conn.commit()
            return record

        return await self._run_write(_op)

    async def get_agent_acp(self, id: str) -> AgentAcp | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_acp WHERE id = ?", (id,)
            ) as cur:
                row = await cur.fetchone()
            return _row_to_agent_acp(row) if row is not None else None

    async def list_agent_acp(self) -> list[AgentAcp]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_acp ORDER BY created_at ASC, rowid ASC"
            ) as cur:
                return [_row_to_agent_acp(row) for row in await cur.fetchall()]

    async def delete_agent_acp(self, id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM agent_acp WHERE id = ?", (id,))
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    async def create_agent_endpoint(
        self,
        id: str,
        name: str,
        protocol: str,
        base_url: str,
        default_model: str,
        extra_models: list[str],
        keychain_ref: str,
        created_at: str | None = None,
    ) -> AgentEndpoint:
        record = AgentEndpoint(
            id=id,
            name=name,
            protocol=protocol,
            base_url=base_url,
            default_model=default_model,
            extra_models=list(extra_models),
            keychain_ref=keychain_ref,
            created_at=created_at or utc_now(),
        )

        async def _op() -> AgentEndpoint:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO agent_endpoints (
                        id, name, protocol, base_url, default_model,
                        extra_models_json, keychain_ref, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.id,
                        record.name,
                        record.protocol,
                        record.base_url,
                        record.default_model,
                        json.dumps(record.extra_models),
                        record.keychain_ref,
                        record.created_at,
                    ),
                )
                await conn.commit()
            return record

        return await self._run_write(_op)

    async def get_agent_endpoint(self, id: str) -> AgentEndpoint | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_endpoints WHERE id = ?", (id,)
            ) as cur:
                row = await cur.fetchone()
            return _row_to_agent_endpoint(row) if row is not None else None

    async def list_agent_endpoints(self) -> list[AgentEndpoint]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_endpoints ORDER BY created_at ASC, rowid ASC"
            ) as cur:
                return [_row_to_agent_endpoint(row) for row in await cur.fetchall()]

    async def update_agent_endpoint(
        self, id: str, **updates: Any
    ) -> AgentEndpoint | None:
        allowed = {"name", "protocol", "base_url", "default_model", "keychain_ref"}
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if value is None:
                continue
            if key == "extra_models":
                fields["extra_models_json"] = json.dumps([str(item) for item in value])
            elif key in allowed:
                fields[key] = value

        async def _op() -> AgentEndpoint | None:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                if fields:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    await conn.execute(
                        f"UPDATE agent_endpoints SET {set_clause} WHERE id = ?",
                        [*fields.values(), id],
                    )
                    await conn.commit()
                async with conn.execute(
                    "SELECT * FROM agent_endpoints WHERE id = ?", (id,)
                ) as cur:
                    row = await cur.fetchone()
                return _row_to_agent_endpoint(row) if row is not None else None

        return await self._run_write(_op)

    async def delete_agent_endpoint(self, id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM agent_endpoints WHERE id = ?", (id,))
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # External MCP settings and requests
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_external_mcp_request(row: aiosqlite.Row) -> dict[str, Any]:
        raw_options = json.loads(row["options_json"] or "[]")
        options = [str(item) for item in raw_options] if isinstance(raw_options, list) else []
        return {
            "id": str(row["id"]),
            "project_path": str(row["project_path"]),
            "session_id": str(row["session_id"]) if row["session_id"] is not None else None,
            "kind": str(row["kind"]),
            "prompt": str(row["prompt"]),
            "options": options,
            "message": str(row["message"]) if row["message"] is not None else None,
            "status": str(row["status"]),
            "answer": str(row["answer"]) if row["answer"] is not None else None,
            "created_at": str(row["created_at"]),
            "resolved_at": str(row["resolved_at"]) if row["resolved_at"] is not None else None,
        }

    async def reserve_event_numbers(self, size: int) -> int:
        """Reserve once per helper lifetime in normal use. A crash can only leave a gap."""
        async with self._connect() as conn:
            await conn.execute(
                "INSERT INTO event_clock VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET next_number=next_number+excluded.next_number",
                (size,),
            )
            rows = await conn.execute_fetchall("SELECT next_number FROM event_clock WHERE id=1")
            await conn.commit()
        return int(rows[0][0]) - size

    async def get_mcp_enabled(self) -> bool:
        async with self._connect() as conn:
            await self._configure_conn(conn)
            async with conn.execute("SELECT enabled FROM mcp_settings WHERE id = 1") as cur:
                row = await cur.fetchone()
            return bool(row[0]) if row is not None else False

    async def set_mcp_enabled(self, enabled: bool) -> None:
        async def _op() -> None:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO mcp_settings (id, enabled) VALUES (1, ?)
                    ON CONFLICT (id) DO UPDATE SET enabled = excluded.enabled
                    """,
                    (int(bool(enabled)),),
                )
                await conn.commit()

        await self._run_write(_op)

    async def create_external_mcp_request(
        self,
        *,
        request_id: str,
        project_path: str,
        session_id: str | None,
        kind: str,
        prompt: str,
        options: list[str] | None = None,
        message: str | None = None,
        status: str = "pending",
    ) -> dict[str, Any]:
        cleaned_prompt = without_secrets(
            str(self.without_values(session_id, prompt)) if session_id else prompt
        )
        cleaned_options = [
            without_secrets(str(self.without_values(session_id, opt)) if session_id else opt)
            for opt in (options or [])
        ]
        cleaned_message = (
            without_secrets(str(self.without_values(session_id, message)) if session_id else message)
            if message is not None
            else None
        )
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO external_mcp_requests (
                        id, project_path, session_id, kind, prompt,
                        options_json, message, status, answer, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL)
                    """,
                    (
                        request_id,
                        project_path,
                        session_id,
                        kind,
                        cleaned_prompt,
                        json.dumps(cleaned_options),
                        cleaned_message,
                        status,
                        now,
                    ),
                )
                await conn.commit()
                async with conn.execute(
                    "SELECT * FROM external_mcp_requests WHERE id = ?",
                    (request_id,),
                ) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return self._row_to_external_mcp_request(row)

        return await self._run_write(_op)

    async def get_external_mcp_request(self, request_id: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM external_mcp_requests WHERE id = ?",
                (request_id,),
            ) as cur:
                row = await cur.fetchone()
            return self._row_to_external_mcp_request(row) if row is not None else None

    async def list_pending_external_mcp_requests(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT * FROM external_mcp_requests
                WHERE status = 'pending'
                ORDER BY created_at ASC, rowid ASC
                """
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_external_mcp_request(row) for row in rows]

    async def claim_external_mcp_request(
        self,
        request_id: str,
        *,
        status: str,
        answer: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically transition a pending external MCP request to a resolved state."""
        cleaned_answer = without_secrets(answer) if answer is not None else None
        now = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = await conn.execute(
                        """
                        UPDATE external_mcp_requests
                        SET status = ?, answer = ?, resolved_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (status, cleaned_answer, now, request_id),
                    )
                    if cur.rowcount != 1:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute(
                        "SELECT * FROM external_mcp_requests WHERE id = ?",
                        (request_id,),
                    ) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    return self._row_to_external_mcp_request(row) if row is not None else None
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def cancel_external_mcp_request(self, request_id: str) -> bool:
        now = utc_now()

        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE external_mcp_requests
                    SET status = 'cancelled', resolved_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (now, request_id),
                )
                await conn.commit()
                return cur.rowcount == 1

        return await self._run_write(_op)

    async def cancel_pending_external_mcp_requests(self) -> int:
        now = utc_now()

        async def _op() -> int:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE external_mcp_requests
                    SET status = 'cancelled', resolved_at = ?
                    WHERE status = 'pending'
                    """,
                    (now,),
                )
                await conn.commit()
                return cur.rowcount or 0

        return await self._run_write(_op)

    async def update_external_mcp_request_status(
        self,
        request_id: str,
        *,
        status: str,
        expected_status: str,
        answer: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically transition an external MCP request from `expected_status` to `status`."""
        cleaned_answer = without_secrets(answer) if answer is not None else None
        now = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = await conn.execute(
                        """
                        UPDATE external_mcp_requests
                        SET status = ?, answer = ?, resolved_at = ?
                        WHERE id = ? AND status = ?
                        """,
                        (status, cleaned_answer, now, request_id, expected_status),
                    )
                    if cur.rowcount != 1:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute(
                        "SELECT * FROM external_mcp_requests WHERE id = ?",
                        (request_id,),
                    ) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    return self._row_to_external_mcp_request(row) if row is not None else None
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # Agent glance widgets
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_agent_widget(row: aiosqlite.Row) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        raw_items = payload.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        raw_expires = row["expires_at"]
        return {
            "slot": str(row["slot"]),
            "form": str(row["form"]),
            "title": str(payload.get("title") or ""),
            "value": payload.get("value"),
            "progress": payload.get("progress"),
            "note": payload.get("note"),
            "status": payload.get("status"),
            "items": items,
            "by": str(row["by"]),
            "updated_at": int(row["updated_at"]),
            "expires_at": int(raw_expires) if raw_expires is not None else None,
        }

    async def list_agent_widgets(self) -> list[dict[str, Any]]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_widgets ORDER BY updated_at DESC, slot ASC"
            ) as cur:
                rows = await cur.fetchall()
            return [self._row_to_agent_widget(row) for row in rows]

    async def get_agent_widget(self, slot: str) -> dict[str, Any] | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM agent_widgets WHERE slot = ?",
                (slot,),
            ) as cur:
                row = await cur.fetchone()
            return self._row_to_agent_widget(row) if row is not None else None

    async def put_agent_widget(
        self,
        *,
        slot: str,
        form: str,
        payload_json: str,
        by: str,
        updated_at: int,
        expires_at: int | None,
        max_slots: int = 6,
        min_interval: int = 15,
    ) -> tuple[Literal["ok", "too_fast", "full"], dict[str, Any] | None]:
        """Atomically enforce the 6-slot cap and per-slot 15-second update interval."""

        async def _op() -> tuple[Literal["ok", "too_fast", "full"], dict[str, Any] | None]:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT updated_at FROM agent_widgets WHERE slot = ?",
                        (slot,),
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        async with conn.execute("SELECT COUNT(*) FROM agent_widgets") as count_cur:
                            count_row = await count_cur.fetchone()
                        if (int(count_row[0]) if count_row is not None else 0) >= max_slots:
                            await conn.execute("ROLLBACK")
                            return "full", None
                    else:
                        prev = int(existing["updated_at"])
                        if 0 <= updated_at - prev < min_interval:
                            await conn.execute("ROLLBACK")
                            return "too_fast", None
                    await conn.execute(
                        """
                        INSERT INTO agent_widgets (slot, form, payload_json, by, updated_at, expires_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT (slot) DO UPDATE SET
                            form = excluded.form,
                            payload_json = excluded.payload_json,
                            by = excluded.by,
                            updated_at = excluded.updated_at,
                            expires_at = excluded.expires_at
                        """,
                        (slot, form, payload_json, by, int(updated_at), expires_at),
                    )
                    async with conn.execute(
                        "SELECT * FROM agent_widgets WHERE slot = ?",
                        (slot,),
                    ) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return "ok", self._row_to_agent_widget(row)
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def delete_agent_widget(self, slot: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM agent_widgets WHERE slot = ?",
                    (slot,),
                )
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    # ------------------------------------------------------------------
    # Terminals, running actions, and copy setup runs
    # ------------------------------------------------------------------

    async def _load_values_for_folders(self, folders: Sequence[str]) -> Values:
        seen_dirs: list[str] = []
        for raw in folders:
            if not raw:
                continue
            try:
                real = os.path.realpath(raw)
            except OSError:
                continue
            if real not in seen_dirs and os.path.isdir(real):
                seen_dirs.append(real)
        if not seen_dirs:
            return Values()
        roots: list[str] = list(seen_dirs)
        for folder in seen_dirs:
            try:
                top = await git_run.ask(folder, "rev-parse", "--show-toplevel")
            except (git_run.GitProblem, OSError):
                top = None
            if top:
                try:
                    real_top = os.path.realpath(top)
                except OSError:
                    continue
                if real_top not in roots and os.path.isdir(real_top):
                    roots.append(real_top)
        scan_roots = list(roots)
        direct_dirs = list(roots)
        paths: list[str] = []
        for root in scan_roots:
            try:
                kept = await files_with_keys(root)
            except (git_run.GitProblem, OSError):
                continue
            for rel in kept.paths:
                full = os.path.join(root, rel)
                paths.append(full)
                parent = os.path.dirname(full)
                if parent not in direct_dirs and len(direct_dirs) < _MAX_SECRET_FOLDERS:
                    direct_dirs.append(parent)
        values = Values()
        await asyncio.to_thread(_learn_folder_secrets, values, direct_dirs, paths)
        return values

    def _scrub_text(
        self,
        session_id: str | None,
        text: str,
        *,
        values: Values | None = None,
        scrub: Callable[[str], str] | None = None,
        is_url: bool = False,
    ) -> str:
        if not text:
            return text
        cleaned = str(scrub(text)) if scrub is not None else text
        if values is not None and values._names:
            cleaned = values.out_of(cleaned)
        # Always invoke without_values (even with empty session_id) so global secrets are scrubbed.
        cleaned = str(self.without_values(session_id or "", cleaned))
        return _without_secrets_keeping_redacted_userinfo(_scrub_url_secrets(cleaned, is_url=is_url))

    async def save_terminal(
        self,
        *,
        id: str,
        session_id: str,
        cwd: str,
        title: str,
        cols: int = 80,
        rows: int = 24,
        status: str = "running",
        exit_code: int | None = None,
        log_path: str,
        created_at: str | None = None,
        updated_at: str | None = None,
        scrub: Callable[[str], str] | None = None,
    ) -> TerminalRecord:
        now = utc_now()
        values: Values | None = None
        if scrub is None and title:
            extra = await self.session_folders(session_id) if session_id else ()
            values = await self._load_values_for_folders((cwd, *extra))
        clean_title = self._scrub_text(session_id, title, values=values, scrub=scrub)
        stamp_created = created_at or now
        stamp_updated = updated_at or now

        async def _op() -> TerminalRecord:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO terminals (
                        id, session_id, cwd, title, cols, rows,
                        status, exit_code, log_path, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        session_id = excluded.session_id,
                        cwd = excluded.cwd,
                        title = excluded.title,
                        cols = excluded.cols,
                        rows = excluded.rows,
                        status = excluded.status,
                        exit_code = excluded.exit_code,
                        log_path = excluded.log_path,
                        updated_at = excluded.updated_at
                    """,
                    (
                        id,
                        session_id,
                        cwd,
                        clean_title,
                        int(cols),
                        int(rows),
                        status,
                        int(exit_code) if exit_code is not None else None,
                        log_path,
                        stamp_created,
                        stamp_updated,
                    ),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM terminals WHERE id = ?", (id,)) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return _row_to_terminal(row)

        return await self._run_write(_op)

    async def get_terminal(self, terminal_id: str) -> TerminalRecord | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute("SELECT * FROM terminals WHERE id = ?", (terminal_id,)) as cur:
                row = await cur.fetchone()
            return _row_to_terminal(row) if row is not None else None

    async def list_terminals(self, session_id: str | None = None) -> list[TerminalRecord]:
        if session_id is None:
            sql = "SELECT * FROM terminals ORDER BY created_at ASC, rowid ASC"
            params: tuple[Any, ...] = ()
        else:
            sql = "SELECT * FROM terminals WHERE session_id = ? ORDER BY created_at ASC, rowid ASC"
            params = (session_id,)
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(sql, params) as cur:
                return [_row_to_terminal(row) for row in await cur.fetchall()]

    async def update_terminal(
        self,
        terminal_id: str,
        *,
        title: str | None = None,
        cols: int | None = None,
        rows: int | None = None,
        status: str | None = None,
        exit_code: int | None = _UNSET,
        updated_at: str | None = None,
        scrub: Callable[[str], str] | None = None,
    ) -> TerminalRecord | None:
        values: Values | None = None
        if scrub is None and title:
            # Load project secrets before taking the SQLite write lock.
            async with self._connect() as conn:
                await self._configure_conn(conn)
                async with conn.execute(
                    "SELECT session_id, cwd FROM terminals WHERE id = ?", (terminal_id,)
                ) as cur:
                    target = await cur.fetchone()
            if target is not None:
                target_sid, target_cwd = str(target[0]), str(target[1])
                extra = await self.session_folders(target_sid) if target_sid else ()
                values = await self._load_values_for_folders((target_cwd, *extra))

        async def _op() -> TerminalRecord | None:
            async with self._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute("SELECT * FROM terminals WHERE id = ?", (terminal_id,)) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        await conn.execute("COMMIT")
                        return None
                    fields: dict[str, Any] = {}
                    if title is not None:
                        fields["title"] = self._scrub_text(
                            str(existing["session_id"]), title, values=values, scrub=scrub
                        )
                    if cols is not None:
                        fields["cols"] = int(cols)
                    if rows is not None:
                        fields["rows"] = int(rows)
                    if status is not None:
                        fields["status"] = status
                    if exit_code is not _UNSET:
                        fields["exit_code"] = int(exit_code) if exit_code is not None else None
                    if fields:
                        fields["updated_at"] = updated_at or utc_now()
                        set_clause = ", ".join(f"{col} = ?" for col in fields)
                        await conn.execute(
                            f"UPDATE terminals SET {set_clause} WHERE id = ?",
                            [*fields.values(), terminal_id],
                        )
                    async with conn.execute("SELECT * FROM terminals WHERE id = ?", (terminal_id,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    return _row_to_terminal(row) if row is not None else None
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def delete_terminal(self, terminal_id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM terminals WHERE id = ?", (terminal_id,))
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    async def delete_session_terminals(self, session_id: str) -> int:
        async def _op() -> int:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM terminals WHERE session_id = ?", (session_id,))
                await conn.commit()
                return cur.rowcount or 0

        return await self._run_write(_op)

    async def save_running_action(
        self,
        *,
        id: str,
        project: str,
        session_id: str | None = None,
        folder: str,
        action_id: str,
        name: str,
        command: str,
        preview_url: str | None = None,
        pid: int,
        started_at: str,
        created_at: str | None = None,
        scrub: Callable[[str], str] | None = None,
    ) -> RunningActionRecord:
        values: Values | None = None
        if scrub is None and (name or command or preview_url):
            extra = await self.session_folders(session_id) if session_id else ()
            values = await self._load_values_for_folders((project, folder, *extra))
        clean_name = self._scrub_text(session_id, name, values=values, scrub=scrub)
        clean_command = self._scrub_text(session_id, command, values=values, scrub=scrub)
        clean_preview = (
            self._scrub_text(session_id, preview_url, values=values, scrub=scrub, is_url=True)
            if preview_url is not None
            else None
        )
        stamp = created_at or utc_now()

        async def _op() -> RunningActionRecord:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO running_actions (
                        id, project, session_id, folder, action_id, name,
                        command, preview_url, pid, started_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        project = excluded.project,
                        session_id = excluded.session_id,
                        folder = excluded.folder,
                        action_id = excluded.action_id,
                        name = excluded.name,
                        command = excluded.command,
                        preview_url = excluded.preview_url,
                        pid = excluded.pid,
                        started_at = excluded.started_at
                    """,
                    (
                        id,
                        project,
                        session_id,
                        folder,
                        action_id,
                        clean_name,
                        clean_command,
                        clean_preview,
                        int(pid),
                        started_at,
                        stamp,
                    ),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM running_actions WHERE id = ?", (id,)) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return _row_to_running_action(row)

        return await self._run_write(_op)

    async def get_running_action(self, id: str) -> RunningActionRecord | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute("SELECT * FROM running_actions WHERE id = ?", (id,)) as cur:
                row = await cur.fetchone()
            return _row_to_running_action(row) if row is not None else None

    async def list_running_actions(
        self,
        project: str | None = None,
        *,
        session_id: str | None = None,
    ) -> list[RunningActionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if project is not None:
            clauses.append("project = ?")
            params.append(project)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM running_actions {where} ORDER BY created_at ASC, rowid ASC"
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(sql, params) as cur:
                return [_row_to_running_action(row) for row in await cur.fetchall()]

    async def delete_running_action(self, id: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute("DELETE FROM running_actions WHERE id = ?", (id,))
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)

    async def delete_running_action_by_pid(self, pid: int, started_at: str) -> int:
        async def _op() -> int:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM running_actions WHERE pid = ? AND started_at = ?",
                    (int(pid), started_at),
                )
                await conn.commit()
                return cur.rowcount or 0

        return await self._run_write(_op)

    async def save_copy_setup_run(
        self,
        *,
        copy_path: str,
        session_id: str = "",
        state: str = "idle",
        step: str | None = None,
        line: str = "",
        missing: Sequence[str] = (),
        settled_tip: str | None = _UNSET,
        terminal_id: str | None = None,
        updated_at: str | None = None,
        scrub: Callable[[str], str] | None = None,
    ) -> CopySetupRunRecord:
        effective_sid = session_id
        has_text = bool(step or line or any(missing))
        if not effective_sid and has_text:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                async with conn.execute(
                    "SELECT session_id FROM copy_setup_runs WHERE copy_path = ?",
                    (copy_path,),
                ) as cur:
                    row = await cur.fetchone()
                    if row is not None and row[0]:
                        effective_sid = str(row[0])
        values: Values | None = None
        if scrub is None and has_text:
            extra = await self.session_folders(effective_sid) if effective_sid else ()
            values = await self._load_values_for_folders((copy_path, *extra))
        sid = effective_sid or None
        clean_step = (
            self._scrub_text(sid, step, values=values, scrub=scrub)
            if step is not None
            else None
        )
        clean_line = self._scrub_text(sid, line, values=values, scrub=scrub)
        clean_missing = [
            self._scrub_text(sid, item, values=values, scrub=scrub) for item in missing
        ]
        stamp = updated_at or utc_now()
        keep_tip = settled_tip is _UNSET
        insert_tip = None if keep_tip else settled_tip

        async def _op() -> CopySetupRunRecord:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                if keep_tip:
                    sql = """
                    INSERT INTO copy_setup_runs (
                        copy_path, session_id, state, step, line,
                        missing_json, settled_tip, terminal_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (copy_path) DO UPDATE SET
                        session_id = CASE
                            WHEN excluded.session_id = '' THEN copy_setup_runs.session_id
                            ELSE excluded.session_id
                        END,
                        state = excluded.state,
                        step = excluded.step,
                        line = excluded.line,
                        missing_json = excluded.missing_json,
                        terminal_id = excluded.terminal_id,
                        updated_at = excluded.updated_at
                    """
                else:
                    sql = """
                    INSERT INTO copy_setup_runs (
                        copy_path, session_id, state, step, line,
                        missing_json, settled_tip, terminal_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (copy_path) DO UPDATE SET
                        session_id = CASE
                            WHEN excluded.session_id = '' THEN copy_setup_runs.session_id
                            ELSE excluded.session_id
                        END,
                        state = excluded.state,
                        step = excluded.step,
                        line = excluded.line,
                        missing_json = excluded.missing_json,
                        settled_tip = excluded.settled_tip,
                        terminal_id = excluded.terminal_id,
                        updated_at = excluded.updated_at
                    """
                await conn.execute(
                    sql,
                    (
                        copy_path,
                        session_id,
                        state,
                        clean_step,
                        clean_line,
                        json.dumps(clean_missing),
                        insert_tip,
                        terminal_id,
                        stamp,
                    ),
                )
                await conn.commit()
                async with conn.execute(
                    "SELECT * FROM copy_setup_runs WHERE copy_path = ?",
                    (copy_path,),
                ) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return _row_to_copy_setup_run(row)

        return await self._run_write(_op)

    async def get_copy_setup_run(self, copy_path: str) -> CopySetupRunRecord | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM copy_setup_runs WHERE copy_path = ?",
                (copy_path,),
            ) as cur:
                row = await cur.fetchone()
            return _row_to_copy_setup_run(row) if row is not None else None

    async def get_copy_setup_run_for_session(self, session_id: str) -> CopySetupRunRecord | None:
        if not session_id:
            return None
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._configure_conn(conn)
            async with conn.execute(
                """
                SELECT * FROM copy_setup_runs
                WHERE session_id = ?
                ORDER BY updated_at DESC, rowid DESC
                LIMIT 1
                """,
                (session_id,),
            ) as cur:
                row = await cur.fetchone()
            return _row_to_copy_setup_run(row) if row is not None else None

    async def set_copy_settled_tip(
        self,
        copy_path: str,
        settled_tip: str,
        *,
        session_id: str = "",
        updated_at: str | None = None,
    ) -> CopySetupRunRecord:
        stamp = updated_at or utc_now()

        async def _op() -> CopySetupRunRecord:
            async with self._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO copy_setup_runs (
                        copy_path, session_id, state, step, line,
                        missing_json, settled_tip, terminal_id, updated_at
                    ) VALUES (?, ?, 'ready', NULL, '', '[]', ?, NULL, ?)
                    ON CONFLICT (copy_path) DO UPDATE SET
                        settled_tip = excluded.settled_tip,
                        session_id = CASE
                            WHEN copy_setup_runs.session_id = '' THEN excluded.session_id
                            ELSE copy_setup_runs.session_id
                        END
                    """,
                    (copy_path, session_id, settled_tip, stamp),
                )
                await conn.commit()
                async with conn.execute(
                    "SELECT * FROM copy_setup_runs WHERE copy_path = ?",
                    (copy_path,),
                ) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return _row_to_copy_setup_run(row)

        return await self._run_write(_op)

    async def delete_copy_setup_run(self, copy_path: str) -> bool:
        async def _op() -> bool:
            async with self._connect() as conn:
                await self._configure_conn(conn)
                cur = await conn.execute(
                    "DELETE FROM copy_setup_runs WHERE copy_path = ?",
                    (copy_path,),
                )
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._run_write(_op)
