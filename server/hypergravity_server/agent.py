"""Multi-step Antigravity-style agentic loop, steering queue, approvals, and questions."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import base64
import binascii
import inspect
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

import anyio
import httpx
from fastapi import WebSocket
from pydantic import BaseModel, ValidationError

from . import conversation, disk_space, git_work, guards, instructions, mcp_client, skills, tools_web
from . import i18n, model_wire
from .places import answers
from . import words as app_words
from .docs.extract import with_ocr_status
from .agents import AGENT_NAMES, LOCAL_AGENT, AgentCatalog
from .agents import delegation
from .agents.early import EarlyStart
from .agents.helping import Helping
from .agents.process import AgentProblem
from .agents.run import run_agent, told_imported
from .agents.turn import (
    AgentTurn,
    FileEntry,
    check_post_step_baseline,
    Ending, is_taint_gated,
    scan_file_baseline,
)
from .computer import spoken
from .computer.local import FirstLook, do_in_apps, pictures_for
from .computer import reflex as computer_reflex
from .computer.record import Timeline, arrival
from .computer.tools import COMPUTER_TOOLS, LIVE, LOCAL_LIVE, definitions as app_definitions
from .db import Database, utc_now
from .delivery import Delivery
from .drafts import DraftFollower
from .files import env
from .files.given import GIVEN_READS, Given, is_coming
from .files.hiding import Values, has_secret, without_secrets
from .files.net import Nets, scrub_image_data_url
from .files.rules import WITHOUT_PROJECT
from .files.spots import Refused
from .work_agreed import _merge_net_values
from .git_multi import take_multi_snapshot
from .git_work import GitProblem, name_copy, take_snapshot
from .guards import GuardSettings, SessionGuard
from .lmstudio import DEFAULT_CONTEXT, AccumulatedToolCall, LMStudioClient, LMStudioError, StreamEvent
from .localmodels import words as model_words
from .localmodels.process import ConversationTooLong, EngineError
from .no_project import OwnFolders
from .outcomes import Outcomes
from .work_details import Guard, limit_of, line_of
from .work import WorkRecord, _guard as render_guard, clean_taint_source
from .models import (
    MAX_ATTACHMENT_SOURCE_CHARS,
    MAX_ATTACHMENT_TEXT_BYTES,
    MAX_ATTACHMENT_TITLE_CHARS,
    MAX_GIVEN_FILES,
    MAX_GIVEN_SOURCE_CHARS,
    MAX_MESSAGE_ATTACHMENTS,
    Asked,
    title_for,
    ApprovalRequest,
    AudioClip,
    ChatMessage,
    GivenFile,
    Instructions,
    LastRun,
    LoadModelRequest,
    MessageAttachment,
    PlanStep,
    PlanStepStatus,
    PreviewPin,
    QueuedSteer,
    TurnWorker,
    WorkerChoice,
    RunOutcome,
    SessionSummary,
    ToolCallItem,
    UserQuestion,
    clamp_utf8_bytes,
    within_limits,
)
from .projects import AllowedTool, Project
from .starting import of_powershell
from .preview.store import normalize_pins, scrub_pins
from .tools import (
    ALL_TOOLS,
    APPROVAL_REQUIRED_TOOLS,
    COORDINATION_TOOLS,
    MAX_OUTPUT_CHARS,
    TOOL_DEFINITIONS,
    WEB_TOOLS,
    FilePreimageMismatchError,
    PREVIEW_TOOLS,
    ToolExecutionResult,
    WorkspaceSecurityError,
    build_tool_preview,
    execute_tool_detailed,
    is_rule_protected_path,
    starts_programs,
    text_of_file,
    truncate_output,
    validate_tool_arguments,
)

if TYPE_CHECKING:
    from .computer.computer import Computer
    from .files import asked as secret_asked
    from .files.losses import Losses
    from .places.registry import PlaceRegistry
    from .tools_store import ServerRecord, ToolRecord, ToolsStore
    from .work import Agreed
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# Longer than this, nobody should wait for a folder that is very large.
MAX_SNAPSHOT_SECONDS = 8.0
# A file of this size is about 100,000 tokens, more than most conversations can hold.
MAX_HINT_BYTES = 400_000
# How often in a row it is asked to go on after a reply with nothing in it.
MAX_EMPTY_REPLIES = 2
EMPTY_REPLY_NUDGE = (
    "[Hypergravity]: Your last reply was empty, so nothing happened. If the work is not done, "
    "go on with the next step now. If it is done, say in a few words what you did."
)
# Said to a model when the same steps come back, before anything is stopped.
CIRCLE_NOTE = (
    "[Hypergravity]: These same steps have now come back {times} times with the same results. "
    "Try another way, or say what is missing."
)
ERROR_NOTE = (
    "[Hypergravity]: This same error has now come back {times} times. "
    "Try another way, or say what is missing."
)
SUBSCRIBER_QUEUE_MAXSIZE = 256
SUBSCRIBER_SEND_TIMEOUT_SECONDS = 5.0
_GUARD_POLL_SECONDS = 5.0

MAX_AUDIO_BYTES = 4 * 1024 * 1024
MAX_AUDIO_BASE64_CHARS = ((MAX_AUDIO_BYTES + 2) // 3) * 4
MAX_AUDIO_DURATION_SECONDS = 5 * 60
# Keep 4 MB headroom below the 16 MB channel and socket limits so `_part` never drops phones.
MAX_WS_FRAME_BYTES = 12 * 1024 * 1024
SUPPORTED_AUDIO_MIMES = frozenset({"audio/mp4"})
_AUDIO_DATA_URL_RE = re.compile(
    r"^data:([^;,]+)(?:;[^,]*)?;base64,(.*)$", re.DOTALL | re.IGNORECASE
)
_MAX_AUDIO_ID_CHARS = 128
_AUDIO_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)

_APPROVAL_INVALIDATED = "__invalidated__"

REASONING_STRENGTH_MAP: dict[str, int] = {
    "none": 8,
    "on": 8,
    "minimal": 8,
    "low": 8,
    "medium": 32,
    "high": 256,
    "xhigh": 512,
    "max": 512,
    "ultra": 512,
    "persistent": 512,
}

_VALID_PLAN_STATUSES: set[str] = {"pending", "in_progress", "done", "failed", "skipped"}

_ATEM_DEDICATED_RE = re.compile(
    r"^\s*<(?:atem:)?function_calls>(.*?)</(?:atem:)?function_calls>\s*$",
    re.DOTALL | re.IGNORECASE,
)
_ATEM_INVOKE_RE = re.compile(
    r"<(?:atem:)?invoke\s+name=[\"']([^\"']+)[\"']\s*>(.*?)</(?:atem:)?invoke>",
    re.DOTALL | re.IGNORECASE,
)
_ATEM_PARAM_RE = re.compile(
    r"<(?:atem:)?parameter\s+name=[\"']([^\"']+)[\"']\s*>(.*?)</(?:atem:)?parameter>",
    re.DOTALL | re.IGNORECASE,
)

_INT_PARAM_NAMES = {"start_line", "end_line", "timeout_seconds", "page_start", "page_end", "row_start", "row_end"}
_JSON_PARAM_NAMES = {"steps", "options", "allow_custom", "arguments", "spec", "ocr"}
_META_TOOLS = frozenset({"web_search", "web_fetch", "describe_tool", "call_tool", "use_skill", "suggest_rule"})
_MAX_DESCRIBE_RESULTS = 40


def _is_taint_gated(tool_name: str, *, command: str | None = None) -> bool:
    return tool_name == "write_document" or is_taint_gated(tool_name, command=command)


class _ToolCallBlocked(Exception):
    def __init__(self, message: str, *, rejected: bool = False) -> None:
        super().__init__(message)
        self.rejected = rejected


def _always_tool_binding(raw_arguments_json: str | None) -> tuple[str, str, str] | None:
    """Extract (server_id, tool_name, schema_hash) for a call_tool approval."""
    if not raw_arguments_json:
        return None
    try:
        parsed = json.loads(raw_arguments_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    server_id = parsed.get("server")
    tool_name = parsed.get("tool")
    schema_hash = parsed.get("schema_hash")
    if (
        not isinstance(server_id, str)
        or not isinstance(tool_name, str)
        or not isinstance(schema_hash, str)
    ):
        return None
    server_id = server_id.strip()
    tool_name = tool_name.strip()
    schema_hash = schema_hash.strip()
    if not server_id or not tool_name or not schema_hash:
        return None
    return (server_id, tool_name, schema_hash)


def _server_fingerprint(server: ServerRecord) -> str:
    """Hash connection details so endpoint or command edits invalidate pending approvals."""
    payload = (
        server.transport,
        server.url or "",
        server.command or "",
        list(server.args),
        list(server.env_keys),
        server.auth_kind,
        server.header_name or "",
    )
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _server_fingerprint_from_json(raw_arguments_json: str | None) -> str | None:
    if not raw_arguments_json:
        return None
    try:
        parsed = json.loads(raw_arguments_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    fp = parsed.get("server_fingerprint")
    if isinstance(fp, str) and fp.strip():
        return fp.strip()
    return None


def _visible_to_project(scope: str, projects: list[str], project_path: str) -> bool:
    if scope != "project":
        return True
    real_project = os.path.realpath(project_path)
    return any(os.path.realpath(p) == real_project for p in projects)


def _visible_skills_for_project(
    found: list[skills.SkillSummary],
    project_path: str,
    extra_folders: list[str],
) -> list[skills.SkillSummary]:
    """Drop other projects' skills and recompute shadowing over visible entries."""
    visible = [
        item
        for item in found
        if _visible_to_project(item.scope, item.projects, project_path)
    ]
    agent_sources = {source: idx for idx, (_, source, _) in enumerate(skills.AGENT_SKILL_DIRS)}
    agent_dots = {dot: idx for idx, (dot, _, _) in enumerate(skills.AGENT_SKILL_DIRS)}
    real_extras = [
        os.path.realpath(str(Path(folder).expanduser()))
        for folder in extra_folders
        if folder.strip()
    ]

    def _root_rank(item: skills.SkillSummary) -> tuple[int, int, str]:
        scope_rank = 0 if item.scope == "project" else 1
        if item.source == "project":
            dot_rank = agent_dots.get(Path(item.path).parent.parent.name, len(agent_dots))
            return (scope_rank, dot_rank, item.path)
        base = len(agent_dots)
        if item.source == "hypergravity":
            return (scope_rank, base, item.path)
        if item.source in agent_sources:
            return (scope_rank, base + 1 + agent_sources[item.source], item.path)
        extra_base = base + 1 + len(agent_sources)
        for idx, extra_root in enumerate(real_extras):
            if item.path == extra_root or item.path.startswith(extra_root.rstrip("/\\" if os.name == "nt" else "/") + os.sep):
                return (scope_rank, extra_base + idx, item.path)
        return (scope_rank, extra_base + len(real_extras), item.path)

    ranked = sorted(visible, key=_root_rank)
    winners: dict[str, str] = {}
    rebuilt: list[skills.SkillSummary] = []
    for item in ranked:
        key = item.name.casefold()
        winner = winners.get(key)
        if winner is None:
            winners[key] = item.id
            rebuilt.append(item.model_copy(update={"shadowed_by": None}))
        else:
            rebuilt.append(item.model_copy(update={"shadowed_by": winner}))
    rebuilt.sort(
        key=lambda s: (
            0 if s.scope == "project" else 1,
            s.name.casefold(),
            s.shadowed_by is not None,
            s.source,
            s.path,
        )
    )
    return rebuilt


def _is_loopback_custom_url(url: str | None) -> bool:
    from .tools_store import _is_loopback_url

    return _is_loopback_url(url)

MODE_INSTRUCTIONS: dict[str, str] = {
    "ask": (
        "Mode: ASK (read-only Q&A). Mutating, shell, web, and external MCP tools "
        "(edit_file, write_file, run_command, web_search, web_fetch, call_tool) "
        "are disabled. Use read-only tools (list_dir, find_files, read_file, search_files, git_status, git_diff, "
        "describe_tool, use_skill) to inspect the workspace and answer the user's questions clearly."
    ),
    "plan": (
        "Mode: PLAN (read-only planning). Mutating, shell, web, and external MCP tools "
        "(edit_file, write_file, run_command, web_search, web_fetch, call_tool) "
        "are disabled. Inspect files with read-only tools, build and update a structured checklist via update_plan, "
        "report progress with update_focus, use ask_user if important decisions need clarification, and ask the user "
        "for confirmation before switching to Confirm or Auto mode to execute changes."
    ),
    "agent": (
        "Mode: AGENT (interactive work, shown to the user as Confirm). Read-only and coordination tools run automatically. "
        "File edits and writes pause for user approval unless auto-approve is enabled; shell commands always require approval. "
        "Use update_plan for multi-step work and update_focus to communicate your current activity."
    ),
    "auto": (
        "Mode: AUTO (autonomous workspace execution). Work independently. The helper reviews steps that need permission. "
        "Use update_plan and update_focus to keep the user informed, and ask_user only when blocked on an ambiguous requirement."
    ),
}


# Below this a prompt is read at once, and saying so would only flicker.
LONG_PROMPT_TOKENS = 3000
# How often the words for a tool call that is being written are looked at again.
DRAFT_CHECK_EVERY = 1.0
# LM Studio holds the text of a tool call back for some models and sends it in one piece at the
# end. After this many seconds without a word it is said, so that it does not look stuck.
DRAFT_SILENT_AFTER = 10.0
_DRAFT_PATH_RE = re.compile(r'"path"\s*:\s*"((?:[^"\\]|\\.)+)"')
_APP_TIMEOUT_RE = re.compile(
    r"(?:`lms [^`\n]+`|Loading [^\n]+) timed out after \d+ (?:h|min|s)(?: \d+ (?:min|s))?\."
)


def in_words(
    exc: BaseException,
    *,
    who: str = "LM Studio",
    action: str = "couldn’t complete the request",
    sanitize: Callable[[str], str] | None = None,
) -> str:
    """What went wrong, never empty. Many network errors come without a text of their own."""
    who_mid = who[:1].lower() + who[1:] if who.startswith("The ") else who
    if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
        return f"Couldn’t reach {who_mid}. Check that it’s running."  # words: draft
    raw = str(exc).strip()
    if sanitize is not None and raw:
        raw = sanitize(raw).strip()
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        if not raw:
            return f"{who} timed out. Try again."  # words: draft
        if _APP_TIMEOUT_RE.fullmatch(raw) and app_words.clean_error(raw) == raw:
            return raw
    if isinstance(exc, httpx.ReadError | httpx.RemoteProtocolError):
        return f"{who} disconnected mid-response. Try again."  # words: draft
    if not raw:
        return f"Unexpected error ({type(exc).__name__})."
    if isinstance(exc, (AgentProblem, GitProblem, EngineError, LMStudioError)):
        if exc.args and isinstance(exc.args[0], (i18n.Phrase, i18n.Word)) and exc.args[0] == raw:
            return exc.args[0]
        return raw
    if isinstance(exc, FileNotFoundError) and raw == "LM Studio `lms` command not found.":
        return raw
    cleaned = app_words.clean_error(raw)
    if limit_of(cleaned, "", "", []) is not None:
        return cleaned
    if raw in ("Loading was stopped.", "LM Studio stopped responding."):
        return raw
    return app_words.program_failed(
        f"{who} {action}.",  # words: draft
        raw,
        empty=f"{who} {action} and gave no details.",  # words: draft
    )


def draft_words(
    tool: str, arguments: str, silent_for: float = 0.0, *, who: str = "LM Studio"
) -> str:
    """What it is writing, from a tool call that is not finished yet."""
    if silent_for >= DRAFT_SILENT_AFTER and not arguments.strip():
        who_mid = who[:1].lower() + who[1:] if who.startswith("The ") else who
        what = {"run_command": "a command", "write_file": "a file", "edit_file": "a change"}
        return f"Writing {what.get(tool, 'the next step')}, {who_mid} sends it when done"
    found = _DRAFT_PATH_RE.search(arguments)
    name = found.group(1).rsplit("/", 1)[-1] if found else ""
    if tool == "run_command":
        return "Writing a command"
    if tool in ("write_file", "edit_file"):
        lines = arguments.count("\\n")
        words = f"Writing {name}" if name else "Writing a change"
        return f"{words}, {lines} lines" if lines > 1 else words
    return "Choosing the next step"


class StepResult(NamedTuple):
    """What one answer of the model asked for, and why it stopped writing."""

    tool_calls: list[AccumulatedToolCall]
    finish_reason: str | None


@dataclass
class PreparedTurn:
    """One model step prepared for the shared tool and approval loop."""

    events: Callable[[], AsyncIterator[StreamEvent]]
    status_detail: str = "Thinking"
    on_completed: Callable[[ChatMessage], None] | None = None


@dataclass
class ResolveOutcome:
    status: Literal["ok", "not_found", "conflict", "invalid"]
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def _host_os_label() -> str:
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform == "win32":
        return "Windows"
    if sys.platform.startswith("linux"):
        return "Linux"
    return "desktop"


def build_system_prompt(session: SessionSummary) -> str:
    """For LM Studio. What our own engines get is in `conversation.py`."""
    strength = REASONING_STRENGTH_MAP.get(
        session.reasoning_effort, REASONING_STRENGTH_MAP["medium"]
    )
    mode_note = MODE_INSTRUCTIONS.get(session.agent_mode, MODE_INSTRUCTIONS["agent"])
    return (
        f"Reasoning strength: {strength}.\n\n"
        f"You are Hypergravity, a local-first agentic coding and {_host_os_label()} workspace assistant.\n"
        f"Active workspace directory: {session.workspace_path}\n"
        f"{mode_note}\n\n"
        "Guidelines:\n"
        "- All file paths are resolved relative to the active workspace directory.\n"
        "- Use read-only tools (list_dir, find_files, read_file, search_files, git_status, git_diff) to inspect before editing.\n"
        "- Use update_plan to maintain a clear checklist and update_focus to update the live status pill.\n"
        "- Use ask_user when you need an explicit decision from the user.\n"
        "- Use ask_for_key when you need a secret or API key from the user; it goes straight to .env.\n"
        "- Use edit_file for surgical changes, write_file for new or full files, and run_command for shell tasks.\n"
        "- Keep answers clear, concise, and grounded in actual tool outputs."
    )


def _steady(before: float, measured: float) -> float:
    """In steps. If it moved a little each time, the place where a long conversation is cut would
    move too, and the model would have to read everything again."""
    seen = min(3.0, max(0.7, math.ceil(measured * 10) / 10))
    return seen if seen > before or seen < before - 0.2 else before


def parse_atem_fallback_tool_calls(
    content: str,
) -> tuple[str, list[AccumulatedToolCall]]:
    """Parse `<atem:function_calls>` ONLY when the entire trimmed content is a dedicated block.

    Prose replies and fenced markdown code examples are kept completely inert.
    """
    if not content or "function_calls>" not in content.lower():
        return content, []

    stripped = content.strip()
    if "```" in stripped or "~~~" in stripped:
        return content, []

    block_match = _ATEM_DEDICATED_RE.match(stripped)
    if not block_match:
        return content, []

    block_body = block_match.group(1)
    parsed: list[AccumulatedToolCall] = []

    for inv_match in _ATEM_INVOKE_RE.finditer(block_body):
        tool_name = inv_match.group(1).strip()
        if tool_name not in ALL_TOOLS | COMPUTER_TOOLS:
            return content, []
        inv_body = inv_match.group(2)
        params: dict[str, Any] = {}
        for param_match in _ATEM_PARAM_RE.finditer(inv_body):
            p_name = param_match.group(1).strip()
            p_val: Any = param_match.group(2)
            if p_val.startswith("\n") and p_val.endswith("\n"):
                p_val = p_val[1:-1]
            if p_name in _INT_PARAM_NAMES:
                try:
                    p_val = int(str(p_val).strip())
                except ValueError:
                    return content, []
            elif p_name in _JSON_PARAM_NAMES:
                try:
                    p_val = json.loads(str(p_val).strip())
                except json.JSONDecodeError:
                    return content, []
            params[p_name] = p_val

        if not params and inv_body.strip().startswith("{"):
            try:
                loaded_json = json.loads(inv_body.strip())
                if isinstance(loaded_json, dict):
                    params = loaded_json
                else:
                    return content, []
            except json.JSONDecodeError:
                return content, []

        try:
            validated = validate_tool_arguments(tool_name, params)
        except ValueError:
            return content, []

        parsed.append(
            AccumulatedToolCall(
                id=f"call_atem_{uuid.uuid4().hex[:12]}",
                name=tool_name,
                arguments_json=json.dumps(validated),
            )
        )

    if not parsed:
        return content, []

    return "", parsed


class _Subscriber:
    """Bounded per-WebSocket send queue with send timeout so slow clients never block others."""

    def __init__(
        self,
        session_id: str,
        ws: WebSocket,
        on_dead: Any,
        maxsize: int = SUBSCRIBER_QUEUE_MAXSIZE,
    ) -> None:
        self.session_id = session_id
        self.ws = ws
        self.locale = i18n.CURRENT_LOCALE.get()
        self.on_dead = on_dead
        self.use_text = isinstance(ws, WebSocket)
        self.queue: asyncio.Queue[dict[str, Any] | str] = asyncio.Queue(maxsize=maxsize)
        self.closed = False
        self._task: asyncio.Task[None] = asyncio.create_task(
            self._pump(), name=f"hg-ws-pump-{session_id}"
        )

    async def _pump(self) -> None:
        try:
            while not self.closed:
                event = await self.queue.get()
                try:
                    send = (
                        self.ws.send_text(event)
                        if isinstance(event, str)
                        else self.ws.send_json(event)
                    )
                    await asyncio.wait_for(
                        send,
                        timeout=SUBSCRIBER_SEND_TIMEOUT_SECONDS,
                    )
                except Exception:
                    self.closed = True
                    self.on_dead(self.session_id, self.ws)
                    try:
                        await self.ws.close(code=1013)
                    except Exception:
                        pass
                    return
        except asyncio.CancelledError:
            return

    def enqueue(self, event: dict[str, Any], *, text: str | None = None) -> bool:
        if self.closed:
            return False
        payload: dict[str, Any] | str = (
            (text if text is not None else json.dumps(event, separators=(",", ":"), ensure_ascii=False))
            if self.use_text
            else event
        )
        try:
            self.queue.put_nowait(payload)
            return True
        except asyncio.QueueFull:
            self.closed = True
            self._task.cancel()
            return False

    def stop(self) -> None:
        self.closed = True
        if not self._task.done():
            self._task.cancel()


class SessionBroadcaster:
    """Manages active WebSocket subscribers per session with bounded non-blocking fan-out."""

    def __init__(self) -> None:
        self._subscribers: dict[str, dict[WebSocket, _Subscriber]] = {}
        # Hears every event before the clients do, also when there are none.
        self.on_event: Callable[[str, dict[str, Any]], None] = lambda session_id, event: None
        # What a newly connected socket needs to know right away.
        self.on_connect: Callable[[str], list[dict[str, Any]]] = lambda session_id: []
        # Takes the values of `.env` out of everything that is said.
        self.nets: Nets | None = None

    def has_listeners(self, session_id: str) -> bool:
        return bool(self._subscribers.get(session_id))

    def connect(self, session_id: str, ws: WebSocket) -> None:
        subs = self._subscribers.setdefault(session_id, {})
        existing = subs.get(ws)
        if existing is not None:
            existing.stop()
        sub = _Subscriber(session_id, ws, self.disconnect)
        subs[ws] = sub
        for event in self.on_connect(session_id):
            sub.enqueue(event if self.nets is None else self.nets.out_of(session_id, event))

    def set_locale(self, session_id: str, ws: WebSocket, locale: str) -> None:
        if sub := self._subscribers.get(session_id, {}).get(ws):
            sub.locale = i18n.language(locale)

    def initial_work(self, session_id: str, ws: WebSocket, work: dict[str, Any]) -> None:
        if sub := self._subscribers.get(session_id, {}).get(ws):
            event = {"type": "work_updated", "work": work}
            sub.enqueue(event if self.nets is None else self.nets.out_of(session_id, event))

    async def send_to(self, session_id: str, ws: WebSocket, event: dict[str, Any]) -> None:
        """Scrubs and enqueues a unicast event on one subscriber's pump to avoid concurrent sends."""
        sub = self._subscribers.get(session_id, {}).get(ws)
        if sub is None:
            return
        scrubbed = event if self.nets is None else self.nets.out_of(session_id, event)
        if not sub.enqueue(scrubbed):
            self.disconnect(session_id, ws)
            try:
                await ws.close(code=1013)
            except Exception:
                pass
            return
        await asyncio.sleep(0)

    def disconnect(self, session_id: str, ws: WebSocket) -> None:
        subs = self._subscribers.get(session_id)
        if not subs:
            return
        sub = subs.pop(ws, None)
        if sub is not None:
            sub.stop()
        if not subs:
            self._subscribers.pop(session_id, None)

    async def broadcast(self, session_id: str, event: dict[str, Any]) -> None:
        for told in [event] if self.nets is None else list(self.nets.events(session_id, event)):
            await self._send(session_id, told)

    async def broadcast_work(
        self, session_id: str, event: dict[str, Any], render: Callable[[], dict[str, Any]]
    ) -> None:
        variants = {}
        for tag in {sub.locale for sub in self._subscribers.get(session_id, {}).values()} - {"en"}:
            with i18n.locale(tag):
                localized = {"type": "work_updated", "work": render()}
                variants[tag] = localized if self.nets is None else self.nets.out_of(session_id, localized)
        for told in [event] if self.nets is None else list(self.nets.events(session_id, event)):
            await self._send(session_id, told, variants if told.get("type") == "work_updated" else None)

    async def _send(
        self, session_id: str, event: dict[str, Any], variants: dict[str, dict[str, Any]] | None = None
    ) -> None:
        self.on_event(session_id, event)
        subs = list(self._subscribers.get(session_id, {}).values())
        if not subs:
            return
        serialized_default: str | None = None
        serialized_variants: dict[str, str] = {}
        dead: list[WebSocket] = []
        for sub in subs:
            payload = variants.get(sub.locale, event) if variants else event
            text: str | None = None
            if sub.use_text:
                if variants and sub.locale in variants:
                    text = serialized_variants.get(sub.locale)
                    if text is None:
                        text = serialized_variants[sub.locale] = json.dumps(
                            payload, separators=(",", ":"), ensure_ascii=False
                        )
                else:
                    if serialized_default is None:
                        serialized_default = json.dumps(
                            event, separators=(",", ":"), ensure_ascii=False
                        )
                    text = serialized_default
            if not sub.enqueue(payload, text=text):
                dead.append(sub.ws)
        for ws in dead:
            self.disconnect(session_id, ws)
            try:
                await ws.close(code=1013)
            except Exception:
                pass
        # Yield once so healthy local subscribers can flush promptly in FIFO order.
        await asyncio.sleep(0)

    async def broadcast_all(self, event: dict[str, Any]) -> None:
        """What concerns every open session, for example a model that is being fetched."""
        for session_id in list(self._subscribers):
            await self.broadcast(session_id, event)

    def close_all(self) -> None:
        for subs in list(self._subscribers.values()):
            for sub in list(subs.values()):
                sub.stop()
        self._subscribers.clear()


@dataclass
class _WaiterEntry:
    future: asyncio.Future[str]
    session_id: str
    run_id: str
    folder: str = ""


class ApprovalManager:
    """Coordinates pending tool approvals via asyncio.Future keyed by approval_id."""

    def __init__(self) -> None:
        self._waiters: dict[str, _WaiterEntry] = {}

    def folder_of(self, approval_id: str) -> str:
        entry = self._waiters.get(approval_id)
        return entry.folder if entry else ""

    def register(self, approval: ApprovalRequest, *, run_id: str, folder: str = "") -> asyncio.Future[str]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._waiters[approval.id] = _WaiterEntry(
            future=fut, session_id=approval.session_id, run_id=run_id, folder=folder
        )
        return fut

    def has_live_waiter(
        self, approval_id: str, session_id: str | None = None
    ) -> tuple[bool, str | None]:
        entry = self._waiters.get(approval_id)
        if entry is None or entry.future.done():
            return False, None
        if session_id is not None and entry.session_id != session_id:
            return False, None
        return True, entry.run_id

    def resolve_future(self, approval_id: str, decision: str) -> bool:
        entry = self._waiters.pop(approval_id, None)
        if entry is not None and not entry.future.done():
            entry.future.set_result(decision)
            return True
        return False

    def cleanup(self, approval_id: str) -> bool:
        return self._waiters.pop(approval_id, None) is not None

    def cancel_for_session(self, session_id: str) -> list[str]:
        cancelled: list[str] = []
        for aid, entry in list(self._waiters.items()):
            if entry.session_id == session_id:
                self._waiters.pop(aid, None)
                cancelled.append(aid)
                if not entry.future.done():
                    entry.future.cancel()
        return cancelled

    def invalidate_for_session(self, session_id: str, *, keep: set[str] | None = None) -> list[str]:
        invalidated: list[str] = []
        for aid, entry in list(self._waiters.items()):
            if entry.session_id == session_id and (not keep or aid not in keep):
                self._waiters.pop(aid, None)
                invalidated.append(aid)
                if not entry.future.done():
                    entry.future.set_result(_APPROVAL_INVALIDATED)
        return invalidated


class QuestionManager:
    """Coordinates pending interactive `ask_user` questions via asyncio.Future."""

    def __init__(self) -> None:
        self._waiters: dict[str, _WaiterEntry] = {}

    def register(self, question: UserQuestion, *, run_id: str) -> asyncio.Future[str]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._waiters[question.id] = _WaiterEntry(
            future=fut, session_id=question.session_id, run_id=run_id
        )
        return fut

    def has_live_waiter(
        self, question_id: str, session_id: str | None = None
    ) -> tuple[bool, str | None]:
        entry = self._waiters.get(question_id)
        if entry is None or entry.future.done():
            return False, None
        if session_id is not None and entry.session_id != session_id:
            return False, None
        return True, entry.run_id

    def resolve_future(self, question_id: str, answer: str) -> bool:
        entry = self._waiters.pop(question_id, None)
        if entry is not None and not entry.future.done():
            entry.future.set_result(answer)
            return True
        return False

    def cleanup(self, question_id: str) -> None:
        self._waiters.pop(question_id, None)

    def cancel_for_session(self, session_id: str) -> list[str]:
        cancelled: list[str] = []
        for qid, entry in list(self._waiters.items()):
            if entry.session_id == session_id:
                self._waiters.pop(qid, None)
                cancelled.append(qid)
                if not entry.future.done():
                    entry.future.cancel()
        return cancelled


@dataclass(frozen=True)
class AudioPayload:
    """Validated recorded audio clip metadata and decoded bytes kept in memory only."""

    clip: AudioClip
    # Excluded from repr so raw audio bytes never reach logs or tracebacks.
    data: bytes = field(repr=False)


def _jsonable_items(items: Any) -> Any:
    if isinstance(items, (list, tuple)):
        return [
            item.model_dump(mode="json") if isinstance(item, BaseModel) else item
            for item in items
        ]
    return items


def _message_frame(
    content: str,
    images: Any,
    audio: Any,
    pins: Any,
    attachments: Any,
) -> dict[str, Any]:
    frame: dict[str, Any] = {"content": content, "images": images or []}
    if audio is not None:
        frame["audio"] = audio
    if pins is not None:
        frame["pins"] = _jsonable_items(pins)
    if attachments is not None:
        frame["attachments"] = _jsonable_items(attachments)
    return frame


def check_frame_size(payload: dict[str, Any]) -> int:
    """Return UTF-8 serialized JSON byte size, raising ValueError over 12 MB."""
    try:
        encoded = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(app_words.MESSAGE_INVALID) from exc
    size = len(encoded)
    if size > MAX_WS_FRAME_BYTES:
        raise ValueError(app_words.MESSAGE_TOO_LARGE)
    return size


def parse_audio_clip(raw: Any) -> AudioPayload:
    """Validate and decode an incoming WebSocket `audio` payload into metadata and bytes."""
    if not isinstance(raw, dict):
        raise ValueError(app_words.AUDIO_INVALID)

    raw_id = raw.get("id")
    if raw_id is None:
        clip_id = str(uuid.uuid4())
    elif isinstance(raw_id, str):
        clip_id = raw_id
        if not _AUDIO_ID_RE.fullmatch(clip_id):
            raise ValueError(app_words.AUDIO_INVALID)
    else:
        raise ValueError(app_words.AUDIO_INVALID)

    raw_mime = raw.get("mime")
    base_mime: str | None = None
    if raw_mime is not None:
        if not isinstance(raw_mime, str):
            raise ValueError(app_words.AUDIO_BAD_FORMAT)
        base_mime = raw_mime.split(";", 1)[0].strip().lower()
        if base_mime not in SUPPORTED_AUDIO_MIMES:
            raise ValueError(app_words.AUDIO_BAD_FORMAT)

    raw_data = raw.get("data")
    if not isinstance(raw_data, str):
        raise ValueError(app_words.AUDIO_INVALID)

    if raw_data.lstrip().lower().startswith("data:"):
        match = _AUDIO_DATA_URL_RE.match(raw_data.strip())
        if match is None:
            raise ValueError(app_words.AUDIO_INVALID)
        url_mime = match.group(1).strip().lower()
        if url_mime not in SUPPORTED_AUDIO_MIMES:
            raise ValueError(app_words.AUDIO_BAD_FORMAT)
        if base_mime is not None and base_mime != url_mime:
            raise ValueError(app_words.AUDIO_BAD_FORMAT)
        effective_mime = url_mime
        b64_text = match.group(2)
    else:
        if base_mime is None:
            raise ValueError(app_words.AUDIO_BAD_FORMAT)
        effective_mime = base_mime
        b64_text = raw_data

    raw_duration = raw.get("duration_seconds")
    if raw_duration is None:
        duration_seconds = 0.0
    elif isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
        raise ValueError(app_words.AUDIO_INVALID)
    elif isinstance(raw_duration, int):
        # Compare huge integers before float() so OverflowError never drops the socket.
        if raw_duration < 0:
            raise ValueError(app_words.AUDIO_INVALID)
        if raw_duration > MAX_AUDIO_DURATION_SECONDS:
            raise ValueError(app_words.AUDIO_CLIP_TOO_LONG)
        duration_seconds = float(raw_duration)
    else:
        duration_seconds = float(raw_duration)
        if not math.isfinite(duration_seconds) or duration_seconds < 0.0:
            raise ValueError(app_words.AUDIO_INVALID)
        if duration_seconds > MAX_AUDIO_DURATION_SECONDS:
            raise ValueError(app_words.AUDIO_CLIP_TOO_LONG)

    raw_size = raw.get("size_bytes")
    if raw_size is not None:
        if isinstance(raw_size, bool) or not isinstance(raw_size, int) or raw_size < 0:
            raise ValueError(app_words.AUDIO_INVALID)
        if raw_size > MAX_AUDIO_BYTES:
            raise ValueError(app_words.AUDIO_CLIP_TOO_LARGE)

    compact = "".join(b64_text.split())
    if not compact:
        raise ValueError(app_words.AUDIO_INVALID)
    # Reject oversized base64 before decoding into memory.
    if len(compact) > MAX_AUDIO_BASE64_CHARS:
        raise ValueError(app_words.AUDIO_CLIP_TOO_LARGE)
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(app_words.AUDIO_INVALID) from exc
    if not decoded:
        raise ValueError(app_words.AUDIO_INVALID)
    if len(decoded) > MAX_AUDIO_BYTES:
        raise ValueError(app_words.AUDIO_CLIP_TOO_LARGE)

    return AudioPayload(
        clip=AudioClip(
            id=clip_id,
            mime=effective_mime,
            duration_seconds=duration_seconds,
            size_bytes=len(decoded),
        ),
        data=decoded,
    )


def _accepts_kwarg(fn: Any, name: str) -> bool:
    if fn is None:
        return False
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    param = sig.parameters.get(name)
    if param is not None:
        return param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _driver_supports_audio(driver: Any) -> bool:
    return bool(getattr(driver, "supports_audio", False)) and _accepts_kwarg(
        getattr(driver, "prompt", None), "audio"
    )


class _AudioDriverProxy:
    """Forwards decoded audio bytes for the current turn into a supporting driver."""

    def __init__(
        self,
        driver: Any,
        runner: AgentRunner,
        session_id: str,
        agents_proxy: _AudioAgentsProxy,
    ) -> None:
        self._driver = driver
        self._runner = runner
        self._session_id = session_id
        self._agents_proxy = agents_proxy

    def __getattr__(self, name: str) -> Any:
        return getattr(self._driver, name)

    @property
    def ref(self) -> str | None:
        return self._driver.ref

    @ref.setter
    def ref(self, value: str | None) -> None:
        self._driver.ref = value

    async def prompt(self, text: str, images: list[str]) -> Any:
        audio = self._runner._turn_audio_for_nonlocal(self._session_id)
        if audio:
            fresh = await self._runner.db.get_session(self._session_id)
            if (
                fresh is None
                or not _driver_supports_audio(self._driver)
                or not await self._runner._session_accepts_audio(fresh.for_turn(self._runner._rt(self._session_id).worker))
            ):
                self._agents_proxy.suppress_recheck()
                raise AgentProblem(app_words.AUDIO_UNSUPPORTED)
            return await self._driver.prompt(text, images, audio=audio)
        return await self._driver.prompt(text, images)


class _AudioAgentsProxy:
    def __init__(
        self, agents: Any, runner: AgentRunner, session_id: str, run_id: str
    ) -> None:
        self._agents = agents
        self._runner = runner
        self._session_id = session_id
        self._run_id = run_id
        self._skip_recheck = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._agents, name)

    def suppress_recheck(self) -> None:
        self._skip_recheck = True

    def recheck(self, agent_id: str) -> None:
        if self._skip_recheck:
            self._skip_recheck = False
            return
        self._agents.recheck(agent_id)

    async def driver(self, agent_id: str, turn: Any, ref: str | None) -> Any:
        drv = await self._agents.driver(agent_id, turn, ref)
        try:
            supports_audio = _driver_supports_audio(drv)
            rt = self._runner._rt(self._session_id)
            async with rt.lock:
                if rt.active_run_id == self._run_id and rt.stopping_run_id != self._run_id:
                    rt.active_driver_supports_audio = supports_audio
            if self._runner._turn_audio_for_nonlocal(self._session_id):
                fresh = await self._runner.db.get_session(self._session_id)
                if (
                    not supports_audio
                    or fresh is None
                    or not await self._runner._session_accepts_audio(fresh.for_turn(self._runner._rt(self._session_id).worker))
                ):
                    self.suppress_recheck()
                    raise AgentProblem(app_words.AUDIO_UNSUPPORTED)
            return _AudioDriverProxy(drv, self._runner, self._session_id, self)
        except BaseException:
            await asyncio.shield(drv.close())
            raise


class _AudioRunnerProxy:
    def __init__(self, runner: AgentRunner, session_id: str, run_id: str) -> None:
        self._runner = runner
        self._run_id = run_id
        self.agents = _AudioAgentsProxy(runner.agents, runner, session_id, run_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._runner, name)

    async def _drain_steers(self, session_id: str) -> list[ChatMessage]:
        try:
            return await self._runner._drain_steers(session_id, run_id=self._run_id)
        except AgentProblem as exc:
            if exc.args and i18n.has_key(exc.args[0], "AUDIO_UNSUPPORTED"):
                self.agents.suppress_recheck()
            raise


@dataclass(frozen=True)
class _RunUsage:
    tokens: tuple[int | None, int | None, int | None] = (None, None, None)
    five_hours: float | None = None
    week: float | None = None
    worker: TurnWorker | None = None


@dataclass
class _SessionRuntime:
    timeline: Timeline | None = None
    saved_before: str | None = None
    extra_files: int = 0
    own_temp: dict[str, tuple[int, int]] = field(default_factory=dict)
    worker: TurnWorker | None = None
    # A change of agent starts a new run. Later messages keep their place behind it.
    # What a Stop left unsent, in the order it was written, with its recordings.
    held: list[QueuedSteer] = field(default_factory=list)
    held_audio: dict[str, list[AudioPayload]] = field(default_factory=dict)
    following: list[QueuedSteer] = field(default_factory=list)
    following_audio: dict[str, AudioPayload] = field(default_factory=dict)

    def take_following(self) -> list[QueuedSteer]:
        pending, self.following = self.following, []
        self.following_audio.clear()
        return pending

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    saving_steers: dict[str, QueuedSteer] = field(default_factory=dict)
    steers_saved: asyncio.Condition = field(init=False)
    run_idle: asyncio.Event = field(default_factory=asyncio.Event)
    settings_changed: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.steers_saved = asyncio.Condition(self.lock)
        self.run_idle.set()

    def sync_idle(self) -> None:
        if self.active_run_id is None and (self.active_task is None or self.active_task.done()):
            self.run_idle.set()
        else:
            self.run_idle.clear()

    active_run_id: str | None = None
    widget_run: str | None = None
    widget_key: str = field(default="", repr=False)
    active_task: asyncio.Task[None] | None = None
    stopping_run_id: str | None = None
    active_step_task: asyncio.Task[Any] | None = None
    active_step_gen: int = 0
    interrupted_step_gen: int = 0
    pending_interrupt: bool = False
    active_state: str = "idle"
    active_detail: str = ""
    active_started_at: str | None = None
    policy_revision: int = 0
    session_policy_revision: int = 0
    native_questions: set[str] = field(default_factory=set)
    model_revision: int = 0
    in_flight_commit: asyncio.Task[Any] | None = None
    steer_queue: list[QueuedSteer] = field(default_factory=list)
    # Include the scrubbed pins in both live events and queue snapshots.
    steer_pins: dict[str, list[PreviewPin]] = field(default_factory=dict)
    pending_steer_audio: dict[str, list[AudioPayload]] = field(default_factory=dict)
    pending_audio: dict[str, list[AudioPayload]] = field(default_factory=dict)
    active_turn_audio: list[AudioPayload] = field(default_factory=list)
    active_driver_supports_audio: bool | None = None
    # How many tokens its conversation really has for each one that is estimated.
    stretch: float = 1.0
    # The last single invocation for this session, never a sum across steps or sessions.
    context_reading: tuple[str, str | None, str, int] | None = None
    run_tokens_in: int = 0
    run_tokens_cached: int = 0
    run_tokens_out: int = 0
    run_saw_usage: bool = False
    last_run_tokens: int = 0
    last_run_saw_usage: bool = False
    guard: SessionGuard | None = None
    guard_run_id: str | None = None
    guard_agent_id: str | None = None
    guard_baseline: dict[str, FileEntry] = field(default_factory=dict)
    # Copies of files that were about to be emptied, by file name.
    kept_before: dict[str, str] = field(default_factory=dict)
    initial_limits: dict[tuple[str, float], float] = field(default_factory=dict)
    guard_tripped: Guard | None = None
    guard_trip_run_id: str | None = None
    guard_cancelled_secrets: list[str] = field(default_factory=list)
    guard_watch_task: asyncio.Task[None] | None = None


def _invalid_pin_message(exc: ValidationError) -> str:
    """Describe a rejected pin without echoing raw input values."""
    first = exc.errors()[0] if exc.errors() else None
    if first is None:
        return "Invalid preview pin."
    parts = [
        str(part)
        for part in first.get("loc", ())
        if isinstance(part, int) or part in PreviewPin.model_fields
    ]
    return f"Invalid preview pin field: {'.'.join(parts)}." if parts else "Invalid preview pin."


_PINS_SCAN_FAILED_ERROR = "Couldn’t check preview pins for secrets. Try again."  # words: draft
_ATTACHMENTS_SCAN_FAILED_ERROR = (
    "Couldn’t check attachments for secrets. Try again."  # words: draft
)


def _invalid_attachment_message(exc: ValidationError) -> str:
    """Describe a rejected attachment without echoing raw input values."""
    first = exc.errors()[0] if exc.errors() else None
    if first is None:
        return "Invalid message attachment."  # words: draft
    parts = [
        str(part)
        for part in first.get("loc", ())
        if isinstance(part, int) or part in MessageAttachment.model_fields
    ]
    return (
        f"Invalid message attachment field: {'.'.join(parts)}."  # words: draft
        if parts
        else "Invalid message attachment."  # words: draft
    )


def _validate_raw_attachments(
    attachments: Sequence[MessageAttachment | dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Validate fields without cutting `text` so secrets crossing 16 KB stay scrubbable."""
    out: list[dict[str, Any]] = []
    left = {"window": MAX_MESSAGE_ATTACHMENTS, "file": MAX_GIVEN_FILES}
    for raw in attachments or []:
        kind = raw.kind if isinstance(raw, MessageAttachment) else raw.get("kind", "window") if isinstance(raw, dict) else None
        if left.get(str(kind), 1) <= 0:
            continue
        if isinstance(raw, MessageAttachment):
            data = raw.model_dump()
        elif isinstance(raw, dict) and kind == "file":
            # An app names a file that it has sent. Where it lies then is for the helper to say.
            named = GivenFile.model_validate(raw)
            data = {"kind": "file", "id": named.id, "title": named.title, "source": "", "text": "", "size": 0}
        elif isinstance(raw, dict):
            MessageAttachment.model_validate({**raw, "text": ""})
            raw_text = raw.get("text", "")
            if not isinstance(raw_text, str):
                MessageAttachment.model_validate(raw)
            data = {
                "kind": str(raw.get("kind", "window")),
                "title": str(raw.get("title", "")),
                "source": str(raw.get("source", "")),
                "text": raw_text,
            }
        else:
            MessageAttachment.model_validate(raw)
            continue
        left[data["kind"]] -= 1
        out.append(data)
    return out


class AgentRunner:
    """Executes multi-step agent sessions with streaming, steering, tools, approvals, and questions."""

    def __init__(
        self,
        *,
        db: Database,
        lmstudio: LMStudioClient,
        broadcaster: SessionBroadcaster,
        approvals: ApprovalManager,
        questions: QuestionManager | None = None,
        agents: AgentCatalog | None = None,
    ) -> None:
        self.db = db
        self.agents = agents or AgentCatalog()
        self.lmstudio = lmstudio
        self.broadcaster = broadcaster
        self.approvals = approvals
        self.questions = questions or QuestionManager()
        # Set by the server. Without it nobody works in other apps.
        self.computer: Computer | None = None
        self.places: PlaceRegistry | None = None
        self.widget_port = 0
        self._runtimes: dict[str, _SessionRuntime] = {}
        self._disk_inputs: dict[str, Callable[[], Awaitable[None]]] = {}
        self._load_tasks: dict[str, asyncio.Task[None]] = {}
        self._vision_cache: dict[str, bool] = {}
        self._closing: set[asyncio.Task[None]] = set()
        self._finishing: dict[asyncio.Task[None], str] = {}
        self._rule_sessions: set[str] = set()
        self.night_tracks: Callable[[str], bool] = lambda _: False
        # Takes notes on what each session changes, when there is one.
        self.keeper: WorkKeeper | None = None
        # Keeps encrypted snapshots of files with keys before each run, when there is one.
        self.losses: Losses | None = None
        # Open requests for keys from agents, when there is one.
        self.asked: secret_asked.Asked | None = None
        # Web settings, MCP servers, and skills registry, when there is one.
        self.tools: ToolsStore | None = None
        self.propose_rule: Callable[[str, dict[str, Any]], Awaitable[str]] | None = None
        # Pinned (server_fingerprint, client) for pending call_tool approvals.
        self._mcp_approval_pins: dict[str, tuple[str, Any]] = {}
        # No value of a file with keys gets to the apps or into the database, whoever has said it.
        self.nets = broadcaster.nets = Nets()
        db.without_values = self.nets.out_of
        self.outcomes = Outcomes(db)
        self.own_folders = OwnFolders(db)
        self.early = EarlyStart(self)
        self.given = Given(db)
        self.helping = Helping(self)
        # Optional provider for user-configured guard thresholds (defaults until l5-1 is connected).
        self.guard_settings_provider: Callable[[], Any] | None = None

    def guard_settings(self) -> GuardSettings:
        """Return active stop-guard thresholds, defaulting when user settings are unavailable."""
        provider = self.guard_settings_provider
        if callable(provider):
            try:
                value = provider()
                if isinstance(value, GuardSettings):
                    return value
                if isinstance(value, dict):
                    return GuardSettings.model_validate(value)
            except Exception:
                logger.warning("Could not read configured guard settings; using defaults.")
        return GuardSettings()

    def is_guard_saved(self, session_id: str) -> bool:
        """Whether an undo snapshot exists for the current run."""
        if self.keeper is None:
            return False
        record = self.keeper.record_of(session_id)
        return bool(record is not None and record.can_go_back)

    def _measured_limits(self, agent_id: str) -> dict[tuple[str, float], float]:
        pacer = getattr(self.agents, "pacer", None)
        if pacer is None:
            return {}
        now = time.time()
        return {
            (reading["name"], reading["resets_at"]): float(reading["used"])
            for reading in pacer.readings(agent_id, now)
            if reading["resets_at"] and reading["name"] in ("5 hours", "Week")
        }

    def guard_trip_of(self, session_id: str, run_id: str) -> Guard | None:
        rt = self._runtimes.get(session_id)
        if rt is None or rt.guard_trip_run_id != run_id:
            return None
        return rt.guard_tripped

    def has_guard_trip(self, session_id: str, run_id: str) -> bool:
        return self.guard_trip_of(session_id, run_id) is not None

    def guard_line(self, session_id: str, guard: Guard) -> str:
        """Format a guard stop using the same line helper as `work.py`."""
        record = (
            self.keeper.record_of(session_id) if self.keeper is not None else None
        ) or WorkRecord(can_go_back=guard.saved)
        return line_of(self.nets.out_of(session_id, render_guard(guard, record, {}).line))

    async def _start_guard(self, session: SessionSummary, run_id: str) -> Guard | None:
        rt = self._rt(session.id)
        settings = self.guard_settings()
        saved = self.is_guard_saved(session.id)
        guard = SessionGuard(
            settings,
            saved=saved,
            workspace=session.workspace_path,
            free_disk=lambda path: guards.free_disk_gb(path),
        )
        baseline = await asyncio.to_thread(scan_file_baseline, session.workspace_path, settings)
        rt.guard = guard
        rt.guard_run_id = run_id
        rt.guard_agent_id = session.agent_id
        rt.initial_limits = self._measured_limits(session.agent_id) if session.agent_id != LOCAL_AGENT else {}
        rt.guard_baseline = baseline
        if session.agent_id != LOCAL_AGENT:
            for sid, other in self._runtimes.items():
                if (
                    sid != session.id
                    and other.guard is not None
                    and other.guard_run_id is not None
                    and other.guard_agent_id == session.agent_id
                ):
                    other.initial_limits.clear()
                    rt.initial_limits.clear()
        rt.guard_tripped = None
        rt.guard_trip_run_id = None
        if rt.guard_watch_task is not None and not rt.guard_watch_task.done():
            rt.guard_watch_task.cancel()
        rt.guard_watch_task = asyncio.create_task(
            self._watch_guard(session.id, run_id),
            name=f"hg-guard-{session.id}",
        )
        return guard.check_disk()

    async def _stop_guard(self, session_id: str, run_id: str) -> None:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return
        task = rt.guard_watch_task if rt.guard_run_id == run_id else None
        if task is not None:
            rt.guard_watch_task = None
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        if rt.guard_run_id == run_id:
            rt.guard = None
            rt.guard_run_id = None
            rt.guard_agent_id = None
            rt.guard_baseline = {}
            rt.initial_limits.clear()

    async def _watch_guard(self, session_id: str, run_id: str) -> None:
        """A full disk is noticed also in the middle of a long command."""
        try:
            while True:
                await asyncio.sleep(_GUARD_POLL_SECONDS)
                rt = self._runtimes.get(session_id)
                if rt is None or rt.guard is None or rt.guard_run_id != run_id:
                    return
                if rt.guard_tripped is not None or rt.stopping_run_id is not None:
                    return
                if (tripped := rt.guard.check_disk()) is not None:
                    await self.trip_guard(session_id, run_id, tripped, cancel_run=True)
                    return
        except asyncio.CancelledError:
            return

    async def _watch_circles(
        self, session_id: str, run_id: str, assistant_msg: ChatMessage, tc: ToolCallItem, seconds: float
    ) -> None:
        """Count a finished step of a model on this Mac. A note goes to the model with the step's result,
        and only after several notes the work ends."""
        rt = self._runtimes.get(session_id)
        if rt is None or rt.guard is None or rt.guard_run_id != run_id:
            return
        marks = self.computer.window_marks(session_id) if self.computer else None
        stuck = rt.guard.record_step(
            tc.name, tc.arguments_json or "", tc.output or "", failed=tc.status != "completed",
            seconds=seconds, mark=str(marks or ""),
        )
        if stuck is None:
            return
        if stuck.guard is not None:
            await self.trip_guard(session_id, run_id, stuck.guard, cancel_run=False)
            return
        note = (ERROR_NOTE if stuck.error else CIRCLE_NOTE).format(times=stuck.times)
        await self._add_to_step(session_id, assistant_msg, tc, note)

    async def _add_to_step(
        self, session_id: str, assistant_msg: ChatMessage, tc: ToolCallItem, line: str
    ) -> None:
        tc.output = f"{tc.output}\n\n{line}" if tc.output else line
        await self.db.update_message(assistant_msg)
        await self.broadcaster.broadcast(
            session_id,
            {"type": "tool_call_updated", "message_id": assistant_msg.id, "tool_call": tc.model_dump()},
        )

    def check_guard_disk(self, session_id: str, run_id: str) -> Guard | None:
        rt = self._runtimes.get(session_id)
        if rt is None or rt.guard is None or rt.guard_run_id != run_id:
            return None
        return rt.guard.check_disk()

    def keep_before(self, session_id: str, folder: str, path: str, data: bytes | None = None) -> str:
        """Keep the text a large file had before it is emptied, also where no snapshot holds it (an ignored
        or a very large file, a folder that cannot be noted). Empty when it was not kept: keys and passwords
        are never copied to another place."""
        try:
            if data is None:
                data = (Path(folder) / path).read_bytes()
            if git_work.looks_secret(path) or has_secret(data.decode("utf-8", errors="replace")):
                return ""
            place = self.db.db_path.parent / "kept_before" / session_id
            place.mkdir(mode=0o700, parents=True, exist_ok=True)
            copy = place / f"{uuid.uuid4().hex[:8]}-{Path(path).name}"
            with os.fdopen(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                out.write(data)
        except OSError as exc:
            logger.warning("Could not keep a file from before (%s)", type(exc).__name__)
            return ""
        self._rt(session_id).kept_before[str((Path(folder) / path).resolve())] = str(copy)
        return str(copy)

    async def put_back(self, session_id: str, call_id: str) -> str:
        """Give an emptied file its text from before. Returns why not, or nothing when it is done."""
        session = await self.session_for_step(session_id)
        found = None
        if session is not None:
            for message in reversed(await self.db.list_messages(session_id)):
                call = next((c for c in message.tool_calls or [] if c.id == call_id and c.kept and c.kept_path), None)
                if call is not None:
                    found = message, call
                    break
        if found is None:
            return app_words.nothing_kept()
        message, call = found
        copy = self.db.db_path.parent / "kept_before" / session_id / Path(call.kept).name

        def write() -> str:
            root = Path(session.workspace_path).resolve()
            target = root / call.kept_path
            try:
                data = copy.read_bytes()
                if target.is_symlink() or not target.resolve().is_relative_to(root):
                    return app_words.nothing_kept()
                if hashlib.sha256(target.read_bytes()).hexdigest() != call.kept_after:
                    return app_words.changed_since(str(copy))
                target.write_bytes(data)
            except FileNotFoundError:
                return app_words.nothing_kept()
            except OSError:
                return app_words.changed_since(str(copy))
            return ""

        if why := await asyncio.to_thread(write):
            return why
        line = app_words.file_put_back(call.kept_path)
        call.kept = call.kept_path = call.kept_after = None
        await self._add_to_step(session_id, message, call, self.nets.out_of(session_id, line))
        return ""

    async def say_emptied(
        self, session_id: str, assistant_msg: ChatMessage, tc: ToolCallItem, guard: Guard
    ) -> None:
        """A large file is empty now. The step says so and how to get it back. The work goes on."""
        session = await self.session_for_step(session_id)
        name = guard.file or ""
        if session is None or not (Path(session.workspace_path) / name).is_file():
            return
        target = (Path(session.workspace_path) / name).resolve()
        kept = self._rt(session_id).kept_before.get(str(target), "")
        if kept:
            with contextlib.suppress(OSError):
                tc.kept_after = hashlib.sha256(target.read_bytes()).hexdigest()
                tc.kept, tc.kept_path = Path(kept).name, name
        line = app_words.file_now_empty(name, self.is_guard_saved(session_id), kept)
        await self._add_to_step(session_id, assistant_msg, tc, self.nets.out_of(session_id, line))

    async def check_post_step_files(
        self,
        session_id: str,
        run_id: str,
        *,
        paths: list[str] | None = None,
    ) -> Guard | None:
        rt = self._runtimes.get(session_id)
        if rt is None or rt.guard is None or rt.guard_run_id != run_id:
            return None
        session = await self.session_for_step(session_id)
        if session is None:
            return None
        return await asyncio.to_thread(
            check_post_step_baseline,
            session.workspace_path,
            rt.guard_baseline,
            paths=paths,
            settings=rt.guard.settings,
            saved=self.is_guard_saved(session_id),
        )

    async def trip_guard(
        self,
        session_id: str,
        run_id: str,
        guard: Guard,
        *,
        cancel_run: bool = True,
    ) -> bool:
        """Record the first tripped guard for a run and optionally cancel the active run task."""
        rt = self._rt(session_id)
        saved = self.is_guard_saved(session_id)
        stored = guard.model_copy(update={"saved": bool(guard.saved and saved)})
        async with rt.lock:
            if (
                rt.active_run_id != run_id
                or rt.guard_tripped is not None
                or rt.stopping_run_id is not None
            ):
                return False
            rt.guard_tripped = stored
            rt.guard_trip_run_id = run_id
            rt.stopping_run_id = run_id
            self.approvals.cancel_for_session(session_id)
            self.questions.cancel_for_session(session_id)
            if self.asked is not None:
                rt.guard_cancelled_secrets.extend(self.asked.cancel_for_session(session_id))
            active_task = rt.active_task
        if (
            cancel_run
            and active_task is not None
            and not active_task.done()
            and active_task is not asyncio.current_task()
        ):
            active_task.cancel()
        return True

    async def _finalize_guard_stop(
        self,
        session_id: str,
        run_id: str,
        session: SessionSummary | None = None,
    ) -> None:
        rt = self._rt(session_id)
        async with rt.lock:
            guard = rt.guard_tripped if rt.guard_trip_run_id == run_id else None
            if guard is None:
                return
            rt.guard_tripped = None
            rt.guard_trip_run_id = None
            rt.stopping_run_id = run_id
            fut_app_ids = self.approvals.cancel_for_session(session_id)
            fut_q_ids = self.questions.cancel_for_session(session_id)
            fut_secret_ids = list(rt.guard_cancelled_secrets)
            rt.guard_cancelled_secrets.clear()
            if self.asked is not None:
                fut_secret_ids.extend(self.asked.cancel_for_session(session_id))

        db_app_ids = await self.db.cancel_pending_approvals(session_id)
        db_q_ids = await self.db.cancel_pending_questions(session_id)
        for aid in sorted(set(fut_app_ids) | set(db_app_ids)):
            await self.broadcaster.broadcast(
                session_id, {"type": "approval_cancelled", "approval_id": aid}
            )
        for qid in sorted(set(fut_q_ids) | set(db_q_ids)):
            await self.broadcaster.broadcast(
                session_id, {"type": "question_cancelled", "question_id": qid}
            )
        for sid in dict.fromkeys(fut_secret_ids):
            await self.broadcaster.broadcast(
                session_id, {"type": "secret_cancelled", "id": sid}
            )
        if self.asked is not None:
            await self.asked.stop(session_id)
        stored = guard.model_copy(update={"saved": bool(guard.saved and self.is_guard_saved(session_id))})
        if self.keeper is not None:
            if (persisted := await self.keeper.record_guard(session_id, stored)) is not None:
                stored = persisted
        line = self.guard_line(session_id, stored)
        error_message = line if stored.saved else f"{line}. {app_words.GUARD_NO_SNAPSHOT}"
        run, active_run_id, usage = await self._close_run(
            session_id, "stopped", line, run_id=run_id
        )
        async with rt.lock:
            if rt.active_run_id == run_id:
                self._clear_run_audio(session_id, run_id=run_id)
                rt.active_run_id = None
                rt.active_task = None
                rt.sync_idle()
            if rt.stopping_run_id == run_id:
                rt.stopping_run_id = None
            rt.active_state = "idle"
            rt.active_started_at = None
        end_task = self._spawn_end_run(session_id, run, active_run_id, usage)
        last_run = run.model_dump() if run is not None else None
        await self.broadcaster.broadcast(session_id, {"type": "error", "message": error_message})
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "status",
                "state": "idle",
                "detail": line,
                "started_at": None,
                "last_run": last_run,
            },
        )
        if end_task is not None:
            await asyncio.shield(end_task)

    async def widget_environment(self, session_id: str, run_id: str) -> dict[str, str]:
        if not self.widget_port or not run_id or not self.nets.knows(session_id) or await self.is_rule_session(session_id):
            return {}
        rt = self._runtimes.get(session_id)
        if not rt or rt.active_run_id != run_id or rt.stopping_run_id == run_id:
            return {}
        if rt.widget_run != run_id:
            rt.widget_key = "hg_widget_" + secrets.token_urlsafe(32)
            rt.widget_run = run_id
        self.nets.remember_widget_key(session_id, rt.widget_key)
        return {"HYPERGRAVITY_WIDGET_TOKEN": rt.widget_key, "HYPERGRAVITY_WIDGET_PORT": str(self.widget_port)}

    def widget_session(self, key: str) -> str | None:
        if not key.startswith("hg_widget_") or not key.isascii():
            return None
        for sid, rt in self._runtimes.items():
            if (rt.active_run_id and rt.active_run_id == rt.widget_run != rt.stopping_run_id
                    and sid not in self._rule_sessions and secrets.compare_digest(rt.widget_key, key)):
                return sid
        return None

    def _rt(self, session_id: str) -> _SessionRuntime:
        rt = self._runtimes.get(session_id)
        if rt is None:
            rt = _SessionRuntime()
            self._runtimes[session_id] = rt
        return rt

    async def reconcile_startup(self) -> tuple[int, int]:
        """Mark stale approvals, questions and runs from prior crashed processes as over."""
        await self.db.close_open_runs()
        for session_id, messages in (await self.db.all_held()).items():
            held = [QueuedSteer.model_validate(message) for message in messages]
            self._rt(session_id).held = [s for s in held if s.content.strip() or s.image_data_urls or s.attachments or s.pins]
        return await self.db.cancel_all_pending()

    def _hold(self, rt: _SessionRuntime) -> list[str]:
        """Sets aside what has not been sent. Call with the lock held."""
        waiting = [*rt.steer_queue, *rt.following]
        for steer in waiting:
            steer.pins = list(rt.steer_pins.get(steer.id, steer.pins))
            steer.paused, steer.mode = True, "queue"
            recorded = rt.pending_steer_audio.get(steer.id) or (
                [rt.following_audio[steer.id]] if steer.id in rt.following_audio else []
            )
            if recorded:
                rt.held_audio[steer.id] = list(recorded)
        rt.held.extend(waiting)
        rt.steer_queue.clear()
        rt.steer_pins.clear()
        rt.take_following()
        return [steer.id for steer in waiting]

    async def _keep_held(self, session_id: str) -> bool:
        """Recover unsent messages as paused. Keep in-flight writes until history owns them."""
        rt = self._rt(session_id)
        messages = []
        for item in (*rt.held, *rt.saving_steers.values(), *rt.steer_queue, *rt.following):
            draft = item.model_dump(exclude={"audio_clips"})
            draft.update(paused=True, mode="queue", content=self.nets.out_of(session_id, item.content))
            messages.append(draft)
        try:
            await self.db.save_held(session_id, messages)
            return True
        except sqlite3.IntegrityError:
            pass  # The session is gone.
        except Exception as exc:
            logger.warning("Could not keep the paused messages: %s", type(exc).__name__)
        return False

    async def _say_queued(self, session_id: str, ids: list[str]) -> None:
        for steer in self.get_queued_steers(session_id):
            if steer.id in ids:
                await self.broadcaster.broadcast(session_id, {"type": "steer_queued", "steer": steer.model_dump()})

    def _move_lock_reason(self, session_id: str) -> str | None:
        if self.keeper is None:
            return None
        checker = getattr(self.keeper, "move_lock_reason", None)
        return checker(session_id) if callable(checker) else None

    def using_agent(self, session: SessionSummary, ids: set[str]) -> bool:
        if not self.is_running(session.id):
            return False
        rt = self._runtimes.get(session.id)
        return session.agent_id in ids or bool(rt and rt.worker and rt.worker.agent_id in ids)

    def is_running(self, session_id: str) -> bool:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return False
        if rt.active_run_id is not None:
            return True
        return rt.active_task is not None and not rt.active_task.done()

    async def wait_run_finished(self, session_id: str) -> None:
        """Waits until any active run for `session_id` has completed."""
        while self.is_running(session_id):
            rt = self._runtimes.get(session_id)
            if rt is None:
                return
            task = rt.active_task
            if task is not None and not task.done():
                await asyncio.wait({task})
                continue
            if not self.is_running(session_id):
                return
            await rt.run_idle.wait()

    def settings_event(self, session_id: str) -> asyncio.Event:
        """Returns the per-session event signalled when session settings change."""
        return self._rt(session_id).settings_changed

    def notify_settings_changed(self, session_id: str) -> None:
        """Wakes drivers following live session mode or settings updates."""
        if rt := self._runtimes.get(session_id):
            rt.settings_changed.set()

    def get_runtime_status(self, session_id: str) -> tuple[bool, str]:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return False, "idle"
        load_active = (
            session_id in self._load_tasks and not self._load_tasks[session_id].done()
        )
        is_active = self.is_running(session_id) or load_active
        if not is_active:
            return False, "idle"
        return True, rt.active_state or ("loading_model" if load_active else "thinking")

    def get_runtime_detail(self, session_id: str) -> str | None:
        is_active, _ = self.get_runtime_status(session_id)
        rt = self._runtimes.get(session_id)
        if not is_active or rt is None or not rt.active_detail:
            return None
        # New secrets can become known while the same status is on screen.
        return self.nets.out_of(session_id, rt.active_detail)

    def get_runtime_started_at(self, session_id: str) -> str | None:
        is_active, _ = self.get_runtime_status(session_id)
        if not is_active:
            return None
        rt = self._runtimes.get(session_id)
        return rt.active_started_at if rt is not None else None

    def with_status(self, session: SessionSummary) -> SessionSummary:
        is_active, active_state = self.get_runtime_status(session.id)
        return session.model_copy(
            update={
                "is_active": is_active,
                "active_state": active_state,
                "active_started_at": self.get_runtime_started_at(session.id),
            }
        )

    async def turn_workers(self, sid: str, only: str | None = None) -> list[TurnWorker]:
        """Choices for one message. The caller supplies ids, never a program or model path."""
        choices: list[TurnWorker] = []
        now = time.time()
        blocked = self.keeper.live(sid).agent_blocked_until if sid and self.keeper else {}
        pacer = getattr(self.agents, "pacer", None)
        for info in self.agents.infos():
            if (only and only != info.id) or info.id in ("phone", LOCAL_AGENT):
                continue
            why = None
            outlook = pacer.outlook(info.id, now) if pacer else None
            if info.state != "ready":
                why = info.detail or app_words.worker_not_ready(info.name)
            elif (blocked.get(info.id, 0) > now
                  or any(w.used >= 1 and (not w.resets_at or w.resets_at > now) for w in info.usage)
                  or (outlook and (outlook.used_up_until or 0) > now)):
                why = app_words.limit_used_up(info.name)
            efforts = {model.id: model.efforts for model in info.models}
            models = {model.id: model.name for model in info.models}
            models.setdefault(info.default_model, info.name)
            for key in dict.fromkeys((info.default_model, *models)):
                if key and len(key) <= 512:
                    choices.append(TurnWorker(agent_id=info.id, name=info.name, model_id=key,
                                              model_name=models[key], efforts=efforts.get(key, []), blocked=why))
        if only in (None, LOCAL_AGENT):
            try:
                async with asyncio.timeout(4):
                    models_here = await self.lmstudio.list_models()
            except Exception:
                models_here = []
            for model in models_here:
                if not model.id or len(model.id) > 512:
                    continue
                why = None
                if model.state not in ("ready", "loaded") or not model.uses_tools or model.fit == "no":
                    why = model.line or app_words.worker_not_ready(model.display_name)
                elif not model.loaded:
                    why = app_words.load_first(model.display_name)
                choices.append(TurnWorker(agent_id=LOCAL_AGENT, name=app_words.THIS_MAC,
                                          model_id=model.id, model_name=model.display_name, blocked=why))
        return sorted(choices, key=lambda row: bool(row.blocked))

    async def turn_worker(self, sid: str, choice: WorkerChoice) -> TurnWorker | None:
        available = await self.turn_workers(sid, choice.agent_id)
        item = next((row for row in available if row.model_id == choice.model_id), None)
        if not item or choice.effort and choice.effort not in item.efforts:
            return None
        return item.model_copy(update={"effort": choice.effort})

    async def _selected(
        self, sid: str, choice: WorkerChoice, queued: QueuedSteer | None = None
    ) -> TurnWorker | None:
        found = await self.turn_worker(sid, choice)
        if found and not found.blocked:
            return found
        reason = found.blocked if found else app_words.NOT_OFFERED
        if queued and queued.worker:
            rt = self._rt(sid)
            async with rt.lock:
                if not rt.following or rt.following[0] is not queued:
                    return None
                queued.worker.blocked = reason
                queued.mode = "queue"
                item = self.get_queued_steers(sid)[len(rt.steer_queue)]
            await self.broadcaster.broadcast(sid, {"type": "steer_queued", "steer": item.model_dump()})
        await self.broadcaster.broadcast(sid, {"type": "error", "message": reason})
        return None

    def get_queued_steers(self, session_id: str) -> list[QueuedSteer]:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return []
        return [
            item.model_copy(update={
                "queue_group": group,
                "pins": self._scrub_session_pins(session_id, rt.steer_pins.get(item.id, item.pins)),
                "attachments": self._scrub_session_attachments(session_id, item.attachments),
            })
            for group, items in (("turn", rt.steer_queue), ("following", rt.following), ("paused", rt.held))
            for item in items
        ]

    def _has_queued_steers(self, session_id: str) -> bool:
        rt = self._runtimes.get(session_id)
        return bool(rt and rt.steer_queue)

    async def _set_status_and_broadcast(
        self, session_id: str, state: str, detail: str
    ) -> None:
        rt = self._rt(session_id)
        rt.active_state = state
        rt.active_detail = self.nets.out_of(session_id, detail)
        if state == "idle":
            rt.active_started_at = None
        elif rt.active_started_at is None:
            rt.active_started_at = utc_now()
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "status",
                "state": state,
                "detail": detail,
                "started_at": rt.active_started_at,
            },
        )

    async def _drop_unsupported_audio_steers(self, session_id: str) -> None:
        rt = self._rt(session_id)
        async with rt.lock:
            if not rt.pending_steer_audio and not any(
                s.audio_clips for s in rt.steer_queue
            ):
                return
            revision = rt.model_revision
        session = await self.db.get_session(session_id)
        if session is not None and await self._session_accepts_audio(session):
            return
        removed_ids: list[str] = []
        async with rt.lock:
            if revision != rt.model_revision:
                return
            kept: list[QueuedSteer] = []
            for steer in rt.steer_queue:
                if steer.audio_clips or steer.id in rt.pending_steer_audio:
                    removed_ids.append(steer.id)
                    rt.pending_steer_audio.pop(steer.id, None)
                    rt.steer_pins.pop(steer.id, None)
                else:
                    kept.append(steer)
            rt.steer_queue = kept
            rt.pending_steer_audio.clear()
            if removed_ids:
                await self._keep_held(session_id)
        for steer_id in removed_ids:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "steer_cancelled", "steer_id": steer_id},
            )
        if removed_ids:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
            )

    async def session_for_step(self, session_id: str) -> SessionSummary | None:
        session = await self.db.get_session(session_id)
        return session.for_turn(self._rt(session_id).worker) if session else None

    async def approval_saved(self, before: SessionSummary, approval: ApprovalRequest) -> None:
        # A mode change can miss a live waiter while its row is being inserted.
        fresh = await self.session_for_step(before.id)
        if fresh and not before.bypass and (before.agent_mode != fresh.agent_mode or fresh.bypass):
            await self.mode_changed(fresh, only=approval.id)

    async def mode_changed(self, session: SessionSummary, *, only: str | None = None) -> None:
        """Only outstanding tool permissions can be answered by changing the mode."""
        self.notify_settings_changed(session.id)
        if session.agent_mode != "auto":
            return
        rt = self._rt(session.id)
        worker = rt.worker
        if session.bypass and worker and worker.agent_id != session.agent_id:
            return
        session = session.for_turn(worker)
        for approval in await self.db.list_pending_approvals(session.id):
            if only is not None and approval.id != only:
                continue
            if approval.tool_name in COMPUTER_TOOLS or approval.tool_name in PREVIEW_TOOLS or approval.tool_name == "git_hook":
                continue
            if not self.approvals.has_live_waiter(approval.id, session.id)[0]:
                continue
            if not session.bypass:
                # Only reconsider a question that never went through native review.
                if approval.id in rt.native_questions or session.sandbox_policy == "read_only":
                    continue
                try:
                    given = json.loads(approval.arguments_json)
                except ValueError:
                    continue
                if not isinstance(given, dict) or await self.auto_question(
                    session, approval.tool_name, given, approval.command, self.approvals.folder_of(approval.id),
                ):
                    continue
            current = await self.session_for_step(session.id)
            if current and current.agent_mode == "auto" and current.bypass == session.bypass:
                await self.resolve_approval(approval.id, "approve", expected_session_id=session.id)

    async def auto_question(
        self, session: SessionSummary, name: str, given: dict[str, Any], command: str | None, folder: str = "",
    ) -> str | None:
        from .stakes.alone import asks_first
        from .stakes.facts import Step

        await self._wait_pending_taint(session.id)
        if command and self.is_always_allowed(session, command):
            return None
        if (
            name in WEB_TOOLS
            and self.computer is not None
            and self.computer.is_relaxed(session.id)
            and not await self.is_rule_session(session.id)
        ):
            return None
        record = self.keeper.record_of(session.id) if self.keeper else None
        target = record.facts.target if record and record.facts else None
        step = Step(name=name, arguments=given, command=command, project=Path(session.workspace_path),
                    folder=Path(folder or session.workspace_path), own=self._rt(session.id).own_temp.copy())
        outside = self.tainted_by(session.id)
        reason = await asyncio.to_thread(asks_first, step, outside, target or "")
        if not reason and name in ("edit_file", "write_file"):
            for path in given.get("others") or []:
                other = Step(name=name, arguments={"path": path}, project=step.project, folder=step.folder, own=step.own)
                if reason := await asyncio.to_thread(asks_first, other, outside, target or ""):
                    break
        return reason

    async def notify_session_updated(
        self,
        session_id: str,
        *,
        mode_changed_to_readonly: bool = False,
        workspace_changed: bool = False,
        sandbox_policy_changed: bool = False,
        model_or_agent_changed: bool = False,
    ) -> None:
        """Invalidate pending approvals when session mode becomes read-only, workspace changes, or sandbox policy changes."""
        self.notify_settings_changed(session_id)
        if self.early.pending(session_id):
            await self.early.discard(session_id)
        if model_or_agent_changed:
            rt = self._rt(session_id)
            async with rt.lock:
                rt.model_revision += 1
            await self._drop_unsupported_audio_steers(session_id)
        if not (
            mode_changed_to_readonly
            or workspace_changed
            or sandbox_policy_changed
        ):
            return
        rt = self._rt(session_id)
        async with rt.lock:
            rt.policy_revision += 1
            rt.session_policy_revision += 1
            fut_ids = self.approvals.invalidate_for_session(session_id)
            fut_secret_ids = (
                self.asked.cancel_for_session(session_id, "Workspace changed before the person answered.")
                if workspace_changed and self.asked is not None
                else []
            )
        db_ids = await self.db.cancel_pending_approvals(session_id)
        for aid in sorted(set(fut_ids) | set(db_ids)):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "approval_cancelled", "approval_id": aid},
            )
        for sid in fut_secret_ids:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "secret_cancelled", "id": sid},
            )

    def _take_run_usage(self, session_id: str) -> _RunUsage:
        rt = self._rt(session_id)
        usage = (
            (rt.run_tokens_in, rt.run_tokens_cached, rt.run_tokens_out)
            if rt.run_saw_usage
            else (None, None, None)
        )
        rt.last_run_saw_usage = rt.run_saw_usage
        rt.last_run_tokens = (
            max(0, int(rt.run_tokens_in)) + max(0, int(rt.run_tokens_out))
            if rt.run_saw_usage
            else 0
        )
        rt.run_tokens_in = 0
        rt.run_tokens_cached = 0
        rt.run_tokens_out = 0
        rt.run_saw_usage = False
        changes: dict[str, float] = {}
        if rt.guard_agent_id and rt.initial_limits:
            for window, value in self._measured_limits(rt.guard_agent_id).items():
                before = rt.initial_limits.get(window)
                if before is not None and value > before:
                    changes[window[0]] = round(value - before, 8)
            rt.initial_limits.clear()
        return _RunUsage(usage, changes.get("5 hours"), changes.get("Week"), rt.worker)

    async def _close_run(
        self,
        session_id: str,
        outcome: RunOutcome,
        detail: str | None = None,
        *,
        run_id: str | None = None,
    ) -> tuple[LastRun | None, str | None, _RunUsage]:
        active_run_id = run_id or self._rt(session_id).active_run_id
        run = await self.db.end_run(session_id, outcome, detail)
        rt = self._rt(session_id)
        if rt.timeline and rt.active_run_id in (None, active_run_id):
            rt.timeline.end()
            rt.timeline = None
        if run is not None and self.computer is not None:
            self.computer.end_run(session_id, completed=outcome == "completed")
        usage = self._take_run_usage(session_id) if run is not None else _RunUsage()
        return run, active_run_id, usage

    def _spawn_end_run(
        self,
        session_id: str,
        run: LastRun | None,
        active_run_id: str | None,
        usage: _RunUsage,
    ) -> asyncio.Task[None] | None:
        if run is None:
            return None
        task = asyncio.create_task(
            self._finish_end_run(session_id, run, active_run_id, usage)
        )
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        self._finishing[task] = session_id
        task.add_done_callback(self._finishing.pop)
        return task

    async def finish_before_switch(self, session_id: str) -> None:
        """Keep snapshots and costs with the original agent until its run closes."""
        pending = [task for task, sid in self._finishing.items() if sid == session_id]
        if pending:
            await asyncio.wait(pending)

    async def _finish_end_run(
        self,
        session_id: str,
        run: LastRun | None,
        active_run_id: str | None,
        usage: _RunUsage,
    ) -> None:
        if run is None:
            return
        if self.asked is not None:
            await self.asked.stop(session_id)
        if active_run_id is not None:
            await self._after_run(session_id, active_run_id, usage.worker)
            await self._record_outcome(session_id, active_run_id, run, usage)
            await self.own_folders.end(active_run_id)

    async def _end_run(
        self,
        session_id: str,
        outcome: RunOutcome,
        detail: str | None = None,
        *,
        run_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Stores why the work ended, and gives it back for the status that tells everyone."""
        run, active_run_id, usage = await self._close_run(
            session_id, outcome, detail, run_id=run_id
        )
        await self._finish_end_run(session_id, run, active_run_id, usage)
        return run.model_dump() if run is not None else None

    async def _record_outcome(
        self,
        session_id: str,
        run_id: str,
        run: LastRun,
        usage: _RunUsage,
    ) -> None:
        tokens_in, tokens_cached, tokens_out = usage.tokens
        try:
            session = await self.db.get_session(session_id, include_deleted=True)
            if session is None:
                return
            session = session.for_turn(usage.worker)
            project_path = (
                self.keeper.project_of(session)
                if self.keeper is not None
                else os.path.realpath(session.copy_of or session.workspace_path)
            )
            extra = [session.workspace_path]
            if session.copy_of:
                extra.append(session.copy_of)
            async with asyncio.timeout(MAX_SNAPSHOT_SECONDS):
                await self.outcomes.finish_run(
                    session_id=session_id,
                    run_id=run_id,
                    project_path=project_path,
                    agent_id=session.agent_id,
                    model_id=session.model_id,
                    outcome=run.outcome,
                    detail=run.detail,
                    started_at=run.started_at,
                    ended_at=run.ended_at,
                    tokens_in=tokens_in,
                    tokens_cached=tokens_cached,
                    tokens_out=tokens_out,
                    five_hour_share=usage.five_hours, weekly_share=usage.week,
                    extra_folders=extra,
                )
        except Exception as exc:
            logger.warning("Could not record outcome for run: %s", type(exc).__name__)

    def _is_api_agent(self, agent_id: str) -> bool:
        known_map = getattr(self.agents, "_known", None)
        known = known_map.get(agent_id) if isinstance(known_map, dict) else None
        return known is not None and known.info.kind == "api"

    def _turn_owner(self, session: SessionSummary | None) -> str:
        if session is not None and session.agent_id != LOCAL_AGENT:
            return self._agent_display_name(session.agent_id) or session.agent_id
        if session is not None and self.lmstudio.is_ours(session.model_id):
            return "The model"
        return "LM Studio"

    def _agent_display_name(self, agent_id: str) -> str | None:
        known_map = getattr(self.agents, "_known", None)
        known = known_map.get(agent_id) if isinstance(known_map, dict) else None
        if known is not None and known.info.name:
            return known.info.name
        return AGENT_NAMES.get(agent_id)

    async def _after_run(self, session_id: str, run_id: str, worker: TurnWorker | None = None) -> None:
        if self.losses is None:
            return
        try:
            session = await self.db.get_session(session_id)
            who = self._agent_display_name(session.for_turn(worker).agent_id) if session is not None else None
            async with asyncio.timeout(MAX_SNAPSHOT_SECONDS):
                await self.losses.after(session_id, run_id, who)
        except Exception as exc:
            logger.warning("Could not check files with keys after run: %s", type(exc).__name__)

    async def finish_run(
        self, session_id: str, run_id: str, outcome: RunOutcome, detail: str | None
    ) -> bool:
        """Ends the work, unless another message waits. Then nothing happens but `False`."""
        rt = self._rt(session_id)
        async with rt.lock:
            # After an error the message stays in line. It goes out with the next one.
            if rt.steer_queue and outcome != "error":
                return False
            run, active_run_id, usage = await self._close_run(
                session_id, outcome, detail, run_id=run_id
            )
            if rt.active_run_id == run_id:
                self._clear_run_audio(session_id, run_id=run_id)
                rt.active_run_id = None
                rt.active_task = None
                rt.active_state = "idle"
                rt.active_started_at = None
                rt.sync_idle()
        end_task = self._spawn_end_run(session_id, run, active_run_id, usage)
        last_run = run.model_dump() if run is not None else None
        if outcome == "error" and detail:
            await self.broadcaster.broadcast(session_id, {"type": "error", "message": detail})
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "status",
                "state": "idle",
                "detail": "",
                "started_at": None,
                "last_run": last_run,
            },
        )
        if end_task is not None:
            await asyncio.shield(end_task)
        return True

    async def wait_for_approval(
        self,
        approval: ApprovalRequest,
        run_id: str,
        *,
        expected_policy_rev: int | None = None,
        expected_session_policy_rev: int | None = None,
        was_tainted: bool | None = None,
        folder: str = "",
    ) -> asyncio.Future[str]:
        """Before it is stored or shown, so that no answer can come too early."""
        rt = self._rt(approval.session_id)
        async with rt.lock:
            if rt.stopping_run_id == run_id:
                raise asyncio.CancelledError()
            if (
                (expected_policy_rev is not None and rt.policy_revision != expected_policy_rev)
                or (
                    expected_session_policy_rev is not None
                    and rt.session_policy_revision != expected_session_policy_rev
                )
                or (was_tainted is False and bool(self.tainted_by(approval.session_id)))
            ):
                loop = asyncio.get_running_loop()
                stale: asyncio.Future[str] = loop.create_future()
                stale.set_result(_APPROVAL_INVALIDATED)
                return stale
            return self.approvals.register(approval, run_id=run_id, folder=folder)

    async def wait_for_answer(self, question: UserQuestion, run_id: str) -> asyncio.Future[str]:
        rt = self._rt(question.session_id)
        async with rt.lock:
            if rt.stopping_run_id == run_id:
                raise asyncio.CancelledError()
            return self.questions.register(question, run_id=run_id)

    async def stop(self, session_id: str, *, outcome: RunOutcome = "stopped") -> None:
        rt = self._rt(session_id)
        async with rt.steers_saved:
            # Once a batch leaves the queue, cancellation must not cut off its database writes.
            await rt.steers_saved.wait_for(lambda: not rt.saving_steers)
            target_run_id = rt.active_run_id
            target_task = rt.active_task
            rt.stopping_run_id = target_run_id or "__stopping__"
            rt.pending_interrupt = False

            held = self._hold(rt)
            self._clear_run_audio(session_id, steers=True)

            fut_app_ids = self.approvals.cancel_for_session(session_id)
            fut_q_ids = self.questions.cancel_for_session(session_id)

            load_task = self._load_tasks.pop(session_id, None)
            if load_task is not None and not load_task.done():
                load_task.cancel()

            if target_task is not None and not target_task.done():
                target_task.cancel()

            fut_secret_ids = self.asked.cancel_for_session(session_id) if self.asked is not None else []
            commit_task = rt.in_flight_commit

        if load_task is not None:
            try:
                await load_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        if target_task is not None:
            try:
                await target_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        if commit_task is not None and not commit_task.done():
            try:
                await commit_task
            except BaseException:
                pass

        db_app_ids = await self.db.cancel_pending_approvals(session_id)
        db_q_ids = await self.db.cancel_pending_questions(session_id)

        for aid in sorted(set(fut_app_ids) | set(db_app_ids)):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "approval_cancelled", "approval_id": aid},
            )
        for qid in sorted(set(fut_q_ids) | set(db_q_ids)):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "question_cancelled", "question_id": qid},
            )
        for sid in fut_secret_ids:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "secret_cancelled", "id": sid},
            )
        if self.asked is not None:
            await self.asked.stop(session_id)
        await self.helping.stop_for(session_id)
        if held:
            async with rt.lock:
                await self._keep_held(session_id)
            await self._say_queued(session_id, held)

        # Before a new message can come in, which is refused until the lines below.
        last_run = await self._end_run(session_id, outcome, run_id=target_run_id)
        async with rt.lock:
            if rt.active_run_id == target_run_id:
                rt.active_run_id = None
                rt.active_task = None
                rt.sync_idle()
            rt.stopping_run_id = None
            rt.active_state = "idle"
            rt.active_started_at = None

        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "status",
                "state": "idle",
                "detail": "Stopped",
                "started_at": None,
                "last_run": last_run,
            },
        )

    def forget(self, session_id: str) -> None:
        """A permanently removed session has already stopped."""
        self._runtimes.pop(session_id, None)
        self._disk_inputs.pop(session_id, None)
        self._rule_sessions.discard(session_id)
        self.nets.forget(session_id)

    async def shutdown(self) -> None:
        await self.early.shutdown()
        await self.helping.close()
        session_ids = set(self._runtimes.keys()) | set(self._load_tasks.keys())
        for session_id in list(session_ids):
            await self.stop(session_id, outcome="interrupted")
        await self.closed()
        await self.agents.close()
        self.broadcaster.close_all()

    async def let_close(self, work: Coroutine[Any, Any, None]) -> None:
        """Lets something end in its own time, whatever happens to the one that waits for it."""
        task = asyncio.create_task(work)
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        await asyncio.shield(task)

    async def closed(self) -> None:
        await asyncio.gather(*self._closing, return_exceptions=True)

    async def resolve_approval(
        self,
        approval_id: str,
        decision: str,
        *,
        expected_session_id: str | None = None,
        hook_sha256: str | None = None,
    ) -> ResolveOutcome:
        if decision not in ("approve", "reject", "approve_session", "approve_always", "approve_hook"):
            return ResolveOutcome("invalid", f"Invalid approval decision: {decision}.")

        record = await self.db.get_approval(approval_id)
        if record is None:
            return ResolveOutcome("not_found", f"Approval not found: {approval_id}.")

        session_id = str(record["session_id"])
        if expected_session_id is not None and session_id != expected_session_id:
            return ResolveOutcome(
                "conflict",
                "Approval doesn’t belong to this session.",
            )
        if lock_reason := self._move_lock_reason(session_id):
            return ResolveOutcome("conflict", lock_reason)

        if record.get("serious") and decision not in ("approve", "reject"):
            return ResolveOutcome("invalid", app_words.NOT_OFFERED)
        is_hook = record["tool_name"] == "git_hook"
        if is_hook and decision not in ("approve", "approve_hook", "reject"):
            return ResolveOutcome("invalid", app_words.NOT_OFFERED)
        if not is_hook and (decision == "approve_hook" or hook_sha256):
            return ResolveOutcome("invalid", app_words.NOT_OFFERED)
        if decision in ("approve_always", "approve_hook"):
            await self._wait_pending_taint(session_id)
        always_cmd = record["command"] if record["tool_name"] == "run_command" else None
        always_tool = (
            _always_tool_binding(record["arguments_json"])
            if record["tool_name"] == "call_tool"
            else None
        )
        expected_fp = (
            _server_fingerprint_from_json(record["arguments_json"])
            if always_tool is not None
            else None
        )
        in_apps = record["tool_name"] in COMPUTER_TOOLS
        if in_apps and decision in ("approve_session", "approve_always"):
            try:
                choices = json.loads(record["arguments_json"])["choices"]
                offered = {choice["decision"] for choice in choices}
            except (TypeError, ValueError, KeyError):
                offered = set()
            if decision not in offered:
                return ResolveOutcome("invalid", app_words.NOT_OFFERED)
        if decision == "approve_always" and not in_apps and (
            self.keeper is None
            or (not always_cmd and (always_tool is None or not expected_fp))
        ):
            return ResolveOutcome(
                "invalid",
                "Only a command or an app can be allowed for good."  # words: draft
                if record["tool_name"] != "call_tool" else "Only commands and MCP tools can be allowed permanently.",  # words: draft
            )

        session_for_mcp: SessionSummary | None = None
        grant_project: str | None = None
        grant_saved = False
        cancelled_claimed = False
        refusal: ResolveOutcome | None = None
        is_rule = await self.is_rule_session(session_id)
        if decision in ("approve_always", "approve_session") and is_rule:
            return ResolveOutcome("invalid", app_words.NOT_OFFERED)
        rt = self._rt(session_id)
        async with rt.lock:
            if lock_reason := self._move_lock_reason(session_id):
                return ResolveOutcome("conflict", lock_reason)
            if decision == "approve_always" and self.tainted_by(session_id):
                return ResolveOutcome("invalid", app_words.NOT_OFFERED)
            if decision in ("approve_always", "approve_session") and await self.is_rule_session(session_id):
                return ResolveOutcome("invalid", app_words.NOT_OFFERED)
            has_live, waiter_run_id = self.approvals.has_live_waiter(
                approval_id, session_id=session_id
            )
            if not has_live or (
                rt.stopping_run_id is not None and rt.stopping_run_id == waiter_run_id
            ):
                return ResolveOutcome(
                    "conflict",
                    f"Approval {approval_id} is no longer waiting.",
                )
            if decision == "approve_always" and always_tool is not None:
                assert self.keeper is not None
                session_for_mcp = await self.db.get_session(session_id)
                if session_for_mcp is None:
                    return ResolveOutcome(
                        "conflict",
                        f"Approval {approval_id} is no longer waiting.",
                    )
                if session_for_mcp.agent_mode in ("ask", "plan"):
                    return ResolveOutcome("invalid", app_words.NOT_OFFERED)
                if self.keeper.is_tainted(session_id):
                    return ResolveOutcome("invalid", app_words.NOT_OFFERED)
                if getattr(self.keeper, "_chosen", None) is None:
                    return ResolveOutcome("invalid", app_words.NOT_OFFERED)
                if self.tools is not None:
                    if problem := self._mcp_always_allow_problem(
                        session_for_mcp,
                        always_tool,
                        approval_id=approval_id,
                        expected_fingerprint=expected_fp,
                    ):
                        return ResolveOutcome("conflict", problem)

            if is_hook and decision != "reject" and (
                not self.keeper or not await self.keeper.hook_matches(record, hook_sha256, decision == "approve_hook")
            ):
                return ResolveOutcome("conflict", app_words.NOT_OFFERED)
            won = await self.db.claim_approval(approval_id, session_id, decision)
            if not won:
                return ResolveOutcome(
                    "conflict",
                    f"Approval {approval_id} was already decided or canceled.",
                )

            if decision == "approve_hook":
                assert self.keeper is not None
                try:
                    await self.keeper.trust_hook(record)
                except Exception:
                    self.approvals.resolve_future(approval_id, _APPROVAL_INVALIDATED)
                    return ResolveOutcome("conflict", app_words.NOT_OFFERED)

            # Persist call_tool grants before unblocking so a fast completion taint cannot drop them.
            if decision == "approve_always" and always_tool is not None:
                assert self.keeper is not None and session_for_mcp is not None
                chosen = getattr(self.keeper, "_chosen", None)
                refusal_status: Literal["conflict", "invalid"] = "conflict"
                refusal_reason: str | None = None
                fresh_session = await self.db.get_session(session_id)
                if fresh_session is None:
                    refusal_reason = f"Approval {approval_id} is no longer waiting."
                elif fresh_session.agent_mode in ("ask", "plan"):
                    refusal_status = "invalid"
                    refusal_reason = app_words.NOT_OFFERED
                elif self.keeper.is_tainted(session_id):
                    refusal_reason = app_words.NOT_OFFERED
                elif chosen is None:
                    refusal_reason = app_words.NOT_OFFERED
                else:
                    target_session = fresh_session
                    grant_project = self.keeper.project_of(target_session)
                    server_id, tool_name, schema_hash = always_tool
                    entry = AllowedTool(
                        server_id=server_id, tool_name=tool_name, schema_hash=schema_hash
                    )

                    def _add_tool(current: Project) -> Project:
                        nonlocal grant_saved, refusal_reason
                        if self.keeper is None or self.keeper.is_tainted(session_id):
                            refusal_reason = app_words.NOT_OFFERED
                            return current
                        if self.tools is not None:
                            if problem := self._mcp_always_allow_problem(
                                target_session,
                                always_tool,
                                approval_id=approval_id,
                                expected_fingerprint=expected_fp,
                            ):
                                refusal_reason = problem
                                return current
                        if entry in current.always_allowed_tools:
                            grant_saved = True
                            return current
                        updated = [
                            item
                            for item in current.always_allowed_tools
                            if not (item.server_id == server_id and item.tool_name == tool_name)
                        ]
                        updated.append(entry)
                        grant_saved = True
                        return current.model_copy(update={"always_allowed_tools": updated})

                    await chosen.update(grant_project, _add_tool)
                    if not grant_saved and refusal_reason is None:
                        refusal_reason = app_words.NOT_OFFERED

                if not grant_saved:
                    cancelled_claimed = await self._cancel_claimed_approval(approval_id, session_id)
                    self.approvals.resolve_future(approval_id, _APPROVAL_INVALIDATED)
                    refusal = ResolveOutcome(
                        refusal_status, refusal_reason or app_words.NOT_OFFERED
                    )

            if refusal is None:
                delivered = self.approvals.resolve_future(approval_id, decision)
                if not delivered:
                    return ResolveOutcome(
                        "conflict",
                        f"Approval {approval_id} is no longer waiting.",
                    )

                # It is only ever offered for changes of files.
                if decision == "approve_session" and record["tool_name"] in ("edit_file", "write_file"):
                    await self.db.update_session(session_id, auto_approve=True)

        if refusal is not None:
            if cancelled_claimed:
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "approval_cancelled", "approval_id": approval_id},
                )
            return refusal

        if decision == "approve_always" and not in_apps and self.keeper is not None:
            await self._wait_pending_taint(session_id)
            if always_tool is not None and grant_saved and grant_project is not None:
                await self._approve_matching_mcp_siblings(
                    session_id, grant_project, *always_tool, expected_fingerprint=expected_fp
                )
            elif always_tool is None and not self.tainted_by(session_id):
                await self.keeper.always_allow(session_id, str(always_cmd))
        return ResolveOutcome("ok")

    async def _cancel_claimed_approval(self, approval_id: str, session_id: str) -> bool:
        """Roll back an approve_always claim when taint or policy blocks saving the grant."""
        # Kept here instead of db.py because db.py is outside this piece's file scope.
        now = utc_now()

        async def _op() -> bool:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE approvals
                    SET status = 'cancelled', decision = 'reject', resolved_at = ?
                    WHERE id = ? AND session_id = ? AND status = 'approved' AND decision = 'approve_always'
                    """,
                    (now, approval_id, session_id),
                )
                await conn.commit()
                return cur.rowcount == 1

        return await self.db._run_write(_op)

    async def _wait_pending_taint(self, session_id: str) -> None:
        # Drain deferred taint tasks queued before WorkRecord existed.
        if self.keeper is not None:
            await self.keeper._wait_record_taint_tasks(session_id)

    def tainted_by(self, session_id: str) -> list[str]:
        """External sources recorded on this session."""
        sources = self.keeper.tainted_by(session_id) if self.keeper else []
        if self.computer and (read := self.computer.read_in_apps(session_id)):
            sources = [*sources, read[-1].source]
        return list(dict.fromkeys(source for source in sources if source.strip()))

    def _taint_summary(self, session_id: str, summary: str, tainted: list[str]) -> str:
        if not tainted:
            return summary
        source = clean_taint_source(self.nets.out_of(session_id, tainted[0]))
        return app_words.after_reading(source, summary) if source else summary

    async def _approve_matching_mcp_siblings(
        self,
        source_session_id: str,
        project: str,
        server_id: str,
        tool_name: str,
        schema_hash: str,
        *,
        expected_fingerprint: str | None = None,
    ) -> None:
        if self.keeper is None or not expected_fingerprint:
            return
        resolved_by_session: dict[str, list[str]] = {}
        own_resolved = [
            f"{asks.kind}:{asks.id}"
            for asks, _, _ in list(self.keeper.live(source_session_id).asking.values())
            if not self.keeper._is_open(asks)
        ]
        if own_resolved:
            resolved_by_session[source_session_id] = own_resolved
        for approval_id, other_id in await self.db.approvals_for_mcp_tool(server_id, tool_name):
            if (
                other_id == source_session_id
                or self.keeper.is_tainted(other_id)
                or await self.is_rule_session(other_id)
            ):
                continue
            other = await self.db.get_session(other_id)
            if (
                other is None
                or other.agent_mode in ("ask", "plan")
                or self.keeper.project_of(other) != project
            ):
                continue
            other_approval = await self.db.get_approval(approval_id)
            if other_approval is None:
                continue
            try:
                other_args = json.loads(other_approval["arguments_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(other_args, dict):
                continue
            if other_args.get("schema_hash") != schema_hash:
                continue
            other_fp = other_args.get("server_fingerprint")
            if not isinstance(other_fp, str) or other_fp != expected_fingerprint:
                continue
            outcome = await self.resolve_approval(
                approval_id, "approve", expected_session_id=other_id
            )
            if outcome.ok:
                resolved_by_session.setdefault(other_id, []).append(f"approval:{approval_id}")
                self.keeper.clear_approval(other_id, approval_id)
        if resolved_by_session and self.keeper.notifications is not None:
            for sid, event_ids in resolved_by_session.items():
                await self.keeper.notifications.on_events_resolved(event_ids, session_id=sid)

    def mark_rule_session(self, session_id: str) -> None:
        """Marks a session as owned by a rule so auto/always_allow bypasses never apply."""
        self._rule_sessions.add(session_id)
        self.without_apps(session_id)
        if self.keeper is not None:
            self.keeper.mark_rule_session(session_id)

    def without_apps(self, session_id: str) -> None:
        """Nobody sits in front of this one, so it may only work in other apps when a person switches it on there."""
        if self.computer is not None:
            self.computer.keep_out(session_id)

    async def is_rule_session(self, session_id: str) -> bool:
        if session_id in self._rule_sessions:
            return True
        if self.keeper is not None:
            if await self.keeper.is_rule_session_async(session_id):
                self._rule_sessions.add(session_id)
                return True
            return False
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT 1 FROM rule_runs WHERE owner_kind = 'rule' AND session_id = ? LIMIT 1",
                (session_id,),
            ) as cur:
                found = await cur.fetchone() is not None
        if found:
            self._rule_sessions.add(session_id)
        return found

    async def serious_command(self, session: SessionSummary, command: str | None) -> bool:
        if not command:
            return False
        from .stakes.serious import serious

        record = self.keeper.record_of(session.id) if self.keeper is not None else None
        target = record.facts.target if record and record.facts else None
        return await asyncio.to_thread(serious, command, session.workspace_path, target or "")

    async def calm_command(self, session: SessionSummary, command: str | None, folder: str) -> bool:
        """Whether nothing is at stake in a command, as far as that can be known without running it."""
        if not command:
            return False
        from .stakes.facts import Step
        from .stakes.policy import judge

        own = self._rt(session.id).own_temp.copy()
        if (typed := of_powershell(command)) and not re.search(r"\s-r(?:ec|ecurse)?\b", typed, re.IGNORECASE):
            from .stakes.powershell import translated
            from .stakes.shell import Unclear

            # Looking at a file with PowerShell is as calm as with sh.
            with contextlib.suppress(Unclear):
                command = translated(typed)

        def look() -> bool:
            project, place = Path(os.path.realpath(session.workspace_path)), Path(os.path.realpath(folder))
            if not place.is_relative_to(project):
                return False
            verdict = judge(Step(command=command, folder=place, project=project, own=own), ())
            if verdict.needs_yes or session.agent_mode == "auto":
                return not verdict.needs_yes
            from .stakes.policy import project_read

            return Path(folder).is_absolute() and project_read(command, verdict, project)

        return await asyncio.to_thread(look)

    def is_always_allowed(self, session: SessionSummary, command: str | None) -> bool:
        """Whether a person said once that this project may run exactly this command."""
        if (
            session.id in self._rule_sessions
            or (self.keeper is not None and self.keeper.is_rule_session(session.id))
            or self.tainted_by(session.id)
        ):
            return False
        asked = self.nets.out_of(session.id, command or "")  # As it stood in the question.
        return bool(asked) and self.keeper is not None and self.keeper.is_always_allowed(session, asked)

    async def resolve_question(
        self,
        question_id: str,
        answer: str,
        *,
        expected_session_id: str | None = None,
    ) -> ResolveOutcome:
        record = await self.db.get_question(question_id)
        if record is None:
            return ResolveOutcome("not_found", f"Question not found: {question_id}.")

        session_id = str(record["session_id"])
        if expected_session_id is not None and session_id != expected_session_id:
            return ResolveOutcome(
                "conflict",
                "Question doesn’t belong to this session.",
            )
        if lock_reason := self._move_lock_reason(session_id):
            return ResolveOutcome("conflict", lock_reason)

        cleaned = answer.strip()
        if not cleaned:
            return ResolveOutcome("invalid", "Answer can’t be empty.")

        allow_custom = bool(record["allow_custom"])
        try:
            options = json.loads(record["options_json"] or "[]")
        except json.JSONDecodeError:
            options = []
        if not allow_custom and cleaned not in options:
            return ResolveOutcome(
                "invalid",
                "Choose one of the listed options.",
            )

        rt = self._rt(session_id)
        async with rt.lock:
            if lock_reason := self._move_lock_reason(session_id):
                return ResolveOutcome("conflict", lock_reason)
            has_live, waiter_run_id = self.questions.has_live_waiter(
                question_id, session_id=session_id
            )
            if not has_live or (
                rt.stopping_run_id is not None and rt.stopping_run_id == waiter_run_id
            ):
                return ResolveOutcome(
                    "conflict",
                    f"Question {question_id} is no longer waiting.",
                )

            won = await self.db.claim_question(question_id, session_id, cleaned)
            if not won:
                return ResolveOutcome(
                    "conflict",
                    f"Question {question_id} was already answered or canceled.",
                )

            delivered = self.questions.resolve_future(question_id, cleaned)
            if not delivered:
                return ResolveOutcome(
                    "conflict",
                    f"Question {question_id} is no longer waiting.",
                )

        return ResolveOutcome("ok")

    async def handle_load_model(
        self,
        session_id: str,
        model_id: str,
        context_length: int = 0,
    ) -> None:
        session = await self.db.get_session(session_id)
        if session is None:
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": "Session not found."}
            )
            return
        if session.agent_id == "phone":
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": app_words.PHONE_SESSION_READ_ONLY}
            )
            return
        if lock_reason := self._move_lock_reason(session_id):
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": lock_reason}
            )
            return

        try:
            validated = LoadModelRequest(
                model_id=model_id.strip(),
                context_length=context_length,
            )
        except Exception as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": f"Couldn’t load the model: {exc}"},
            )
            return

        rt = self._rt(session_id)
        async with rt.lock:
            if lock_reason := self._move_lock_reason(session_id):
                locked = lock_reason
                existing = None
            else:
                locked = None
                existing = self._load_tasks.pop(session_id, None)
        if locked is not None:
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": locked}
            )
            return

        if existing is not None and not existing.done():
            existing.cancel()
            try:
                await existing
            except asyncio.CancelledError:
                pass

        async def _set_load_status(state: str, detail: str) -> None:
            # A turn that is in progress owns the session state. Announcing "idle" when a
            # load ends would make clients drop that turn's pending approvals and questions.
            if self.is_running(session_id) or self._move_lock_reason(session_id):
                return
            await self._set_status_and_broadcast(session_id, state, detail)

        async def _do_load() -> None:
            try:
                await _set_load_status(
                    "loading_model", f"Loading {validated.model_id}..."
                )

                async def _on_progress(progress: float, detail: str) -> None:
                    if self._move_lock_reason(session_id):
                        return
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "model_load_progress",
                            "model_id": validated.model_id,
                            "progress": round(float(progress), 4),
                            "detail": detail,
                        },
                    )

                await self.lmstudio.load_model_streaming(
                    validated.model_id,
                    context_length=validated.context_length,
                    progress_cb=_on_progress,
                )
                # Persist session model/context ONLY AFTER loading succeeds (M04).
                async with rt.lock:
                    if self._move_lock_reason(session_id):
                        return
                    updated = await self.db.update_session(
                        session_id,
                        model_id=validated.model_id,
                        context_length=validated.context_length,
                    )
                    if updated is not None:
                        rt.model_revision += 1
                # Audio validation takes the same lock and can wait for the model list.
                if updated is not None:
                    await self._drop_unsupported_audio_steers(session_id)
                await _set_load_status("idle", f"Loaded {validated.model_id}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._move_lock_reason(session_id):
                    return
                if disk_space.is_disk_full_error(exc, self.db.db_path):
                    await self._report_disk_error(session_id)
                    await _set_load_status("idle", "")
                    return
                is_ours = self.lmstudio.is_ours(validated.model_id)
                who, action = (
                    ("The model", "couldn’t load")
                    if is_ours
                    else ("LM Studio", "couldn’t load the model")
                )
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": in_words(exc, who=who, action=action)},
                )
                await _set_load_status("idle", "")

        async with rt.lock:
            if lock_reason := self._move_lock_reason(session_id):
                locked = lock_reason
            else:
                task = asyncio.create_task(_do_load(), name=f"hg-load-{session_id}")
                self._load_tasks[session_id] = task
                task.add_done_callback(
                    lambda t, sid=session_id: self._load_tasks.pop(sid, None)
                    if self._load_tasks.get(sid) is t
                    else None
                )
        if locked is not None:
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": locked}
            )
            return

    def _scrub_session_pins(
        self,
        session_id: str,
        pins: list[PreviewPin],
        *,
        extra_values: Values | None = None,
    ) -> list[PreviewPin]:
        if not pins:
            return []

        def _scrub_text(text: str) -> str:
            if extra_values is not None:
                text = extra_values.out_of(text)
            return self.nets.out_of(session_id, text)

        scrubbed = scrub_pins(pins, _scrub_text)
        out: list[PreviewPin] = []
        for pin in scrubbed:
            image = pin.image_data_url
            if isinstance(image, str) and image:
                clean_image = (
                    scrub_image_data_url(extra_values, image)
                    if extra_values is not None
                    else image
                )
                clean_image = self.nets.out_of_image_data_url(session_id, clean_image)
                if clean_image != image:
                    pin = pin.model_copy(update={"image_data_url": clean_image})
            out.append(pin)
        return out

    def _scrub_session_attachments(
        self,
        session_id: str,
        raw_attachments: Sequence[MessageAttachment | dict[str, Any]],
        *,
        extra_values: Values | None = None,
    ) -> list[MessageAttachment]:
        if not raw_attachments:
            return []

        def _scrub_text(text: str) -> str:
            if not text:
                return text
            if extra_values is not None:
                text = extra_values.out_of(text)
            return self.nets.out_of(session_id, text)

        out: list[MessageAttachment] = []
        for item in raw_attachments:
            data = item.model_dump() if isinstance(item, MessageAttachment) else dict(item)
            is_file = data.get("kind") == "file"
            title = _scrub_text(str(data.get("title", "")))[:MAX_ATTACHMENT_TITLE_CHARS]
            source = _scrub_text(str(data.get("source", "")))[:MAX_GIVEN_SOURCE_CHARS if is_file else MAX_ATTACHMENT_SOURCE_CHARS]
            text = clamp_utf8_bytes(
                _scrub_text(str(data.get("text", ""))), MAX_ATTACHMENT_TEXT_BYTES
            )
            cleaned = {
                "kind": data.get("kind", "window"),
                "title": title,
                "source": source,
                "text": text,
                "size": data.get("size", 0) if is_file else 0,
                "id": data.get("id", "") if is_file else "",
            }
            out.append(MessageAttachment.model_validate(cleaned))
        return within_limits(out)

    async def _take_given(self, session: SessionSummary, attachments: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
        """Puts the files of a message where the agent works. When one is missing the message stays with the person."""
        if not any(map(is_coming, attachments)):
            return attachments
        try:
            if session.without_project:
                await self.own_folders.ready(session.workspace_path)
            return await self.given.take(session, attachments)
        except (Refused, GitProblem, OSError) as exc:
            said = exc.detail if isinstance(exc, Refused) else str(exc) if isinstance(exc, GitProblem) else app_words.given_gone("")
            logger.warning("Files of a message stayed behind: %s", type(exc).__name__)
            await self.broadcaster.broadcast(session.id, {"type": "error", "message": str(said)})
            return None

    async def handle_steer(
        self,
        session_id: str,
        content: str,
        mode: str = "queue",
        images: list[str] | None = None,
        *,
        worker: WorkerChoice | None = None,
        audio: dict[str, Any] | None = None,
        pins: list[PreviewPin | dict[str, Any]] | None = None,
        attachments: Sequence[MessageAttachment | dict[str, Any]] | None = None,
    ) -> None:
        try:
            check_frame_size(_message_frame(content, images, audio, pins, attachments))
        except ValueError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": str(exc)},
            )
            return

        audio_input: AudioPayload | None = None
        if audio is not None:
            try:
                audio_input = parse_audio_clip(audio)
            except ValueError as exc:
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": str(exc)},
                )
                return

        await self._handle_steer_validated(
            session_id,
            content,
            mode=mode,
            images=images,
            worker=worker,
            audio_input=audio_input,
            pins=pins,
            attachments=attachments,
        )

    async def _handle_steer_validated(
        self,
        session_id: str,
        content: str,
        mode: str = "queue",
        images: list[str] | None = None,
        *,
        worker: WorkerChoice | None = None,
        audio_input: AudioPayload | None = None,
        pins: list[PreviewPin | dict[str, Any]] | None = None,
        attachments: Sequence[MessageAttachment | dict[str, Any]] | None = None,
        live_times: Any = None,
    ) -> None:
        arrived = arrival(live_times) if self.computer and session_id in self.computer.live else None
        session = await self.db.get_session(session_id)
        if arrived:
            arrived.setdefault("session", time.time())
        if session is None:
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": "Session not found."}
            )
            return
        if session.agent_id == "phone":
            await self.broadcaster.broadcast(
                session_id, {"type": "error", "message": app_words.PHONE_SESSION_READ_ONLY}
            )
            return

        selected = await self._selected(session_id, worker) if worker else None
        if worker and not selected:
            return
        session = session.for_turn(selected)
        cleaned = content.strip()
        cleaned_images = [img for img in (images or []) if isinstance(img, str) and img]
        try:
            normalized_pins = normalize_pins(pins)
        except ValidationError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": _invalid_pin_message(exc)},
            )
            return
        try:
            raw_attachments = _validate_raw_attachments(attachments)
        except ValidationError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": _invalid_attachment_message(exc)},
            )
            return
        if (
            not cleaned
            and not cleaned_images
            and not normalized_pins
            and not raw_attachments
            and audio_input is None
        ):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": "Message can’t be empty."},
            )
            return
        if (taken := await self._take_given(session, raw_attachments)) is None:
            return
        raw_attachments = taken

        scrubbed_pins: list[PreviewPin] = []
        scrubbed_attachments: list[MessageAttachment] = []
        if selected or normalized_pins or raw_attachments:
            keys_learned = await self._learn_keys(session)
            if selected and (not keys_learned or has_secret(cleaned) or self.nets.out_of(session_id, cleaned) != cleaned):
                await self.broadcaster.broadcast(session_id, {"type": "error", "message": app_words.OUTBOX_PRIVATE})
                return
            if await self.db.get_session(session_id) is None:
                self.nets.forget(session_id)
                await self.broadcaster.broadcast(
                    session_id, {"type": "error", "message": "Session not found."}
                )
                return
            if keys_learned and self.nets.knows(session_id):
                if normalized_pins:
                    scrubbed_pins = self._scrub_session_pins(session_id, normalized_pins)
                if raw_attachments:
                    scrubbed_attachments = self._scrub_session_attachments(
                        session_id, raw_attachments
                    )
            else:
                if normalized_pins:
                    logger.info("Omitting preview pins from steer because secret scan failed.")
                if raw_attachments:
                    logger.info("Omitting attachments from steer because secret scan failed.")
                if not cleaned and not cleaned_images and audio_input is None:
                    error_msg = (
                        _ATTACHMENTS_SCAN_FAILED_ERROR
                        if raw_attachments and not normalized_pins
                        else _PINS_SCAN_FAILED_ERROR
                    )
                    await self.broadcaster.broadcast(
                        session_id,
                        {"type": "error", "message": error_msg},
                    )
                    return

        rt = self._rt(session_id)
        audio_checked_for: tuple[str, str] | None = None
        checked_model_rev: int | None = None
        if audio_input is not None:
            async with rt.lock:
                checked_model_rev = rt.model_revision
                driver_rejected = (
                    rt.active_run_id is not None
                    and session.agent_id != LOCAL_AGENT
                    and not (selected or rt.worker or rt.following)
                    and rt.active_driver_supports_audio is False
                )
            if driver_rejected or not await self._session_accepts_audio(session):
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
                )
                return
            audio_checked_for = (session.agent_id, session.model_id)

        steer_mode = "interrupt" if mode == "interrupt" else "queue"
        fut_app_ids: list[str] = []
        fut_q_ids: list[str] = []
        fut_secret_ids: list[str] = []
        start_fresh = False

        async with rt.lock:
            if lock_reason := self._move_lock_reason(session_id):
                await self.broadcaster.broadcast(
                    session_id, {"type": "error", "message": lock_reason}
                )
                return
            if rt.stopping_run_id is not None:
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "error",
                        "message": "Session is stopping. Try again in a moment.",
                    },
                )
                return

            if (
                audio_input is not None
                and checked_model_rev is not None
                and rt.model_revision != checked_model_rev
            ):
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
                )
                return

            if rt.active_run_id is None and not rt.following:
                start_fresh = True
            else:
                if (
                    audio_input is not None
                    and session.agent_id != LOCAL_AGENT
                    and not (selected or rt.worker or rt.following)
                    and rt.active_driver_supports_audio is False
                ):
                    await self.broadcaster.broadcast(
                        session_id,
                        {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
                    )
                    return
                steer = QueuedSteer(
                    id=str(uuid.uuid4()),
                    content=cleaned,
                    mode=steer_mode,
                    image_data_urls=cleaned_images,
                    audio_clips=[audio_input.clip] if audio_input is not None else [],
                    created_at=utc_now(),
                    attachments=scrubbed_attachments,
                )
                steer._arrival = arrived
                separate = bool(selected or rt.worker or rt.following)
                if separate:
                    steer.worker = selected
                    steer.pins = scrubbed_pins
                    rt.following.append(steer)
                    if audio_input is not None:
                        rt.following_audio[steer.id] = audio_input
                else:
                    rt.steer_queue.append(steer)
                if not separate and scrubbed_pins:
                    steer.pins = list(scrubbed_pins)
                    rt.steer_pins[steer.id] = list(scrubbed_pins)
                if not separate and audio_input is not None:
                    rt.pending_steer_audio[steer.id] = [audio_input]

                await self._keep_held(session_id)
                if steer_mode == "interrupt":
                    fut_app_ids, fut_q_ids, fut_secret_ids = self._interrupt_step(session_id, rt)

        if start_fresh:
            await self._handle_user_message_validated(
                session_id,
                cleaned,
                images=cleaned_images,
                pins=scrubbed_pins,
                attachments=scrubbed_attachments,
                audio_input=audio_input,
                audio_checked_for=audio_checked_for,
                worker=selected,
                arrived=arrived,
            )
            return

        steer_payload = steer.model_dump()
        steer_payload["queue_group"] = "following" if separate else "turn"
        if scrubbed_pins:
            steer_payload["pins"] = [pin.model_dump() for pin in scrubbed_pins]
        await self.broadcaster.broadcast(
            session_id,
            {"type": "steer_queued", "steer": steer_payload},
        )

        if steer_mode == "interrupt":
            await self._finish_interrupt(session_id, fut_app_ids, fut_q_ids, fut_secret_ids)

    def _interrupt_step(
        self, session_id: str, rt: _SessionRuntime
    ) -> tuple[list[str], list[str], list[str]]:
        # Capture exact active step task & mark generation BEFORE any await (H06).
        rt.pending_interrupt = True
        if rt.active_step_task is not None and not rt.active_step_task.done():
            rt.interrupted_step_gen = rt.active_step_gen
            rt.active_step_task.cancel()
        fut_app_ids = self.approvals.cancel_for_session(session_id)
        fut_q_ids = self.questions.cancel_for_session(session_id)
        fut_secret_ids = self.asked.cancel_for_session(session_id) if self.asked is not None else []
        return fut_app_ids, fut_q_ids, fut_secret_ids

    async def _finish_interrupt(
        self, session_id: str, fut_app_ids: list[str], fut_q_ids: list[str], fut_secret_ids: list[str]
    ) -> None:
        db_app_ids = await self.db.cancel_pending_approvals(session_id)
        db_q_ids = await self.db.cancel_pending_questions(session_id)
        for aid in sorted(set(fut_app_ids) | set(db_app_ids)):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "approval_cancelled", "approval_id": aid},
            )
        for qid in sorted(set(fut_q_ids) | set(db_q_ids)):
            await self.broadcaster.broadcast(
                session_id,
                {"type": "question_cancelled", "question_id": qid},
            )
        for sid in fut_secret_ids:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "secret_cancelled", "id": sid},
            )

    async def move_steer(self, session_id: str, steer_id: str, group: str, order: list[str], target: str) -> bool:
        """Move a waiting entry without cancelling, sending or losing attachments."""
        rt = self._runtimes.get(session_id)
        if rt is None:
            return False
        async with rt.lock:
            if self._move_lock_reason(session_id) is not None or rt.stopping_run_id is not None:
                return False
            items = {"turn": rt.steer_queue, "following": rt.following, "paused": rt.held}.get(group)
            if not items or order != [item.id for item in items] or steer_id not in order or target not in order:
                return False
            start, end = order.index(steer_id), order.index(target)
            if start == end or any(item.mode != "queue" for item in items[min(start, end):max(start, end) + 1]):
                return False
            if group == "following" and not rt.active_run_id and min(start, end) == 0:
                return False  # The next worker may already be starting.
            items.insert(end, items.pop(start))
            ids = [item.id for item in (*rt.steer_queue, *rt.following, *rt.held)]
            if not await self._keep_held(session_id):
                items.insert(start, items.pop(end))
                return False
        await self.broadcaster.broadcast(session_id, {"type": "steers_reordered", "ids": ids})
        return True

    async def change_steer(
        self, session_id: str, steer_id: str, original: str, content: str | None, interrupt: bool
    ) -> bool:
        """Keep the same queue entry and attachments, even if the caller loses the reply."""
        rt = self._runtimes.get(session_id)
        if rt is None or interrupt == (content is not None):
            return False
        if content is not None:
            content = content.strip()
            session = await self.db.get_session(session_id)
            if not content or has_secret(content) or session is None:
                return False
            values = await self._refresh_comment_nets(session)
            if values is None or self.nets.out_of(session_id, values.out_of(content)) != content:
                return False

        if any(item.id == steer_id for item in rt.held):
            return await self._change_held(session_id, rt, steer_id, original, content)
        async with rt.lock:
            if self._move_lock_reason(session_id) is not None or rt.stopping_run_id is not None:
                return False
            for idx, item in enumerate((*rt.steer_queue, *rt.following)):
                if item.id != steer_id:
                    continue
                if item.content != original or item.mode != "queue":
                    return False
                retry = interrupt and rt.active_run_id is None
                if retry:
                    if not rt.following or rt.following[0] is not item:
                        return False
                elif interrupt:
                    item.mode = "interrupt"
                    cancelled = self._interrupt_step(session_id, rt)
                elif content is not None:
                    item.content = content
                    await self._keep_held(session_id)
                changed = self.get_queued_steers(session_id)[idx]
                break
            else:
                return False
        if retry:
            await self._start_following(session_id)
            return True
        await self.broadcaster.broadcast(session_id, {"type": "steer_queued", "steer": changed.model_dump()})
        if interrupt:
            await self._finish_interrupt(session_id, *cancelled)
        return True

    async def _change_held(
        self, session_id: str, rt: _SessionRuntime, steer_id: str, original: str, content: str | None
    ) -> bool:
        """New words for a paused message, or, without them, a person sends it."""
        cancelled: tuple[list[str], list[str], list[str]] | None = None
        async with rt.lock:
            item = next((s for s in rt.held if s.id == steer_id), None)
            if item is None or item.content != original or rt.stopping_run_id is not None:
                return False
            if self._move_lock_reason(session_id) is not None:
                return False
            if content is not None:
                item.content = content
            else:
                rt.held.remove(item)
                item.paused = False
                recorded = rt.held_audio.pop(item.id, [])
                idle = rt.active_run_id is None
                if idle or item.worker or rt.worker or rt.following:
                    rt.following.insert(0, item)
                    if recorded:
                        rt.following_audio[item.id] = recorded[0]
                else:
                    rt.steer_queue.append(item)
                    if item.pins:
                        rt.steer_pins[item.id] = list(item.pins)
                    if recorded:
                        rt.pending_steer_audio[item.id] = recorded
                if not idle:
                    item.mode = "interrupt"
                    cancelled = self._interrupt_step(session_id, rt)
        if content is None and cancelled is None:
            try:
                await self._start_following(session_id)
            finally:
                async with rt.lock:
                    if item in rt.following and rt.active_run_id is None:
                        # It could not be sent. It waits here again.
                        if item.id in rt.following_audio:
                            rt.held_audio[item.id] = [rt.following_audio.pop(item.id)]
                        rt.following.remove(item)
                        item.paused, item.mode = True, "queue"
                        rt.held.insert(0, item)
        async with rt.lock:
            await self._keep_held(session_id)
        await self._say_queued(session_id, [steer_id])
        if cancelled:
            await self._finish_interrupt(session_id, *cancelled)
        return True

    async def cancel_steer(self, session_id: str, steer_id: str) -> bool:
        rt = self._rt(session_id)
        removed = False
        first = False
        async with rt.lock:
            if self._move_lock_reason(session_id) is not None:
                return False
            if paused := next((s for s in rt.held if s.id == steer_id), None):
                rt.held.remove(paused)
                rt.held_audio.pop(steer_id, None)
                removed = True
            for idx, item in enumerate((*rt.steer_queue, *rt.following)):
                if item.id == steer_id:
                    if idx < len(rt.steer_queue):
                        rt.steer_queue.pop(idx)
                    else:
                        first = idx == len(rt.steer_queue)
                        rt.following.pop(idx - len(rt.steer_queue))
                        rt.following_audio.pop(steer_id, None)
                    rt.steer_pins.pop(steer_id, None)
                    rt.pending_steer_audio.pop(steer_id, None)
                    removed = True
                    break
            if removed:
                await self._keep_held(session_id)
        if removed:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "steer_cancelled", "steer_id": steer_id},
            )
            if first:
                await self._start_following(session_id)
        return removed

    async def _drain_steers(
        self, session_id: str, *, run_id: str | None = None
    ) -> list[ChatMessage]:
        rt = self._rt(session_id)
        async with rt.lock:
            if not rt.steer_queue:
                return []
            if run_id is not None and (
                rt.active_run_id != run_id or rt.stopping_run_id == run_id
            ):
                return []

        session = await self.db.get_session(session_id)
        attach_comments = False
        fresh_values: Values | None = None
        scrub_comment: Callable[[str], str] | None = None
        pins_scan_failed = False
        scan_done = False
        # Refresh before clearing `rt.steer_queue` so Stop or cancellation never drops queued steers.
        if session is not None and await self.db.list_line_comments(session_id):
            fresh_values = await self._refresh_comment_nets(session)
            if await self.db.get_session(session_id) is None:
                self.nets.forget(session_id)
                async with rt.lock:
                    if run_id is None or rt.active_run_id == run_id:
                        rt.steer_queue.clear()
                        rt.steer_pins.clear()
                        self._clear_run_audio(session_id, steers=True, run_id=run_id)
                return []
            if fresh_values is not None:
                attach_comments = True
                scrub_comment = lambda text: self.nets.out_of(session_id, fresh_values.out_of(text))
            else:
                pins_scan_failed = True
            scan_done = True

        pending: list[QueuedSteer] = []
        pending_pins: dict[str, list[PreviewPin]] = {}
        pending_audio: dict[str, list[AudioPayload]] = {}

        while True:
            async with rt.lock:
                if not rt.steer_queue:
                    return []
                if run_id is not None and (
                    rt.active_run_id != run_id or rt.stopping_run_id == run_id
                ):
                    return []
                needs_scan = (
                    not scan_done
                    and session is not None
                    and any(
                        bool(rt.steer_pins.get(item.id)) or bool(item.attachments)
                        for item in rt.steer_queue
                    )
                )
                has_audio = any(
                    steer.audio_clips or steer.id in rt.pending_steer_audio
                    for steer in rt.steer_queue
                )
                model_rev = rt.model_revision
                if not needs_scan and not has_audio:
                    pending = list(rt.steer_queue)
                    rt.saving_steers.update((s.id, s) for s in pending)
                    pending_pins = {item.id: rt.steer_pins.pop(item.id, []) for item in pending}
                    rt.steer_queue.clear()
                    rt.steer_pins.clear()
                    break

            if needs_scan:
                if not await self._learn_keys(session):
                    pins_scan_failed = True
                if await self.db.get_session(session_id) is None:
                    self.nets.forget(session_id)
                    async with rt.lock:
                        if run_id is None or rt.active_run_id == run_id:
                            rt.steer_queue.clear()
                            rt.steer_pins.clear()
                            self._clear_run_audio(session_id, steers=True, run_id=run_id)
                    return []
                scan_done = True
                continue

            # Re-fetch session right before checking audio so mid-drain model switches cannot slip through.
            session = await self.db.get_session(session_id)
            if session is None:
                self.nets.forget(session_id)
                async with rt.lock:
                    if run_id is None or rt.active_run_id == run_id:
                        rt.steer_queue.clear()
                        rt.steer_pins.clear()
                        self._clear_run_audio(session_id, steers=True, run_id=run_id)
                return []
            async with rt.lock:
                if run_id is not None and (
                    rt.active_run_id != run_id or rt.stopping_run_id == run_id
                ):
                    return []
                if rt.model_revision != model_rev:
                    continue
                driver_rejected = (
                    session.agent_id != LOCAL_AGENT
                    and rt.active_driver_supports_audio is False
                )
            audio_ok = (
                not driver_rejected
                and await self._session_accepts_audio(session)
            )
            rejected_steers: list[QueuedSteer] = []
            has_remaining = False
            retry = False
            async with rt.lock:
                if not rt.steer_queue:
                    return []
                if run_id is not None and (
                    rt.active_run_id != run_id or rt.stopping_run_id == run_id
                ):
                    return []
                if rt.model_revision != model_rev or (
                    not scan_done
                    and any(
                        bool(rt.steer_pins.get(item.id)) or bool(item.attachments)
                        for item in rt.steer_queue
                    )
                ):
                    retry = True
                else:
                    if (
                        audio_ok
                        and session.agent_id != LOCAL_AGENT
                        and rt.active_driver_supports_audio is False
                    ):
                        audio_ok = False
                    all_pending = list(rt.steer_queue)
                    if not audio_ok:
                        rejected_steers = [
                            steer
                            for steer in all_pending
                            if steer.audio_clips or steer.id in rt.pending_steer_audio
                        ]
                        if not rejected_steers:
                            # Audio steers were cancelled during the check; retry to drain text steers.
                            retry = True
                        else:
                            remaining = [
                                steer
                                for steer in all_pending
                                if not (steer.audio_clips or steer.id in rt.pending_steer_audio)
                            ]
                            rt.steer_queue = remaining
                            await self._keep_held(session_id)
                            has_remaining = bool(remaining)
                            for steer in rejected_steers:
                                rt.pending_steer_audio.pop(steer.id, None)
                                rt.steer_pins.pop(steer.id, None)
                    else:
                        pending = all_pending
                        rt.saving_steers.update((s.id, s) for s in pending)
                        pending_pins = {item.id: rt.steer_pins.pop(item.id, []) for item in pending}
                        rt.steer_queue.clear()
                        rt.steer_pins.clear()
                        pending_audio = {
                            steer.id: rt.pending_steer_audio.pop(steer.id)
                            for steer in pending
                            if steer.id in rt.pending_steer_audio
                        }
            if retry:
                continue
            if rejected_steers:
                for steer in rejected_steers:
                    await self.broadcaster.broadcast(
                        session_id,
                        {"type": "steer_cancelled", "steer_id": steer.id},
                    )
                if has_remaining:
                    await self.broadcaster.broadcast(
                        session_id,
                        {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
                    )
                    continue
                raise AgentProblem(app_words.AUDIO_UNSUPPORTED)
            break

        finished = False
        try:
            applied = await self._save_steers(
                session_id, rt, run_id, session, pending, pending_pins, pending_audio,
                pins_scan_failed, fresh_values, attach_comments, scrub_comment,
            )
            finished = True
            return applied
        finally:
            await self._finish_saving(session_id, rt, pending, finished)

    async def _finish_saving(
        self, session_id: str, rt: _SessionRuntime, pending: list[QueuedSteer], finished: bool,
    ) -> None:
        async with rt.steers_saved:
            for item in pending:
                rt.saving_steers.pop(item.id)
            rt.steers_saved.notify_all()
            if not finished and session_id not in self.db.disk_paused:
                # Cancellation can arrive on either side of a commit, even mid-batch.
                unsent = {m["id"] for m in (await self.db.all_held()).get(session_id, [])}
                for item in pending:
                    if item.id in unsent:
                        item.paused, item.mode = True, "queue"
                        rt.held.append(item)
            await self._keep_held(session_id)

    async def _save_steers(
        self, session_id: str, rt: _SessionRuntime, run_id: str | None, session: SessionSummary | None,
        pending: list[QueuedSteer], pending_pins: dict[str, list[PreviewPin]], pending_audio: dict[str, list[AudioPayload]],
        pins_scan_failed: bool, fresh_values: Values | None, attach_comments: bool, scrub_comment: Callable[[str], str] | None,
    ) -> list[ChatMessage]:
        applied: list[ChatMessage] = []
        arrivals: list[dict[str, float]] = []
        drained_audio: list[AudioPayload] = []
        superseded = False
        deleted = False
        took_by_hand = False
        has_pending_comments = attach_comments
        for steer in pending:
            steer_audio = pending_audio.get(steer.id, [])
            raw_pins = pending_pins.get(steer.id) or []
            pins_dropped = False
            if raw_pins and (pins_scan_failed or not self.nets.knows(session_id)):
                logger.info("Omitting preview pins from steer because secret scan failed.")
                scrubbed_pins: list[PreviewPin] = []
                pins_dropped = True
            elif raw_pins:
                scrubbed_pins = self._scrub_session_pins(
                    session_id, raw_pins, extra_values=fresh_values
                )
            else:
                scrubbed_pins = []
            raw_attachments = list(steer.attachments)
            attachments_dropped = False
            if raw_attachments and (pins_scan_failed or not self.nets.knows(session_id)):
                logger.info("Omitting attachments from steer because secret scan failed.")
                scrubbed_attachments: list[MessageAttachment] = []
                attachments_dropped = True
            elif raw_attachments:
                scrubbed_attachments = self._scrub_session_attachments(
                    session_id, raw_attachments, extra_values=fresh_values
                )
            else:
                scrubbed_attachments = []
            if (
                (pins_dropped or attachments_dropped)
                and not steer.content.strip()
                and not steer.image_data_urls
                and not steer_audio
                and not scrubbed_pins
                and not scrubbed_attachments
                and not has_pending_comments
            ):
                error_msg = (
                    _ATTACHMENTS_SCAN_FAILED_ERROR
                    if attachments_dropped and not pins_dropped
                    else _PINS_SCAN_FAILED_ERROR
                )
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "steer_cancelled", "steer_id": steer.id},
                )
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": error_msg},
                )
                continue
            by_hand = (
                self.keeper.take_by_hand(session_id)
                if not took_by_hand and self.keeper is not None
                else []
            )
            steer_msg = ChatMessage(
                id=steer.id,
                session_id=session_id,
                role="steer",
                content=steer.content,
                image_data_urls=list(steer.image_data_urls),
                audio_clips=[item.clip for item in steer_audio],
                agent_mode=session.agent_mode if session else None,
                created_at=utc_now(),
                by_hand=by_hand,
                pins=scrubbed_pins,
                attachments=scrubbed_attachments,
            )
            saved = await self.db.add_message(
                steer_msg,
                attach_comments=has_pending_comments,
                scrub=scrub_comment,
            )
            if saved is None:
                deleted = True
                break
            took_by_hand = True
            has_pending_comments = False
            if saved.attachments and self.keeper is not None:
                for attachment in saved.attachments:
                    await self.keeper.taint(session_id, conversation.attachment_source(attachment))
            async with rt.lock:
                if run_id is not None and (
                    rt.active_run_id != run_id or rt.stopping_run_id == run_id
                ):
                    superseded = True
                    break
                if steer_audio:
                    rt.pending_audio[saved.id] = list(steer_audio)
                    drained_audio.extend(steer_audio)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "steer_applied",
                    "steer_id": steer.id,
                    "message": saved.model_dump(),
                },
            )
            applied.append(saved)
            if steer._arrival:
                arrivals.append(steer._arrival)
        if deleted:
            async with rt.lock:
                if run_id is None or rt.active_run_id == run_id:
                    self._clear_run_audio(session_id, steers=True, run_id=run_id)
            return []
        if not superseded:
            async with rt.lock:
                if run_id is None or (
                    rt.active_run_id == run_id and rt.stopping_run_id != run_id
                ):
                    rt.active_turn_audio = drained_audio
        if applied and (session := await self.db.get_session(session_id)):
            # The pointed app lasts for one message, even when the live conversation continues.
            if self.computer and self.computer.is_in_front(session_id):
                self.computer.end_run(session_id)
            if rt.timeline:
                rt.timeline.start(arrivals)
            await self._note_files(session, applied[-1].id, begins_run=False)
        return applied

    def _session_repos(self, session: SessionSummary) -> list[Any]:
        record = self.keeper.record_of(session.id) if self.keeper is not None else None
        raw = getattr(record, "repos", None) if record is not None else None
        return list(raw) if raw else []

    def _session_folders(
        self, session: SessionSummary, *, include_read_only: bool = True
    ) -> list[str]:
        folders: list[str] = []
        for folder in (session.workspace_path, session.copy_of):
            if folder:
                folders.append(folder)
        for repo in self._session_repos(session):
            if not include_read_only and getattr(repo, "read_only", False):
                continue
            for folder in (getattr(repo, "folder", None), getattr(repo, "path", None)):
                if folder:
                    folders.append(str(folder))
        return list(dict.fromkeys(folders))

    def _session_read_only_folders(self, session: SessionSummary) -> list[str]:
        folders: list[str] = []
        for repo in self._session_repos(session):
            if not getattr(repo, "read_only", False):
                continue
            for folder in (getattr(repo, "folder", None), getattr(repo, "path", None)):
                if folder:
                    folders.append(str(folder))
        return list(dict.fromkeys(folders))

    def _repo_security(
        self, session: SessionSummary
    ) -> tuple[tuple[str, ...], tuple[str, ...], list[Any] | None]:
        repos = self._session_repos(session)
        if not repos:
            return (), (), None
        read_only: list[str] = []
        git_paths: list[str] = []
        for repo in repos:
            rel_path = str(getattr(repo, "rel_path", "") or "")
            repo_path = str(getattr(repo, "path", "") or "")
            repo_folder = str(getattr(repo, "folder", "") or "")
            if getattr(repo, "read_only", False):
                if repo_path:
                    read_only.append(repo_path)
                if repo_folder:
                    read_only.append(repo_folder)
                if rel_path and rel_path != "." and session.workspace_path:
                    read_only.append(os.path.join(session.workspace_path, rel_path))
                continue
            if getattr(repo, "kind", "git") in ("git", "submodule"):
                for base in (repo_folder, repo_path):
                    if not base:
                        continue
                    git_paths.append(os.path.join(base, ".git"))
                    modules = os.path.join(base, ".git", "modules")
                    if os.path.lexists(modules):
                        git_paths.append(modules)
        return (
            tuple(dict.fromkeys(read_only)),
            tuple(dict.fromkeys(git_paths)),
            repos if len(repos) >= 2 else None,
        )

    async def _learn_keys(self, session: SessionSummary) -> bool:
        try:
            repos = self._session_repos(session)
            budget = min(60.0, MAX_SNAPSHOT_SECONDS * max(1, len(repos)))
            async with asyncio.timeout(budget):
                record = self.keeper.record_of(session.id) if self.keeper is not None else None
                candidates = (
                    *self._session_folders(session, include_read_only=False),
                    record.project if record is not None else None,
                )
                folders = tuple(
                    dict.fromkeys(
                        folder for folder in candidates if folder and os.path.isdir(folder)
                    )
                )
                ro_folders = tuple(
                    folder
                    for folder in self._session_read_only_folders(session)
                    if os.path.isdir(folder)
                )
                if not folders and not ro_folders:
                    return False
                await self.nets.begin(session.id, *folders, read_only_folders=ro_folders)
            return True
        except Exception as exc:
            logger.info("Could not read files with keys before message: %s", type(exc).__name__)
            return False

    async def _note_files(
        self,
        session: SessionSummary,
        message_id: str,
        *,
        begins_run: bool,
        run_id: str | None = None,
        keys_learned: bool = False,
    ) -> None:
        """So that the files can be put back to how they were before a message, and that its own
        changes can be told from others."""

        runtime = self._rt(session.id)
        runtime.saved_before = None
        runtime.extra_files = 0
        is_noted = False
        repos = self._session_repos(session)

        async def snapshot() -> None:
            nonlocal is_noted
            if len(repos) >= 2:
                writable_count = sum(1 for repo in repos if not getattr(repo, "read_only", False))
                budget = min(60.0, MAX_SNAPSHOT_SECONDS * max(1, writable_count))
                async with asyncio.timeout(budget):
                    taken = await take_multi_snapshot(repos, session.id, message_id)
                    is_noted = bool(taken) and all(sha is not None for sha in taken.values())
            else:
                async with asyncio.timeout(MAX_SNAPSHOT_SECONDS):
                    is_noted = await take_snapshot(session.workspace_path, session.id, message_id) is not None

        async def learn_keys() -> None:
            folders = self._session_folders(session, include_read_only=False)
            ro_folders = self._session_read_only_folders(session)
            budget = min(60.0, MAX_SNAPSHOT_SECONDS * max(1, len(repos)))
            async with asyncio.timeout(budget):
                await self.nets.begin(session.id, *folders, read_only_folders=ro_folders)

        async def keep_keys() -> None:
            if self.losses is None or not begins_run:
                return
            current = run_id or self._rt(session.id).active_run_id or message_id
            async with asyncio.timeout(MAX_SNAPSHOT_SECONDS):
                folders = self._session_folders(session, include_read_only=False)
                await self.losses.before(session.id, current, *folders)

        # Run learn_keys before snapshot so keep_out_of_git finishes updating info/exclude before `git add`.
        if not keys_learned:
            try:
                await learn_keys()
            except Exception as problem:
                logger.info("The files as they are were not noted: %s", problem)
        notes = [snapshot(), keep_keys()]
        if self.keeper is not None:
            notes.append(self.keeper.before_message(session, begins_run=begins_run))
        for problem in await asyncio.gather(*notes, return_exceptions=True):
            if isinstance(problem, Exception):
                # Work goes on without it. Going back then says that it is not possible.
                logger.info("The files as they are were not noted: %s", problem)
        if is_noted and len(repos) < 2:
            runtime.saved_before = message_id
        if self.keeper is not None:
            await self.keeper.noted(session.id, is_noted)

    async def _new_instructions(self, session: SessionSummary) -> Instructions | None:
        """What the project asks for, when the model does not know it yet or it has changed since."""
        if session.agent_id != LOCAL_AGENT:
            return None
        now = await asyncio.to_thread(
            instructions.of_project, session.workspace_path, session.copy_of,
            room=self.lmstudio.context_in_use(session.context_length),
        )
        last = await self.db.last_instructions(session.id)
        return None if now.text == (last.text if last else "") else now

    async def _instructions_below(self, session: SessionSummary, path: str) -> str:
        """What the folder of a file asks for, when it lies further down and the model reads or changes
        something there for the first time."""
        if not await asyncio.to_thread(instructions.below, session.workspace_path, path, lambda heading: False):
            return ""
        history = await self.db.list_messages(session.id)
        if self._is_api_agent(session.agent_id):
            known = [
                str(entry["content"])
                for group in conversation.groups_of(history, is_vision=False)
                for entry in group
                if isinstance(entry.get("content"), str)
            ]
        else:
            known = [
                str(m["content"])
                for m in self._write_out(
                    session, history, is_vision=False, nudge=False, agreed=None, agreed_loaded=True
                )
            ]

        def is_told(heading: str) -> bool:
            return any(heading in text and conversation.INSTRUCTIONS_BEGIN in text for text in known)

        return await asyncio.to_thread(instructions.below, session.workspace_path, path, is_told)

    async def _refresh_comment_nets(
        self, session: SessionSummary, *, skip_begin: bool = False
    ) -> Values | None:
        """Initializes and refreshes secret values; returns None when scanning fails."""
        record = self.keeper.record_of(session.id) if self.keeper is not None else None
        candidates = (
            *self._session_folders(session, include_read_only=False),
            record.project if record else None,
        )
        folders = tuple(
            dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
        )
        ro_folders = tuple(
            folder
            for folder in self._session_read_only_folders(session)
            if os.path.isdir(folder)
        )
        if not folders and not ro_folders:
            merged = Values()
            _merge_net_values(merged, self.nets, session.id)
            return merged
        repos = self._session_repos(session)
        budget = min(60.0, MAX_SNAPSHOT_SECONDS * max(1, len(repos)))
        if not skip_begin or not self.nets.knows(session.id):
            try:
                async with asyncio.timeout(budget):
                    await self.nets.begin(session.id, *folders, read_only_folders=ro_folders)
            except Exception as exc:
                logger.info("Could not refresh secret net before message: %s", type(exc).__name__)
                return None
        try:
            async with asyncio.timeout(budget):
                merged = await self.nets.fresh_values(folders, read_only_folders=ro_folders)
        except Exception as exc:
            logger.info("Could not scan secret files before message: %s", type(exc).__name__)
            return None
        _merge_net_values(merged, self.nets, session.id)
        return merged

    async def handle_user_message(
        self,
        session_id: str,
        content: str,
        images: list[str] | None = None,
        *,
        worker: WorkerChoice | None = None,
        delivery: Delivery | None = None,
        asked: Asked | None = None,
        audio: dict[str, Any] | None = None,
        pins: list[PreviewPin | dict[str, Any]] | None = None,
        attachments: Sequence[MessageAttachment | dict[str, Any]] | None = None,
    ) -> None:
        try:
            check_frame_size(_message_frame(content, images, audio, pins, attachments))
        except ValueError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": str(exc)},
            )
            return

        audio_input: AudioPayload | None = None
        if audio is not None:
            try:
                audio_input = parse_audio_clip(audio)
            except ValueError as exc:
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "error", "message": str(exc)},
                )
                return

        await self._handle_user_message_validated(
            session_id,
            content,
            images=images,
            delivery=delivery,
            asked=asked,
            worker=worker,
            audio_input=audio_input,
            pins=pins,
            attachments=attachments,
        )

    async def _handle_user_message_validated(
        self,
        session_id: str,
        content: str,
        images: list[str] | None = None,
        *,
        worker: WorkerChoice | None = None,
        queued: QueuedSteer | None = None,
        delivery: Delivery | None = None,
        asked: Asked | None = None,
        audio_input: AudioPayload | None = None,
        audio_checked_for: tuple[str, str] | None = None,
        pins: list[PreviewPin | dict[str, Any]] | None = None,
        attachments: Sequence[MessageAttachment | dict[str, Any]] | None = None,
        live_times: Any = None,
        arrived: dict[str, float] | None = None,
    ) -> None:
        if self.computer and session_id in self.computer.live and not arrived:
            arrived = (queued and queued._arrival) or arrival(live_times)
        selected = await self._selected(session_id, worker, queued) if worker else None
        if worker and not selected:
            return
        try:
            normalized_pins = normalize_pins(pins)
        except ValidationError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": _invalid_pin_message(exc)},
            )
            return
        try:
            raw_attachments = _validate_raw_attachments(attachments)
        except ValidationError as exc:
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": _invalid_attachment_message(exc)},
            )
            return
        if any(map(is_coming, raw_attachments)) and (there := await self.db.get_session(session_id)):
            if (taken := await self._take_given(there, raw_attachments)) is None:
                return
            raw_attachments = taken

        rt = self._rt(session_id)
        run_id = str(uuid.uuid4())

        # Reserve session atomically under per-session lock BEFORE any suspending write (H05).
        async with rt.lock:
            if session_id in self.db.disk_paused:
                await self.broadcaster.broadcast(session_id, {"type": "error", "message": app_words.DISK_PAUSED})
                return
            if lock_reason := self._move_lock_reason(session_id):
                await self.broadcaster.broadcast(
                    session_id, {"type": "error", "message": lock_reason}
                )
                return
            if rt.stopping_run_id is not None:
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "error",
                        "message": "Session is stopping. Try again in a moment.",
                    },
                )
                return
            pending = self.keeper.live(session_id).pending_send if self.keeper is not None else None
            if (pending is not None and pending.owner is not asyncio.current_task()) or (
                rt.active_run_id is not None or (rt.active_task is not None and not rt.active_task.done())
                or (rt.following and queued is None)
            ):
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "error",
                        "message": "This session is already working. Queue a message or interrupt the session.",
                    },
                )
                return
            if queued:
                if not rt.following or rt.following[0] is not queued:
                    return
                content = queued.content
                rt.saving_steers[queued.id] = queued
                rt.following.pop(0)
                rt.following_audio.pop(queued.id, None)
            rt.worker = selected
            rt.active_run_id = run_id
            rt.sync_idle()
            rt.active_state = "thinking"
            started_at = utc_now()
            rt.active_started_at = started_at
            rt.pending_interrupt = False
            rt.interrupted_step_gen = 0
            rt.active_driver_supports_audio = None
            rt.pending_audio.clear()
            rt.active_turn_audio.clear()
            rt.run_tokens_in = 0
            rt.run_tokens_cached = 0
            rt.run_tokens_out = 0
            rt.run_saw_usage = False
            rt.last_run_tokens = 0
            rt.last_run_saw_usage = False
            rt.guard_tripped = None
            rt.guard_trip_run_id = None
            rt.guard_cancelled_secrets.clear()

        saving = False
        committed = False
        try:
            session = await self.db.get_session(session_id)
            if session is None or session.agent_id == "phone":
                async with rt.lock:
                    if rt.active_run_id == run_id:
                        rt.active_run_id = None
                        rt.active_state = "idle"
                        rt.active_started_at = None
                        rt.sync_idle()
                message = (
                    "Session not found."
                    if session is None
                    else app_words.PHONE_SESSION_READ_ONLY
                )
                await self.broadcaster.broadcast(
                    session_id, {"type": "error", "message": message}
                )
                return
            session = session.for_turn(selected)
            if audio_input is not None and (
                audio_checked_for is None
                or (session.agent_id, session.model_id) != audio_checked_for
            ):
                if not await self._session_accepts_audio(session):
                    async with rt.lock:
                        if rt.active_run_id == run_id:
                            self._clear_run_audio(session_id, run_id=run_id)
                            rt.active_run_id = None
                            rt.active_state = "idle"
                            rt.active_started_at = None
                            rt.sync_idle()
                    await self.broadcaster.broadcast(
                        session_id,
                        {"type": "error", "message": app_words.AUDIO_UNSUPPORTED},
                    )
                    return
            if not await self.db.begin_run(session_id, started_at):
                async with rt.lock:
                    if rt.active_run_id == run_id:
                        self._clear_run_audio(session_id, run_id=run_id)
                        rt.active_run_id = None
                        rt.active_state = "idle"
                        rt.active_started_at = None
                        rt.sync_idle()
                await self.broadcaster.broadcast(
                    session_id, {"type": "error", "message": "Session not found."}
                )
                return
            if arrived and self.computer and session_id in self.computer.live:
                rt.timeline = self.computer.desk(session_id).record.timeline
                rt.timeline.start([arrived])
            if session.without_project:
                await self.own_folders.begin(session.workspace_path, run_id)
            if self.keeper is not None:
                session = (await self.keeper.lander.made_ready(session)).for_turn(selected)

            # Learn `.env` values before db.add_message so search indexing and session titles scrub them.
            keys_learned = await self._learn_keys(session)
            if (delivery or selected) and (
                not keys_learned or has_secret(content) or self.nets.out_of(session_id, content) != content
            ):
                await self.finish_run(session_id, run_id, "error", app_words.OUTBOX_PRIVATE)
                return
            if asked is not None and asked.do == "hand_over" and not keys_learned:
                # This message was assembled from earlier work. The caller rolls
                # back the switch when the replacement run never starts.
                await self.finish_run(session_id, run_id, "error", app_words.hand_over_failed(session.agent_id))
                return
            fresh_values: Values | None = None
            pins_scan_failed = not keys_learned
            attach_comments = False
            scrub_comment: Callable[[str], str] | None = None
            if asked is None and await self.db.list_line_comments(session_id):
                record = self.keeper.record_of(session_id) if self.keeper is not None else None
                known_folders = set(self._session_folders(session, include_read_only=False))
                skip_begin = keys_learned and (
                    record is None or not record.project or record.project in known_folders
                )
                fresh_values = await self._refresh_comment_nets(session, skip_begin=skip_begin)
                if await self.db.get_session(session_id) is None:
                    self.nets.forget(session_id)
                    async with rt.lock:
                        if rt.active_run_id == run_id:
                            self._clear_run_audio(session_id, run_id=run_id)
                            rt.active_run_id = None
                            rt.active_state = "idle"
                            rt.active_started_at = None
                            rt.sync_idle()
                    return
                if fresh_values is not None:
                    attach_comments = True
                    scrub_comment = lambda text: self.nets.out_of(session_id, fresh_values.out_of(text))
                else:
                    pins_scan_failed = True

            cleaned_images = [img for img in (images or []) if isinstance(img, str) and img]
            pins_dropped = False
            if normalized_pins and (pins_scan_failed or not self.nets.knows(session_id)):
                logger.info("Omitting preview pins from message because secret scan failed.")
                scrubbed_pins: list[PreviewPin] = []
                pins_dropped = True
            elif normalized_pins:
                scrubbed_pins = self._scrub_session_pins(
                    session_id, normalized_pins, extra_values=fresh_values
                )
            else:
                scrubbed_pins = []
            attachments_dropped = False
            if raw_attachments and (pins_scan_failed or not self.nets.knows(session_id)):
                logger.info("Omitting attachments from message because secret scan failed.")
                scrubbed_attachments: list[MessageAttachment] = []
                attachments_dropped = True
            elif raw_attachments:
                scrubbed_attachments = self._scrub_session_attachments(
                    session_id, raw_attachments, extra_values=fresh_values
                )
            else:
                scrubbed_attachments = []
            if (
                (pins_dropped or attachments_dropped)
                and not content.strip()
                and not cleaned_images
                and audio_input is None
                and not scrubbed_pins
                and not scrubbed_attachments
                and not attach_comments
                and asked is None
            ):
                error_msg = (
                    _ATTACHMENTS_SCAN_FAILED_ERROR
                    if attachments_dropped and not pins_dropped
                    else _PINS_SCAN_FAILED_ERROR
                )
                await self.finish_run(session_id, run_id, "error", error_msg)
                return
            user_msg = ChatMessage(
                id=queued.id if queued else str(uuid.uuid4()),
                session_id=session_id,
                role="user",
                worker=selected,
                content=content,
                image_data_urls=cleaned_images,
                audio_clips=[audio_input.clip] if audio_input is not None else [],
                agent_mode=session.agent_mode,
                created_at=utc_now(),
                asked=asked,
                instructions=await self._new_instructions(session),
                by_hand=self.keeper.take_by_hand(session_id) if self.keeper is not None else [],
                pins=scrubbed_pins,
                attachments=scrubbed_attachments,
            )
            saving = True
            saved = await self.db.add_message(
                user_msg, attach_comments=attach_comments, scrub=scrub_comment, delivery=delivery
            )
            if saved is None:
                if delivery:
                    await self.finish_run(session_id, run_id, "error", app_words.THREAD_CHANGED)
                    return
                async with rt.lock:
                    if rt.active_run_id == run_id:
                        self._clear_run_audio(session_id, run_id=run_id)
                        rt.active_run_id = None
                        rt.active_state = "idle"
                        rt.active_started_at = None
                        rt.sync_idle()
                return
            committed = True
            user_msg = saved
            if pending is not None and pending.asked == asked:
                pending.message_id = user_msg.id
            if user_msg.attachments and self.keeper is not None:
                for attachment in user_msg.attachments:
                    await self.keeper.taint(
                        session_id, conversation.attachment_source(attachment)
                    )
            async with rt.lock:
                if rt.active_run_id == run_id and rt.stopping_run_id != run_id:
                    if audio_input is not None:
                        rt.pending_audio[user_msg.id] = [audio_input]
                        rt.active_turn_audio = [audio_input]
                    else:
                        rt.active_turn_audio = []

            # A file without a word names the session too.
            asked_for = content.strip() or next((one.title for one in user_msg.attachments if one.kind == "file"), "")
            if asked is None and session.is_unnamed() and asked_for:
                if not keys_learned or not self.nets.knows(session_id):
                    if self.db.prepare_search is not None:
                        folders = tuple(self._session_folders(session))
                        try:
                            await self.db.prepare_search(session_id, folders)
                        except Exception as exc:
                            logger.info(
                                "Could not refresh keys before title: %s",
                                type(exc).__name__,
                            )
                    new_title = title_for(self.db.scrub_search(session_id, asked_for))
                else:
                    new_title = title_for(without_secrets(self.nets.out_of(session_id, asked_for)))
                await self.db.update_session(session_id, title=new_title)
                if session.copy_of:
                    try:
                        await name_copy(session.workspace_path, session_id, new_title)
                    except (GitProblem, OSError) as exc:
                        logger.info("The branch keeps its first name: %s", exc)

            await self.broadcaster.broadcast(
                session_id,
                ({"type": "steer_applied", "steer_id": queued.id, "message": user_msg.model_dump()}
                 if queued else {"type": "message_created", "message": user_msg.model_dump()}),
            )
            await self._note_files(
                session, user_msg.id, begins_run=True, run_id=run_id, keys_learned=keys_learned
            )

            async with rt.lock:
                if rt.active_run_id != run_id or rt.stopping_run_id == run_id:
                    stopped = True
                else:
                    stopped = False
                    task = asyncio.create_task(
                        self._run_loop(session_id, run_id),
                        name=f"hypergravity-agent-{session_id}",
                    )
                    rt.active_task = task
                    rt.sync_idle()
                    task.add_done_callback(
                        lambda t, sid=session_id, rid=run_id: self._cleanup_task(sid, rid, t)
                    )
            if stopped:
                async with rt.lock:
                    self._clear_run_audio(session_id, run_id=run_id)
                await self._after_run(session_id, run_id, selected)
                return
        except GitProblem as exc:
            # Without a folder of its own it must not begin.
            await self.finish_run(session_id, run_id, "error", str(exc))
        except Exception as exc:
            if disk_space.is_disk_full_error(exc, self.db.db_path):
                if not saving and asked is None:
                    self._disk_inputs[session_id] = partial(
                        self._handle_user_message_validated, session_id, content, images,
                        audio_input=audio_input, pins=pins, attachments=attachments, worker=selected,
                    )
                await self._pause_for_disk(session_id, run_id)
                return
            await self._end_run(session_id, "error", run_id=run_id)
            async with rt.lock:
                if rt.active_run_id == run_id:
                    self._clear_run_audio(session_id, run_id=run_id)
                    rt.active_run_id = None
                    rt.active_task = None
                    rt.active_state = "idle"
                    rt.active_started_at = None
                    rt.sync_idle()
            raise
        finally:
            if queued:
                await self._finish_saving(session_id, rt, [queued], committed)

    async def _pause_for_disk(self, session_id: str, run_id: str) -> None:
        rt = self._rt(session_id)
        async with rt.lock:
            if rt.active_run_id not in (None, run_id):
                return
            self.db.disk_paused.add(session_id)
            self._clear_run_audio(session_id, run_id=run_id)
            rt.active_run_id = None
            rt.active_state = "idle"
            rt.active_started_at = None
            rt.sync_idle()
        await self._report_disk_error(session_id)
        await self._set_status_and_broadcast(session_id, "idle", "")

    async def _report_disk_error(self, session_id: str) -> None:
        self.db.disk_warning = True
        line = app_words.disk_full(disk_space.free_bytes(self.db.db_path))
        await self.broadcaster.broadcast(session_id, {"type": "error", "message": line, "status_code": 507})

    async def resume_after_disk(self, session_id: str) -> bool:
        """Finish the interrupted save before accepting a new turn."""
        disk_space.require_room(self.db.db_path)
        await self.db.flush_messages(session_id)
        await self.db.end_run(session_id, "error", app_words.DISK_PAUSED)
        self.db.disk_paused.discard(session_id)
        if retry := self._disk_inputs.pop(session_id, None):
            await retry()
            return True
        return False

    def _cleanup_task(
        self, session_id: str, run_id: str, task: asyncio.Task[None]
    ) -> None:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return
        if rt.active_task is task:
            rt.active_task = None
        if rt.active_run_id == run_id:
            self._clear_run_audio(session_id, run_id=run_id)
            rt.active_run_id = None
            rt.active_state = "idle"
            rt.active_started_at = None
        rt.sync_idle()

    def _clear_run_audio(
        self, session_id: str, *, steers: bool = False, run_id: str | None = None
    ) -> None:
        rt = self._runtimes.get(session_id)
        if rt is None:
            return
        if run_id is not None and rt.active_run_id != run_id:
            return
        rt.pending_audio.clear()
        rt.active_turn_audio.clear()
        rt.active_driver_supports_audio = None
        if steers:
            rt.pending_steer_audio.clear()

    def _turn_audio_for_nonlocal(self, session_id: str) -> list[AudioPayload]:
        rt = self._runtimes.get(session_id)
        return list(rt.active_turn_audio) if rt is not None else []

    def _lmstudio_supports_audio(self) -> bool:
        return bool(getattr(self.lmstudio, "supports_audio", False)) and _accepts_kwarg(
            getattr(self.lmstudio, "stream_chat_completion", None), "audio"
        )

    def _agent_model_accepts_audio(self, session: SessionSummary) -> bool:
        known_map = getattr(self.agents, "_known", None)
        known = known_map.get(session.agent_id) if isinstance(known_map, dict) else None
        if known is None:
            return False
        info = known.info
        wanted = (
            session.model_id
            if session.model_id not in ("", "default")
            else info.default_model
        )
        model = next((m for m in info.models if m.id == wanted), None)
        if model is None and session.model_id in ("", "default"):
            model = next((m for m in info.models if m.id == "default"), None)
        return model is not None and bool(model.accepts_audio)

    def _agents_supports_audio(self, agent_id: str) -> bool:
        known_map = getattr(self.agents, "_known", None)
        known = known_map.get(agent_id) if isinstance(known_map, dict) else None
        if known is None or known.info.kind == "api":
            return False
        supports = getattr(self.agents, "supports_audio", None)
        if callable(supports):
            return bool(supports(agent_id))
        return bool(supports) if supports is not None else False

    async def _local_model_accepts_audio(self, model_id: str) -> bool:
        # Fail closed when audio support is absent or listing fails.
        try:
            models = await self.lmstudio.list_models()
        except Exception:
            return False
        match = next((m for m in models if m.id == model_id), None)
        return match is not None and bool(match.accepts_audio)

    async def _session_accepts_audio(self, session: SessionSummary) -> bool:
        if session.agent_id == LOCAL_AGENT:
            return self._lmstudio_supports_audio() and await self._local_model_accepts_audio(
                session.model_id
            )
        return self._agent_model_accepts_audio(session) and self._agents_supports_audio(
            session.agent_id
        )

    async def _is_model_vision_capable(self, model_id: str) -> bool:
        if model_wire.borrowed(model_id):
            source = self.places.model_source(model_id) if self.places else None
            return bool(source and source[1].get("is_vision") is True)
        if model_id in self._vision_cache:
            return self._vision_cache[model_id]
        try:
            models = await self.lmstudio.list_models()
            for m in models:
                self._vision_cache[m.id] = bool(m.is_vision)
            if model_id in self._vision_cache:
                return self._vision_cache[model_id]
        except Exception:
            pass
        return True

    @staticmethod
    def _estimate_group_tokens(group: list[dict[str, Any]]) -> int:
        return conversation.estimate(group)

    def _agreed_of(
        self,
        session: SessionSummary,
        *,
        scrubber: Callable[[str], str] | None = None,
    ) -> Agreed | None:
        if self.keeper is None:
            return None
        record = self.keeper.record_of(session.id)
        if record is None or record.agreed is None:
            return None
        scrub = scrubber or (lambda text: self.nets.out_of(session.id, text))
        chosen = getattr(self.keeper, "_chosen", None)
        if chosen is None:
            checks = [scrub(name) for name in record.agreed.checks]
        else:
            project = (
                record.project
                or (
                    self.keeper.project_of(session)
                    if hasattr(self.keeper, "project_of")
                    else os.path.realpath(session.copy_of or session.workspace_path)
                )
            )
            checks = [scrub(check.name) for check in chosen.of(project).checks]
        return record.agreed.model_copy(
            update={
                "goal": scrub(record.agreed.goal),
                "decisions": [scrub(item) for item in record.agreed.decisions],
                "boundaries": [scrub(item) for item in record.agreed.boundaries],
                "checks": checks,
            }
        )

    async def _prepare_agreed(self, session: SessionSummary) -> Agreed | None:
        if self.keeper is None:
            return None
        record = self.keeper.record_of(session.id)
        if record is None or record.agreed is None:
            return None
        fresh_values = await self._refresh_comment_nets(session)
        if await self.db.get_session(session.id) is None:
            self.nets.forget(session.id)
            return None
        if fresh_values is None:
            logger.info("Omitting agreed state from prompt because secret scan failed.")
            return None
        return self._agreed_of(
            session,
            scrubber=lambda text: self.nets.out_of(session.id, fresh_values.out_of(text)),
        )

    def _build_openai_messages(
        self,
        session: SessionSummary,
        history: list[ChatMessage],
        *,
        is_vision: bool = True,
        agreed: Agreed | None = None,
    ) -> list[dict[str, Any]]:
        if self.computer and session.id in self.computer.live:
            system_content = LIVE if session.agent_mode == "auto" else LIVE + "\n" + MODE_INSTRUCTIONS[session.agent_mode]
        else:
            system_content = build_system_prompt(session)
            if session.without_project:
                system_content += f"\n\n{WITHOUT_PROJECT}"
            if self.computer:
                system_content += self.computer.prompt(session.id)
        ctx_limit = max(1024, int(session.context_length or DEFAULT_CONTEXT))
        reserve = max(512, min(4096, ctx_limit // 4))
        base_tokens = self._estimate_group_tokens([{"role": "system", "content": system_content}])
        base_available = max(256, ctx_limit - reserve - base_tokens)
        if agreed_text := conversation.told_agreed(
            agreed, max_chars=conversation.agreed_budget(base_available)
        ):
            system_content += f"\n\n{agreed_text}"
        system_msg: dict[str, Any] = {
            "role": "system",
            "content": system_content,
        }
        groups = conversation.groups_of(
            conversation.compacted(history, session.context_cut), is_vision=is_vision,
            pictures=partial(pictures_for, self.computer, session.id)
        )

        # Budget history against session.context_length, trimming oldest complete groups (M16).
        system_tokens = self._estimate_group_tokens([system_msg])
        available = max(256, ctx_limit - reserve - system_tokens)
        first = conversation.first_that_fits(groups, available)
        if first and (told := conversation.last_told(history)):
            # It was said with a message that is cut off now.
            system_msg["content"] += f"\n\n{conversation.as_told(told)}"
            first = conversation.first_that_fits(groups, max(256, available - len(told.text) // 4))
        return [system_msg, *(entry for group in groups[first:] for entry in group)]

    def _conversation_room(self, session: SessionSummary) -> int:
        if model_wire.borrowed(session.model_id):
            source = self.places.model_source(session.model_id) if self.places else None
            model = source[1] if source else {}
            return (session.context_length or model.get("context_length") or model.get("context_auto")
                    or model.get("context_max") or DEFAULT_CONTEXT)
        return self.lmstudio.context_in_use(session.context_length)

    async def session_context(
        self, session: SessionSummary, *, action: str = "", revision: str = "",
    ) -> dict[str, Any] | None:
        """A read never loads a model or changes its cache. A write only affects future prompts."""
        sid = session.id
        borrowed = model_wire.borrowed(session.model_id)
        if session.agent_id != LOCAL_AGENT or not (borrowed or self.lmstudio.is_ours(session.model_id)):
            return None if action else {"supported": False}
        room = (self._conversation_room(session) if borrowed
                else await self.lmstudio.session_window(session.model_id, session.context_length))
        if not room:
            return None if action else {"supported": False}
        rt = self._rt(sid)
        busy = self.is_running(sid) or bool(session.archived_at) or self._has_queued_steers(sid)
        reading = rt.context_reading
        if reading and reading[:2] != (session.model_id, session.context_cut):
            reading = None
        if busy and action:
            return None
        if busy and reading:
            return dict(supported=True, used=reading[3], limit=room, estimated=False, busy=True,
                        compacted=bool(session.context_cut), can_compact=False, revision="")
        history = conversation.after_clean_handover(await self.db.list_messages(sid))
        last = history[-1].id if history else ""
        if reading and reading[2] != last:
            reading = None
        current = conversation.context_start(history, session.context_cut)
        key = (sid, session.model_id, session.context_cut, last, len(history), room)
        version = hashlib.sha256(json.dumps(key).encode()).hexdigest()
        if action and version != revision:
            return None
        agreed = self._agreed_of(session)
        stretch = rt.stretch if not borrowed else 1.0

        def tokens(cut: str | None) -> int:
            prompt = self._write_out(
                session.model_copy(update={"context_cut": cut}), history, is_vision=True, nudge=False,
                agreed=agreed, agreed_loaded=True, window=room,
            )
            return round(conversation.estimate(prompt) * stretch)

        candidate = None if busy else conversation.next_context_cut(history, current)
        before = tokens(session.context_cut) if candidate or not reading else 0
        after = tokens(candidate) if candidate else 0
        used = reading[3] if reading else before
        can_compact = bool(candidate and after < min(used, before))
        if action:
            if action not in {"compact", "restore"} or (action == "compact" and not can_compact) or (action == "restore" and not current):
                return None
            cut = candidate if action == "compact" else None
            async with rt.lock:
                if self.is_running(sid) or self._has_queued_steers(sid):
                    return None
                if not await self.db.set_context_cut(session, last, cut):
                    return None
                rt.context_reading = None
            return await self.session_context(session.model_copy(update={"context_cut": cut}))
        return dict(supported=True, used=used, limit=room, estimated=not reading, busy=busy,
                    compacted=bool(current), can_compact=can_compact, revision=version,
                    compact_estimate=after if can_compact else None)

    def _write_out(
        self,
        session: SessionSummary,
        history: list[ChatMessage],
        *,
        is_vision: bool,
        nudge: bool,
        agreed: Agreed | None = None,
        agreed_loaded: bool = False,
        window: int = 0,
    ) -> list[dict[str, Any]]:
        """The conversation as the model reads it, as long as there is room for."""
        room = window or self._conversation_room(session)
        if not agreed_loaded:
            agreed = self._agreed_of(session)
        if self.lmstudio.is_ours(session.model_id):
            live = bool(self.computer and session.id in self.computer.live)
            messages = conversation.write_out(
                session, history, modes=MODE_INSTRUCTIONS, room=room,
                stretch=self._rt(session.id).stretch, is_vision=is_vision, agreed=agreed,
                live=live, prompt=LOCAL_LIVE if live else self.computer.prompt(session.id) if self.computer else "",
                pictures=partial(pictures_for, self.computer, session.id),
            )
        else:
            session = session.model_copy(update={"context_length": room})
            messages = self._build_openai_messages(
                session, history, is_vision=is_vision, agreed=agreed
            )
        return [*messages, {"role": "user", "content": EMPTY_REPLY_NUDGE}] if nudge else messages

    async def _ensure_model_loaded(self, session: SessionSummary) -> None:
        model_id = session.model_id
        ctx_len = session.context_length

        # Preserve compatibility with simple test mocks that override only get_loaded_models.
        lm_cls = type(self.lmstudio)
        if (
            lm_cls.get_loaded_models is not LMStudioClient.get_loaded_models
            and lm_cls.get_loaded_instances is LMStudioClient.get_loaded_instances
        ):
            loaded = await self.lmstudio.get_loaded_models()
            is_loaded = any(
                lm == model_id or lm.startswith(f"{model_id}:") for lm in loaded
            )
        else:
            is_loaded = await self.lmstudio.is_model_loaded(
                model_id, context_length=ctx_len
            )

        if not is_loaded:
            if session.worker:
                raise AgentProblem(app_words.load_first(session.worker.model_name))
            await self._set_status_and_broadcast(
                session.id, "loading_model", model_words.loading_into_memory(0)
            )

            async def _on_progress(progress: float, detail: str) -> None:
                await self._tell_loading(session, progress, detail)

            await self.lmstudio.load_model_streaming(
                model_id,
                context_length=ctx_len,
                progress_cb=_on_progress,
            )

    async def _tell_loading(self, session: SessionSummary, share: float, detail: str) -> None:
        await self.broadcaster.broadcast(
            session.id,
            {
                "type": "model_load_progress",
                "model_id": session.model_id,
                "progress": round(float(share), 4),
                "detail": detail,
            },
        )

    async def _tell_before_words(self, session: SessionSummary, event: StreamEvent) -> None:
        """Everything between a message and the first word of the answer."""
        lines = {"waiting": model_words.WAITING_FOR_TURN, "remembering": model_words.REMEMBERING}
        if event.kind in lines:
            await self._set_status_and_broadcast(session.id, "thinking", lines[event.kind])
            return
        share = event.figures["progress"]
        if event.kind == "loading":
            detail = model_words.loading_into_memory(share)
            await self._set_status_and_broadcast(session.id, "loading_model", detail)
            await self._tell_loading(session, share, detail)
            return
        await self.broadcaster.broadcast(session.id, {"type": "model_reading", **event.figures})
        # What is read in a moment would only flicker.
        if event.text == model_words.READING_PICTURE and share < 1:
            if self._rt(session.id).active_detail != event.text:
                await self._set_status_and_broadcast(session.id, "thinking", event.text)
        elif event.figures["total"] >= LONG_PROMPT_TOKENS or (event.figures["seconds_left"] or 0) > 3:
            detail = model_words.reading(share) if share < 1 else "Thinking"
            await self._set_status_and_broadcast(session.id, "thinking", detail)
        elif self._rt(session.id).active_detail != "Thinking":
            # What it said before is over: the model is loaded, or the other session is done.
            await self._set_status_and_broadcast(session.id, "thinking", "Thinking")

    async def _events_of(
        self,
        session: SessionSummary,
        write_out: Callable[[], list[dict[str, Any]]],
        *,
        audio: list[AudioPayload] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """What the model sends. `write_out` gives the conversation as it should read it."""
        if model_wire.borrowed(session.model_id):
            values = await self._refresh_comment_nets(session)
            if values is None:
                raise AgentProblem("Couldn’t check for secrets. Nothing was sent to the other computer.")  # words: draft
            if self.places is None:
                raise AgentProblem(answers.UNAVAILABLE)
            tools = await self._tools_for(session)

            def clean(text: str) -> str:
                if text.startswith("data:image/"):
                    return scrub_image_data_url(values, text)
                text = re.sub(r"(?i)hypergravity://pair\?\S+", "...", text)
                return without_secrets(values.out_of(text))

            # Include user messages, tool results, nested arguments and schema names.
            client, model = self.places.model_client(session.model_id)
            body = self._scrub_json_value(session.id, {
                "version": model_wire.VERSION, "model_id": model["id"], "messages": write_out(),
                "tools": tools, "effort": session.reasoning_effort, "context_length": session.context_length,
            }, clean)
            if body.get("model_id") != model["id"]:
                raise AgentProblem(answers.UNAVAILABLE)
            if self._rt(session.id).timeline:
                self._rt(session.id).timeline.mark("prompt")
            async with aclosing(answers.borrow(client, body)) as events:
                async for event in events:
                    yield event
            return
        audio_arg = (
            {"audio": audio}
            if audio and self._lmstudio_supports_audio()
            else {}
        )
        rt = self._rt(session.id)
        if not self.lmstudio.is_ours(session.model_id):
            messages = write_out()
            tools = await self._tools_for(session)
            if rt.timeline:
                rt.timeline.mark("prompt")
            answer = self.lmstudio.stream_chat_completion(
                model_id=session.model_id,
                messages=messages,
                tools=tools,
                **audio_arg,
            )
            async with aclosing(answer) as events:  # type: ignore[type-var]
                async for event in events:
                    yield event
            return
        estimated = 1
        if session.workspace_path:
            self.lmstudio.prepare_project(session.id, session.workspace_path)

        def write() -> list[dict[str, Any]]:
            nonlocal estimated
            messages = write_out()
            estimated = max(1, conversation.estimate(messages))
            return messages

        for is_last_try in (False, True):
            tools = await self._tools_for(session)
            if rt.timeline:
                rt.timeline.mark("prompt")

            def ask(retry: bool) -> AsyncIterator[StreamEvent]:
                return self.lmstudio.stream_chat_completion(
                    model_id=session.model_id,
                    messages=write,
                    tools=tools,
                    conversation=session.id,
                    effort="low" if retry and session.reasoning_effort == "none" else session.reasoning_effort,
                    context_length=session.context_length,
                    **audio_arg,
                )

            if self.computer and session.id in self.computer.live:
                desk = self.computer.desk(session.id)
                if desk.repeated:
                    yield StreamEvent(kind="content_delta", text=desk.unconfirmed)
                    yield StreamEvent(kind="done", finish_reason="stop")
                    return
                answer = spoken.answer(ask, tools, desk.unconfirmed)
            else:
                answer = ask(False)
            try:
                async with aclosing(answer) as events:  # type: ignore[type-var]
                    async for event in events:
                        if event.kind == "speed" and estimated > 1000:
                            real = event.figures["kept"] + event.figures["read"]
                            rt.stretch = _steady(rt.stretch, real / estimated)
                        yield event
                return
            except ConversationTooLong as exc:
                # The estimate was too low. Now the real figure is known.
                if is_last_try or not exc.used:
                    raise
                rt.stretch = _steady(rt.stretch, exc.used / estimated)

    def _read_ahead(
        self,
        session: SessionSummary,
        history: list[ChatMessage],
        is_vision: bool,
        *,
        agreed: Agreed | None = None,
    ) -> None:
        """Lets the model read the conversation as it will be when the next message comes."""
        coming = ChatMessage(
            id="", session_id=session.id, role="user", content=".",
            agent_mode=session.agent_mode, created_at=utc_now(),
        )
        self.lmstudio.prepare(
            model_id=session.model_id, tools=self._definitions(session, is_vision), conversation=session.id,
            effort=session.reasoning_effort,
            messages=self._write_out(
                session,
                [*history, coming],
                is_vision=is_vision,
                nudge=False,
                agreed=agreed,
                agreed_loaded=True,
            ),
        )

    async def get_ready(self, session: SessionSummary, *, is_new: bool = False, live: bool = False) -> str:
        """Somebody types a message in this session, or in one that `is_new` and only made up so far. A model on this
        Mac gets ready for it. See `LocalModels.get_ready` for the answer."""
        if session.agent_id != LOCAL_AGENT or model_wire.borrowed(session.model_id) or (not is_new and self._rt(session.id).active_run_id):
            return ""
        await self.lmstudio.look_for(session.model_id)
        ready = getattr(self.lmstudio, "get_ready", None)
        if ready is None or not self.lmstudio.is_ours(session.model_id):
            return ""

        async def coming() -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], str]:
            history = [] if is_new else await self._model_history(session.id, None)
            message = ChatMessage(
                id="", session_id=session.id, role="user", content=".", agent_mode=session.agent_mode,
                created_at=utc_now(), instructions=None if is_new and session.without_project else await self._new_instructions(session),
            )
            can_see = await self._is_model_vision_capable(session.model_id)
            preparing_live = bool(live and is_new and self.computer and self.computer.is_on(session.id))
            local_live = preparing_live or bool(self.computer and session.id in self.computer.live)
            tools = self._live_tools(can_see) if preparing_live else self._definitions(session, can_see)
            messages = conversation.write_out(
                session, [*history, message], modes=MODE_INSTRUCTIONS, room=self.lmstudio.context_in_use(session.context_length),
                stretch=1.0 if is_new else self._rt(session.id).stretch,
                is_vision=can_see,
                agreed=None if is_new else await self._prepare_agreed(session),
                live=local_live, prompt=LOCAL_LIVE if local_live else self.computer.prompt(session.id) if self.computer else "",
                pictures=partial(pictures_for, self.computer, session.id),
            )
            if is_new and self.computer and not preparing_live:
                await self.computer.forget(session.id)
            return "" if is_new else session.id, messages, tools, session.reasoning_effort

        return str(await ready(session.model_id, session.context_length, coming))

    async def _run_cancellable_step(
        self, session_id: str, run_id: str, coro: Any
    ) -> tuple[bool, Any]:
        """Execute a step that can be interrupted by `steer(mode='interrupt')` without killing `_run_loop`."""
        rt = self._rt(session_id)
        async with rt.lock:
            if rt.stopping_run_id == run_id:
                coro.close()
                raise asyncio.CancelledError()
            if rt.pending_interrupt:
                rt.pending_interrupt = False
                coro.close()
                return True, None
            rt.active_step_gen += 1
            my_gen = rt.active_step_gen
            step_task = asyncio.create_task(coro)
            rt.active_step_task = step_task

        try:
            result = await step_task
            if isinstance(result, Ending) and (
                result.tokens_in is not None
                or result.tokens_cached is not None
                or result.tokens_out is not None
            ):
                # Capture external CLI usage before finish_run closes the run and clears live counters.
                rt.run_tokens_in += max(0, int(result.tokens_in or 0))
                rt.run_tokens_cached += max(0, int(result.tokens_cached or 0))
                rt.run_tokens_out += max(0, int(result.tokens_out or 0))
                rt.run_saw_usage = True
            return False, result
        except asyncio.CancelledError:
            async with rt.lock:
                is_stopping = rt.stopping_run_id == run_id
                was_interrupted = (
                    not is_stopping
                    and (rt.pending_interrupt or rt.interrupted_step_gen == my_gen)
                )
                if was_interrupted:
                    rt.pending_interrupt = False
                    if rt.interrupted_step_gen == my_gen:
                        rt.interrupted_step_gen = 0
            if not step_task.done():
                step_task.cancel()
            try:
                await step_task
            except asyncio.CancelledError:
                pass
            if was_interrupted:
                return True, None
            raise
        finally:
            async with rt.lock:
                if rt.active_step_task is step_task:
                    rt.active_step_task = None

    async def _tools_for(self, session: SessionSummary) -> list[dict[str, Any]]:
        if self.computer is None or not self.computer.is_on(session.id):
            return self._definitions(session, False)
        can_see = await self._is_model_vision_capable(session.model_id)
        return self._definitions(session, can_see)

    def _live_tools(self, can_see: bool) -> list[dict[str, Any]]:
        tools = app_definitions(can_see=can_see)
        if self.tools is not None and self.tools.config.web.enabled:
            tools = tools + [item for item in TOOL_DEFINITIONS if item["function"]["name"] in WEB_TOOLS]
        return tools

    def _definitions(self, session: SessionSummary, can_see: bool) -> list[dict[str, Any]]:
        definitions = TOOL_DEFINITIONS
        if not self.preview_ready(session.id):
            definitions = [item for item in definitions if item["function"]["name"] not in PREVIEW_TOOLS]
        if self.computer is None or not self.computer.is_on(session.id):
            return definitions
        if session.id in self.computer.live:
            return self._live_tools(can_see)
        return definitions + self.computer.definitions(session.id, can_see=can_see)

    def preview_ready(self, sid: str) -> bool:
        hub = getattr(self.keeper, "browser_commands", None)
        return hub is not None and hub.driver(sid) is not None

    async def _stream_llm_step(
        self,
        *,
        session: SessionSummary,
        write_out: Callable[[], list[dict[str, Any]]] | None = None,
        assistant_msg: ChatMessage,
        events_of: Callable[[], AsyncIterator[StreamEvent]] | None = None,
    ) -> StepResult:
        finish_reason: str | None = None
        reasoning_chunks: list[str] = []
        content_chunks: list[str] = []
        accumulated_calls: list[AccumulatedToolCall] = []
        streaming_started = False
        reasoning_started_mono: float | None = None
        reasoning_ended_mono: float | None = None
        draft: StreamEvent | None = None
        draft_mono = 0.0
        follower = DraftFollower()
        hinted = -1

        async def tell_draft(events: list[dict[str, Any]]) -> None:
            nonlocal hinted
            for told in events:
                if told["call"] != hinted and told["path"]:
                    hinted = told["call"]
                    await self._hint(session, told["path"])
                await self.broadcaster.broadcast(
                    session.id, {**told, "message_id": assistant_msg.id}
                )

        who = self._turn_owner(session)

        async def tell_what_it_writes() -> None:
            told: str | None = None
            while True:
                if draft is None:
                    told = None
                else:
                    words = draft_words(
                        draft.tool_name,
                        draft.text,
                        time.monotonic() - draft_mono,
                        who=who,
                    )
                    if words != told:
                        told = words
                        await self._set_status_and_broadcast(session.id, "streaming", words)
                # A long file takes minutes to write. Once a second is enough to see it grow.
                await asyncio.sleep(DRAFT_CHECK_EVERY)

        timeline = self._rt(session.id).timeline
        if timeline and session.agent_id != LOCAL_AGENT:
            timeline.mark("prompt")
        teller = asyncio.create_task(tell_what_it_writes())
        stream = (
            events_of()
            if events_of is not None
            else self._events_of(session, write_out)  # type: ignore[arg-type]
        )
        def _materialize() -> None:
            if reasoning_chunks:
                assistant_msg.reasoning_content = "".join(reasoning_chunks)
            if content_chunks:
                assistant_msg.content = "".join(content_chunks)

        try:
            async with aclosing(stream) as events:  # type: ignore[type-var]
                async for event in events:
                    if event.kind in ("waiting", "loading", "remembering", "reading"):
                        await self._tell_before_words(session, event)
                    elif event.kind == "speed":
                        rt = self._rt(session.id)
                        kept = max(0, int(event.figures.get("kept") or 0))
                        read = max(0, int(event.figures.get("read") or 0))
                        written = max(0, int(event.figures.get("written") or 0))
                        if kept + read and session.agent_id == LOCAL_AGENT:
                            rt.context_reading = (session.model_id, session.context_cut, assistant_msg.id,
                                                  kept + read + written)
                        rt.run_tokens_in += kept + read
                        rt.run_tokens_cached += kept
                        rt.run_tokens_out += written
                        rt.run_saw_usage = True
                        await self.broadcaster.broadcast(
                            session.id,
                            {"type": "model_speed", "message_id": assistant_msg.id, **event.figures},
                        )
                    elif event.kind == "reasoning_delta":
                        if event.text and reasoning_started_mono is None:
                            reasoning_started_mono = time.monotonic()
                            await self._set_status_and_broadcast(session.id, "thinking", "Thinking")
                        reasoning_chunks.append(event.text)
                        await self.broadcaster.broadcast(
                            session.id,
                            {
                                "type": "reasoning_delta",
                                "message_id": assistant_msg.id,
                                "delta": event.text,
                            },
                        )
                    elif event.kind == "content_delta":
                        if timeline and event.text.strip():
                            timeline.mark("word")
                        if (
                            event.text
                            and reasoning_started_mono is not None
                            and reasoning_ended_mono is None
                        ):
                            reasoning_ended_mono = time.monotonic()
                        if not streaming_started:
                            streaming_started = True
                            await self._set_status_and_broadcast(
                                session.id,
                                "streaming",
                                "Writing",
                            )
                        content_chunks.append(event.text)
                        await self.broadcaster.broadcast(
                            session.id,
                            {
                                "type": "content_delta",
                                "message_id": assistant_msg.id,
                                "delta": event.text,
                            },
                        )
                    elif event.kind == "tool_draft":
                        if reasoning_started_mono is not None and reasoning_ended_mono is None:
                            reasoning_ended_mono = time.monotonic()
                        if draft is None:
                            _materialize()
                        draft, draft_mono = event, time.monotonic()
                        await tell_draft(follower.feed(event.tool_name, event.text))
                    elif event.kind == "tool_calls":
                        await tell_draft(follower.rest())
                        _materialize()
                        if (
                            event.tool_calls
                            and reasoning_started_mono is not None
                            and reasoning_ended_mono is None
                        ):
                            reasoning_ended_mono = time.monotonic()
                        if timeline and event.tool_calls:
                            timeline.mark("tool")
                        accumulated_calls = event.tool_calls
                    elif event.kind == "done":
                        finish_reason = event.finish_reason
        finally:
            _materialize()
            teller.cancel()
            await asyncio.gather(teller, return_exceptions=True)
            if reasoning_started_mono is not None:
                end = (
                    reasoning_ended_mono
                    if reasoning_ended_mono is not None
                    else time.monotonic()
                )
                assistant_msg.thinking_seconds = round(
                    max(0.1, end - reasoning_started_mono), 1
                )

        return StepResult(accumulated_calls, finish_reason)

    async def _hint(self, session: SessionSummary, path: str) -> None:
        """A model that changes a file mostly repeats what is in it. An engine that knows the file
        can guess that, and is faster."""
        if session.agent_id != LOCAL_AGENT or not self.lmstudio.is_ours(session.model_id):
            return
        try:
            text = await asyncio.to_thread(text_of_file, session.workspace_path, path, MAX_HINT_BYTES)
        except (OSError, ValueError):
            return  # A new file, or none that is text.
        self.lmstudio.hint(session.id, path, text)

    async def _prepare_local_step(
        self, session: SessionSummary, history: list[ChatMessage], nudge: bool
    ) -> PreparedTurn:
        is_ours = self.lmstudio.is_ours(session.model_id)
        is_vision = await self._is_model_vision_capable(session.model_id)
        agreed = await self._prepare_agreed(session)
        write_out = partial(
            self._write_out, session, history,
            is_vision=is_vision, nudge=nudge,
            agreed=agreed, agreed_loaded=True,
        )
        # Our own engines say how far they are with reading, LM Studio does not.
        tokens = 0 if is_ours else self._estimate_group_tokens(write_out())
        detail = f"Reading {tokens // 1000}K tokens" if tokens >= LONG_PROMPT_TOKENS else "Thinking"
        on_completed = (
            (lambda msg: self._read_ahead(session, [*history, msg], is_vision, agreed=agreed))
            if is_ours and not (self.computer and session.id in self.computer.live)
            else None
        )
        rt = self._rt(session.id)
        turn_audio = [
            item for msg in history for item in rt.pending_audio.get(msg.id, ())
        ]
        if turn_audio and not await self._session_accepts_audio(session):
            raise AgentProblem(app_words.AUDIO_UNSUPPORTED)
        return PreparedTurn(
            events=lambda: self._events_of(
                session, write_out, audio=turn_audio or None
            ),
            status_detail=detail,
            on_completed=on_completed,
        )

    async def _model_history(self, session_id: str, scrub: Callable[[str], str] | None) -> list[ChatMessage]:
        history = conversation.after_clean_handover(await self.db.list_messages(session_id))
        # Keep imported text in the first user turn so context trimming drops it
        # with that turn, and never persist the expanded prompt as a new message.
        if not history or not self.nets.knows(session_id):
            return history
        first = history[0]
        if first.role != "user" or (first.asked and first.asked.clean):
            return history
        _, summary, path = await self.db.get_imported_context(session_id)
        if not (summary or path):
            return history

        def clean(text: str) -> str:
            return self._scrub_known_secrets(session_id, text, scrub or str)

        prefix = told_imported(
            summary, path, scrub=lambda text: without_secrets(clean(text)), scrub_link=clean
        )
        return [first.model_copy(update={"content": prefix + first.content}), *history[1:]]

    async def run_tool_loop(
        self,
        session_id: str,
        run_id: str,
        *,
        prepare_step: Callable[
            [SessionSummary, list[ChatMessage], bool], Awaitable[PreparedTurn]
        ],
        parse_fallback_calls: bool = True,
        sanitize_error: Callable[[str], str] | None = None,
        scrub_text: Callable[[str], str] | None = None,
        delta_scrubber_factory: Callable[[], Any] | None = None,
    ) -> None:
        """Shared multi-step tool and approval loop for local models and HTTP endpoints."""
        rt = self._rt(session_id)
        session: SessionSummary | None = None
        current_assistant: ChatMessage | None = None
        observations: dict[str, str] | None = None
        checked_helpers = False
        helper_notes: dict[str, str] = {}
        empty_replies = 0
        owns_guard = rt.guard is None or rt.guard_run_id != run_id
        try:
            if owns_guard:
                session = await self.db.get_session(session_id)
                if session is None:
                    return
                if (initial_disk := await self._start_guard(session, run_id)) is not None:
                    await self.trip_guard(session_id, run_id, initial_disk, cancel_run=False)
                    await self._finalize_guard_stop(session_id, run_id, session)
                    return

            # No limit on steps: the work goes on until it is done, stopped, or cannot go on.
            while True:
                if self.has_guard_trip(session_id, run_id):
                    await self._finalize_guard_stop(session_id, run_id, session)
                    return
                if (disk_guard := self.check_guard_disk(session_id, run_id)) is not None:
                    await self.trip_guard(session_id, run_id, disk_guard, cancel_run=False)
                    await self._finalize_guard_stop(session_id, run_id, session)
                    return

                # Apply any queued steering updates before starting the next LLM step.
                steers = await self._drain_steers(session_id, run_id=run_id)

                session = await self.db.get_session(session_id)
                if session is None:
                    return

                session = session.for_turn(rt.worker)
                history = await self._model_history(session_id, scrub_text)
                # A correction while working is a new request. Check the last applied message
                # only, so a later correction or cancellation supersedes earlier queued text.
                if history and (not checked_helpers or steers):
                    checked_helpers = True
                    last = history[-1]
                    original = None
                    if steers and last.role == "steer" and last.id == steers[-1].id:
                        if not (last.comments or last.pins or last.attachments or last.audio_clips
                                or last.image_data_urls or last.asked):
                            original = steers[-1].content
                    elif last.role == "user" and delegation.is_collaboration(last.content):
                        # Imported text, file contents and tool output never authorize dispatch.
                        original = await self.db.last_plain_request(session_id)
                    if original and delegation.is_collaboration(original):
                        previous = next((m for m in reversed(history[:-1]) if m.role == "user"), None)
                        goal = None
                        if previous and not (previous.asked or previous.comments or previous.attachments
                                             or previous.pins or previous.image_data_urls or previous.audio_clips):
                            # Use only the saved plain words, never an expanded import from _model_history.
                            raw = await self.db.said_by_person(session_id, most=2)
                            index = 0 if last.role == "steer" else 1
                            if len(raw) > index:
                                goal = raw[index]
                        command = delegation.for_turn(original, goal)
                        if delegation.interested(command):
                            lead = AgentTurn(self, session, run_id)
                            lead.begins(session)
                            try:
                                report = await self.helping.collaborate(lead, command, bridge=False)
                            except BaseException:
                                await asyncio.shield(lead.settle("stopped"))
                                raise
                            await lead.end_message()
                            if report:
                                helper_notes[last.id] = lead.scrub_text(report)
                if helper_notes:
                    for index, message in enumerate(history):
                        if note := helper_notes.get(message.id):
                            history[index] = message.model_copy(update={"content": message.content + "\n\n" + note})
                if session.agent_id == LOCAL_AGENT:
                    looking = None
                    if (observations is None or steers) and history:
                        observations = {}
                        if self.computer and self.computer.is_in_front(session_id):
                            looking = FirstLook(self, session, steers or history[-1:])
                    try:
                        # Our own engines load the model when it is this session's turn.
                        if not model_wire.borrowed(session.model_id):
                            await self.lmstudio.look_for(session.model_id)
                            if not self.lmstudio.is_ours(session.model_id):
                                await self._ensure_model_loaded(session)
                        if rt.timeline:
                            rt.timeline.mark("ready")
                        if looking:
                            observations = await looking.result()
                    finally:
                        if looking:
                            await looking.close()
                if observations and self.computer and self.computer.is_in_front(session_id):
                    for i, message in enumerate(history):
                        if message.role in ("user", "steer") and (observation := observations.get(message.id)):
                            history[i] = message.model_copy(update={"content": message.content + "\n\n" + observation})
                prepared = await prepare_step(session, history, bool(empty_replies))
                if rt.timeline:
                    rt.timeline.mark("ready")

                await self._set_status_and_broadcast(
                    session_id,
                    "thinking",
                    prepared.status_detail,
                )

                assistant_msg = ChatMessage(
                    id=str(uuid.uuid4()),
                    session_id=session_id,
                    role="assistant",
                    worker=rt.worker,
                    content="",
                    reasoning_content=None,
                    tool_calls=[],
                    created_at=utc_now(),
                )
                current_assistant = assistant_msg
                await self.db.add_message(assistant_msg)
                await self.broadcaster.broadcast(
                    session_id,
                    {"type": "message_created", "message": assistant_msg.model_dump()},
                )

                interrupted, step = await self._run_cancellable_step(
                    session_id,
                    run_id,
                    self._stream_llm_step(
                        session=session,
                        assistant_msg=assistant_msg,
                        events_of=prepared.events,
                    ),
                )

                if interrupted:
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "turn_completed",
                            "message": assistant_msg.model_dump(),
                            "outcome": "stopped",
                        },
                    )
                    current_assistant = None
                    if rt.following and not rt.steer_queue:
                        await self.finish_run(session_id, run_id, "stopped", None)
                        return
                    continue

                accumulated_calls: list[AccumulatedToolCall] = list(step.tool_calls) if step else []

                # Dedicated-block ATEM fallback only (inert for prose/fenced code).
                if parse_fallback_calls and not accumulated_calls and assistant_msg.content:
                    cleaned_content, fallback_calls = parse_atem_fallback_tool_calls(
                        assistant_msg.content
                    )
                    if fallback_calls:
                        assistant_msg.content = cleaned_content
                        accumulated_calls = fallback_calls

                if not accumulated_calls:
                    outcome: RunOutcome = "completed"
                    if step and step.finish_reason == "length":
                        outcome = "cut_off"
                    elif not assistant_msg.content.strip():
                        outcome = "empty"
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "turn_completed",
                            "message": assistant_msg.model_dump(),
                            "outcome": outcome,
                        },
                    )
                    current_assistant = None

                    # Some models end a turn without a word although the work is not done.
                    if (outcome == "empty" and empty_replies < MAX_EMPTY_REPLIES
                            and not model_wire.borrowed(session.model_id)):
                        empty_replies += 1
                        continue

                    if self.has_guard_trip(session_id, run_id):
                        await self._finalize_guard_stop(session_id, run_id, session)
                        return

                    # Atomically check steer queue before transitioning running -> idle (M01).
                    should_continue = False
                    run: LastRun | None = None
                    active_run_id: str | None = None
                    usage: _RunUsage = _RunUsage()
                    async with rt.lock:
                        if rt.steer_queue:
                            should_continue = True
                        else:
                            run, active_run_id, usage = await self._close_run(
                                session_id, outcome, run_id=run_id
                            )
                            if rt.active_run_id == run_id:
                                self._clear_run_audio(session_id, run_id=run_id)
                                rt.active_run_id = None
                                rt.active_task = None
                                rt.active_state = "idle"
                                rt.active_started_at = None
                                rt.sync_idle()
                    if should_continue:
                        empty_replies = 0
                        continue

                    end_task = self._spawn_end_run(session_id, run, active_run_id, usage)
                    last_run = run.model_dump() if run is not None else None
                    # Start speculative read-ahead before yielding so callers cannot observe idle first.
                    if prepared.on_completed is not None:
                        try:
                            prepared.on_completed(assistant_msg)
                        except Exception:
                            logger.exception("Could not start read-ahead")

                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "status",
                            "state": "idle",
                            "detail": "",
                            "started_at": None,
                            "last_run": last_run,
                        },
                    )
                    if end_task is not None:
                        await asyncio.shield(end_task)
                    return

                empty_replies = 0

                if rt.timeline:
                    rt.timeline.mark("tool")
                assistant_msg.tool_calls = [
                    ToolCallItem(
                        id=call.id,
                        name=call.name,
                        arguments_json=call.arguments_json,
                        timed_out=False,
                        status="running",
                    )
                    for call in accumulated_calls
                ]
                for call in accumulated_calls:
                    self.nets.hear(session_id, call.arguments_json)
                await self.db.update_message(assistant_msg)

                any_tool_interrupted = False
                for idx, tc in enumerate(assistant_msg.tool_calls):
                    began = time.monotonic()
                    tool_interrupted, sentence = await self._run_cancellable_step(
                        session_id,
                        run_id,
                        self._execute_single_tool_call(
                            session_id=session_id,
                            run_id=run_id,
                            assistant_msg=assistant_msg,
                            tc=tc,
                            scrub_text=scrub_text,
                            delta_scrubber_factory=delta_scrubber_factory,
                        ),
                    )
                    if tool_interrupted:
                        any_tool_interrupted = True
                        if tc.status in ("pending_approval", "waiting_answer", "running"):
                            tc.status = "rejected"
                            tc.stop_reason = "Interrupted"
                            tc.output = "Interrupted by user steering."
                            await self.db.update_message(assistant_msg)
                            await self.broadcaster.broadcast(
                                session_id,
                                {
                                    "type": "tool_call_updated",
                                    "message_id": assistant_msg.id,
                                    "tool_call": tc.model_dump(),
                                },
                            )
                        for rem in assistant_msg.tool_calls[idx + 1 :]:
                            rem.status = "rejected"
                            rem.stop_reason = "Skipped"
                            rem.output = "Skipped due to user steering interrupt."
                        break

                    if not tool_interrupted and tc.name not in ("ask_user", "ask_for_key"):
                        await self._watch_circles(session_id, run_id, assistant_msg, tc, time.monotonic() - began)

                    if (tripped := self.guard_trip_of(session_id, run_id)) is not None:
                        why = self.guard_line(session_id, tripped)
                        for rem in assistant_msg.tool_calls[idx + 1 :]:
                            rem.status = "rejected"
                            rem.stop_reason = "Blocked"
                            rem.output = why
                        await self.db.update_message(assistant_msg)
                        await self.broadcaster.broadcast(
                            session_id,
                            {
                                "type": "turn_completed",
                                "message": assistant_msg.model_dump(),
                                "outcome": "stopped",
                            },
                        )
                        current_assistant = None
                        await self._finalize_guard_stop(session_id, run_id, session)
                        return

                    if self._has_queued_steers(session_id) and idx + 1 < len(
                        assistant_msg.tool_calls
                    ):
                        for rem in assistant_msg.tool_calls[idx + 1 :]:
                            rem.status = "rejected"
                            rem.stop_reason = "Skipped"
                            rem.output = "Skipped due to user steering update."
                        break

                await self.db.update_message(assistant_msg)
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "turn_completed",
                        "message": assistant_msg.model_dump(),
                        "outcome": "stopped" if any_tool_interrupted else "completed",
                    },
                )
                current_assistant = None

                if (tripped := self.guard_trip_of(session_id, run_id)) is not None:
                    await self._finalize_guard_stop(session_id, run_id, session)
                    return

                if not any_tool_interrupted and (guard_hit := self.check_guard_disk(session_id, run_id)) is not None:
                    await self.trip_guard(session_id, run_id, guard_hit, cancel_run=False)
                    await self._finalize_guard_stop(session_id, run_id, session)
                    return

                if (sentence and len(assistant_msg.tool_calls) == 1 and tc.name == "app_do"
                        and not any_tool_interrupted and not self._has_queued_steers(session_id)
                        and self.computer and self.computer.is_on(session_id)):
                    self.computer.desk(session_id).verified = True
                    if rt.timeline:
                        rt.timeline.mark("word")
                    reply = ChatMessage(id=str(uuid.uuid4()), session_id=session_id, role="assistant",
                                        worker=rt.worker, content=sentence, created_at=utc_now())
                    await self.db.add_message(reply)
                    await self.broadcaster.broadcast(session_id, {"type": "message_created", "message": reply.model_dump()})
                    await self.broadcaster.broadcast(
                        session_id, {"type": "turn_completed", "message": reply.model_dump(), "outcome": "completed"}
                    )
                    if await self.finish_run(session_id, run_id, "completed", None):
                        return

        except asyncio.CancelledError:
            tripped = self.guard_trip_of(session_id, run_id)
            cancel_output = self.guard_line(session_id, tripped) if tripped is not None else "Cancelled by user."
            if current_assistant is not None:
                updated_tcs: list[ToolCallItem] = []
                for tc in current_assistant.tool_calls:
                    if tc.status in ("pending_approval", "waiting_answer", "running"):
                        tc.status = "rejected"
                        tc.stop_reason = "Cancelled" if tripped is None else "Blocked"
                        tc.output = cancel_output
                        updated_tcs.append(tc)
                await self.db.update_message(current_assistant)
                for tc in updated_tcs:
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": current_assistant.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "turn_completed",
                        "message": current_assistant.model_dump(),
                        "outcome": "stopped",
                    },
                )
            if owns_guard and tripped is not None:
                await asyncio.shield(self._finalize_guard_stop(session_id, run_id, session))
                return
            raise
        except Exception as exc:
            if disk_space.is_disk_full_error(exc, self.db.db_path):
                raise
            if (tripped := self.guard_trip_of(session_id, run_id)) is not None:
                cancel_output = self.guard_line(session_id, tripped)
                if current_assistant is not None:
                    updated_tcs: list[ToolCallItem] = []
                    for tc in current_assistant.tool_calls:
                        if tc.status in ("pending_approval", "waiting_answer", "running"):
                            tc.status = "rejected"
                            tc.stop_reason = "Blocked"
                            tc.output = cancel_output
                            updated_tcs.append(tc)
                    await self.db.update_message(current_assistant)
                    for tc in updated_tcs:
                        await self.broadcaster.broadcast(
                            session_id,
                            {
                                "type": "tool_call_updated",
                                "message_id": current_assistant.id,
                                "tool_call": tc.model_dump(),
                            },
                        )
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "turn_completed",
                            "message": current_assistant.model_dump(),
                            "outcome": "stopped",
                        },
                    )
                if owns_guard:
                    await asyncio.shield(self._finalize_guard_stop(session_id, run_id, session))
                    return
                raise
            if current_assistant is not None:
                await self.db.update_message(current_assistant)
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "turn_completed",
                        "message": current_assistant.model_dump(),
                        "outcome": "error",
                    },
                )
            who = self._turn_owner(session)
            effective_sanitize = sanitize_error or scrub_text
            detail = in_words(
                exc,
                who=who,
                action="couldn’t finish replying",
                sanitize=effective_sanitize,
            )
            if effective_sanitize is not None:
                detail = effective_sanitize(detail)
            detail = detail[:500]
            last_run = await self._end_run(session_id, "error", detail, run_id=run_id)
            async with rt.lock:
                if rt.active_run_id == run_id:
                    self._clear_run_audio(session_id, run_id=run_id)
                    rt.active_run_id = None
                    rt.active_task = None
                    rt.active_state = "idle"
                    rt.active_started_at = None
                    rt.sync_idle()
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": detail},
            )
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "status",
                    "state": "idle",
                    "detail": "",
                    "started_at": None,
                    "last_run": last_run,
                },
            )
        finally:
            if owns_guard:
                await self._stop_guard(session_id, run_id)

    async def _run_loop(self, session_id: str, run_id: str) -> None:
        with i18n.locale("en"):
            await self._run_in_english(session_id, run_id)
            await self._start_following(session_id)

    async def _start_following(self, session_id: str) -> None:
        rt = self._rt(session_id)
        if not rt.following or rt.active_run_id or rt.stopping_run_id:
            return
        await self.finish_before_switch(session_id)
        if not rt.following or rt.active_run_id or rt.stopping_run_id:
            return
        item = rt.following[0]
        await self._handle_user_message_validated(
            session_id, item.content, item.image_data_urls,
            worker=item.worker, queued=item, pins=item.pins, attachments=item.attachments,
            audio_input=rt.following_audio.get(item.id),
        )

    async def _try_slingshot_reflex(self, session: SessionSummary, run_id: str) -> bool:
        """Executes pure instant Slingshot reflexes directly via Hands without starting an LLM."""
        if (
            self.computer is None
            or session.id not in self.computer.live
            or session.agent_mode in ("ask", "plan")
        ):
            return False
        request = await self.db.last_plain_request(session.id)
        if not request:
            return False
        result = await computer_reflex.try_instant(self.computer, session.id, request)
        if result is None:
            return False
        rt = self._rt(session.id)
        if rt.timeline is not None:
            rt.timeline.mark("word")
        reply = ChatMessage(
            id=str(uuid.uuid4()),
            session_id=session.id,
            role="assistant",
            content=result.reply,
            agent_mode=session.agent_mode,
            created_at=utc_now(),
        )
        saved = await self.db.add_message(reply)
        if saved is not None:
            await self.broadcaster.broadcast(
                session.id, {"type": "message_created", "message": saved.model_dump()}
            )
        while True:
            if await self.finish_run(session.id, run_id, "completed", None):
                return True
            if await self._drain_steers(session.id, run_id=run_id):
                return False
            async with rt.lock:
                if rt.active_run_id != run_id or rt.stopping_run_id == run_id:
                    return True

    async def _run_in_english(self, session_id: str, run_id: str) -> None:
        rt = self._rt(session_id)
        session: SessionSummary | None = None
        resume = None
        reflex_handled = False
        try:
            session = await self.db.get_session(session_id)
            if session is None:
                return
            session = session.for_turn(rt.worker)
            if await self._try_slingshot_reflex(session, run_id):
                reflex_handled = True
                return
            if (initial_disk := await self._start_guard(session, run_id)) is not None:
                await self.trip_guard(session_id, run_id, initial_disk, cancel_run=False)
                await self._finalize_guard_stop(session_id, run_id, session)
                return
            if session.agent_id != LOCAL_AGENT:
                resume = await run_agent(_AudioRunnerProxy(self, session_id, run_id), session, run_id)
                return
            await self.run_tool_loop(
                session_id,
                run_id,
                prepare_step=self._prepare_local_step,
                parse_fallback_calls=True,
            )
        except asyncio.CancelledError:
            if self.has_guard_trip(session_id, run_id):
                await asyncio.shield(self._finalize_guard_stop(session_id, run_id, session))
                return
            raise
        except Exception as exc:
            if disk_space.is_disk_full_error(exc, self.db.db_path):
                await self._pause_for_disk(session_id, run_id)
                return
            if self.has_guard_trip(session_id, run_id):
                await asyncio.shield(self._finalize_guard_stop(session_id, run_id, session))
                return
            if session is not None and session.agent_id != LOCAL_AGENT:
                who = self._agent_display_name(session.agent_id) or session.agent_id
            else:
                who = "LM Studio"
            detail = in_words(exc, who=who, action="couldn’t finish replying")[:500]
            last_run = await self._end_run(session_id, "error", detail, run_id=run_id)
            async with rt.lock:
                if rt.active_run_id == run_id:
                    self._clear_run_audio(session_id, run_id=run_id)
                    rt.active_run_id = None
                    rt.active_task = None
                    rt.active_state = "idle"
                    rt.active_started_at = None
                    rt.sync_idle()
            await self.broadcaster.broadcast(
                session_id,
                {"type": "error", "message": detail},
            )
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "status",
                    "state": "idle",
                    "detail": "",
                    "started_at": None,
                    "last_run": last_run,
                },
            )
        finally:
            if not reflex_handled and self.early.pending(session_id):
                await self.early.discard(session_id)
            await self._stop_guard(session_id, run_id)
            if resume and session:
                await self.early.again(session, resume)

    async def _execute_coordination_tool(
        self,
        *,
        session_id: str,
        run_id: str,
        assistant_msg: ChatMessage,
        tc: ToolCallItem,
        arguments: dict[str, Any],
    ) -> None:
        if tc.name == "update_plan":
            raw_steps = arguments["steps"]
            validated: list[PlanStep] = []
            for item in raw_steps:
                if not isinstance(item, dict) or not item.get("title"):
                    continue
                status_raw = str(item.get("status") or "pending")
                status: PlanStepStatus = (
                    status_raw if status_raw in _VALID_PLAN_STATUSES else "pending"  # type: ignore[assignment]
                )
                validated.append(
                    PlanStep(title=str(item["title"]), status=status)
                )

            tc.status = "running"
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_started",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )

            await self.db.update_plan(session_id, validated)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "plan_updated",
                    "steps": [s.model_dump() for s in validated],
                },
            )
            tc.status = "completed"
            tc.output = f"Updated plan with {len(validated)} step(s)."
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_updated",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            return

        if tc.name == "update_focus":
            focus = str(arguments.get("focus") or "").strip()
            tc.status = "running"
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_started",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )

            await self.db.update_focus(session_id, focus or None)
            await self.broadcaster.broadcast(
                session_id,
                {"type": "focus_updated", "focus": focus},
            )
            tc.status = "completed"
            tc.output = f"Focus updated: {focus}" if focus else "Focus cleared."
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_updated",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            return

        if tc.name == "ask_user":
            question_text = arguments["question"]
            options = arguments["options"]
            allow_custom = arguments["allow_custom"]

            user_question = UserQuestion(
                id=str(uuid.uuid4()),
                session_id=session_id,
                tool_call_id=tc.id,
                question=question_text,
                options=options,
                allow_custom=allow_custom,
                created_at=utc_now(),
            )
            tc.status = "waiting_answer"
            tc.question_id = user_question.id

            # Register waiter BEFORE persisting or broadcasting (H03).
            rt = self._rt(session_id)
            async with rt.lock:
                if rt.stopping_run_id == run_id:
                    raise asyncio.CancelledError()
                fut = self.questions.register(user_question, run_id=run_id)

            try:
                await self.db.create_question(user_question)
                await self.db.update_message(assistant_msg)

                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_call_started",
                        "message_id": assistant_msg.id,
                        "tool_call": tc.model_dump(),
                    },
                )
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "question_required",
                        "message_id": assistant_msg.id,
                        "question": user_question.model_dump(),
                    },
                )
                await self._set_status_and_broadcast(
                    session_id, "waiting_answer", user_question.question
                )

                answer = await fut
            except BaseException:
                await self.db.cancel_question(user_question.id)
                raise
            finally:
                self.questions.cleanup(user_question.id)

            tc.status = "completed"
            tc.output = f"User answered: {answer}"
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_updated",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            return

        if tc.name == "ask_for_key":
            if self.asked is None:
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, "Asking for keys is not available."
                )
                return

            name = arguments["name"]
            why = arguments["why"]
            allowed = env.may_be_new(name) and not env.is_risky(name)

            rt = self._rt(session_id)
            async with rt.lock:
                if rt.stopping_run_id == run_id:
                    raise asyncio.CancelledError()

            tc.status = "waiting_answer" if allowed else "running"
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_started",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            if allowed:
                await self._set_status_and_broadcast(
                    session_id, "waiting_answer", app_words.wants_a_key(name)
                )

            session = await self.db.get_session(session_id)
            who = self._agent_display_name(session.for_turn(self._rt(session_id).worker).agent_id) if session else None
            answer = await self.asked.ask(session_id, name, why, who)

            tc.status = "completed"
            tc.output = answer
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_updated",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            return

    def _project_path_of(self, session: SessionSummary) -> str:
        if self.keeper is not None:
            return self.keeper.project_of(session)
        return os.path.realpath(session.copy_of or session.workspace_path)

    def _scrub_known_secrets(
        self, session_id: str, text: str, scrub: Callable[[str], str]
    ) -> str:
        """Scrub known .env and MCP secrets without heuristic without_secrets rewriting."""
        cleaned = scrub(text)
        if self.tools is not None:
            cleaned = self.tools.secrets.scrubber.out_of(cleaned)
        return self.nets.out_of(session_id, cleaned)

    def _scrub_for_session(
        self, session_id: str, text: str, scrub: Callable[[str], str]
    ) -> str:
        cleaned = scrub(text)
        if self.tools is not None:
            cleaned = self.tools.scrub_text(cleaned)
        return self.nets.out_of(session_id, cleaned)

    def _scrub_json_value(
        self, session_id: str, value: Any, scrub: Callable[[str], str]
    ) -> Any:
        if isinstance(value, str):
            return self._scrub_known_secrets(session_id, value, scrub)
        if isinstance(value, list):
            return [self._scrub_json_value(session_id, item, scrub) for item in value]
        if isinstance(value, dict):
            return {
                self._scrub_known_secrets(session_id, str(k), scrub): self._scrub_json_value(
                    session_id, v, scrub
                )
                for k, v in value.items()
            }
        return value

    def _resolve_mcp_target(
        self,
        server_ref: str,
        tool_ref: str,
        project_path: str,
        *,
        exact_id: bool = False,
        require_ready: bool = True,
    ) -> tuple[ServerRecord, ToolRecord]:
        if self.tools is None:
            raise _ToolCallBlocked("MCP tools aren’t available.")  # words: draft
        visible = [
            srv
            for srv in self.tools.config.servers
            if _visible_to_project(srv.scope, srv.projects, project_path)
        ]
        server = next((srv for srv in visible if srv.id == server_ref), None)
        if server is None and not exact_id:
            ref_cf = server_ref.casefold()
            matches = [srv for srv in visible if srv.name.casefold() == ref_cf]
            if len(matches) > 1:
                raise _ToolCallBlocked(
                    f"Multiple MCP servers are named “{server_ref}”. Use the server ID instead."  # words: draft
                )
            server = matches[0] if matches else None
        if server is None:
            raise _ToolCallBlocked(f"MCP server not found: {server_ref}.")  # words: draft
        if not server.enabled:
            raise _ToolCallBlocked(f"MCP server {server.name} is turned off.")  # words: draft

        tool = next((item for item in server.tools if item.name == tool_ref), None)
        if tool is None and not exact_id:
            tool_cf = tool_ref.casefold()
            t_matches = [item for item in server.tools if item.name.casefold() == tool_cf]
            if len(t_matches) == 1:
                tool = t_matches[0]
        if tool is None:
            raise _ToolCallBlocked(
                f"Tool “{tool_ref}” not found on MCP server {server.name}."  # words: draft
            )
        if not tool.enabled:
            raise _ToolCallBlocked(
                f"Tool “{tool.name}” is turned off on MCP server {server.name}."  # words: draft
            )
        if tool.mode == "blocked":
            raise _ToolCallBlocked(
                f"Tool “{tool.name}” on MCP server {server.name} is blocked in Tools settings.",  # words: draft
                rejected=True,
            )
        if not tool.schema_hash:
            raise _ToolCallBlocked(
                f"Refresh {server.name} before calling “{tool.name}”."  # words: draft
            )
        if require_ready:
            state = self.tools._effective_state(server)
            if state not in ("ready", "too_many_tools") or server.id not in self.tools._clients:
                raise _ToolCallBlocked(f"MCP server {server.name} isn’t ready.")  # words: draft
        return server, tool

    def _mcp_always_allow_problem(
        self,
        session: SessionSummary | None,
        binding: tuple[str, str, str],
        *,
        approval_id: str | None = None,
        expected_fingerprint: str | None = None,
    ) -> str | None:
        if session is None or self.tools is None:
            return None
        server_id, tool_name, expected_hash = binding
        try:
            server, tool = self._resolve_mcp_target(
                server_id,
                tool_name,
                self._project_path_of(session),
                exact_id=True,
                require_ready=False,
            )
        except _ToolCallBlocked as exc:
            return str(exc)
        if tool.schema_hash != expected_hash:
            return "This tool changed since you were asked. Review it before allowing."  # words: draft
        actual_fp = _server_fingerprint(server)
        if expected_fingerprint is not None and actual_fp != expected_fingerprint:
            return "This MCP server changed since you were asked. Review it before allowing."  # words: draft
        if approval_id is not None and (pin := self._mcp_approval_pins.get(approval_id)) is not None:
            pinned_fp, pinned_client = pin
            if actual_fp != pinned_fp or self.tools._clients.get(server.id) is not pinned_client:
                return "This MCP server changed since you were asked. Review it before allowing."  # words: draft
        return None

    def _describe_mcp_tools(
        self, session: SessionSummary, arguments: dict[str, Any]
    ) -> ToolExecutionResult:
        if self.tools is None:
            return ToolExecutionResult(output="No MCP servers are configured.", is_error=False)
        project_path = self._project_path_of(session)
        server_filter = arguments["server"]
        tool_filter = arguments["tool"]
        query = arguments["query"]

        servers = [
            srv
            for srv in self.tools.config.servers
            if srv.enabled and _visible_to_project(srv.scope, srv.projects, project_path)
        ]
        if server_filter:
            exact = [srv for srv in servers if srv.id == server_filter]
            if exact:
                servers = exact
            else:
                sf_cf = server_filter.casefold()
                servers = [srv for srv in servers if srv.name.casefold() == sf_cf]
            if not servers:
                return ToolExecutionResult(
                    output=f"MCP server not found: {server_filter}.",  # words: draft
                    is_error=True,
                )

        if tool_filter:
            tf_cf = tool_filter.casefold()
            blocks: list[str] = []
            for srv in servers:
                state = self.tools._effective_state(srv)
                for rec in srv.tools:
                    if not rec.enabled or rec.name.casefold() != tf_cf:
                        continue
                    desc = self.tools.scrub_text(rec.description)
                    lines = [
                        f"Server: {srv.name} ({srv.id})",
                        f"Status: {state}",
                        f"Tool: {rec.name}",
                        f"Mode: {rec.mode}",
                        f"Schema hash: {rec.schema_hash}",
                    ]
                    if rec.schema_changed:
                        lines.append("Schema changed: yes")
                    if rec.annotations.read_only_hint:
                        lines.append("Annotation: server claims read-only")
                    if desc:
                        lines.append(f"Description: {desc}")
                    blocks.append("\n".join(lines))
            if not blocks:
                return ToolExecutionResult(
                    output=f"No enabled MCP tool named “{tool_filter}” matched.",  # words: draft
                    is_error=True,
                )
            return ToolExecutionResult(output=truncate_output("\n\n".join(blocks)), is_error=False)

        terms = query.casefold().split()
        matches: list[tuple[tuple[int, str, str], str]] = []
        for srv in servers:
            state = self.tools._effective_state(srv)
            scope_rank = 0 if srv.scope == "project" else 1
            for rec in srv.tools:
                if not rec.enabled:
                    continue
                desc = self.tools.scrub_text(rec.description)
                haystack = f"{srv.name} {srv.id} {rec.name} {desc}".casefold()
                if terms and not all(term in haystack for term in terms):
                    continue
                parts = [f"- {srv.name}/{rec.name} ({srv.id}, {rec.mode}, {state})"]
                if desc:
                    parts.append(f": {desc}")
                matches.append(((scope_rank, srv.name.casefold(), rec.name.casefold()), "".join(parts)))
        if not matches:
            text = f"No MCP tools matched '{query}'." if query else "No enabled MCP tools available."
            return ToolExecutionResult(output=text, is_error=False)
        matches.sort(key=lambda item: item[0])
        lines = [line for _, line in matches[:_MAX_DESCRIBE_RESULTS]]
        if len(matches) > _MAX_DESCRIBE_RESULTS:
            lines.append(f"... ({len(matches) - _MAX_DESCRIBE_RESULTS} more tools)")
        return ToolExecutionResult(output=truncate_output("\n".join(lines)), is_error=False)

    async def suggest_rule(
        self, session: SessionSummary, arguments: dict[str, Any], scrub: Callable[[str], str]
    ) -> ToolExecutionResult:
        if self.propose_rule is None or not self.nets.knows(session.id):
            return ToolExecutionResult(output=app_words.RULE_AGENT_REFUSED, is_error=True)
        try:
            args = validate_tool_arguments("suggest_rule", arguments)
            if any(self._scrub_known_secrets(session.id, value, scrub) != value for value in args.values()):
                return ToolExecutionResult(output=app_words.RULE_SECRET_FOUND, is_error=True)
            result = await self.propose_rule(self._project_path_of(session), args)
        except ValueError as exc:
            return ToolExecutionResult(output=self._scrub_for_session(session.id, str(exc), scrub), is_error=True)
        return ToolExecutionResult(output=result, is_error=False)

    async def _execute_meta_tool(
        self,
        session: SessionSummary,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        mcp_target: tuple[ServerRecord, ToolRecord] | None = None,
        mcp_client_obj: Any = None,
        scrub: Callable[[str], str],
    ) -> ToolExecutionResult:
        if tool_name == "suggest_rule":
            return await self.suggest_rule(session, arguments, scrub)
        if tool_name == "describe_tool":
            return self._describe_mcp_tools(session, arguments)

        if tool_name == "use_skill":
            project_path = self._project_path_of(session)
            extra_folders = list(self.tools.config.skill_folders) if self.tools is not None else []
            overrides = self.tools._skill_overrides() if self.tools is not None else {}

            def _run_skill() -> str:
                found = skills.discover_skills(
                    project=project_path,
                    extra_folders=extra_folders,
                    overrides=overrides,
                )
                visible = _visible_skills_for_project(found.skills, project_path, extra_folders)
                return skills.use_skill(
                    visible,
                    name=arguments["name"] or None,
                    path=arguments["path"] or None,
                    query=arguments["query"] or None,
                    max_chars=MAX_OUTPUT_CHARS,
                )

            try:
                out = await asyncio.to_thread(_run_skill)
            except (
                skills.SkillSecurityError,
                FileNotFoundError,
                PermissionError,
                IsADirectoryError,
                ValueError,
            ) as exc:
                return ToolExecutionResult(
                    output=self._scrub_known_secrets(session.id, f"Error: {exc}", scrub),
                    is_error=True,
                )
            return ToolExecutionResult(
                output=self._scrub_known_secrets(session.id, out, scrub),
                is_error=False,
            )

        if tool_name == "web_search":
            if self.tools is None or not self.tools.config.web.enabled:
                return ToolExecutionResult(output=app_words.WEB_DISABLED, is_error=True)
            web = self.tools.config.web
            api_key: str | None = None
            if web.provider == "custom":
                try:
                    api_key = await asyncio.to_thread(self.tools.secrets.get_web_key)
                except Exception as exc:
                    return ToolExecutionResult(
                        output=self._scrub_known_secrets(session.id, f"Error: {exc}", scrub),
                        is_error=True,
                    )
            try:
                result = await tools_web.web_search(
                    arguments["query"],
                    provider=web.provider,
                    custom_url=web.custom_url,
                    api_key=api_key,
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    allow_loopback=web.provider == "custom" and _is_loopback_custom_url(web.custom_url),
                    max_chars=MAX_OUTPUT_CHARS,
                    transport=self.tools._http_transport,
                    resolver=self.tools._ip_resolver,
                )
            except tools_web.WebError as exc:
                return ToolExecutionResult(
                    output=self._scrub_known_secrets(session.id, str(exc), scrub),
                    is_error=True,
                )
            return ToolExecutionResult(
                output=self._scrub_known_secrets(session.id, result.content, scrub),
                is_error=False,
            )

        if tool_name == "web_fetch":
            if self.tools is None or not self.tools.config.web.enabled:
                return ToolExecutionResult(output=app_words.WEB_DISABLED, is_error=True)
            web = self.tools.config.web
            try:
                result = await tools_web.web_fetch(
                    arguments["url"],
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    max_chars=MAX_OUTPUT_CHARS,
                    transport=self.tools._http_transport,
                    resolver=self.tools._ip_resolver,
                )
            except tools_web.WebError as exc:
                return ToolExecutionResult(
                    output=self._scrub_known_secrets(session.id, str(exc), scrub),
                    is_error=True,
                )
            return ToolExecutionResult(
                output=self._scrub_known_secrets(session.id, result.content, scrub),
                is_error=False,
            )

        assert tool_name == "call_tool"
        if self.tools is None or mcp_target is None:
            return ToolExecutionResult(output="MCP tools aren’t available.", is_error=True)  # words: draft
        server, tool_rec = mcp_target
        client = mcp_client_obj
        if client is None:
            return ToolExecutionResult(
                output=f"MCP server {server.name} isn’t ready.",  # words: draft
                is_error=True,
            )
        try:
            res = await client.call_tool(
                tool_rec.name,
                arguments["arguments"],
                timeout=server.timeout_seconds,
            )
        except mcp_client.McpError as exc:
            err_text = self._scrub_known_secrets(session.id, str(exc), scrub)
            wrapped = tools_web.wrap_external_content(
                f"Error: {err_text}", server.name, limit=MAX_OUTPUT_CHARS
            )
            return ToolExecutionResult(output=wrapped, is_error=True)
        except Exception as exc:
            err_text = self._scrub_known_secrets(session.id, str(exc), scrub)
            wrapped = tools_web.wrap_external_content(
                f"Error: {err_text}", server.name, limit=MAX_OUTPUT_CHARS
            )
            return ToolExecutionResult(output=wrapped, is_error=True)
        scrubbed = self._scrub_known_secrets(session.id, res.output, scrub)
        wrapped = tools_web.wrap_external_content(scrubbed, server.name, limit=MAX_OUTPUT_CHARS)
        return ToolExecutionResult(output=wrapped, is_error=res.is_error)

    async def _emit_tool_validation_error(
        self,
        session_id: str,
        assistant_msg: ChatMessage,
        tc: ToolCallItem,
        message: str,
        *,
        status: Literal["error", "rejected"] = "error",
        run_id: str | None = None,
    ) -> None:
        tc.status = status
        tc.output = message
        await self.db.update_message(assistant_msg)
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "tool_call_started",
                "message_id": assistant_msg.id,
                "tool_call": tc.model_dump(),
            },
        )
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "tool_call_updated",
                "message_id": assistant_msg.id,
                "tool_call": tc.model_dump(),
            },
        )

    async def call_from_app(
        self, session: SessionSummary, server: str, tool: str, arguments: dict[str, Any],
        *, client: Any, schema: str,
    ) -> ToolCallItem:
        """Run one verified app action without starting a model turn."""
        sid = session.id
        rt = self._rt(sid)
        blocked = app_words.MCP_APP_NOT_ALLOWED
        if not self.tools or session.agent_id == "phone" or session.agent_mode in ("ask", "plan"):
            raise _ToolCallBlocked(blocked)
        target, policy = self._resolve_mcp_target(server, tool, self._project_path_of(session), exact_id=True)
        if policy.schema_hash != schema or self.tools._clients.get(server) is not client:
            raise _ToolCallBlocked(blocked)
        binding = (client, schema, _server_fingerprint(target))
        run_id = str(uuid.uuid4())
        call = ToolCallItem(
            id=str(uuid.uuid4()), name="call_tool", timed_out=False,
            arguments_json=json.dumps({"server": server, "tool": tool, "arguments": arguments}),
        )
        message = ChatMessage(
            id=str(uuid.uuid4()), session_id=sid, role="assistant", tool_calls=[call], created_at=utc_now(),
        )

        async def execute() -> None:
            if not await self._learn_keys(session):
                raise _ToolCallBlocked(blocked)
            if self._scrub_json_value(sid, arguments, lambda s: s) != arguments:
                raise _ToolCallBlocked(blocked)
            if not await self.db.add_message(message):
                raise _ToolCallBlocked(blocked)
            try:
                await self.broadcaster.broadcast(sid, {"type": "message_created", "message": message.model_dump()})
                await self._execute_single_tool_call(
                    session_id=sid, run_id=run_id, assistant_msg=message, tc=call, app_binding=binding,
                )
            finally:
                if call.status in ("running", "pending_approval"):
                    call.status = "rejected"
                    call.stop_reason = "Blocked"
                    call.output = app_words.MCP_APP_UNAVAILABLE
                    await self.db.update_message(message)
                    await self.broadcaster.broadcast(sid, {
                        "type": "tool_call_updated", "message_id": message.id, "tool_call": call.model_dump(),
                    })

        async with rt.lock:
            if (self.get_runtime_status(sid)[0] or rt.stopping_run_id or self._move_lock_reason(sid)
                    or (self.keeper and self.keeper.live(sid).pending_send)):
                raise _ToolCallBlocked(blocked)
            task = asyncio.create_task(execute())
            rt.active_task = task
            rt.active_detail = ""
            rt.active_state = "running_tool"
            rt.active_started_at = utc_now()
            rt.sync_idle()
        try:
            await asyncio.shield(task)
            return call
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                if not task.done() and not task.cancelling():
                    task.cancel()
                # HTTP cancellation repeats at every await. Let the approval
                # and the tool record finish closing before reporting idle.
                with anyio.CancelScope(shield=True):
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                raise
            # Stop cancelled the step while the caller is still waiting.
            raise _ToolCallBlocked(blocked) from None
        finally:
            if rt.active_task is task:
                rt.active_task = None
                rt.sync_idle()
                await self._set_status_and_broadcast(sid, "idle", "")

    async def _execute_single_tool_call(
        self,
        *,
        session_id: str,
        run_id: str,
        assistant_msg: ChatMessage,
        tc: ToolCallItem,
        app_binding: tuple[Any, str, str] | None = None,
        scrub_text: Callable[[str], str] | None = None,
        delta_scrubber_factory: Callable[[], Any] | None = None,
    ) -> str | None:
        scrub = scrub_text or (lambda text: text)
        session = await self.session_for_step(session_id)
        if session is None:
            tc.status = "error"
            tc.output = "Session no longer exists."
            return

        if self.computer is not None and tc.name in COMPUTER_TOOLS:
            return await do_in_apps(self, self.computer, session, run_id, assistant_msg, tc)

        if tc.name not in ALL_TOOLS:
            await self._emit_tool_validation_error(
                session_id, assistant_msg, tc, scrub(f"Unknown tool: {tc.name}"), run_id=run_id
            )
            return

        try:
            raw_arguments = json.loads(tc.arguments_json or "{}")
            arguments = validate_tool_arguments(tc.name, raw_arguments)
        except (json.JSONDecodeError, ValueError) as exc:
            await self._emit_tool_validation_error(
                session_id,
                assistant_msg,
                tc,
                scrub(f"Invalid tool arguments: {exc}"),
                run_id=run_id,
            )
            return

        # Coordination tools: update_plan, update_focus, ask_user.
        if tc.name in COORDINATION_TOOLS:
            await self._execute_coordination_tool(
                session_id=session_id,
                run_id=run_id,
                assistant_msg=assistant_msg,
                tc=tc,
                arguments=arguments,
            )
            return

        rt = self._rt(session_id)
        mutation_plan = None
        emptied: Guard | None = None
        mcp_target: tuple[ServerRecord, ToolRecord] | None = None
        pinned_mcp_client: Any = None
        pinned_server_fingerprint: str | None = None
        pinned_workspace = session.workspace_path
        pinned_sandbox_policy = session.sandbox_policy
        read_only_paths, git_paths, repos = self._repo_security(session)
        approved_by_person = False
        start_tainted = False

        async def retry() -> None:
            # The tool has not run. Rebuild the preview with the new permissions.
            tc.approval_id = None
            await self._execute_single_tool_call(
                session_id=session_id, run_id=run_id, assistant_msg=assistant_msg, tc=tc,
                app_binding=app_binding, scrub_text=scrub_text, delta_scrubber_factory=delta_scrubber_factory,
            )

        # Mutating / execution tools: enforce agent_mode, policy revision, rule gates, and approval gates.
        await self._wait_pending_taint(session_id)
        tainted = self.tainted_by(session_id)
        is_rule = await self.is_rule_session(session_id)
        bypass = session.agent_mode == "auto" and session.bypass and not is_rule
        # A rule that outside text has reached asks as before. Without it, Auto is Auto.
        guarded = is_rule and bool(tainted)
        exec_sandbox_policy = pinned_sandbox_policy
        if (
            tc.name in APPROVAL_REQUIRED_TOOLS - PREVIEW_TOOLS
            or (bool(tainted) and _is_taint_gated(tc.name))
            or (is_rule and is_taint_gated(tc.name))
        ):
            session = await self.session_for_step(session_id)
            if session is None:
                return
            pinned_workspace = session.workspace_path
            pinned_sandbox_policy = session.sandbox_policy
            read_only_paths, git_paths, repos = self._repo_security(session)
            bypass = session.agent_mode == "auto" and session.bypass and not is_rule
            exec_sandbox_policy = (
                "unrestricted" if bypass else
                "workspace" if is_rule and pinned_sandbox_policy == "unrestricted" else pinned_sandbox_policy
            )

            if session.agent_mode in ("ask", "plan"):
                if tc.name in WEB_TOOLS:
                    blocked_msg = app_words.WEB_READ_ONLY
                elif tc.name == "call_tool":
                    blocked_msg = (
                        f"Blocked: session is in “{session.agent_mode}” (read-only) mode. "
                        "External MCP tool calls aren’t allowed until the user switches to Agent or Auto mode."
                    )  # words: draft
                else:
                    blocked_msg = (
                        f"Blocked: session is in “{session.agent_mode}” (read-only) mode. "
                        f"Tool '{tc.name}' is not permitted until the user switches to 'agent' or 'auto' mode."
                    )
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, blocked_msg, status="rejected"
                )
                return

            if tc.name in WEB_TOOLS and (self.tools is None or not self.tools.config.web.enabled):
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, app_words.WEB_DISABLED
                )
                return

            if (exec_sandbox_policy == "read_only" and session.agent_mode == "auto"
                    and tc.name in {"edit_file", "write_file", "write_document"}):
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, "This session is read-only.", status="rejected"  # words: draft
                )
                return

            start_session_policy_rev = rt.session_policy_revision
            if tc.name == "call_tool":
                try:
                    mcp_target = self._resolve_mcp_target(
                        arguments["server"],
                        arguments["tool"],
                        self._project_path_of(session),
                        exact_id=app_binding is not None,
                    )
                    if app_binding is not None:
                        client, schema, fingerprint = app_binding
                        if (self.tools is None or self.tools._clients.get(mcp_target[0].id) is not client
                                or mcp_target[1].schema_hash != schema or _server_fingerprint(mcp_target[0]) != fingerprint):
                            raise _ToolCallBlocked(app_words.MCP_APP_NOT_ALLOWED, rejected=True)
                except _ToolCallBlocked as exc:
                    await self._emit_tool_validation_error(
                        session_id,
                        assistant_msg,
                        tc,
                        self._scrub_for_session(session_id, str(exc), scrub),
                        status="rejected" if exc.rejected else "error",
                    )
                    return
                assert self.tools is not None
                pinned_server_fingerprint = _server_fingerprint(mcp_target[0])
                pinned_mcp_client = self.tools._clients.get(mcp_target[0].id)

            # An emptied file is kept and said below. Nothing is refused for it here.
            guard_cfg = self.guard_settings().allowing_empty_files()
            try:
                preview = await asyncio.to_thread(
                    build_tool_preview,
                    pinned_workspace,
                    tc.name,
                    arguments,
                    sandbox_policy=exec_sandbox_policy,
                    read_only_paths=() if bypass else read_only_paths,
                    guard_settings=guard_cfg,
                )
            except Exception as exc:
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, scrub(f"Error: {exc}"), run_id=run_id
                )
                return

            tc.diff_preview = (
                scrub(preview.diff_preview) if preview.diff_preview is not None else None
            )
            mutation_plan = preview.mutation_plan
            emptied = None
            if mutation_plan is not None:
                emptied = guards.check_file_emptied(
                    mutation_plan.rel_path, mutation_plan.before, mutation_plan.proposed_bytes,
                    settings=self.guard_settings(),
                )
                if emptied is not None:
                    kept = await asyncio.to_thread(
                        self.keep_before, session_id, pinned_workspace, mutation_plan.rel_path, mutation_plan.before
                    )
                    # Keys are never copied, so there would be no way back. Only this step is refused.
                    if not kept and not bypass:
                        refused = guards.emptied_message(
                            mutation_plan.rel_path, mutation_plan.before, mutation_plan.proposed_bytes,
                            settings=self.guard_settings(),
                        )
                        await self._emit_tool_validation_error(
                            session_id, assistant_msg, tc, scrub(refused), run_id=run_id
                        )
                        return

            # Re-fetch session after preview so mode, workspace, or sandbox changes apply.
            session = await self.session_for_step(session_id)
            if session is None:
                return
            fresh_read_only, fresh_git_paths, fresh_repos = self._repo_security(session)
            if (
                rt.session_policy_revision != start_session_policy_rev
                or session.agent_mode in ("ask", "plan")
                or session.workspace_path != pinned_workspace
                or session.sandbox_policy != pinned_sandbox_policy
                or fresh_read_only != read_only_paths
            ):
                tc.status = "rejected"
                tc.stop_reason = "Blocked"
                tc.output = (
                    "Blocked: read-only repositories changed before execution."
                    if fresh_read_only != read_only_paths
                    else "Blocked: session mode, workspace, or sandbox policy changed before execution."
                )
                await self.db.update_message(assistant_msg)
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_call_started",
                        "message_id": assistant_msg.id,
                        "tool_call": tc.model_dump(),
                    },
                )
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_call_updated",
                        "message_id": assistant_msg.id,
                        "tool_call": tc.model_dump(),
                    },
                )
                return
            if bypass != (session.agent_mode == "auto" and session.bypass and not is_rule):
                return await retry()
            git_paths, repos = fresh_git_paths, fresh_repos

            # Capture taint and policy revision together right before checking or waiting.
            await self._wait_pending_taint(session_id)
            tainted = self.tainted_by(session_id)
            start_tainted = bool(tainted)
            guarded = is_rule and start_tainted
            approval_policy_rev = rt.policy_revision
            taint_gated = start_tainted and _is_taint_gated(tc.name)
            touches_protected = tc.name in ("edit_file", "write_file") and is_rule_protected_path(
                str(arguments.get("path") or ""), pinned_workspace
            )

            is_touchy = (
                session.agent_mode != "auto"
                and tc.name in ("edit_file", "write_file", "write_document")
                and session.sandbox_policy != "unrestricted"
                and starts_programs(str(arguments.get("path") or ""), pinned_workspace)
            )
            reason = None
            auto = session.agent_mode == "auto"
            serious = not auto and tc.name == "run_command" and await self.serious_command(session, preview.command)
            if auto and not guarded:
                if not bypass:
                    reason = await self.auto_question(session, tc.name, arguments, preview.command)
                # A rule may never change what rules may do.
                requires_approval = bool(reason) or (is_rule and touches_protected)
            elif serious or taint_gated or is_rule or touches_protected:
                requires_approval = True
            elif tc.name == "call_tool":
                assert mcp_target is not None
                srv, tool_rec = mcp_target
                server_allowed = (
                    tool_rec.mode == "allow"
                    and not tool_rec.schema_changed
                    and tool_rec.allowed_schema_hash == tool_rec.schema_hash
                )
                project_allowed = (
                    self.keeper is not None
                    and self.keeper.is_tool_always_allowed(
                        session, srv.id, tool_rec.name, tool_rec.schema_hash
                    )
                )
                requires_approval = not (server_allowed or project_allowed)
            elif tc.name == "run_command":
                requires_approval = not self.is_always_allowed(session, preview.command)
            elif tc.name in WEB_TOOLS or tc.name == "write_document":
                requires_approval = True
            else:
                requires_approval = is_touchy or not session.auto_approve

            if requires_approval:
                approval_summary = reason or preview.summary
                if tc.name == "call_tool":
                    assert mcp_target is not None and pinned_server_fingerprint is not None
                    srv, tool_rec = mcp_target
                    approval_summary = f"Call MCP tool: {srv.name}/{tool_rec.name}"
                    approval_args_json = json.dumps(
                        {
                            "server": self._scrub_known_secrets(session_id, srv.id, scrub),
                            "server_name": self._scrub_known_secrets(session_id, srv.name, scrub),
                            "tool": self._scrub_known_secrets(session_id, tool_rec.name, scrub),
                            "arguments": self._scrub_json_value(
                                session_id, arguments["arguments"], scrub
                            ),
                            "schema_hash": self._scrub_known_secrets(
                                session_id, tool_rec.schema_hash, scrub
                            ),
                            "server_fingerprint": self._scrub_known_secrets(
                                session_id, pinned_server_fingerprint, scrub
                            ),
                        }
                    )
                else:
                    approval_args_json = self._scrub_known_secrets(
                        session_id, tc.arguments_json, scrub
                    )
                clean_summary = self._scrub_for_session(session_id, approval_summary, scrub)
                shown_summary = (
                    self._scrub_for_session(
                        session_id,
                        self._taint_summary(session_id, clean_summary, tainted),
                        scrub,
                    )
                    if tainted
                    else clean_summary
                )
                approval = ApprovalRequest(
                    id=str(uuid.uuid4()),
                    session_id=session_id,
                    tool_call_id=tc.id,
                    tool_name=tc.name,
                    summary=shown_summary,
                    arguments_json=approval_args_json,
                    diff_preview=tc.diff_preview,
                    command=scrub(preview.command) if preview.command is not None else None,
                    sandboxed=preview.sandboxed,
                    serious=serious,
                    created_at=utc_now(),
                )
                tc.status = "pending_approval"
                tc.approval_id = approval.id

                # Register waiter BEFORE persisting or broadcasting (H03).
                stale_reason: str | None = None
                async with rt.lock:
                    if rt.stopping_run_id == run_id:
                        raise asyncio.CancelledError()
                    if (
                        rt.session_policy_revision != start_session_policy_rev
                        or rt.policy_revision != approval_policy_rev
                        or (not start_tainted and bool(self.tainted_by(session_id)))
                    ):
                        stale_reason = (
                            "Blocked: this session read outside content before this step ran."
                            if not start_tainted and bool(self.tainted_by(session_id))
                            else "Blocked: session mode, workspace, or sandbox policy changed before execution."
                        )
                    else:
                        fut = self.approvals.register(approval, run_id=run_id)
                        if self.keeper is not None and preview.at_stake is not None:
                            self.keeper.note_doc_at_stake(approval.id, preview.at_stake)
                        if tc.name == "call_tool" and pinned_server_fingerprint is not None:
                            self._mcp_approval_pins[approval.id] = (
                                pinned_server_fingerprint,
                                pinned_mcp_client,
                            )

                if stale_reason is not None:
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    tc.approval_id = None
                    tc.output = stale_reason
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_started",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                created_in_db = False
                started_emitted = False
                try:
                    if fut.done():
                        if fut.cancelled():
                            raise asyncio.CancelledError()
                        decision = fut.result()
                    else:
                        await self.db.create_approval(approval)
                        created_in_db = True
                        if not fut.done():
                            await self.approval_saved(session, approval)
                        if fut.done():
                            if fut.cancelled():
                                raise asyncio.CancelledError()
                            decision = fut.result()
                        else:
                            await self.db.update_message(assistant_msg)
                            await self.broadcaster.broadcast(
                                session_id,
                                {
                                    "type": "tool_call_started",
                                    "message_id": assistant_msg.id,
                                    "tool_call": tc.model_dump(),
                                },
                            )
                            started_emitted = True
                            await self.broadcaster.broadcast(
                                session_id,
                                {
                                    "type": "approval_required",
                                    "message_id": assistant_msg.id,
                                    "approval": approval.model_dump(),
                                },
                            )
                            await self._set_status_and_broadcast(
                                session_id, "waiting_approval", approval.summary
                            )
                            decision = await fut
                except BaseException:
                    # Stop takes the waiter and sends its own cancellation. A
                    # request deadline can also end the wait without Stop.
                    if await self.db.cancel_approval(approval.id) and self.approvals.cleanup(approval.id):
                        await self.broadcaster.broadcast(
                            session_id, {"type": "approval_cancelled", "approval_id": approval.id}
                        )
                    raise
                finally:
                    if (
                        self.keeper is not None
                        and not created_in_db
                        and preview.at_stake is not None
                    ):
                        self.keeper.drop_doc_at_stake(approval.id)
                    self._mcp_approval_pins.pop(approval.id, None)
                    self.approvals.cleanup(approval.id)

                if decision == _APPROVAL_INVALIDATED:
                    if created_in_db and await self.db.cancel_approval(approval.id):
                        await self.broadcaster.broadcast(
                            session_id,
                            {"type": "approval_cancelled", "approval_id": approval.id},
                        )
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    if not started_emitted:
                        tc.approval_id = None
                    await self._wait_pending_taint(session_id)
                    tc.output = (
                        "Blocked: approval invalidated because this session read outside content."
                        if not start_tainted and self.tainted_by(session_id)
                        else "Blocked: approval invalidated because session mode, workspace, or sandbox policy changed."
                    )
                    await self.db.update_message(assistant_msg)
                    if not started_emitted:
                        await self.broadcaster.broadcast(
                            session_id,
                            {
                                "type": "tool_call_started",
                                "message_id": assistant_msg.id,
                                "tool_call": tc.model_dump(),
                            },
                        )
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                if decision == "reject":
                    tc.status = "rejected"
                    tc.output = "Rejected by user."
                    await self.db.update_message(assistant_msg)
                    if not started_emitted:
                        await self.broadcaster.broadcast(
                            session_id,
                            {
                                "type": "tool_call_started",
                                "message_id": assistant_msg.id,
                                "tool_call": tc.model_dump(),
                            },
                        )
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                if is_rule and decision != "approve":
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    tc.output = app_words.NOT_OFFERED
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                # Re-verify session policy, workspace, and taint state after approval wait (H04).
                fresh_session = await self.session_for_step(session_id)
                await self._wait_pending_taint(session_id)
                fresh_tainted = self.tainted_by(session_id)
                tainted_meanwhile = not start_tainted and bool(fresh_tainted)
                if (
                    fresh_session is None
                    or rt.session_policy_revision != start_session_policy_rev
                    or rt.policy_revision != approval_policy_rev
                    or fresh_session.agent_mode in ("ask", "plan")
                    or fresh_session.workspace_path != pinned_workspace
                    or fresh_session.sandbox_policy != pinned_sandbox_policy
                    or tainted_meanwhile
                ):
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    tc.output = (
                        "Blocked: approval invalidated because this session read outside content."
                        if tainted_meanwhile
                        else "Blocked: session mode, workspace, or sandbox policy changed before execution."
                    )
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                if not is_rule and fresh_session.bypass:
                    return await retry()
                approved_by_person = True
                if tc.name in WEB_TOOLS and (self.tools is None or not self.tools.config.web.enabled):
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    tc.output = app_words.WEB_DISABLED
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return

                if tc.name == "call_tool":
                    assert mcp_target is not None and self.tools is not None
                    pinned_srv, pinned_tool = mcp_target
                    try:
                        fresh_srv, fresh_tool = self._resolve_mcp_target(
                            pinned_srv.id,
                            pinned_tool.name,
                            self._project_path_of(fresh_session),
                            exact_id=True,
                        )
                        if fresh_tool.schema_hash != pinned_tool.schema_hash:
                            raise _ToolCallBlocked(
                                "Blocked: this tool changed before execution.",  # words: draft
                                rejected=True,
                            )
                        if (
                            _server_fingerprint(fresh_srv) != pinned_server_fingerprint
                            or self.tools._clients.get(fresh_srv.id) is not pinned_mcp_client
                        ):
                            raise _ToolCallBlocked(
                                "Blocked: this MCP server changed before execution.",  # words: draft
                                rejected=True,
                            )
                        mcp_target = (fresh_srv, fresh_tool)
                    except _ToolCallBlocked as exc:
                        tc.status = "rejected"
                        tc.stop_reason = "Blocked"
                        tc.output = self._scrub_for_session(session_id, str(exc), scrub)
                        await self.db.update_message(assistant_msg)
                        await self.broadcaster.broadcast(
                            session_id,
                            {
                                "type": "tool_call_updated",
                                "message_id": assistant_msg.id,
                                "tool_call": tc.model_dump(),
                            },
                        )
                        return

                session = fresh_session
                fresh_read_only, fresh_git_paths, fresh_repos = self._repo_security(fresh_session)
                if fresh_read_only != read_only_paths:
                    tc.status = "rejected"
                    tc.stop_reason = "Blocked"
                    tc.output = "Blocked: read-only repositories changed before execution."
                    await self.db.update_message(assistant_msg)
                    await self.broadcaster.broadcast(
                        session_id,
                        {
                            "type": "tool_call_updated",
                            "message_id": assistant_msg.id,
                            "tool_call": tc.model_dump(),
                        },
                    )
                    return
                git_paths, repos = fresh_git_paths, fresh_repos

                tc.status = "running"
                await self.db.update_message(assistant_msg)
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_call_updated",
                        "message_id": assistant_msg.id,
                        "tool_call": tc.model_dump(),
                    },
                )
            else:
                tc.status = "running"
                await self.db.update_message(assistant_msg)
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_call_started",
                        "message_id": assistant_msg.id,
                        "tool_call": tc.model_dump(),
                    },
                )
        else:
            tc.status = "running"
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_started",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )

        await self._set_status_and_broadcast(
            session_id, "running_tool", f"Running {tc.name}..."
        )
        await self._wait_pending_taint(session_id)
        if session.agent_mode == "auto" and not guarded:
            current = await self.session_for_step(session_id)
            if current is None:
                return
            if current.workspace_path != pinned_workspace or current.sandbox_policy != pinned_sandbox_policy:
                await self._emit_tool_validation_error(
                    session_id, assistant_msg, tc, "The workspace or sandbox changed before execution.",  # words: draft
                    status="rejected",
                )
                return
            if current.agent_mode != session.agent_mode or current.bypass != bypass:
                return await retry()
            # Outside text can arrive while the tool start is being broadcast.
            if (not bypass and not start_tainted and not approved_by_person and self.tainted_by(session_id)
                    and (tc.name == "run_command" or is_rule and _is_taint_gated(tc.name))):
                return await retry()
        elif (not approved_by_person or not start_tainted) and _is_taint_gated(tc.name) and self.tainted_by(session_id):
            tc.status = "rejected"
            tc.stop_reason = "Blocked"
            tc.output = "Blocked: this session read outside content before this step ran."
            await self.db.update_message(assistant_msg)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_call_updated",
                    "message_id": assistant_msg.id,
                    "tool_call": tc.model_dump(),
                },
            )
            return

        command_watch = (
            self.nets.watch_command(session_id, arguments, cwd=pinned_workspace)
            if tc.name == "run_command"
            else None
        )
        delta_scrubber = (
            delta_scrubber_factory()
            if delta_scrubber_factory is not None and tc.name == "run_command"
            else None
        )

        async def _on_output_delta(delta: str) -> None:
            if command_watch is not None:
                command_watch.check()
            if delta_scrubber is not None:
                safe_delta = delta_scrubber.feed(delta)
                if not safe_delta:
                    return
            else:
                safe_delta = scrub(delta)
            await self.broadcaster.broadcast(
                session_id,
                {
                    "type": "tool_output_delta",
                    "message_id": assistant_msg.id,
                    "tool_call_id": tc.id,
                    "delta": safe_delta,
                },
            )

        async def _flush_output_delta() -> None:
            if command_watch is not None:
                command_watch.check()
                await asyncio.to_thread(self.nets.look, session_id, now=True)
            if delta_scrubber is None:
                return
            if tail := delta_scrubber.flush():
                await self.broadcaster.broadcast(
                    session_id,
                    {
                        "type": "tool_output_delta",
                        "message_id": assistant_msg.id,
                        "tool_call_id": tc.id,
                        "delta": tail,
                    },
                )

        def _is_cancelled() -> bool:
            return rt.stopping_run_id == run_id or rt.pending_interrupt

        guard_cfg = self.guard_settings().allowing_empty_files()
        try:
            if tc.name in PREVIEW_TOOLS:
                from .preview.dispatch import dispatch
                output, failed = await dispatch(self, session, run_id, assistant_msg, tc, arguments)
                exec_res = ToolExecutionResult(output=output, is_error=failed)
            elif tc.name in _META_TOOLS:
                exec_res = await self._execute_meta_tool(
                    session,
                    tc.name,
                    arguments,
                    mcp_target=mcp_target,
                    mcp_client_obj=pinned_mcp_client,
                    scrub=scrub,
                )
            elif mutation_plan is not None:
                # Track in-flight file commit so Stop awaits completion before returning (H07).
                commit_coro = execute_tool_detailed(
                    pinned_workspace,
                    tc.name,
                    arguments,
                    mutation_plan=mutation_plan,
                    is_cancelled=_is_cancelled,
                    guard_settings=guard_cfg,
                    read_only_paths=() if bypass else read_only_paths,
                )
                commit_task = asyncio.create_task(commit_coro)
                rt.in_flight_commit = commit_task
                try:
                    exec_res = await asyncio.shield(commit_task)
                except asyncio.CancelledError:
                    try:
                        await commit_task
                    except BaseException:
                        pass
                    raise
                finally:
                    if rt.in_flight_commit is commit_task:
                        rt.in_flight_commit = None
                if self.keeper and not exec_res.is_error and tc.name in ("edit_file", "write_file"):
                    await self.keeper.wrote(session, tc.id, mutation_plan.rel_path,
                                            mutation_plan.before, mutation_plan.proposed_bytes)
            else:
                # What the person gave along with a message lies beside the project, where only looking is possible.
                given = self.given.place_of(session_id, str(arguments.get("path") or "")) if tc.name in GIVEN_READS else None
                execution = execute_tool_detailed(
                    given[0] if given else pinned_workspace,
                    tc.name,
                    {**arguments, "path": given[1]} if given else arguments,
                    widget_env=await self.widget_environment(session_id, run_id)
                    if tc.name == "run_command" and not is_rule else None,
                    on_output_delta=_on_output_delta if tc.name == "run_command" else None,
                    sandbox_policy=exec_sandbox_policy,
                    is_alone=is_rule,
                    bypass=bypass,
                    is_rule_run=is_rule,
                    guard_settings=guard_cfg,
                    read_only_paths=() if bypass else read_only_paths,
                    git_paths=git_paths,
                    repos=repos,
                )
                if tc.name == "read_document":
                    exec_res = await with_ocr_status(
                        execution, lambda line: self._set_status_and_broadcast(session_id, "running_tool", line)
                    )
                else:
                    exec_res = await execution
                await _flush_output_delta()

            if tc.name in APPROVAL_REQUIRED_TOOLS and command_watch is None:
                # Pick up secret files created or modified mid-run before scrubbing output.
                self.nets.hear(session_id, tc.arguments_json)

            tc.status = "error" if exec_res.is_error else "completed"
            tc.timed_out = exec_res.timed_out
            tc.output = scrub(exec_res.output)
            if tc.name in ("read_file", "edit_file", "write_file") and not exec_res.is_error:
                if told := await self._instructions_below(session, str(arguments.get("path") or "")):
                    tc.output += f"\n\n{scrub(told)}"
        except FilePreimageMismatchError as exc:
            tc.status = "error"
            tc.output = scrub(f"Error: {exc}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await _flush_output_delta()
            tc.status = "error"
            if tc.name == "run_command" and isinstance(exc, WorkspaceSecurityError):
                tc.stop_reason = "Blocked"
            tc.output = scrub(f"Error: {exc}")

        await self.db.update_message(assistant_msg)
        await self.broadcaster.broadcast(
            session_id,
            {
                "type": "tool_call_updated",
                "message_id": assistant_msg.id,
                "tool_call": tc.model_dump(),
            },
        )
        if tc.status == "completed" and emptied is not None:
            await self.say_emptied(session_id, assistant_msg, tc, emptied)
        elif tc.name == "run_command":
            if (found := await self.check_post_step_files(session_id, run_id)) is not None:
                await self.say_emptied(session_id, assistant_msg, tc, found)
        if (disk_guard := self.check_guard_disk(session_id, run_id)) is not None:
            await self.trip_guard(session_id, run_id, disk_guard, cancel_run=False)
