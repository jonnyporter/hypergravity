"""Keeps the state of every session's work up to date.

It hears what happens in the sessions, asks the engine about their folders, and tells the apps when
something is different. Nobody ever waits for it: what is not known yet is said to be looked at.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import subprocess
import time
import unicodedata
import uuid
import weakref
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from . import copy_packages, copy_setup, git_run, git_solve, git_work, i18n, plan_limits, words
from .work_cleaner import WorkCleaner
from .work_why import WorkWhy
from .agents import LOCAL_AGENT
from .agents.catalog import AGENT_NAMES
from .agents.external_mcp import ExternalMcpServer
from .docs.tools import document_taint_source
from .branch_store import remember_edit
from .db import utc_now
from .config import default_worker_settings, normalize_worker_settings
from .engine import Engine, EngineProblem
from .files.hiding import looks_secret, without_secrets
from .git_merge import is_merging, solves, take_back, with_marks
from .git_run import GitProblem
from .git_work import _main_branch, current_branch, project_of, takes_pull_requests, tip_of
from .hyg.words import given
from .models import (
    ApprovalRequest,
    Asked,
    GuardKind,
    LastRun,
    LeftOut,
    ModelInfo,
    OtherStep,
    SessionMove,
    SessionSummary,
    ToolCallItem,
    Work,
    WorkAsks,
    WorkHandover,
    WorkLanding,
    WorkStep,
)
from .pacing import Piece
from .preview.browser_tools import (
    BROWSER_TOOL_NAMES,
    PREVIEW_INPUT_TOOL_NAMES,
    PREVIEW_TOOL_NAMES,
    SIGN_IN_GATED_TOOL_NAMES,
    browser_commands,
    detect_risky_action,
    external_taint_source,
    is_project_origin,
    origin_of_url,
)
from .preview.sign_in import SignInStore
from .preview.store import add_allowed_origin, normalize_origin
from .project_config import read_t3_config
from .projects import AllowedTool, ChosenCheck, Project, Projects
from .terminal import TerminalManager
from .week_report import WeekStore
from .work_events import WorkEvents, transitions
from .work import (
    GOES_TO_ITS_END,
    MAX_TAINT_SOURCES,
    Checking,
    CheckResult,
    Facts,
    GuardFinding,
    Landed,
    Now,
    ReadFact,
    ReadFirst,
    ReadFolded,
    ReadPlace,
    ReadTouch,
    RepoRecord,
    WorkRecord,
    active_guard_findings,
    can_bundle_approval,
    clean_taint_source,
    order_of,
    work_of,
)
from .work_checkpoints import WorkCheckpoints
from .work_checks import CheckProblem, WorkChecker
from .work_clashes import WorkClashes
from .work_details import Guard, Limit, fits_banner, is_at_stake, limit_of, line_of, moment, question_of, stake_of
from .work_multi_lander import WorkMultiLander, writable
from .work_landing import WorkLander
from .work_projects import StopRequest, WorkProjects
from .work_requests import WorkRequests
from .work_review import run_read_first

if TYPE_CHECKING:
    from .agent import AgentRunner, ResolveOutcome
    from .files.pages import Files
    from .notifications import Notifications
    from .places.move import MoveManager

logger = logging.getLogger(__name__)

# Steps that change nothing. Everything else that is not a named change of a file may change any file.
_ONLY_LOOKS = {
    "ask_for_key", "ask_user", "browser_console", "browser_look", "browser_network", "browser_screenshot",
    "describe_tool", "find_files", "git_diff", "git_status", "list_dir", "read_document", "read_file",
    "search_files", "simulator_look", "simulator_screenshot", "update_focus", "update_plan", "use_skill",
    "web_fetch", "web_search",
}  # fmt: skip
_CHANGES = {"edit_file", "write_file", "write_document"}
_WEB_TOOLS = frozenset({"web_fetch", "web_search"})
_TAINTS_SESSION = _WEB_TOOLS | {"call_tool", "read_document"}
# Writing a file and telling about it are not the same moment.
_BEFORE, _AFTER = 0.05, 0.25
_TELL_AFTER = 0.05
# A folder is looked at again after a second at the earliest, and after several times what it took.
_PAUSE, _PAUSE_WHILE_WORKING, _PAUSE_TIMES = 1.0, 5.0, 4.0
# After this many seconds, how the work stands counts as old for the one who has it in front of them.
_OLD_IN_FRONT = 15.0
# So many seconds pass until each watched folder counts as changed once, whatever macOS says.
_ROUND = 300.0
# A message waits no longer than this for a look at the folder.
_MOST_WAIT = 5.0
# When a look had no time to look for every line in main, so many more follow by themselves, each with this time.
_LONG_LOOKS, _LONG_LOOK = 2, 120.0
# So many folders at once, however many projects there are.
_SIDE_BY_SIDE = 3
_MOST_PATHS = 200
MAX_AUTO_SWITCHES = 2
_LOCAL_MODELS_FRESH = 30.0
_LOCAL_MODELS_TIMEOUT = 2.0
_LOCAL_MODELS_RETRY_DELAY = 5.0
_LOCAL_MODELS_MAX_FAILURES = 3


@dataclass
class _SendStatus:
    asked: Asked | None = None
    started: bool = False
    failed: bool = False
    message_id: str | None = None
    owner: asyncio.Task[Any] | None = None


@dataclass
class Live:
    """What is only true while the helper runs."""

    undoable: str | None = None
    folder: str = ""
    title: str = ""
    unnamed: bool = False
    detail: str | None = None
    # Steps that run, with the time they began.
    steps: dict[str, tuple[ToolCallItem, float]] = field(default_factory=dict)
    # Open questions with their line, the oldest first.
    asking: dict[str, tuple[WorkAsks, str, bool]] = field(default_factory=dict)
    # Preview approval flags keyed by approval ID: (may_allow_site, allow_once, origin).
    asking_preview: dict[str, tuple[bool, bool, str | None]] = field(default_factory=dict)
    # Bundle key (raw command HMAC digest, sandbox_policy) for open approvals, keyed by approval ID.
    asking_commands: dict[str, tuple[str, str]] = field(default_factory=dict)
    project: str | None = None
    project_ports: list[int] = field(default_factory=list)
    sandbox_policy: str | None = None
    # Files it changed since the last message that began a run, and those that it changed for the first
    # time since the last look at the folder.
    run: set[str] = field(default_factory=set)
    turn_start: tuple[str, float] | None = None
    unseen: set[str] = field(default_factory=set)
    # How the folder was before the step that is under way.
    tip: str | None = None
    gone: set[str] = field(default_factory=set)
    commands: set[asyncio.Task[None]] = field(default_factory=set)
    taint_tasks: set[asyncio.Task[None]] = field(default_factory=set)
    record_taint_tasks: set[asyncio.Task[None]] = field(default_factory=set)
    taint_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Nobody knows yet how the last run left the folder.
    is_looking: bool = False
    # Something changed there since the last look. It is looked at again when somebody wants to see it.
    is_stale: bool = False
    looked_at: float = float("-inf")
    look_took: float = 0.0
    # So many looks in a row had no time to look for every line.
    too_short: int = 0
    later: asyncio.Task[None] | None = None
    # A look that waits for its turn. It will see all that happens until then, so one is enough.
    next_look: asyncio.Task[None] | None = None
    # It goes on by itself after a limit. If that is still used up, it waits once more.
    waits_again: bool = False
    # Agents tried during the current user turn, auto switches used (max 2), and per-agent limit resets.
    attempted_agents: list[str] = field(default_factory=list)
    auto_switches: int = 0
    run_number: int = 0
    user_turn: bool = False
    agent_blocked_until: dict[str, float] = field(default_factory=dict)
    handover: WorkHandover | None = None
    # The checks that run, whether a person stopped the last ones, and whether they run after the next run in any case.
    checking: Checking | None = None
    repo_checks: dict[str, Checking] = field(default_factory=dict)
    blocked_checks: dict[str, tuple[str | None, dict[str, CheckResult]]] = field(default_factory=dict)
    not_started: dict[str, CheckResult] = field(default_factory=dict)
    held_rules: set[str] = field(default_factory=set)
    checks_were_stopped: bool = False
    checks_follow: bool = False
    # Eligible to start an automatic check fix round after this check run finishes.
    auto_fix_eligible: bool = False
    # True while `_settle` awaits `_look_now` and `checker.go_on` (before auto-fix starts or clears).
    settling_checks: bool = False
    prompt: str = ""
    # The `Asked` metadata and outcome marker for an in-flight `handle_user_message` call.
    pending_asked: Asked | None = None
    pending_send: _SendStatus | None = None
    # A run is under way, and how the folder was before it is noted.
    has_begun: bool = False
    # When a person changed a file by hand the last time. Such changes are noted one after the other.
    typed_at: float = float("-inf")
    noting: asyncio.Lock = field(default_factory=asyncio.Lock)
    landing: WorkLanding | None = None
    saving: asyncio.Lock = field(default_factory=asyncio.Lock)
    told: Work | None = None
    is_telling: bool = False
    finished: int = 0
    last_work_state: str | None = None
    last_work_event: str | None = None
    # Active run duration tracking (excluding approval/question waits) for `run_spans`.
    run_started_at: str | None = None
    run_started_mono: float | None = None
    run_agent_id: str | None = None
    run_directed: bool = False
    # Another agent has asked for this run and goes on with its answer, so nobody else has to hear of its end.
    run_helps: bool = False
    run_project: str | None = None
    run_waited_seconds: float = 0.0
    run_wait_started_mono: float | None = None
    run_wait_ids: set[str] = field(default_factory=set)


class WorkKeeper:
    def __init__(self, agent: AgentRunner, engine: Engine, projects: Projects) -> None:
        self._agent = agent
        self._db = agent.db
        self.feed = WorkEvents(agent.db)
        self._engine = engine
        self._chosen = projects
        self._records: dict[str, WorkRecord] = {}
        self._lives: dict[str, Live] = {}
        # Files that a session named itself, so that nobody else's command gets them.
        self._claims: dict[tuple[str, str], tuple[str, float]] = {}
        self._projects: dict[str, asyncio.Lock] = {}
        self._looks = asyncio.Semaphore(_SIDE_BY_SIDE)
        self._work: set[asyncio.Task[Any]] = set()
        self._watched: list[str] = []
        self._comparing: set[str] = set()
        self._paused: set[str] = set()
        self._rule_sessions: set[str] = set()
        self._later_sessions: set[str] = set()
        self._watch_later: asyncio.Task[None] | None = None
        # Per-process key for raw command matching so scrubbed secrets never collide in memory.
        self._hmac_key = secrets.token_bytes(32)
        self._approval_digests: dict[str, tuple[str, str]] = {}
        # Server-supplied preview approval hints keyed by approval ID: (summary, may_allow_site, allow_once, origin, already_tainted).
        self._preview_hints: dict[str, tuple[str, bool, bool, str | None, bool]] = {}
        # Un-scrubbed document risk flags computed during preview_write_document, keyed by approval ID.
        self._doc_at_stake: dict[str, bool] = {}
        self.sign_ins = SignInStore(self._db)
        self.browser_commands = browser_commands
        self.terminals: TerminalManager | None = None
        self._settle_locks: dict[str, asyncio.Lock] = {}
        self._setup_tasks: dict[str, set[asyncio.Task[None]]] = {}
        self._setup_stops: weakref.WeakValueDictionary[str, asyncio.Event] = weakref.WeakValueDictionary()
        from .work_agreed import WorkAgreed

        self.agreed = WorkAgreed(agent, projects, self)
        self.checker = WorkChecker(agent, engine, projects, self, agreed=self.agreed)
        self.checkpoints = WorkCheckpoints(agent, engine, self)
        self.clashes = WorkClashes(agent, engine, self)
        self.origins = WorkWhy(self._db, nets=agent.nets)
        self._steps: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self.cleaner = WorkCleaner(agent, projects, self, lock_for=self.step_lock)
        self._hook_folders: dict[str, tuple[str, str]] = {}
        self.lander = WorkLander(agent, projects, self)
        self.multi = WorkMultiLander(self)
        self.projects = WorkProjects(agent, engine, projects, self)
        self.requests = WorkRequests(agent, self)
        self.external_mcp = ExternalMcpServer(agent, engine, self)
        # Files that a person changes by hand. They come by themselves when they are there.
        self.files: Files | None = None
        self.notifications: Notifications | None = None
        self.night: Any | None = None
        self._week_store: WeekStore | None = None
        self.on_branch_merged: Callable[..., Any] | None = None
        self.moves: MoveManager | None = None
        self.worker_settings_provider: Callable[[], dict[str, Any]] | None = None
        self.is_racing: Callable[[str], bool] = lambda _: False
        self.on_user_turn: Callable[[str], Coroutine[Any, Any, None]] | None = None
        self.on_auto_handover: Callable[[str], Coroutine[Any, Any, None]] | None = None
        self._local_models: list[ModelInfo] = []
        self._local_models_at: float = float("-inf")
        self._local_models_retry_after: float = float("-inf")
        self._local_models_failures: int = 0
        self._local_models_lock = asyncio.Lock()
        engine.on_change = self._changed
        self._rounds: asyncio.Task[Any] | None = None
        agent.keeper = self
        agent.broadcaster.on_event = self.hear
        base_register = getattr(agent.approvals.register, "__hg_base__", agent.approvals.register)

        def register(approval: ApprovalRequest, *, run_id: str, folder: str = "") -> asyncio.Future[str]:
            fut = base_register(approval, run_id=run_id, folder=folder)
            if agent.keeper is not None:
                agent.keeper._record_raw_approval(approval)
            return fut

        register.__hg_base__ = base_register  # type: ignore[attr-defined]
        agent.approvals.register = register  # type: ignore[method-assign]

        # Enforce read-only web, preview allow_site, and tainted approve_always rules on direct approval endpoints too.
        from .agent import ResolveOutcome

        base_resolve = getattr(agent.resolve_approval, "__hg_base__", agent.resolve_approval)

        async def resolve_approval(
            approval_id: str,
            decision: str,
            *,
            expected_session_id: str | None = None,
            hook_sha256: str | None = None,
        ) -> ResolveOutcome:
            if agent.keeper is not None:
                if problem := await agent.keeper.approval_block_reason(
                    approval_id, decision, expected_session_id=expected_session_id
                ):
                    return ResolveOutcome("invalid", problem)
                if decision == "allow_site":
                    return await agent.keeper._resolve_allow_site(
                        base_resolve,
                        approval_id,
                        expected_session_id=expected_session_id,
                    )
            outcome = await base_resolve(
                approval_id, decision, expected_session_id=expected_session_id,
                **({"hook_sha256": hook_sha256} if hook_sha256 is not None else {}),
            )
            if outcome.ok and agent.keeper is not None:
                agent.keeper._end_ask_wait_globally(f"approval:{approval_id}", expected_session_id)
            return outcome

        resolve_approval.__hg_base__ = base_resolve  # type: ignore[attr-defined]
        agent.resolve_approval = resolve_approval  # type: ignore[method-assign]

        base_resolve_question = getattr(
            agent.resolve_question, "__hg_base__", agent.resolve_question
        )

        async def resolve_question(
            question_id: str,
            answer: str,
            *,
            expected_session_id: str | None = None,
        ) -> ResolveOutcome:
            outcome = await base_resolve_question(
                question_id, answer, expected_session_id=expected_session_id
            )
            if outcome.ok and agent.keeper is not None:
                agent.keeper._end_ask_wait_globally(f"question:{question_id}", expected_session_id)
            return outcome

        resolve_question.__hg_base__ = base_resolve_question  # type: ignore[attr-defined]
        agent.resolve_question = resolve_question  # type: ignore[method-assign]

    # What the apps get

    def _scrub_text(self, session_id: str, text: str) -> str:
        clean = without_secrets(str(self._agent.nets.out_of(session_id, text)))
        return text if clean == text else clean

    def work_for(self, session: SessionSummary) -> Work:
        """From what is known already, so it is quick for any number of sessions."""
        if session.id in self._db.disk_paused:
            return Work(state="needs_you", why="stopped", line=words.DISK_PAUSED,
                        next=WorkStep(do="go_on", title=words.GO_ON))
        record = self._records.get(session.id)
        live = self.live(session.id)
        live.title = session.title
        live.unnamed = session.is_unnamed()
        project_path = self.project_of(session)
        live.project = project_path
        live.sandbox_policy = session.sandbox_policy
        if live.asking_commands and any(
            policy != session.sandbox_policy for _, policy in live.asking_commands.values()
        ):
            live.asking_commands = {
                aid: (digest, session.sandbox_policy)
                for aid, (digest, _) in live.asking_commands.items()
            }
        asks, line, may_always = next(
            (entry for entry in live.asking.values() if self._is_open(entry[0])), (None, "", False)
        )
        may_allow_site, allow_once, _ = (
            live.asking_preview.get(asks.id, (False, False, None))
            if asks is not None and asks.kind == "approval"
            else (False, False, None)
        )
        same_count = (
            len(self._same_command_sessions(session.id, project_path, key))
            if asks is not None and asks.kind == "approval" and (key := live.asking_commands.get(asks.id))
            else 0
        )
        project = self._chosen.of(record.project if record is not None and record.project else "")
        now = Now(
            has_engine=self._engine.is_there, is_looking=live.is_looking, unseen=len(live.unseen), detail=live.detail,
            step=next((step for step, _ in reversed(live.steps.values())), None),
            asks=asks, asks_line=i18n.label(line) if asks and asks.kind != "question" else line, is_hook=bool(asks and asks.id in self._hook_folders),
            may_always=may_always and session.agent_mode not in ("ask", "plan") and not (record is not None and record.tainted_by) and not self.is_rule_session(session.id),
            may_allow_site=may_allow_site and session.agent_mode not in ("ask", "plan") and not (record is not None and record.tainted_by) and not self.is_rule_session(session.id),
            allow_once=allow_once,
            same_count=same_count,
            checks=project.checks, checking=live.checking, checks_were_stopped=live.checks_were_stopped,
            rounds=project.rounds,
            landing=live.landing, lands_by_request=project.lands_by == "pull_request",
            others=(
                [other for other in self.clashes.others_of(record) if other.id not in self._paused]
                if record is not None
                else []
            ),
            helpers=self._helpers(session) if record is not None and record.limit is not None else [],
            has_other_agent=record is not None and record.limit is not None and record.limit.agent != session.agent_id,
        )  # fmt: skip
        multi = record and len(record.repos) >= 2
        latest = self.multi.latest.get(session.id) if multi else None
        if multi:
            from .multi_state import RepoNow

            now.multi_landing = latest.summary() if latest else None
            now.repo_now = {
                r.id: RepoNow(checks=self._chosen.of(r.path).checks, is_looking=live.is_looking,
                              checking=live.repo_checks.get(r.id), checks_were_stopped=live.checks_were_stopped)
                for r in record.repos
            }
        work = work_of(session, record, now, scrub=lambda text: self._scrub_text(session.id, text))
        if live.held_rules and work.state != "needs_you":
            work = Work(
                state="needs_you", why="rule_step", line=words.RULE_REVIEW_STEP,
                order=order_of("needs_you", "approval", session.updated_at),
            )
        if record and not multi and (last := record.single_landing) and live.undoable == last.id:
            if work.main and work.main.state == "in_main" and not live.landing:
                work.landing_id = last.id
                work.undo_tips = {last.branch: last.merge}
        if multi:
            work.landing_id = record.landing_id
            by_id = {r.id: r for r in record.repos}
            for row in work.repos or []:
                if facts := by_id[row.id].facts:
                    row.tip, row.tree, row.target_tip = facts.tip, facts.tree, facts.target_tip
                if latest:
                    row.landing_state = latest.states.get(row.id)
        if (
            work.why == "limit"
            and work.next is not None
            and work.next.do == "switch"
            and len(work.also) < 2
            and all(step.do != "clean_switch" for step in work.also)
        ):
            work = work.model_copy(
                update={"also": [*work.also, OtherStep(do="clean_switch", title=words.CLEAN_HANDOVER)]}
            )
        if live.handover is not None and work.handover is None:
            work = work.model_copy(update={"handover": live.handover})
        return work

    def move_for(self, session_id: str) -> SessionMove | None:
        return self.moves.summary_for(session_id) if self.moves is not None else None

    def move_lock_reason(self, session_id: str) -> str | None:
        return self.moves.lock_reason(session_id) if self.moves is not None else None

    def is_move_locked(self, session_id: str) -> bool:
        return self.move_lock_reason(session_id) is not None

    def with_work(self, session: SessionSummary) -> SessionSummary:
        """For someone who looks at it now."""
        live = self.live(session.id)
        # File events can be missed while the Mac sleeps or when a volume has no watcher.
        if (session.id not in self._paused and self._engine.is_there
                and self._agent.broadcaster.has_listeners(session.id)
                and time.monotonic() - live.looked_at > max(5, live.look_took * 10)
                and (known := self._records.get(session.id)) and _has_work(known)):
            live.looked_at = time.monotonic()
            live.is_stale = True
            # A clash can change solely through edits in another open folder.
            if known.project:
                for sid, other in self.records_in(known.project).items():
                    if sid != session.id and _has_open_files(other) and self._agent.broadcaster.has_listeners(sid):
                        seen = self.live(sid)
                        if time.monotonic() - seen.looked_at > max(5, seen.look_took * 10):
                            seen.looked_at = live.looked_at
                            self._is_stale(sid)
        if session.id not in self._paused and live.is_stale:
            self._look_later(session.id)
        work = self.work_for(session)
        if session.later_until is not None:
            self._later_sessions.add(session.id)
            live = self.live(session.id)
            if live.last_work_state is None:
                live.last_work_state = work.state
                live.last_work_event = work.event_id
        else:
            self._later_sessions.discard(session.id)
        record = self._records.get(session.id)
        branch = record.facts.branch if record is not None and record.facts is not None else None
        run = session.last_run
        if run and run.detail and run.detail_copy:
            run = run.model_copy(update={"detail": i18n.render(run.detail_copy, run.detail)})
        return session.model_copy(
            update={
                "last_run": run,
                "work": work,
                "title": session.display_title(),
                # `work_for` just found it. Windows opens a folder to tell its true path, and a list has many sessions.
                "project_path": live.project or self.project_of(session),
                "branch": branch,
                "move": self.move_for(session.id),
            }
        )

    def is_own(self, session: SessionSummary, path: str) -> bool | None:
        """Whether the session itself changed a file. `None` when nobody took notes."""
        if session.is_in_copy:
            return True
        record = self._records.get(session.id)
        if record is None or record.root is None:
            return None
        return _below(record.root, session.workspace_path, path) in record.touched

    def own_files(self, session_id: str) -> list[str]:
        """The files it changed itself, as seen from the root of the repository."""
        record = self._records.get(session_id)
        return list(record.touched) if record is not None else []

    def record_of(self, session_id: str) -> WorkRecord | None:
        return self._records.get(session_id)

    def facts_of(self, session_id: str) -> Facts | None:
        record = self._records.get(session_id)
        return record.facts if record is not None else None

    @property
    def records(self) -> dict[str, WorkRecord]:
        return {id: record for id, record in self._records.items() if id not in self._paused}

    def is_paused(self, session_id: str) -> bool:
        return session_id in self._paused

    def records_in(self, project: str) -> dict[str, WorkRecord]:
        return {
            id: record
            for id, record in self._records.items()
            if id not in self._paused and record.project == project
        }

    def is_landing_to_end(self, session_id: str) -> bool:
        if session_id in self.multi.tasks:
            return self.multi.latest[session_id].phase not in ("preparing", "prepared")
        entry = self.lander._entry(session_id)
        if entry is not None:
            return entry.landing.step in GOES_TO_ITS_END
        landing = self.live(session_id).landing
        return landing is not None and landing.step in GOES_TO_ITS_END

    def note_later(self, session: SessionSummary, work: Work | None = None) -> None:
        """Tracks snoozed sessions and the state already present when snoozed."""
        live = self.live(session.id)
        if session.later_until is None:
            self._later_sessions.discard(session.id)
            return
        self._later_sessions.add(session.id)
        current = work if work is not None else self.work_for(self._agent.with_status(session))
        live.last_work_state = current.state
        live.last_work_event = current.event_id

    def later_snapshot(self, session_id: str) -> tuple[str | None, str | None, bool]:
        live = self.live(session_id)
        return (live.last_work_state, live.last_work_event, session_id in self._later_sessions)

    def track_later(self, session_id: str) -> None:
        self._later_sessions.add(session_id)

    def restore_later(
        self, session_id: str, state: str | None, event: str | None, tracked: bool
    ) -> None:
        live = self.live(session_id)
        live.last_work_state = state
        live.last_work_event = event
        if tracked:
            self._later_sessions.add(session_id)
        else:
            self._later_sessions.discard(session_id)

    async def wake_later(
        self, session_id: str, *, expected_until: str
    ) -> SessionSummary | None:
        """Clears an expired `later_until` timestamp and notifies open listeners."""
        cleared = await self._db.clear_later(session_id, expected_until=expected_until)
        if cleared is None:
            return None
        self._later_sessions.discard(session_id)
        if self._agent.broadcaster.has_listeners(session_id):
            with i18n.locale("en"):
                await self._broadcast_work(cleared, self.work_for(self._agent.with_status(cleared)))
        return cleared

    def _command_digest(self, command: str) -> str:
        return hmac.new(self._hmac_key, command.encode("utf-8"), hashlib.sha256).hexdigest()

    def _record_raw_approval(self, approval: ApprovalRequest) -> None:
        if approval.serious or not can_bundle_approval(approval.tool_name, approval.command, approval.sandboxed):
            self._approval_digests.pop(approval.id, None)
            return
        assert approval.command is not None
        self._approval_digests[approval.id] = (
            approval.session_id,
            self._command_digest(approval.command),
        )

    def bundle_digest(
        self, approval_id: str, session_id: str, shown_command: str | None
    ) -> str | None:
        """Returns the raw command HMAC digest only if the waiter is live and unscrubbed."""
        entry = self._approval_digests.get(approval_id)
        if entry is None:
            return None
        owner, raw_digest = entry
        if owner != session_id:
            return None
        if not self._agent.approvals.has_live_waiter(approval_id, session_id=session_id)[0]:
            self._approval_digests.pop(approval_id, None)
            return None
        if not shown_command or not hmac.compare_digest(
            raw_digest, self._command_digest(shown_command)
        ):
            return None
        return raw_digest

    def clear_approval(self, session_id: str, approval_id: str) -> None:
        """Drops a resolved approval and refreshes matching siblings in the same project."""
        self._end_ask_wait(session_id, f"approval:{approval_id}")
        live = self.live(session_id)
        live.asking.pop(approval_id, None)
        live.asking_preview.pop(approval_id, None)
        self._preview_hints.pop(approval_id, None)
        self._approval_digests.pop(approval_id, None)
        if key := live.asking_commands.pop(approval_id, None):
            self._tell_same_command(session_id, self._project_of_id(session_id), key)
        self.tell(session_id)

    def note_preview_approval(
        self,
        approval_id: str,
        *,
        summary: str,
        may_allow_site: bool,
        allow_once: bool,
        origin: str | None,
        already_tainted: bool = False,
    ) -> None:
        """Record server-computed preview approval flags before broadcasting `approval_required`."""
        self._preview_hints[approval_id] = (
            summary,
            bool(may_allow_site),
            bool(allow_once),
            normalize_origin(origin) if origin else None,
            bool(already_tainted),
        )

    def allowed_origins(self, session_id: str) -> list[str]:
        """Exact external origins allowed for this session."""
        record = self._records.get(session_id)
        return list(record.allowed_origins) if record is not None else []

    async def allow_origin(self, session_id: str, raw_origin: str) -> list[str]:
        """Persist one validated exact origin on this session unless tainted, paused, or a rule run."""
        origin = normalize_origin(raw_origin)
        if origin is None:
            raise ValueError(f"Invalid origin: {raw_origin!r}")
        if (
            session_id in self._paused
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return self.allowed_origins(session_id)
        record = self._records.get(session_id)
        if record is None:
            session = await self._db.get_session(session_id)
            if (
                session is None
                or session_id in self._paused
                or self.is_tainted(session_id)
                or self.is_rule_session(session_id)
            ):
                return []
            await self.created(session)
            record = self._records.get(session_id)
            if record is None:
                return []
        updated = add_allowed_origin(record.allowed_origins, origin)
        if updated != record.allowed_origins:
            record.allowed_origins = updated
            await self.save(session_id)
            self.tell(session_id)
        return list(record.allowed_origins)

    async def project_ports(self, session: SessionSummary) -> list[int]:
        """Running loopback ports owned by `session` or its unowned project."""
        from .preview.proxy import project_ports as scan_project_ports

        project = self.project_of(session)
        ports = await scan_project_ports(self.projects, project, session_id=session.id)
        self.live(session.id).project_ports = list(ports)
        return ports

    async def _is_sign_in_active(self, session: SessionSummary) -> bool:
        try:
            return await self.sign_ins.has_active(self.project_of(session))
        except Exception:
            # Fail closed so unreadable persisted sign-in state still gates look/screenshot.
            return True

    def _approval_origin(self, record: dict[str, Any]) -> str | None:
        approval_id = str(record.get("id") or "")
        hint = self._preview_hints.get(approval_id)
        if hint is not None and hint[3] is not None:
            return hint[3]
        args = given(str(record.get("arguments_json") or "{}"))
        raw = args.get("origin") or args.get("url")
        return origin_of_url(raw) if isinstance(raw, str) and raw.strip() else None

    def _approval_is_risky(self, record: dict[str, Any]) -> bool:
        tool_name = str(record.get("tool_name") or "")
        args = given(str(record.get("arguments_json") or "{}"))
        if isinstance(args.get("risky_action"), str) and args["risky_action"].strip():
            return True
        target_info = args.get("target_info") if isinstance(args.get("target_info"), dict) else None
        return detect_risky_action(tool_name, args, target_info=target_info) is not None

    async def is_preview_approval_blocked_in_readonly(
        self, session: SessionSummary, record: dict[str, Any]
    ) -> bool:
        """True when Ask or Plan blocks approving this preview tool call."""
        tool_name = str(record.get("tool_name") or "")
        if tool_name in PREVIEW_INPUT_TOOL_NAMES:
            return True
        if tool_name == "browser_look":
            origin = self._approval_origin(record)
            if origin is None:
                return True
            ports = await self.project_ports(session)
            return not is_project_origin(origin, ports)
        return False

    async def allow_site_origin(self, approval_id: str, session_id: str) -> str | None:
        """Validated exact origin eligible for `allow_site`, or None if disallowed."""
        record = await self._db.get_approval(approval_id)
        if record is None or str(record["session_id"]) != session_id:
            return None
        tool_name = str(record["tool_name"])
        if (
            tool_name not in BROWSER_TOOL_NAMES
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return None
        session = await self._db.get_session(session_id)
        if session is None or session.agent_mode in ("ask", "plan"):
            return None
        hint = self._preview_hints.get(approval_id)
        if hint is not None and not hint[1]:
            return None
        if self._approval_is_risky(record):
            return None
        if tool_name in SIGN_IN_GATED_TOOL_NAMES and await self._is_sign_in_active(session):
            return None
        origin = self._approval_origin(record)
        if origin is None:
            return None
        if is_project_origin(origin, await self.project_ports(session)):
            return None
        return normalize_origin(origin)

    async def can_allow_site(self, session_id: str, approval_id: str) -> bool:
        return (await self.allow_site_origin(approval_id, session_id)) is not None

    async def _resolve_allow_site(
        self,
        base_resolve: Any,
        approval_id: str,
        *,
        expected_session_id: str | None = None,
    ) -> ResolveOutcome:
        from .agent import ResolveOutcome

        record = await self._db.get_approval(approval_id)
        if record is None:
            return ResolveOutcome("not_found", f"Approval not found: {approval_id}.")
        session_id = str(record["session_id"])
        if expected_session_id is not None and session_id != expected_session_id:
            return ResolveOutcome("conflict", "Approval doesn’t belong to this session.")
        origin = await self.allow_site_origin(approval_id, session_id)
        if (
            origin is None
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return ResolveOutcome("invalid", words.NOT_OFFERED)
        # Resolve through base_resolve as single-action approve until agent.py accepts allow_site directly.
        outcome: ResolveOutcome = await base_resolve(
            approval_id, "approve", expected_session_id=expected_session_id
        )
        if outcome.ok:
            tool_name = str(record["tool_name"])
            is_rule = await self.is_rule_session_async(session_id)
            session = await self._db.get_session(session_id)
            sign_in_active = (
                await self._is_sign_in_active(session)
                if session is not None and tool_name in SIGN_IN_GATED_TOOL_NAMES
                else False
            )
            if session is not None and tool_name in SIGN_IN_GATED_TOOL_NAMES:
                # Re-read mode after the async sign-in lookup so a switch to Ask or Plan cannot persist.
                session = await self._db.get_session(session_id)
            if (
                session is not None
                and session.agent_mode not in ("ask", "plan")
                and not self.is_tainted(session_id)
                and not is_rule
                and not sign_in_active
            ):
                await self.allow_origin(session_id, origin)
        return outcome

    def _project_of_id(self, session_id: str) -> str | None:
        record = self._records.get(session_id)
        if record is not None and record.project:
            return record.project
        live = self._lives.get(session_id)
        if live is None:
            return None
        if live.project:
            return live.project
        return os.path.realpath(live.folder) if live.folder else None

    def _same_command_sessions(
        self,
        session_id: str,
        project: str | None,
        key: tuple[str, str] | None,
        *,
        include_tainted_source: bool = False,
    ) -> list[str]:
        if not project or key is None or (not include_tainted_source and (self.is_tainted(session_id) or self.is_rule_session(session_id))):
            return []
        digest, sandbox_policy = key
        found: list[str] = []
        for other_id, other_live in self._lives.items():
            if other_id == session_id or other_id in self._paused or self.is_tainted(other_id) or self.is_rule_session(other_id):
                continue
            if self._project_of_id(other_id) != project:
                continue
            if any(
                asks.kind == "approval"
                and (other_key := other_live.asking_commands.get(asks.id)) is not None
                and other_key[1] == sandbox_policy
                and hmac.compare_digest(other_key[0], digest)
                and self._is_open(asks)
                for asks, _, _ in other_live.asking.values()
            ):
                found.append(other_id)
        return found

    def _tell_same_command(
        self, session_id: str, project: str | None, key: tuple[str, str] | None
    ) -> None:
        # Refresh clean siblings even when session_id just became tainted.
        for other_id in self._same_command_sessions(
            session_id, project, key, include_tainted_source=True
        ):
            self.tell(other_id)

    def chosen_checks(self, project: str) -> list[ChosenCheck]:
        """Checks explicitly chosen by a person for `project`."""
        return list(self._chosen.of(project).checks)

    async def external_bring_in_problem(self, session: SessionSummary) -> str | None:
        """Why an external `bring_in` request may not land this session now, or `None`."""
        if reason := self.move_lock_reason(session.id):
            return reason
        if self.is_paused(session.id):
            return words.NOT_OFFERED
        record = self._records.get(session.id)
        if record is None:
            return words.NOT_OFFERED
        if self._agent.is_running(session.id):
            return words.STOP_BEFORE_MERGE
        live = self.live(session.id)
        if live.checking is not None:
            return words.CHECKS_ARE_RUNNING
        if live.landing is not None or self.lander._entry(session.id) is not None:
            return words.NOT_OFFERED
        project = record.project or self.project_of(session)
        if self.checkpoints.is_restoring(project):
            return words.RESTORE_IN_PROGRESS
        facts = record.facts
        if facts is not None and facts.is_on_target:
            return words.ALREADY_ON_TARGET
        folder = record.root or record.folder or session.workspace_path
        branch = await current_branch(folder)
        target = (
            (facts.target if facts is not None and facts.target else None)
            or record.target
            or await _main_branch(project)
        )
        if branch and target and branch == target:
            return words.ALREADY_ON_TARGET
        if not record.is_copy and (not branch or not target):
            return words.ALREADY_ON_TARGET
        if facts is not None and (facts.is_in_main or not facts.files):
            return words.NOT_OFFERED
        return None

    def project_of(self, session: SessionSummary) -> str:
        """The main folder of its repository, or its own folder where there is no Git."""
        record = self._records.get(session.id) or self._records.get(session.helper_of or "")
        return (record.project if record else None) or os.path.realpath(session.copy_of or session.workspace_path)

    # What a person says about it

    async def seen(self, session_id: str) -> None:
        record = self._records.get(session_id)
        if record is not None and not record.seen:
            record.seen = True
            await self.save(session_id)
            self.tell(session_id)
        if self.notifications is not None:
            await self.notifications.on_session_seen(session_id)

    async def saw_tests(self, sid: str, ids: list[str]) -> None:
        record = self.record_of(sid)
        if record and ids and ids != record.seen_tests and ids == [f.id for f in active_guard_findings(record)]:
            record.seen_tests = ids
            await self.save(sid)
            self.tell(sid)

    async def look(
        self, session_id: str, *, run_guard: bool = False, update_read_first: bool = True
    ) -> Facts | None:
        """Right now, for someone who has just done something with the folder, or is about to. `None`
        when nobody can say how it is."""
        record = self._records.get(session_id)
        if record is None or not self._engine.is_there:
            return None
        if not _has_work(record):
            if update_read_first and session_id not in self._paused and record.read_first is not None:
                record.read_first = None
                await self.save(session_id)
            return None
        return await self._look_now(session_id, run_guard=run_guard, update_read_first=update_read_first)

    def look_soon(self, session_id: str) -> None:
        self._look_later(session_id)

    def is_in_front(self, session_id: str) -> None:
        """Somebody has it before their eyes, again and again. A busy macOS tells minutes late what other
        programs changed, so an old picture is made anew. That takes a hundredth of the time at the most."""
        if session_id not in self._records:
            return
        live = self.live(session_id)
        if time.monotonic() - live.looked_at >= max(_OLD_IN_FRONT, live.look_took * 100):
            self._look_later(session_id)

    async def refresh_project(self, root: str) -> None:
        """Reassigns sessions owned by `root` after Git starts there, rebases open paths, and refreshes watches."""
        canonical = os.path.realpath(root)
        prefix = canonical.rstrip(os.sep) + os.sep
        changed = False
        for id, record in list(self._records.items()):
            folder = os.path.realpath(record.folder) if record.folder else ""
            project = os.path.realpath(record.project) if record.project else ""
            if not (folder == canonical or folder.startswith(prefix) or project == canonical or project.startswith(prefix)):
                continue
            probe = project if (record.is_copy or not (folder and os.path.isdir(folder))) else folder
            if not probe or not os.path.isdir(probe):
                continue
            if await project_of(probe) != canonical:
                continue
            if self._records.get(id) is not record:
                continue
            record_changed = False
            if record.project != canonical:
                record.project = canonical
                record_changed = True
            if not record.is_copy and record.root:
                old_root = os.path.realpath(record.root)
                if old_root == canonical or old_root.startswith(prefix):
                    if old_root != canonical:
                        rebased = [
                            unicodedata.normalize(
                                "NFC",
                                os.path.relpath(os.path.join(old_root, item), canonical).replace(os.sep, "/"),
                            )
                            for item in record.touched
                        ]
                        record.root = canonical
                        record.touched = list(dict.fromkeys(rebased))
                        record.read_first = None
                        record_changed = True
                    elif record.root != canonical:
                        record.root = canonical
                        record_changed = True
            if record_changed:
                await self.save(id)
                if self._records.get(id) is not record:
                    continue
                self.tell(id)
            self.live(id).is_stale = True
            self.look_soon(id)
            changed = True
        if changed:
            self._watch()

    def tainted_by(self, session_id: str) -> list[str]:
        """External sources recorded on this session."""
        record = self._records.get(session_id)
        return list(record.tainted_by) if record is not None else []

    def is_tainted(self, session_id: str) -> bool:
        """Whether this session has read untrusted external content since the last reset."""
        record = self._records.get(session_id)
        return record is not None and bool(record.tainted_by)

    def _invalidate_approvals_sync(self, session_id: str) -> list[str]:
        rt = self._agent._rt(session_id)
        rt.policy_revision += 1
        # A provider's own review has already asked the person.
        fut_ids = self._agent.approvals.invalidate_for_session(session_id, keep=rt.native_questions)
        live = self.live(session_id)
        asking = live.asking
        asking_ids: list[str] = []
        keys_to_tell: set[tuple[str, str]] = set()
        for aid, (asks, _, _) in list(asking.items()):
            if asks.kind == "approval" and aid not in rt.native_questions:
                asking.pop(aid, None)
                live.asking_preview.pop(aid, None)
                self._preview_hints.pop(aid, None)
                self._approval_digests.pop(aid, None)
                if key := live.asking_commands.pop(aid, None):
                    keys_to_tell.add(key)
                asking_ids.append(aid)
        for aid in fut_ids:
            live.asking_preview.pop(aid, None)
            self._preview_hints.pop(aid, None)
            self._approval_digests.pop(aid, None)
            if key := live.asking_commands.pop(aid, None):
                keys_to_tell.add(key)
        if keys_to_tell:
            project = self._project_of_id(session_id)
            for key in keys_to_tell:
                self._tell_same_command(session_id, project, key)
        return sorted(set(fut_ids) | set(asking_ids))

    async def _wait_task_set(self, tasks: set[asyncio.Task[None]]) -> None:
        current = asyncio.current_task()
        while True:
            pending = [task for task in tasks if task is not current and not task.done()]
            if not pending:
                return
            await asyncio.gather(*pending, return_exceptions=True)

    async def _wait_taint_tasks(self, session_id: str) -> None:
        await self._wait_task_set(self.live(session_id).taint_tasks)

    async def _wait_record_taint_tasks(self, session_id: str) -> None:
        await self._wait_task_set(self.live(session_id).record_taint_tasks)

    async def _finish_taint(self, session_id: str, *, cancel_ids: list[str]) -> None:
        await self.save(session_id)
        # Cancel only the exact approvals invalidated at taint time so post-taint approvals stay live.
        for aid in cancel_ids:
            await self._db.cancel_approval(aid)
        for aid in cancel_ids:
            await self._agent.broadcaster.broadcast(
                session_id,
                {"type": "approval_cancelled", "approval_id": aid},
            )
        self.tell(session_id)

    def _taint_source_for_tool(self, session_id: str, tool: ToolCallItem) -> str | None:
        if tool.name in BROWSER_TOOL_NAMES:
            args = given(tool.arguments_json)
            raw_url = args.get("origin") or args.get("url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                return None
            source = external_taint_source(raw_url, self.live(session_id).project_ports)
            if source is None:
                return None
            return clean_taint_source(self._scrub_text(session_id, source)) or None
        if tool.name not in _TAINTS_SESSION:
            return None
        args = given(tool.arguments_json)
        if tool.name == "web_fetch":
            raw_source = _host_of_url(str(args.get("url") or ""))
        elif tool.name == "web_search":
            raw_source = "web search"
        elif tool.name == "read_document":
            raw_path = args.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                return None
            raw_source = document_taint_source(raw_path, self.live(session_id).folder)
        else:
            server = args.get("server")
            raw_source = server if isinstance(server, str) and server.strip() else "external tool"
        return clean_taint_source(self._scrub_text(session_id, raw_source)) or None

    def _note_browser_taint(self, session_id: str, tool: ToolCallItem) -> None:
        if session_id in self._paused:
            return
        args = given(tool.arguments_json)
        raw_url = args.get("origin") or args.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            return
        norm_origin = origin_of_url(raw_url)
        if norm_origin is None:
            return
        parsed = urlparse(norm_origin)
        if parsed.scheme == "http" and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost"):
            task = self.in_background(self._record_browser_taint(session_id, raw_url))
            live = self.live(session_id)
            live.record_taint_tasks.add(task)
            task.add_done_callback(live.record_taint_tasks.discard)
            return
        if source := external_taint_source(raw_url, ()):
            clean = clean_taint_source(self._scrub_text(session_id, source))
            if clean:
                self._record_taint(session_id, clean)

    async def _record_browser_taint(self, session_id: str, raw_url: str) -> None:
        if session_id in self._paused:
            return
        session = await self._db.get_session(session_id)
        if session is None or session_id in self._paused:
            return
        ports = await self.project_ports(session)
        if session_id in self._paused:
            return
        source = external_taint_source(raw_url, ports)
        if source is None:
            return
        await self.taint(session_id, source)

    def _record_taint(self, session_id: str, source: str) -> None:
        if session_id in self._paused:
            return
        record = self._records.get(session_id)
        live = self.live(session_id)
        if record is None:
            task = self.in_background(self.taint(session_id, source))
            live.record_taint_tasks.add(task)
            task.add_done_callback(live.record_taint_tasks.discard)
            return
        if source in record.tainted_by or len(record.tainted_by) >= MAX_TAINT_SOURCES:
            return
        was_tainted = bool(record.tainted_by)
        record.tainted_by.append(source)
        cancel_ids = self._invalidate_approvals_sync(session_id) if not was_tainted else []
        task = self.in_background(self._finish_taint(session_id, cancel_ids=cancel_ids))
        live.taint_tasks.add(task)
        task.add_done_callback(live.taint_tasks.discard)

    async def taint(self, session_id: str, source: str) -> bool:
        """Records an external source on the session and invalidates pending approvals on first taint."""
        if session_id in self._paused:
            return False
        clean = clean_taint_source(self._scrub_text(session_id, source))
        if not clean:
            return False
        live = self.live(session_id)
        async with live.taint_lock:
            if session_id in self._paused:
                return False
            record = self._records.get(session_id)
            if record is None:
                session = await self._db.get_session(session_id)
                if session is None or session_id in self._paused:
                    return False
                if self._records.get(session_id) is None:
                    await self.created(session)
                if session_id in self._paused:
                    return False
                record = self._records.get(session_id)
                if record is None:
                    return False
            if clean in record.tainted_by or len(record.tainted_by) >= MAX_TAINT_SOURCES:
                await self._wait_taint_tasks(session_id)
                return False
            was_tainted = bool(record.tainted_by)
            record.tainted_by.append(clean)
            cancel_ids: list[str] = []
            if not was_tainted:
                # Hold rt.lock while invalidating so wait_for_approval cannot register into a stale revision.
                async with self._agent._rt(session_id).lock:
                    if record.tainted_by:
                        cancel_ids = self._invalidate_approvals_sync(session_id)
            await self._wait_taint_tasks(session_id)
            await self._finish_taint(session_id, cancel_ids=cancel_ids)
            return True

    async def reset_care(self, session_id: str) -> None:
        """Clears outside-read taint and allowed origins for this session and broadcasts the updated work."""
        if session_id in self._paused:
            return
        live = self._lives.get(session_id)
        if live is None:
            record = self._records.get(session_id)
            if record is None or (not record.tainted_by and not record.allowed_origins):
                return
            live = self.live(session_id)
        # Drain queued record-creation taints before acquiring taint_lock so they cannot deadlock.
        await self._wait_record_taint_tasks(session_id)
        async with live.taint_lock:
            if session_id in self._paused:
                return
            await self._wait_taint_tasks(session_id)
            record = self._records.get(session_id)
            if record is None or (not record.tainted_by and not record.allowed_origins):
                return
            record.tainted_by = []
            record.allowed_origins = []
            await self.save(session_id)
            self.tell(session_id)

    def note_rule_run(self, session_id: str, run_id: str, state: str) -> None:
        held = self.live(session_id).held_rules
        before = bool(held)
        if state in ("waiting_approval", "uncertain"):
            held.add(run_id)
        else:
            held.discard(run_id)
        if bool(held) != before:
            self.is_news(session_id)
            self.tell(session_id)

    def mark_rule_session(self, session_id: str) -> None:
        """Records a session as owned by a rule so bypasses and bundling stay disabled."""
        self._rule_sessions.add(session_id)

    def is_rule_session(self, session_id: str) -> bool:
        return session_id in self._rule_sessions

    async def is_rule_session_async(self, session_id: str) -> bool:
        if session_id in self._rule_sessions:
            return True
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT 1 FROM rule_runs WHERE owner_kind = 'rule' AND session_id = ? LIMIT 1",
                (session_id,),
            ) as cur:
                found = await cur.fetchone() is not None
        if found:
            self._rule_sessions.add(session_id)
        return found

    async def approval_block_reason(
        self,
        approval_id: str,
        decision: str,
        *,
        expected_session_id: str | None = None,
    ) -> str | None:
        """Refuses disallowed web, preview, allow_site, tainted, read-only, and rule-run approvals."""
        if decision not in ("approve", "approve_session", "approve_always", "allow_site"):
            return None
        record = await self._db.get_approval(approval_id)
        if record is None:
            return None
        session_id = str(record["session_id"])
        if expected_session_id is not None and session_id != expected_session_id:
            return None
        session = await self._db.get_session(session_id)
        if session is None:
            return None
        if decision in ("approve_session", "approve_always", "allow_site") and await self.is_rule_session_async(session_id):
            return words.NOT_OFFERED
        if decision == "allow_site":
            if session.agent_mode in ("ask", "plan") and record["tool_name"] in PREVIEW_TOOL_NAMES:
                return (
                    words.EXTERNAL_PREVIEW_READ_ONLY
                    if record["tool_name"] == "browser_look"
                    else words.PREVIEW_READ_ONLY
                )
            if not await self.can_allow_site(session_id, approval_id):
                return words.NOT_OFFERED
            return None
        if session.agent_mode in ("ask", "plan"):
            if record["tool_name"] in _WEB_TOOLS:
                return words.WEB_READ_ONLY
            if record["tool_name"] in PREVIEW_TOOL_NAMES and await self.is_preview_approval_blocked_in_readonly(
                session, record
            ):
                return (
                    words.EXTERNAL_PREVIEW_READ_ONLY
                    if record["tool_name"] == "browser_look"
                    else words.PREVIEW_READ_ONLY
                )
        if decision == "approve_always" and (
            self.is_tainted(session_id)
            or session.agent_mode in ("ask", "plan")
            or record["tool_name"] in PREVIEW_TOOL_NAMES
        ):
            return words.NOT_OFFERED
        return None

    def step_lock(self, session_id: str) -> asyncio.Lock:
        return self._steps.setdefault(session_id, asyncio.Lock())

    async def wrote(self, session: SessionSummary, step: str, path: str, before: bytes, after: bytes) -> None:
        if before == after:
            return
        try:
            if not git_work.looks_secret(path) and self._scrub_text(session.id, path) == path:
                await remember_edit(self._db, session.id, path, before, after)
        except Exception as exc:
            logger.warning("Could not record an edit for rewind (%s)", type(exc).__name__)
        try:
            await self.origins.wrote(session.id, self.live(session.id).prompt, step, session.agent_id,
                                     path, before, after, folder=session.workspace_path, project=self.project_of(session))
        except Exception as exc:
            logger.warning("Could not record a line origin (%s)", type(exc).__name__)

    async def committed(self, session: SessionSummary, sha: str) -> None:
        from .work_landing import _checks_payload

        facts = self.facts_of(session.id)
        project = self.project_of(session)
        checks = _checks_payload(facts, self._chosen.of(project).checks) if facts else None
        await self.lander._record_origin_landed(session.id, sha, checks, project, session.workspace_path)

    async def git_options(self, sid: str, folder: str, names: tuple[str, ...]) -> dict[str, Any]:
        project = self._project_of_id(sid)
        if not project:
            raise GitProblem(words.NOT_OFFERED)
        once: dict[str, str] = {}
        while True:
            approved = {**self._chosen.of(project).approved_hooks, **once}
            try:
                await git_work.check_hooks(folder, names, approved_hooks=approved)
                return {"approved_hooks": approved} if approved else {}
            except git_work.HookApprovalNeeded as hook:
                if sid in self._paused:
                    raise GitProblem(words.NOT_OFFERED) from None
                await self._agent.nets.begin(sid, folder, project)
                aid = uuid.uuid4().hex
                approval = ApprovalRequest(
                    id=aid, session_id=sid, tool_call_id=aid, tool_name="git_hook", arguments_json="{}",
                    summary=self._scrub_text(sid, str(hook)), hook_name=hook.hook_name,
                    hook_summary=self._scrub_text(sid, hook.hook_summary), hook_sha256=hook.hook_sha256,
                    created_at=utc_now(),
                )
                waiter = await self._agent.wait_for_approval(approval, aid)
                self._hook_folders[aid] = folder, project
                try:
                    await self._db.create_approval(approval)
                    await self._agent.broadcaster.broadcast(
                        sid, {"type": "approval_required", "approval": approval.model_dump()}
                    )
                    if await waiter not in ("approve", "approve_hook") or self._project_of_id(sid) != project:
                        raise GitProblem(words.NOT_OFFERED)
                    once[hook.hook_name] = hook.hook_sha256
                finally:
                    self._hook_folders.pop(aid, None)
                    self._agent.approvals.cleanup(aid)
                    if await self._db.cancel_approval(aid):
                        await self._agent.broadcaster.broadcast(sid, {"type": "approval_cancelled", "approval_id": aid})
                    self.clear_approval(sid, aid)

    async def hook_matches(self, approval: dict[str, Any], digest: str | None, remember: bool) -> bool:
        location = self._hook_folders.get(approval["id"])
        sid = approval["session_id"]
        if not location or self._project_of_id(sid) != location[1] or not digest or digest != approval["hook_sha256"]:
            return False
        if remember:
            session = await self._db.get_session(sid)
            if (not session or session.agent_mode in ("ask", "plan") or self.is_tainted(sid)
                    or await self.is_rule_session_async(sid)):
                return False
        try:
            await git_work.check_hooks(location[0], (approval["hook_name"],))
        except git_work.HookApprovalNeeded as hook:
            return hook.hook_sha256 == digest
        except GitProblem:
            pass
        return False

    async def trust_hook(self, approval: dict[str, Any]) -> None:
        def trust(cfg: Project) -> Project:
            if self.is_tainted(approval["session_id"]) or approval["id"] not in self._hook_folders:
                raise GitProblem(words.NOT_OFFERED)
            hooks = {**cfg.approved_hooks, approval["hook_name"]: approval["hook_sha256"]}
            return cfg.model_copy(update={"approved_hooks": hooks})

        await self._chosen.update(self._hook_folders[approval["id"]][1], trust)

    def _may_always(self, session_id: str, approval: ApprovalRequest) -> bool:
        if approval.serious or self.is_tainted(session_id) or self.is_rule_session(session_id):
            return False
        if approval.tool_name == "git_hook":
            return approval.id in self._hook_folders and bool(approval.hook_sha256)
        # Only run_command is offered until agent.py:resolve_approval supports call_tool schema binding in 3a.
        return approval.tool_name == "run_command" and bool(approval.command)

    def is_always_allowed(self, session: SessionSummary, command: str) -> bool:
        if self.is_tainted(session.id) or self.is_rule_session(session.id):
            return False
        return command in self._chosen.of(self.project_of(session)).always_allowed

    def is_tool_always_allowed(
        self,
        session: SessionSummary,
        server_id: str,
        tool_name: str,
        schema_hash: str,
    ) -> bool:
        if (
            not server_id.strip()
            or not tool_name.strip()
            or not schema_hash.strip()
            or self.is_tainted(session.id)
            or self.is_rule_session(session.id)
        ):
            return False
        entry = AllowedTool(server_id=server_id, tool_name=tool_name, schema_hash=schema_hash)
        return entry in self._chosen.of(self.project_of(session)).always_allowed_tools

    async def always_allow(self, session_id: str, command: str) -> None:
        """Exactly this command, in every session of the project. Those that ask about it now hear it too."""
        if self.is_tainted(session_id) or await self.is_rule_session_async(session_id):
            return
        session = await self._db.get_session(session_id)
        if (
            session is None
            or session.agent_mode in ("ask", "plan")
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return
        project = self.project_of(session)

        def add_command(current: Project) -> Project:
            return current.with_commands([command], set())

        await self._chosen.update(project, add_command)
        resolved_by_session: dict[str, list[str]] = {}
        own_resolved = [
            f"{asks.kind}:{asks.id}"
            for asks, _, _ in list(self.live(session_id).asking.values())
            if not self._is_open(asks)
        ]
        if own_resolved:
            resolved_by_session[session_id] = own_resolved
        for approval_id, other_id in await self._db.approvals_for_command(command):
            if self.is_tainted(other_id) or await self.is_rule_session_async(other_id):
                continue
            other = await self._db.get_session(other_id)
            if other is not None and other.agent_mode not in ("ask", "plan") and self.project_of(other) == project:
                outcome = await self._agent.resolve_approval(approval_id, "approve", expected_session_id=other_id)
                if outcome.ok:
                    resolved_by_session.setdefault(other_id, []).append(f"approval:{approval_id}")
                    self.clear_approval(other_id, approval_id)
        if resolved_by_session and self.notifications is not None:
            for sid, event_ids in resolved_by_session.items():
                await self.notifications.on_events_resolved(event_ids, session_id=sid)

    async def always_allow_tool(
        self,
        session_id: str,
        server_id: str,
        tool_name: str,
        schema_hash: str,
    ) -> None:
        """Allows one MCP tool in this project while its schema hash matches."""
        if (
            not server_id.strip()
            or not tool_name.strip()
            or not schema_hash.strip()
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return
        session = await self._db.get_session(session_id)
        if (
            session is None
            or session.agent_mode in ("ask", "plan")
            or self.is_tainted(session_id)
            or await self.is_rule_session_async(session_id)
        ):
            return
        project = self.project_of(session)
        entry = AllowedTool(server_id=server_id, tool_name=tool_name, schema_hash=schema_hash)

        def add_tool(current: Project) -> Project:
            if entry in current.always_allowed_tools:
                return current
            # Replace older hashes for the same tool so stale permissions never linger.
            updated = [
                item for item in current.always_allowed_tools
                if not (item.server_id == server_id and item.tool_name == tool_name)
            ]
            updated.append(entry)
            return current.model_copy(update={"always_allowed_tools": updated})

        await self._chosen.update(project, add_tool)
        resolved_by_session: dict[str, list[str]] = {}
        own_resolved = [
            f"{asks.kind}:{asks.id}"
            for asks, _, _ in list(self.live(session_id).asking.values())
            if not self._is_open(asks)
        ]
        if own_resolved:
            resolved_by_session[session_id] = own_resolved
        for approval_id, other_id in await self._db.approvals_for_mcp_tool(server_id, tool_name):
            if self.is_tainted(other_id) or await self.is_rule_session_async(other_id):
                continue
            other = await self._db.get_session(other_id)
            if other is None or other.agent_mode in ("ask", "plan") or self.project_of(other) != project:
                continue
            approval = await self._db.get_approval(approval_id)
            if approval is None:
                continue
            if given(approval["arguments_json"]).get("schema_hash") != schema_hash:
                continue
            outcome = await self._agent.resolve_approval(
                approval_id, "approve", expected_session_id=other_id
            )
            if outcome.ok:
                resolved_by_session.setdefault(other_id, []).append(f"approval:{approval_id}")
                self.clear_approval(other_id, approval_id)
        if resolved_by_session and self.notifications is not None:
            for sid, event_ids in resolved_by_session.items():
                await self.notifications.on_events_resolved(event_ids, session_id=sid)

    async def wait_for_limit(self, session_id: str, waits: bool) -> None:
        record = self._records.get(session_id)
        if record is None or record.limit is None or (waits and record.limit.until is None):
            return
        record.limit = record.limit.model_copy(update={"goes_on": waits, "is_again": False})
        await self.save(session_id)
        self.tell(session_id)

    async def record_guard(self, session_id: str, guard: Guard) -> Guard | None:
        """Persist a stop-guard record on the session and notify listeners."""
        if session_id in self._paused:
            return None
        record = self._records.get(session_id)
        if record is None:
            session = await self._db.get_session(session_id)
            if session is None or session_id in self._paused:
                return None
            await self.created(session)
            record = self._records.get(session_id)
            if record is None or session_id in self._paused:
                return None
        saved = bool(guard.saved and record.can_go_back)
        stored = guard.model_copy(update={"saved": saved})
        record.guard = stored
        record.seen = False
        await self.save(session_id)
        self.tell(session_id)
        return stored

    async def clear_guard(self, session_id: str) -> None:
        """Clear any active stop-guard record on the session."""
        if session_id in self._paused:
            return
        record = self._records.get(session_id)
        if record is None or record.guard is None:
            return
        record.guard = None
        await self.save(session_id)
        self.tell(session_id)

    async def reset_guard_counter(self, session_id: str, kind: GuardKind) -> None:
        """Reset the tripped guard's counter once and clear the active guard record."""
        if session_id in self._paused:
            return
        rt = self._agent._runtimes.get(session_id)
        if rt is not None:
            if rt.guard is not None:
                rt.guard.reset(kind)
        await self.clear_guard(session_id)

    def worker_settings(self) -> dict[str, Any]:
        """Return normalized worker routing settings from the active provider or defaults."""
        provider = self.worker_settings_provider
        if callable(provider):
            try:
                return normalize_worker_settings(provider())
            except Exception:
                logger.warning("Could not read worker settings; using defaults.")
        return default_worker_settings()

    def auto_handover_enabled(self) -> bool:
        return bool(self.worker_settings()["hand_over_auto"])

    def can_auto_switch(self, session_id: str) -> bool:
        return (
            not self.is_rule_session(session_id)
            and not self._is_night_tracked(session_id)
            and not self.is_racing(session_id)
            and not self.is_move_locked(session_id)
            and self.live(session_id).auto_switches < MAX_AUTO_SWITCHES
            and not self.live(session_id).run_helps
        )

    def clear_attempted_agents(self, session_id: str) -> None:
        live = self.live(session_id)
        live.attempted_agents.clear()
        live.auto_switches = 0

    def _record_limit_attempt(self, session_id: str, limit: Limit) -> None:
        live = self.live(session_id)
        until = moment(limit.until)
        if until is not None and until.timestamp() <= time.time():
            return
        if limit.agent not in live.attempted_agents:
            live.attempted_agents.append(limit.agent)
        if until is not None:
            live.agent_blocked_until[limit.agent] = until.timestamp()

    @staticmethod
    def _usable_local_models(models: list[ModelInfo]) -> list[ModelInfo]:
        usable = [
            model for model in models
            if model.state in ("loaded", "ready") and model.fit == "yes" and model.uses_tools
        ]
        return sorted(usable, key=lambda model: (not model.loaded, -model.size_bytes, model.display_name.lower()))

    def best_local_model(self) -> ModelInfo | None:
        usable = self._usable_local_models(self._local_models)
        return usable[0] if usable else None

    async def refresh_local_models(self, *, force: bool = False) -> list[ModelInfo]:
        """Cache local models from LM Studio with a short timeout; keep last good list on failure."""
        async with self._local_models_lock:
            now = time.monotonic()
            if not force and (
                now - self._local_models_at < _LOCAL_MODELS_FRESH
                or now < self._local_models_retry_after
            ):
                return list(self._local_models)
            before = [(m.id, m.display_name) for m in self._usable_local_models(self._local_models)]
            lm = getattr(self._agent, "lmstudio", None)
            if lm is None:
                self._local_models = []
                self._local_models_failures = 0
                self._local_models_at = time.monotonic()
                self._local_models_retry_after = float("-inf")
            else:
                try:
                    async with asyncio.timeout(_LOCAL_MODELS_TIMEOUT):
                        fetched = list(await lm.list_models())
                except TimeoutError:
                    # Keep the last good list on a transient timeout up to a small bound.
                    self._local_models_failures += 1
                    if self._local_models_failures >= _LOCAL_MODELS_MAX_FAILURES:
                        self._local_models = []
                    self._local_models_retry_after = time.monotonic() + _LOCAL_MODELS_RETRY_DELAY
                except Exception:
                    # Clear stale models on connection or client errors so offline engines are dropped.
                    self._local_models = []
                    self._local_models_failures += 1
                    self._local_models_retry_after = time.monotonic() + _LOCAL_MODELS_RETRY_DELAY
                else:
                    self._local_models = fetched
                    self._local_models_failures = 0
                    self._local_models_at = time.monotonic()
                    self._local_models_retry_after = float("-inf")
            after = [(m.id, m.display_name) for m in self._usable_local_models(self._local_models)]
            if after != before:
                for sid, record in list(self._records.items()):
                    if sid not in self._paused and record.limit is not None:
                        self.tell(sid)
            return list(self._local_models)

    def waiting_for_limits(self) -> list[tuple[str, str]]:
        """The sessions that go on by themselves, with the time."""
        found = []
        for id, record in self._records.items():
            if id not in self._paused and record.limit is not None and record.limit.goes_on and record.limit.until:
                found.append((id, record.limit.until))
        return found

    async def goes_on_by_itself(self, session_id: str) -> None:
        """The time has come. Whatever happens next, it is not tried twice for the same time."""
        record = self._records[session_id]
        assert record.limit is not None
        live = self.live(session_id)
        live.waits_again = not record.limit.is_again
        live.attempted_agents.clear()
        live.auto_switches = 0
        live.agent_blocked_until.pop(record.limit.agent, None)
        record.limit = record.limit.model_copy(update={"goes_on": False})
        await self.save(session_id)

    def _is_open(self, asks: WorkAsks) -> bool:
        if asks.kind == "secret":
            return self._agent.asked is not None and self._agent.asked.has_live_waiter(asks.id)
        waiters = self._agent.approvals if asks.kind == "approval" else self._agent.questions
        return waiters.has_live_waiter(asks.id)[0]

    def _helpers(self, session: SessionSummary) -> list[tuple[str, str, float | None]]:
        """Who could go on when a limit is used up, respecting fallback_order and Pacer.advise."""
        if self.is_racing(session.id):
            return []
        now = time.time()
        record = self._records.get(session.id)
        live = self.live(session.id)

        expired_agents: set[str] = set()
        for agent_id, until in list(live.agent_blocked_until.items()):
            if until <= now:
                live.agent_blocked_until.pop(agent_id, None)
                expired_agents.add(agent_id)
        if expired_agents:
            live.attempted_agents = [aid for aid in live.attempted_agents if aid not in expired_agents]

        blocked = {session.agent_id, *live.attempted_agents}
        if record is not None and record.limit is not None:
            limit_until = moment(record.limit.until)
            if limit_until is None or limit_until.timestamp() > now:
                blocked.add(record.limit.agent)
        blocked.update(live.agent_blocked_until.keys())

        fallback_order: list[str] = self.worker_settings()["fallback_order"]
        rank = {agent_id: idx for idx, agent_id in enumerate(fallback_order)}

        pacer = getattr(self._agent.agents, "pacer", None)
        candidates: dict[str, tuple[str, float | None]] = {}
        plans_with_key: list[tuple[tuple[int, float, str], str]] = []
        for info in self._agent.agents.infos():
            if info.id in blocked or info.state != "ready" or info.kind == "api":
                continue
            outlook = pacer.outlook(info.id, now) if pacer is not None else None
            if outlook is not None and outlook.used_up_until is not None and outlook.used_up_until > now:
                continue
            active_usage = [u for u in info.usage if u.resets_at is None or u.resets_at > now]
            seen_names = {u.name for u in active_usage}
            windows = [(u.name, 1 - u.used) for u in active_usage]
            if pacer is not None:
                for reading in pacer.readings(info.id, now):
                    if reading["name"] not in seen_names:
                        windows.append((reading["name"], 1 - float(reading["used"])))
            if windows:
                left: float | None = min(value for _, value in windows)
            elif outlook is not None:
                left = outlook.left
            else:
                left = None
            if left is not None and left <= 0.02:
                continue
            # Choose by the tightest window, but show the one in the plan table.
            main = max(windows, key=lambda pair: plan_limits.rank(pair[0]), default=("", left))
            candidates[info.id] = (info.name, main[1])
            sort_key = (rank.get(info.id, len(fallback_order)), -(left if left is not None else 0.5), info.id)
            plans_with_key.append((sort_key, info.id))

        plans = [agent_id for _, agent_id in sorted(plans_with_key)]
        best_local = self.best_local_model()
        local_ids: list[str] = []
        if best_local is not None and LOCAL_AGENT not in blocked:
            local_ids = [LOCAL_AGENT]
            candidates[LOCAL_AGENT] = (best_local.display_name, None)

        if pacer is not None and (plans or local_ids):
            advice = pacer.advise(
                Piece(is_hard=False, tried=tuple(live.attempted_agents)),
                plans,
                local_ids if LOCAL_AGENT in rank else [],
                now,
            )
            ordered = [worker for worker in (advice.worker, *advice.others) if worker is not None]
            if LOCAL_AGENT in ordered and LOCAL_AGENT in rank:
                # Pacer.advise orders [*plenty, *local, *saving]; keep plenty plans and local ordered by fallback_order.
                local_pos = ordered.index(LOCAL_AGENT)
                head = sorted(
                    [*ordered[:local_pos], LOCAL_AGENT],
                    key=lambda aid: (rank.get(aid, len(fallback_order)), ordered.index(aid)),
                )
                ordered = [*head, *ordered[local_pos + 1 :]]
            elif LOCAL_AGENT in local_ids and LOCAL_AGENT not in ordered:
                # When local is omitted from fallback_order, keep it after ranked plans instead of ahead of saving plans.
                ordered.append(LOCAL_AGENT)
        else:
            ordered = sorted(
                [*plans, *local_ids],
                key=lambda aid: (rank.get(aid, len(fallback_order)), plans.index(aid) if aid in plans else len(plans)),
            )

        return [(agent_id, candidates[agent_id][0], candidates[agent_id][1]) for agent_id in ordered if agent_id in candidates]

    # The beginning and the end

    async def start(self) -> None:
        # Creating tables as the first turn ends can interrupt an FTS5 search.
        await self._agent.outcomes.ensure_table()
        if store := self._week_store_for():
            await store.ensure_tables()
        self._records = {id: WorkRecord.model_validate_json(data) for id, data in (await self._db.load_work()).items()}
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT DISTINCT session_id FROM rule_runs WHERE owner_kind = 'rule' AND session_id IS NOT NULL"
            ) as cur:
                self._rule_sessions = {str(row[0]) for row in await cur.fetchall()}
            async with conn.execute(
                "SELECT session_id, run_id FROM rule_runs WHERE owner_kind = 'rule' AND session_id IS NOT NULL "
                "AND ended_at IS NULL AND state IN ('waiting_approval', 'uncertain')"
            ) as cur:
                for session_id, run_id in await cur.fetchall():
                    self.live(session_id).held_rules.add(run_id)
        sessions = await self._db.list_sessions()
        live_ids = {session.id for session in sessions}
        for session in sessions:
            self.live(session.id).title = session.title
            self.live(session.id).unnamed = session.is_unnamed()
        for id, record in self._records.items():
            if id not in live_ids:
                self._paused.add(id)
                continue
            live = self.live(id)
            live.folder = record.folder
            if record.landing_pending:
                record.seen = False
            # Anything can have happened while the helper was not running.
            live.is_stale = _is_open_work(record)
        for session in sessions:
            if session.later_until is not None:
                self.note_later(session)
        self._watch()
        await self.multi.recover()
        await self.lander.load_batches()
        self.requests.begin()
        await self.external_mcp.start()
        self.cleaner.start()

    async def close(self) -> None:
        await self.multi.close()
        await self.cleaner.close()
        self.browser_commands.close()
        await self.external_mcp.close()
        for task in list(self._work):
            task.cancel()
        await asyncio.gather(*self._work, return_exceptions=True)
        await self.origins.close()
        await self._engine.close()

    def forked(self, sid: str, title: str, record: WorkRecord) -> None:
        self._records[sid] = record
        self.live(sid).folder, self.live(sid).title = record.folder, title
        self.tell(sid)

    async def created(self, session: SessionSummary, *, target: str | None = None) -> None:
        """A copy belongs to the branch that it was made from."""
        live = self.live(session.id)
        project = await project_of(session.copy_of or session.workspace_path)
        if session.copy_of and session.is_in_copy and session.id not in self._records:
            # Automatic sessions such as races do not run project scripts.
            if await self._db.get_copy_setup_run_for_session(session.id) is None:
                root = await git_run.ask(session.workspace_path, "rev-parse", "--show-toplevel")
                if root and Path(root).parent == git_work.copies_folder().resolve():
                    names = await copy_packages.prepare(project, root, self._chosen.of(project).copy_folders)
                    if names:
                        await self._db.save_copy_setup_run(
                            session_id=session.id, copy_path=root, state="ready", line=words.cloned_folders(names),
                        )
        if target is None and session.copy_of and session.is_in_copy:
            target = await current_branch(session.copy_of)
        async with live.noting:
            existing = self._records.get(session.id)
            if existing is not None and existing.folder == session.workspace_path:
                live.folder, live.title = existing.folder, session.title
                live.unnamed = session.is_unnamed()
                return
            tainted = list(existing.tainted_by) if existing is not None else []
            record = WorkRecord(
                folder=session.workspace_path,
                is_copy=session.is_in_copy,
                project=project,
                target=target,
                start=await tip_of(session.workspace_path, "HEAD") if session.is_in_copy else None,
                tainted_by=tainted,
            )
            self._records[session.id] = record
            live.folder, live.title = record.folder, session.title
            live.unnamed = session.is_unnamed()
            await self.save(session.id)

    async def has_no_copy(self, session_id: str, original: str, *, in_trash: bool = False) -> None:
        """Its copy was taken away, since its work is in main. What is known about that stays."""
        record = self._records[session_id]
        if self.files is not None:
            self.files.forget(record.folder)
        self.live(session_id).folder = record.folder = original
        record.is_copy, record.root, record.touched, record.in_trash = False, record.project, [], in_trash
        record.allowed_origins = []
        if record.facts is not None:
            if not record.facts.is_on_target:
                record.landed_branch = record.facts.branch
            record.facts = record.facts.model_copy(update={"is_own_folder": False})
        await self.save(session_id)
        self._watch()
        self.tell(session_id)

    def pause(self, session_id: str) -> None:
        """Stops watching and emitting for a soft-deleted session while keeping its WorkRecord."""
        self._paused.add(session_id)
        self.browser_commands.cancel_session(session_id)
        if (live := self._lives.get(session_id)) is not None:
            if live.later is not None:
                live.later.cancel()
                live.later = None
            project = self._project_of_id(session_id)
            for key in set(live.asking_commands.values()):
                self._tell_same_command(session_id, project, key)
        self._watch()
        if (record := self._records.get(session_id)) is not None and record.project:
            self.clashes.compare_later(record.project)

    def resume(self, session_id: str) -> None:
        """Resumes watching a restored session with its WorkRecord intact."""
        self._paused.discard(session_id)
        record = self._records.get(session_id)
        if record is not None and _is_open_work(record):
            self.live(session_id).is_stale = True
            self._look_later(session_id)
        if (live := self._lives.get(session_id)) is not None:
            project = self._project_of_id(session_id)
            for key in set(live.asking_commands.values()):
                self._tell_same_command(session_id, project, key)
        self._watch()
        if record is not None and record.project:
            self.clashes.compare_later(record.project)
        self.tell(session_id)

    def forget(self, session_id: str) -> None:
        project = self._project_of_id(session_id)
        self._paused.discard(session_id)
        self._rule_sessions.discard(session_id)
        self._later_sessions.discard(session_id)
        self.in_background(self.origins.forget(session_id, project=project))
        self.browser_commands.detach(session_id)
        self.lander.drop(session_id)
        self.checker.drop(session_id)
        if stop := self._setup_stops.pop(session_id, None):
            stop.set()
        for task in list(self._setup_tasks.pop(session_id, ())):
            task.cancel()
        record = self._records.pop(session_id, None)
        live = self._lives.pop(session_id, None)
        if record is not None:
            for candidate in (record.root, record.folder):
                if candidate:
                    real = os.path.realpath(candidate)
                    lock = self._settle_locks.get(real)
                    if lock is not None and not lock.locked():
                        self._settle_locks.pop(real, None)
        for aid in [aid for aid, (owner, _) in self._approval_digests.items() if owner == session_id]:
            self._approval_digests.pop(aid, None)
        if live is not None:
            for aid in (*live.asking.keys(), *live.asking_preview.keys()):
                self._preview_hints.pop(aid, None)
            if live.later is not None:
                live.later.cancel()
            for key in set(live.asking_commands.values()):
                self._tell_same_command(session_id, project, key)
        self._watch()
        if record is not None and record.is_copy and self.files is not None:
            self.files.forget(record.folder)
        if record is not None and record.project:
            self.clashes.compare_later(record.project)
        if self.notifications is not None:
            self.in_background(self.notifications.on_session_deleted(session_id))

    @contextmanager
    def sending(self, session_id: str, asked: Asked) -> Iterator[_SendStatus]:
        """Carries `asked` into `before_message` and records silent send errors while `handle_user_message` runs."""
        live = self.live(session_id)
        status = _SendStatus(asked=asked, owner=asyncio.current_task())
        previous_asked, live.pending_asked = live.pending_asked, asked
        previous_send, live.pending_send = live.pending_send, status
        try:
            yield status
        finally:
            live.pending_asked = previous_asked
            live.pending_send = previous_send

    async def before_message(
        self, session: SessionSummary, *, begins_run: bool, asked: Asked | None = None
    ) -> None:
        """Before an agent hears a message. Notes how the folder is, so that what it changes can be
        told from what others did before."""
        if session.id in self._paused or self.is_move_locked(session.id):
            return
        live = self.live(session.id)
        record = self._records.get(session.id)
        if record is None or record.folder != session.workspace_path:
            await self.created(session)
            record = self._records[session.id]
        if begins_run and self.files is not None:
            await self.files.run_begins(session.id)
        if begins_run and self.notifications is not None:
            await self.notifications.on_run_started(session.id)
        async with live.noting:
            if session.id in self._paused:
                return
            if begins_run:
                effective_asked = asked if asked is not None else live.pending_asked
                live.pending_asked = None
                if (
                    live.pending_send is not None
                    and effective_asked is not None
                    and live.pending_send.asked == effective_asked
                ):
                    live.pending_send.started = True
                live.has_begun = True
                live.run_number += 1
                live.user_turn = effective_asked is None
                live.run_helps = effective_asked is not None and effective_asked.do == "help"
                live.run_started_at = utc_now()
                live.run_started_mono = time.monotonic()
                live.run_agent_id = session.agent_id
                live.run_directed = session.worker is not None
                live.run_project = record.project or self.project_of(session)
                live.run_waited_seconds = 0.0
                live.run_wait_started_mono = None
                live.run_wait_ids.clear()
                live.run.clear()
                self.checker.drop(session.id)
                # Whoever writes has read what was there.
                prev_limit = record.limit
                record.landing_reason = None
                record.seen, record.run_files, record.limit, record.guard, record.not_landed = True, 0, None, None, None
                record.landing_pending = False
                if effective_asked is None:
                    record.fix_round = record.fix_idle = 0
                    record.fix_tree, record.fix_seen = None, []
                    self.clear_attempted_agents(session.id)
                    live.handover = None
                elif (
                    effective_asked.do == "go_on"
                    and prev_limit is not None
                    and (until := moment(prev_limit.until)) is not None
                    and until <= datetime.now(UTC)
                ):
                    self.clear_attempted_agents(session.id)
                    live.agent_blocked_until.pop(prev_limit.agent, None)
                if live.is_stale and record.facts is not None:
                    await self._look_now(session.id, limit=_MOST_WAIT)
            elif live.steps:
                return  # What the step under way changes is still to be told from what was before it.
            if session.id in self._paused:
                return
            self._note_folder(record, await self._touched(live), is_new=begins_run)
            if session.id in self._paused:
                return
            await self.save(session.id)

    def _note_folder(self, record: WorkRecord, found: dict[str, Any] | None, *, is_new: bool) -> None:
        if found is None or not found["is_repo"]:
            record.root = os.path.realpath(record.folder)
            return
        record.root = found["root"]
        new_start = found.get("tip") or ""
        # A commit made in a copy before anybody has looked is work that is still under way.
        is_unseen = record.is_copy and record.facts is None and record.start not in (None, "", new_start)
        if is_new and not is_unseen and not _has_open_files(record) and (record.facts is not None or not record.touched):
            # The work before this is settled. What comes now is a new piece, and starts here.
            if new_start != record.start:
                record.fix_round = record.fix_idle = 0
                record.fix_tree, record.fix_seen = None, []
                record.guard_tree = None
                record.guard_findings = []
                record.excluded_parts = {}
                record.fine_marks = {}
            record.read_first = None
            record.start, record.touched, record.facts, record.proven = new_start, [], None, None
            record.others, record.sorted_out, record.request = [], [], None
            record.solved, record.pending_solve, record.taken_back, record.undo_solve = [], [], [], False

    async def noted(self, session_id: str, can_go_back: bool) -> None:
        """Whether the files can be put back to how they were before the last message."""
        if session_id in self._paused:
            return
        record = self._records.get(session_id)
        if record is not None and record.can_go_back != can_go_back:
            record.can_go_back = can_go_back
            await self.save(session_id)

    # What a person changes by hand

    async def changed_by_hand(
        self, session: SessionSummary, changes: list[tuple[str, str | None, str | None]], files: list[str]
    ) -> None:
        """It counts like a change of the agent. Each one is a path, as seen from the folder of the session, with its
        version before and after. `files` are all that are other ones now, also those in a folder."""
        if session.id in self._paused or self.is_move_locked(session.id):
            return
        record = self._records.get(session.id)
        if record is None or record.folder != session.workspace_path:
            await self.created(session)
            record = self._records[session.id]
        live = self.live(session.id)
        live.typed_at = time.monotonic()
        for path, before, now in changes:
            first = record.by_hand.pop(path, before)
            if first != now:  # Otherwise the person has taken it back.
                record.by_hand[path] = first
        if record.facts is not None:
            # What the checks have said was about another content.
            record.facts = record.facts.model_copy(update={"results": []})
        self.in_background(self._note_by_hand(session.id, record, files))

    async def _note_by_hand(self, session_id: str, record: WorkRecord, files: list[str]) -> None:
        live = self.live(session_id)
        async with live.noting:
            if self._records.get(session_id) is not record:
                return
            # It can be the first change of a new piece of work, like a message. Also when that message comes now.
            if not live.has_begun and not (record.root and _has_open_files(record)):
                if live.is_stale and record.facts is not None:
                    await self._look_now(session_id, limit=_MOST_WAIT)
                self._note_folder(record, await self._touched(live), is_new=True)
            if self._records.get(session_id) is not record:
                return
            live.is_stale = True
            self._own(session_id, files, by_hand=True)
            await self.save(session_id)
        self.checker.after_typing(session_id, record.project)
        self.tell(session_id)

    def take_by_hand(self, session_id: str) -> list[str]:
        """For the next message."""
        if session_id in self._paused:
            return []
        record = self._records.get(session_id)
        if record is None or not record.by_hand:
            return []
        paths, record.by_hand = list(record.by_hand), {}
        self.in_background(self.save(session_id))
        self.tell(session_id)
        return paths

    # What happens in a session

    def hear(self, session_id: str, event: dict[str, Any]) -> None:
        """Every event on its way to the apps. This has to be quick."""
        match event.get("type"):
            case "status":
                live = self.live(session_id)
                live.detail = event.get("detail") or None
                if event.get("state") == "idle":
                    live.detail = None
                    if "last_run" in event:
                        live.pending_asked = None
                        self._ended(session_id, event["last_run"])
            case "tool_call_started" | "tool_call_updated":
                self._note_step(session_id, event["tool_call"])
            case "approval_required":
                raw_approval = event["approval"]
                if isinstance(raw_approval, dict) and isinstance(raw_approval.get("id"), str):
                    self._start_ask_wait(session_id, f"approval:{raw_approval['id']}")
                self.in_background(self._note_approval(session_id, ApprovalRequest(**raw_approval)))
            case "question_required":
                raw_question = event["question"]
                if isinstance(raw_question, dict) and isinstance(raw_question.get("id"), str):
                    self._start_ask_wait(session_id, f"question:{raw_question['id']}")
                    # The list can be read before the question text is safe to show.
                    asks = WorkAsks(kind="question", id=raw_question["id"])
                    if self._is_open(asks):
                        self.live(session_id).asking.setdefault(asks.id, (asks, words.QUESTION_PENDING, False))
                self.in_background(self._note_question(session_id, raw_question))
            case "secret_required":
                secret = event["secret"]
                asks = WorkAsks(kind="secret", id=secret["id"])
                line = self._scrub_text(session_id, words.wants_a_key(secret["name"]))
                self.live(session_id).asking[asks.id] = (asks, line, False)
                self.is_news(session_id)
            case "approval_cancelled" | "question_cancelled":
                removed_id = event.get("approval_id") or event.get("question_id") or ""
                kind = "approval" if event.get("type") == "approval_cancelled" else "question"
                if removed_id:
                    self._end_ask_wait(session_id, f"{kind}:{removed_id}")
                live = self.live(session_id)
                live.asking.pop(removed_id, None)
                live.asking_preview.pop(removed_id, None)
                self._preview_hints.pop(removed_id, None)
                self._approval_digests.pop(removed_id, None)
                if key := live.asking_commands.pop(removed_id, None):
                    self._tell_same_command(session_id, self._project_of_id(session_id), key)
                if removed_id and self.notifications is not None:
                    self.in_background(self.notifications.on_events_resolved([f"{kind}:{removed_id}"], session_id=session_id))
            case "secret_cancelled":
                removed_id = event.get("id") or ""
                self.live(session_id).asking.pop(removed_id, None)
                if removed_id and self.notifications is not None:
                    self.in_background(self.notifications.on_events_resolved([f"secret:{removed_id}"], session_id=session_id))
            case "plan_updated":
                pass
            case "message_created":
                message = event.get("message")
                if isinstance(message, dict) and message.get("role") == "user":
                    live = self.live(session_id)
                    live.prompt = str(message.get("content") or "")
                    if not live.has_begun and message.get("id"):
                        live.turn_start = (message["id"], time.time())
                    raw_asked = message.get("asked")
                    if raw_asked:
                        try:
                            parsed = Asked.model_validate(raw_asked)
                            live.pending_asked = parsed
                            if live.pending_send is not None and live.pending_send.asked == parsed:
                                live.pending_send.started = True
                                msg_id = message.get("id")
                                if isinstance(msg_id, str) and msg_id:
                                    live.pending_send.message_id = msg_id
                        except ValueError:
                            pass
                    else:
                        live.pending_asked = None
            case "error":
                if (live := self._lives.get(session_id)) is not None and live.pending_send is not None:
                    rt = self._agent._runtimes.get(session_id)
                    if live.pending_send.owner is asyncio.current_task() and (
                        rt is None or rt.active_task is None or rt.active_task.done()
                    ):
                        live.pending_send.failed = True
                return
            case _:
                return
        self.tell(session_id)

    async def _ensure_nets(self, session_id: str) -> str:
        live = self.live(session_id)
        record = self._records.get(session_id)
        session = None
        if not live.folder and (session := await self._db.get_session(session_id)) is not None:
            live.folder = session.workspace_path
        if not self._agent.nets.knows(session_id):
            folders = [path for path in (live.folder, record.project if record else None) if path]
            if not folders:
                if session is None:
                    session = await self._db.get_session(session_id)
                if session is not None:
                    folders = [path for path in (session.workspace_path, session.copy_of) if path]
            if folders:
                await self._agent.nets.begin(session_id, *folders)
        return live.folder or "/"

    async def _note_approval(self, session_id: str, approval: ApprovalRequest) -> None:
        session: SessionSummary | None = None
        is_preview = approval.tool_name in PREVIEW_TOOL_NAMES
        if approval.tool_name in _WEB_TOOLS or is_preview:
            session = await self._db.get_session(session_id)
            if session is not None and session.agent_mode in ("ask", "plan"):
                blocked = approval.tool_name in _WEB_TOOLS or await self.is_preview_approval_blocked_in_readonly(
                    session, approval.model_dump()
                )
                if blocked:
                    outcome = await self._agent.resolve_approval(
                        approval.id, "reject", expected_session_id=session_id
                    )
                    if outcome.ok:
                        await self._agent.broadcaster.broadcast(
                            session_id,
                            {"type": "approval_cancelled", "approval_id": approval.id},
                        )
                    return
        sign_in_active = (
            await self._is_sign_in_active(session)
            if is_preview and session is not None and approval.tool_name in SIGN_IN_GATED_TOOL_NAMES
            else False
        )
        folder = await self._ensure_nets(session_id)
        if session_id in self._paused:
            return
        bundleable = not approval.serious and can_bundle_approval(approval.tool_name, approval.command, approval.sandboxed)
        asks = WorkAsks(kind="approval", id=approval.id)
        if not self._is_open(asks):
            self._end_ask_wait(session_id, f"approval:{approval.id}")
            return
        is_rule = await self.is_rule_session_async(session_id)
        if session_id in self._paused or not self._is_open(asks):
            return
        hint = self._preview_hints.get(approval.id) if is_preview else None
        approval_dict = approval.model_dump() if is_preview else None
        preview_origin = self._approval_origin(approval_dict) if approval_dict is not None else None
        line = ""
        has_line = False
        line_tainted: list[str] = []
        computed_at_stake: bool | None = self._doc_at_stake.get(approval.id)
        session_loaded = session is not None
        while True:
            tainted = self.tainted_by(session_id)
            is_rule = is_rule or self.is_rule_session(session_id)
            if not session_loaded and not tainted and bundleable and not is_rule:
                session = await self._db.get_session(session_id)
                session_loaded = True
                if session_id in self._paused or not self._is_open(asks):
                    return
                continue
            if not has_line or tainted != line_tainted:
                line_tainted = list(tainted)
                if approval.tool_name == "git_hook":
                    line = approval.summary
                elif is_preview and approval.tool_name in SIGN_IN_GATED_TOOL_NAMES and sign_in_active:
                    line = words.signed_in_look(preview_origin)
                    if line_tainted:
                        line = words.after_reading(line_tainted[0], line)
                elif hint is not None:
                    line = hint[0]
                    if line_tainted and not hint[4]:
                        line = words.after_reading(line_tainted[0], line)
                else:
                    line = await asyncio.to_thread(
                        stake_of,
                        approval,
                        folder,
                        truncate=False,
                        tainted_by=line_tainted,
                        sign_in_active=sign_in_active,
                    )
                has_line = True
                if session_id in self._paused or not self._is_open(asks):
                    return
                continue
            if computed_at_stake is None and not tainted:
                computed_at_stake = await asyncio.to_thread(is_at_stake, approval, folder)
                if session_id in self._paused or not self._is_open(asks):
                    return
                continue
            break
        # Update asking and asking_commands together without yielding once tainted, rule, line, and session match.
        line = line_of(self._scrub_text(session_id, line))
        may_allow_site = False
        allow_once = False
        if is_preview:
            assert approval_dict is not None
            is_risky = self._approval_is_risky(approval_dict)
            is_local = False
            if preview_origin is not None and session is not None and not is_risky:
                if hint is not None:
                    is_local = False if hint[1] else is_project_origin(preview_origin, self.live(session_id).project_ports)
                else:
                    is_local = is_project_origin(preview_origin, await self.project_ports(session))
                    if session_id in self._paused or not self._is_open(asks):
                        return
                    tainted = self.tainted_by(session_id)
                    if tainted != line_tainted:
                        line_tainted = list(tainted)
                        rebuilt = await asyncio.to_thread(
                            stake_of,
                            approval,
                            folder,
                            truncate=False,
                            tainted_by=line_tainted,
                            sign_in_active=sign_in_active,
                        )
                        if session_id in self._paused or not self._is_open(asks):
                            return
                        line = line_of(self._scrub_text(session_id, rebuilt))
            if is_risky or (approval.tool_name in SIGN_IN_GATED_TOOL_NAMES and sign_in_active):
                allow_once = True
                may_allow_site = False
            elif hint is not None:
                allow_once = hint[2] or bool(tainted)
                may_allow_site = (
                    hint[1]
                    and not tainted
                    and not is_rule
                    and not allow_once
                    and preview_origin is not None
                    and not is_local
                    and session is not None
                    and session.agent_mode not in ("ask", "plan")
                )
            elif tainted:
                allow_once = True
                may_allow_site = False
            elif (
                approval.tool_name in BROWSER_TOOL_NAMES
                and preview_origin is not None
                and not is_local
                and not is_rule
                and session is not None
                and session.agent_mode not in ("ask", "plan")
            ):
                may_allow_site = True
        asks = WorkAsks(
            kind="approval",
            id=approval.id,
            is_command=approval.tool_name == "run_command",
            at_stake=approval.serious or bool(tainted) or is_rule or allow_once or (False if may_allow_site else bool(computed_at_stake)),
            fits_banner=not approval.serious and fits_banner(approval, line),
        )
        live = self.live(session_id)
        record = self._records.get(session_id)
        live.asking[asks.id] = (asks, line, self._may_always(session_id, approval))
        if is_preview:
            live.asking_preview[asks.id] = (may_allow_site, allow_once, preview_origin)
        else:
            live.asking_preview.pop(asks.id, None)
        digest = (
            self.bundle_digest(approval.id, session_id, approval.command)
            if not tainted and bundleable and not is_rule and can_bundle_approval(approval.tool_name, approval.command, approval.sandboxed)
            else None
        )
        if digest is not None and session is not None:
            if record is None or not record.project:
                live.project = self.project_of(session)
            live.sandbox_policy = session.sandbox_policy
            key = (digest, session.sandbox_policy)
            live.asking_commands[asks.id] = key
            self._tell_same_command(session_id, self._project_of_id(session_id), key)
        else:
            live.asking_commands.pop(asks.id, None)
        self.is_news(session_id)
        self.tell(session_id)

    async def _note_question(self, session_id: str, question: dict[str, Any]) -> None:
        await self._ensure_nets(session_id)
        asks = WorkAsks(kind="question", id=question["id"])
        if not self._is_open(asks):
            self._end_ask_wait(session_id, f"question:{question['id']}")
            return
        line = line_of(self._scrub_text(session_id, question_of(question["question"], truncate=False)))
        self.live(session_id).asking[asks.id] = (asks, line, False)
        self.is_news(session_id)
        self.tell(session_id)

    def note_doc_at_stake(self, approval_id: str, at_stake: bool) -> None:
        self._doc_at_stake[approval_id] = bool(at_stake)

    def drop_doc_at_stake(self, approval_id: str) -> None:
        self._doc_at_stake.pop(approval_id, None)

    def _drop_closed_asking(self, session_id: str) -> None:
        live = self.live(session_id)
        closed: list[str] = []
        for id, (asks, _, _) in list(live.asking.items()):
            if not self._is_open(asks):
                del live.asking[id]
                live.asking_preview.pop(id, None)
                self._preview_hints.pop(id, None)
                self._doc_at_stake.pop(id, None)
                if asks.kind in ("approval", "question"):
                    self._end_ask_wait(session_id, f"{asks.kind}:{asks.id}")
                self._approval_digests.pop(id, None)
                if key := live.asking_commands.pop(id, None):
                    self._tell_same_command(session_id, self._project_of_id(session_id), key)
                closed.append(f"{asks.kind}:{asks.id}")
        if closed and self.notifications is not None:
            self.in_background(self.notifications.on_events_resolved(closed, session_id=session_id))

    def _note_step(self, session_id: str, told: dict[str, Any]) -> None:
        live = self.live(session_id)
        tool = ToolCallItem(**{key: told[key] for key in ("id", "name", "arguments_json", "status")})
        if tool.status == "running":
            # The time counts from when it really began, which is after a yes.
            began = live.steps[tool.id][1] if tool.id in live.steps else time.time()
            live.steps[tool.id] = (tool, began)
            self._drop_closed_asking(session_id)
            return
        self._drop_closed_asking(session_id)
        ran = live.steps.pop(tool.id, None)
        # Pre-execution validation errors emit status="error" without a prior running step, so ran is None.
        # Failed preview RPCs never returned a page; PreviewToolRunner records taint once a response arrives.
        should_taint = tool.status == "completed" or (
            tool.status == "error"
            and ran is not None
            and tool.name not in PREVIEW_TOOL_NAMES
            and tool.name != "read_document"
        )
        if should_taint:
            if tool.name in BROWSER_TOOL_NAMES:
                self._note_browser_taint(session_id, tool)
            elif source := self._taint_source_for_tool(session_id, tool):
                self._record_taint(session_id, source)
        if ran is None or tool.status in ("pending_approval", "waiting_answer") or tool.name in _ONLY_LOOKS:
            return
        if tool.name in _CHANGES:
            if tool.status == "completed":
                args = given(tool.arguments_json)
                self._own(session_id, [str(path) for path in (args.get("path"), *(args.get("others") or [])) if path])
            return
        task = self.in_background(self._after_command(session_id, ran[1], time.time()))
        live.commands.add(task)
        task.add_done_callback(live.commands.discard)

    def helped(self, session_id: str, paths: list[str]) -> None:
        """Files that another agent changed for it, in the same folder."""
        self._own(session_id, paths)

    def _own(self, session_id: str, paths: list[str], *, by_hand: bool = False) -> None:
        """Files that it changed by name, as its tools wrote them, or a person on a page of it."""
        record = self._records.get(session_id)
        if record is None or record.root is None:
            return
        found = [path for path in (_below(record.root, record.folder, path) for path in paths) if path]
        for path in found:
            self._claims[(record.root, path)] = (session_id, time.time())
        self._add(session_id, found, by_hand=by_hand)

    def _add(self, session_id: str, paths: list[str], *, by_hand: bool = False) -> None:
        record, live = self._records[session_id], self.live(session_id)
        new = [path for path in paths if path not in record.touched]
        record.touched += new
        if new and not record.is_copy:
            record.read_first = None
        if not by_hand:
            live.run.update(paths)
        live.unseen.update(new)
        if paths:
            if new:
                self.in_background(self.save(session_id))
                self._watch()
            self._look_later(session_id)
            self.tell(session_id)

    async def _after_turn(self, session_id: str, number: int, message: str, began: float) -> None:
        """Agents can change files without ever reporting a tool step."""
        from .change_ranges import Folder, compare

        record, live = self._records.get(session_id), self.live(session_id)
        if not record or not record.root or len(record.repos) >= 2 or session_id in self._paused:
            return
        ref = f"refs/hypergravity/{session_id}/{message}"
        folder = Folder(record.folder, "", record.target or "main")
        try:
            async with asyncio.timeout(_MOST_WAIT):
                store = git_work._store_of(record.folder)
                if (store / "HEAD").is_file() and not await git_run.ask(record.folder, "rev-parse", "--git-dir"):
                    with git_run.with_store(store, Path(record.folder)):
                        changes = await compare(folder, "turn", ref, space=False, count=True, store=store)
                else:
                    changes = await compare(folder, "turn", ref, space=False, count=True)
        except (GitProblem, OSError, TimeoutError) as exc:
            logger.info("Could not compare the turn: %s", type(exc).__name__)
            return
        if live.run_number != number or self._records.get(session_id) is not record or session_id in self._paused:
            return
        paths = []
        for change in changes or []:
            path = _below(record.root, record.folder, change["path"])
            if not path or path in live.run:
                continue
            owner, at = self._claims.get((record.root, path), (session_id, 0.0))
            if owner == session_id or at < began:
                paths.append(path)
        if paths:
            self._add(session_id, paths)

    async def _after_command(self, session_id: str, began: float, ended: float) -> None:
        """A command does not say what it changed. So everything counts that changed while it ran."""
        record, live = self._records.get(session_id), self.live(session_id)
        if record is None or record.root is None:
            return
        found = await self._touched(live, since=began - _BEFORE, until=ended + _AFTER)
        if found is None or not found["is_repo"]:
            return
        paths = []
        for path in [*found["files"], *found["committed"]]:
            owner, at = self._claims.get((record.root, path), (session_id, 0.0))
            if owner == session_id or at < began:
                paths.append(path)
        self._add(session_id, paths)

    async def _touched(self, live: Live, **time: float) -> dict[str, Any] | None:
        """What changed in the folder, and how it is now for the next time. `None` when nobody can say."""
        if not self._engine.is_there or not live.folder:
            return None
        gone, start = live.gone, {"from": live.tip} if live.tip else {}
        try:
            found = await self._engine.ask("touched", path=live.folder, limit=_MOST_WAIT, **time, **start)
        except EngineProblem as exc:
            logger.info("What changed in the folder is not known: %s", exc)
            return None
        if found["is_repo"]:
            live.tip, live.gone = found.get("tip"), set(found["gone"])
            found["files"] = [path for path in found["files"] if path not in gone]
        return found

    def _ended(self, session_id: str, told: dict[str, Any] | None) -> None:
        live, record = self.live(session_id), self._records.get(session_id)
        now = time.time()
        for tool, began in list(live.steps.values()):
            # Stopped in the middle, a command has still changed what it has changed.
            if tool.name not in _ONLY_LOOKS and tool.name not in _CHANGES:
                task = self.in_background(self._after_command(session_id, began, now))
                live.commands.add(task)
                task.add_done_callback(live.commands.discard)
        live.steps.clear()
        self.browser_commands.cancel_session(session_id)
        keys = set(live.asking_commands.values())
        for aid in (*live.asking.keys(), *live.asking_commands.keys(), *live.asking_preview.keys()):
            self._approval_digests.pop(aid, None)
            self._preview_hints.pop(aid, None)
        live.asking.clear()
        live.asking_preview.clear()
        live.asking_commands.clear()
        project = self._project_of_id(session_id)
        for key in keys:
            self._tell_same_command(session_id, project, key)
        live.has_begun = False
        if self.files is not None:
            self.files.run_ended(session_id)
        start, live.turn_start = live.turn_start, None
        if record is None or told is None:
            self._clear_run_timing(live)
            return
        run = LastRun(**told)
        if run.outcome == "completed" and self.feed.listening() and not live.run_helps:
            live.finished += 1
            self.tell(session_id)
        if start and record.can_go_back:
            task = self.in_background(self._after_turn(session_id, live.run_number, *start))
            live.commands.add(task)
            task.add_done_callback(live.commands.discard)
        span_data = self._take_run_span(session_id, live, record, run)
        live.is_looking = self._engine.is_there and bool(record.is_copy or record.touched or live.commands)
        record.run_files = len(live.run)
        self.checker.drop(session_id)
        if len(record.repos) < 2 and run.outcome == "completed" and (live.run or live.commands) and not live.run_helps:
            # Set at once, so that it does not look finished for a moment before they run.
            live.checking = self.checker.after_run(session_id, record.project)
        if not live.run_helps:
            self.is_news(session_id)
        self.in_background(self._settle(session_id, run, span_data, live.run_number))

    async def _settle(
        self, session_id: str, run: LastRun, span_data: dict[str, Any] | None = None,
        run_number: int | None = None,
    ) -> None:
        """After the end of a run, once it is known what its last commands did."""
        live, record = self.live(session_id), self._records[session_id]
        writing: asyncio.Task[None] | None = None
        if span_data is not None and session_id not in self._paused:
            writing = self.in_background(self._record_run_span(span_data))
        # Both of these start Git, which takes a while on some computers. After an error it is said first whether a limit
        # is used up, or else the session would only seem to have failed until then.
        commands = set(live.commands)
        if commands and run.outcome != "error":
            await asyncio.wait(commands, timeout=10)
        if run_number is not None and run_number != live.run_number:
            return
        record.run_files = len(live.run)
        if run.outcome == "completed":
            await self.clashes.conclude(session_id)
            if len(record.repos) >= 2 and (record.run_files or live.checks_follow):
                follow, live.checks_follow = live.checks_follow, False
                if session := await self._db.get_session(session_id):
                    try:
                        await self.checker.start_multi(session, None, None, automatic=not follow)
                    except CheckProblem:
                        pass
        waits_again, live.waits_again = live.waits_again, False
        should_auto_handover = False
        limit: Limit | None = None
        if run.outcome == "error" and (session := await self._db.get_session(session_id)):
            if session_id in self._paused or self._records.get(session_id) is not record:
                return
            if run_number is not None and run_number != live.run_number:
                return
            worker_id = (span_data or {}).get("agent_id")
            other = bool(worker_id and worker_id != session.agent_id)
            limit = self._limit(session.model_copy(update={"agent_id": worker_id}) if other else session, run)
            if limit and (span_data or {}).get("directed"):
                self._record_limit_attempt(session_id, limit)
                limit = None
            record.limit = limit
            if limit is not None:
                self._record_limit_attempt(session_id, limit)
                if limit.until and waits_again:
                    limit = limit.model_copy(update={"goes_on": True, "is_again": True})
                    record.limit = limit
                elif (
                    self.auto_handover_enabled()
                    and self.can_auto_switch(session_id)
                    and self.on_auto_handover is not None
                ):
                    should_auto_handover = True
                self.tell(session_id)
            if commands:
                await asyncio.wait(commands, timeout=10)
            if self._records.get(session_id) is not record or (run_number is not None and run_number != live.run_number):
                return
            record.run_files = len(live.run)
        await self.save(session_id)
        if live.repo_checks:
            self.tell(session_id)
        elif (checking := live.checking) is None:
            live.auto_fix_eligible = False
            self._look(session_id)
        else:
            if record.run_files:
                live.settling_checks = True
                try:
                    await self._look_now(session_id)
                    await self.checker.go_on(session_id, checking)
                finally:
                    live.settling_checks = False
            elif live.checking is checking:
                live.checking = None
                live.auto_fix_eligible = False
                self._look(session_id)
        self.tell(session_id)
        if writing is not None:
            await asyncio.wait([writing])
        if (
            self.on_user_turn is not None and live.user_turn and live.run_number == run_number
            and not self.is_rule_session(session_id) and not self._is_night_tracked(session_id)
            and session_id not in self._paused
        ):
            live.user_turn = False
            self.in_background(self.on_user_turn(record.project or record.folder))
        if (
            should_auto_handover
            and self.on_auto_handover is not None
            and session_id not in self._paused
            and self._records.get(session_id) is record
            and record.limit is limit
        ):
            self.in_background(self.on_auto_handover(session_id))

    def _limit(self, session: SessionSummary, run: LastRun) -> Limit | None:
        info = next((info for info in self._agent.agents.infos() if info.id == session.agent_id), None)
        if info is None:
            return None
        usage = [(entry.used, entry.resets_at) for entry in info.usage]
        return limit_of(run.detail, info.id, AGENT_NAMES.get(info.id, info.name), usage)

    async def setup_copy(
        self,
        project_root: str,
        copy_path: str,
        *,
        session_id: str,
        allow_missing: bool = False,
    ) -> copy_setup.SetupRun:
        """Runs copy setup hooks after `make_copy` and persists progress."""
        stop = self._setup_stops.setdefault(session_id, asyncio.Event())
        project = await project_of(project_root)
        resolved_copy = (
            await git_run.ask(copy_path, "rev-parse", "--show-toplevel")
            if os.path.isdir(copy_path)
            else None
        )
        worktree_root = os.path.realpath(resolved_copy or copy_path)
        chosen = self._chosen.of(project)

        async def on_update(run: copy_setup.SetupRun) -> None:
            if stop.is_set() or session_id in self._paused:
                return
            if not allow_missing and await self._db.get_session(session_id) is None:
                return
            if run.state == "failed" and self.terminals:
                text = "\n".join([*run.missing, run.failure_output])
                try:
                    info = self.terminals.save_history(session_id, text)
                    run.terminal_id = info.id
                    await self._db.save_terminal(
                        id=info.id, session_id=session_id, cwd=worktree_root,
                        title="Setup", status="exited", log_path=info.log_path,  # words: draft
                    )
                except (OSError, ValueError):
                    logger.warning("Could not save setup history.")
            await self._db.save_copy_setup_run(
                copy_path=run.copy_path,
                session_id=run.session_id or session_id,
                state=run.state,
                step=run.step,
                line=run.line,
                missing=run.missing,
                terminal_id=run.terminal_id,
                updated_at=run.updated_at,
            )

        def on_background(task: asyncio.Task[None]) -> None:
            self._work.add(task)
            bucket = self._setup_tasks.setdefault(session_id, set())
            bucket.add(task)

            def _done(finished: asyncio.Task[None]) -> None:
                self._work.discard(finished)
                tasks = self._setup_tasks.get(session_id)
                if tasks is not None:
                    tasks.discard(finished)
                    if not tasks:
                        self._setup_tasks.pop(session_id, None)

            task.add_done_callback(_done)

        return await copy_setup.run_after_make(
            project,
            worktree_root,
            session_id=session_id,
            approved_actions=chosen.approved_actions,
            approved_layout=chosen.approved_layout,
            copy_folders=chosen.copy_folders,
            on_update=on_update,
            on_background=on_background,
        )

    async def cancel_setup(self, session_id: str, copy_path: str | None = None) -> None:
        """Cancels in-flight setup tasks for `session_id` and removes its persisted setup rows."""
        if stop := self._setup_stops.pop(session_id, None):
            stop.set()
        tasks = list(self._setup_tasks.pop(session_id, ()))
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await copy_setup.cancel_background_tasks(session_id)

        paths_to_clear: set[str] = set()
        if copy_path:
            paths_to_clear.add(os.path.realpath(copy_path))
            if os.path.isdir(copy_path):
                top = await git_run.ask(copy_path, "rev-parse", "--show-toplevel")
                if top:
                    paths_to_clear.add(os.path.realpath(top))
        record = self._records.get(session_id)
        if record is not None:
            for candidate in (record.root, record.folder):
                if candidate:
                    paths_to_clear.add(os.path.realpath(candidate))
        while (row := await self._db.get_copy_setup_run_for_session(session_id)) is not None:
            paths_to_clear.add(os.path.realpath(row.copy_path))
            await self._db.delete_copy_setup_run(row.copy_path)
        for path in paths_to_clear:
            await self._db.delete_copy_setup_run(path)
            lock = self._settle_locks.get(path)
            if lock is not None and not lock.locked():
                self._settle_locks.pop(path, None)

    async def run_on_settled(
        self,
        session_id: str,
        project_root: str,
        copy_path: str,
        *,
        landed_tip: str | None = None,
    ) -> copy_setup.SettleResult:
        """Runs `stopOnSettle` and trusted `runOnSettle` once per landed commit tip."""
        real_project = os.path.realpath(await project_of(project_root))
        resolved_copy = (
            await git_run.ask(copy_path, "rev-parse", "--show-toplevel")
            if os.path.isdir(copy_path)
            else None
        )
        real_copy = os.path.realpath(resolved_copy or copy_path)
        lock = self._settle_locks.setdefault(real_copy, asyncio.Lock())
        async with lock:
            previous = await self._db.get_copy_setup_run(real_copy)
            previous_tip = previous.settled_tip if previous is not None else None
            if landed_tip and previous_tip == landed_tip:
                return copy_setup.SettleResult(
                    ran=False, already_settled=True, settled_tip=landed_tip
                )
            config = await asyncio.to_thread(read_t3_config, real_project)
            if config.malformed:
                logger.warning("Copy settle note for %s: %s", session_id, words.BAD_T3_JSON)
                return copy_setup.SettleResult(
                    ran=False, settled_tip=previous_tip, warnings=[words.BAD_T3_JSON]
                )

            stop_ids = {script.id for script in config.scripts if script.stop_on_settle}
            stopped_pids: list[int] = []
            stop_errors: list[str] = []
            stop_failed = False
            if stop_ids:
                rows = await self._db.list_running_actions(session_id=session_id)
                values = await copy_setup._load_project_values(real_project)
                for row in rows:
                    if row.action_id not in stop_ids:
                        continue
                    if not await _is_in_worktree(row.folder, real_copy):
                        continue
                    try:
                        stopped = await self.projects.stop(
                            StopRequest(pid=row.pid, started_at=row.started_at)
                        )
                        if stopped.has_ended:
                            stopped_pids.append(row.pid)
                        else:
                            stop_failed = True
                            stop_errors.append(copy_setup._scrub(stopped.line, values))
                    except Exception as exc:
                        stop_failed = True
                        stop_errors.append(copy_setup._scrub(str(exc), values))
                if stop_failed:
                    for error in stop_errors:
                        logger.warning("Copy settle error for %s: %s", session_id, error)
                    return copy_setup.SettleResult(
                        ran=True,
                        settled_tip=previous_tip,
                        stopped_pids=stopped_pids,
                        errors=stop_errors,
                    )

            result = await copy_setup.on_settled(
                real_project,
                real_copy,
                session_id=session_id,
                landed_tip=landed_tip,
                previous_settled_tip=previous_tip,
                approved_actions=self._chosen.of(real_project).approved_actions,
                running_actions=(),
                stop_action=None,
            )
            if stopped_pids:
                result.stopped_pids = [*stopped_pids, *result.stopped_pids]
            if result.warnings or result.errors:
                logger.warning("One or more settle steps were skipped or failed for %s.", session_id)
            if result.ran and landed_tip:
                await self._db.set_copy_settled_tip(real_copy, landed_tip, session_id=session_id)
            return result

    async def _record_landed(self, session_id: str) -> None:
        try:
            await self._agent.outcomes.record_landed(session_id)
        except Exception as exc:
            logger.warning("Could not record landed outcome: %s", type(exc).__name__)

    def _week_store_for(self) -> WeekStore | None:
        db = getattr(self._agent, "db", None)
        if db is None or not callable(getattr(db, "_run_write", None)):
            return None
        if self._week_store is None or self._week_store._db is not db:
            self._week_store = WeekStore(db)
        return self._week_store

    def _start_ask_wait(self, session_id: str, key: str) -> None:
        live = self._lives.get(session_id)
        if live is None or (live.run_started_mono is None and not live.has_begun):
            return
        if key in live.run_wait_ids:
            return
        live.run_wait_ids.add(key)
        if live.run_wait_started_mono is None:
            live.run_wait_started_mono = time.monotonic()

    def _end_ask_wait(self, session_id: str, key: str) -> None:
        live = self._lives.get(session_id)
        if live is None or key not in live.run_wait_ids:
            return
        live.run_wait_ids.discard(key)
        if not live.run_wait_ids and live.run_wait_started_mono is not None:
            live.run_waited_seconds += max(0.0, time.monotonic() - live.run_wait_started_mono)
            live.run_wait_started_mono = None

    def _end_ask_wait_globally(self, key: str, session_id: str | None) -> None:
        if session_id is not None:
            self._end_ask_wait(session_id, key)
            return
        for sid, live in list(self._lives.items()):
            if key in live.run_wait_ids:
                self._end_ask_wait(sid, key)

    def _clear_run_timing(self, live: Live) -> None:
        live.run_started_at = None
        live.run_started_mono = None
        live.run_agent_id = None
        live.run_directed = False
        live.run_project = None
        live.run_waited_seconds = 0.0
        live.run_wait_started_mono = None
        live.run_wait_ids.clear()

    def _take_run_span(
        self, session_id: str, live: Live, record: WorkRecord, run: LastRun
    ) -> dict[str, Any] | None:
        now_mono = time.monotonic()
        waited = live.run_waited_seconds
        if live.run_wait_started_mono is not None:
            waited += max(0.0, now_mono - live.run_wait_started_mono)
        started_at = run.started_at or live.run_started_at
        ended_at = run.ended_at or utc_now()
        run_started_mono = live.run_started_mono
        agent_id = live.run_agent_id
        directed = live.run_directed
        project = live.run_project or record.project or ""
        folder = live.folder or record.folder or ""
        self._clear_run_timing(live)
        if not started_at:
            return None
        if run_started_mono is not None:
            elapsed = max(0.0, now_mono - run_started_mono)
        else:
            start_dt = _parse_iso(run.started_at or started_at)
            end_dt = _parse_iso(run.ended_at or ended_at)
            elapsed = (
                max(0.0, (end_dt - start_dt).total_seconds())
                if start_dt is not None and end_dt is not None
                else 0.0
            )
        return {
            "session_id": session_id,
            "project": project,
            "folder": folder,
            "agent_id": agent_id,
            "directed": directed,
            "started_at": started_at,
            "ended_at": ended_at,
            "wait_seconds": max(0.0, elapsed - waited),
            "outcome": run.outcome,
        }

    async def _record_run_span(self, span_data: dict[str, Any]) -> None:
        store = self._week_store_for()
        if store is None:
            return
        project = span_data["project"]
        agent_id = span_data["agent_id"]
        folder = span_data["folder"]
        if not project or not agent_id:
            session = await self._db.get_session(span_data["session_id"])
            if session is None:
                return
            project = project or self.project_of(session)
            agent_id = agent_id or session.agent_id
            folder = folder or session.workspace_path
        extra = (folder,) if folder and folder != project else ()
        try:
            await store.record_run_span(
                session_id=span_data["session_id"],
                project=project,
                agent_id=agent_id,
                started_at=span_data["started_at"],
                ended_at=span_data["ended_at"],
                wait_seconds=span_data["wait_seconds"],
                outcome=span_data["outcome"],
                extra_folders=extra,
                nets=self._agent.nets,
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.warning("Could not record run span: %s", type(exc).__name__)

    async def _emit_branch_merged(
        self,
        *,
        project: str,
        branch: str | None,
        target: str | None,
        tip: str | None,
        target_tip: str | None,
        session_id: str,
    ) -> None:
        callback = self.on_branch_merged
        if callback is None:
            return
        try:
            result = callback(
                project=project,
                branch=branch,
                target=target,
                tip=tip,
                target_tip=target_tip,
                session_id=session_id,
            )
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:
            logger.warning("branch_merged trigger callback failed: %s", type(exc).__name__)

    # Asking the engine

    def _look_later(self, session_id: str) -> None:
        """Soon, but not more often than makes sense."""
        if session_id in self._paused:
            return
        live = self.live(session_id)
        if live.later is not None and not live.later.done():
            return

        async def later() -> None:
            pause = _PAUSE_WHILE_WORKING if self._agent.is_running(session_id) else _PAUSE
            due = live.looked_at + max(pause, live.look_took * _PAUSE_TIMES)
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            live.later = None
            self._look(session_id)

        live.later = self.in_background(later())

    def _look(self, session_id: str) -> None:
        if session_id in self._paused:
            return
        record, live = self._records.get(session_id), self.live(session_id)
        if record is None or not self._engine.is_there or not _has_work(record):
            live.is_looking = False
            return
        live.is_looking = live.is_looking or record.facts is None
        if live.next_look is None or live.next_look.done():
            live.next_look = self.in_background(self._look_now(session_id))

    async def repo_facts(self, repo: RepoRecord) -> Facts:
        async with self.turn(repo.path):
            answer = await self._engine.ask("facts", path=repo.folder, target=repo.target, **{"from": repo.start})
        facts = _facts_in(answer)
        if not facts.is_repo or repo.target and facts.target != repo.target:
            raise GitProblem(words.NOT_OFFERED)
        return facts

    async def refresh_repos(self, sid: str, record: WorkRecord) -> None:
        if not record.is_copy:
            self.live(sid).is_looking = self.live(sid).is_stale = False
            return

        scrub = await self.requests._project_scrubber(
            sid, record.project, *(p for r in record.repos for p in (r.folder, r.path))
        )

        async def refresh(repo: RepoRecord) -> None:
            try:
                facts = await self.repo_facts(repo)
                if blocked := live.blocked_checks.get(repo.id):
                    tree, results = blocked
                    if tree == facts.tree:
                        facts.results = [c for c in facts.results if c.check not in results] + list(results.values())
                    else:
                        live.blocked_checks.pop(repo.id, None)
                repo.facts = facts
                if (scrub and facts.tree and facts.target_tip and not facts.is_in_main
                        and (facts.files or facts.open_files)):
                    repo.guard_findings = await self.lander.branch_findings(
                        repo.folder, facts.target_tip, facts.tree, scrub=scrub
                    )
                    for item in repo.guard_findings:
                        item.path = f"{scrub(repo.rel_path)}/{item.path}"
                        item.id = f"{repo.id}:{item.id}:{facts.tree}"
                    repo.guard_tree = facts.tree
                else:
                    repo.guard_findings, repo.guard_tree = [], None
            except (EngineProblem, GitProblem):
                repo.facts = None

        live = self.live(sid)
        live.is_stale, live.next_look = False, None
        await asyncio.gather(*(refresh(repo) for repo in writable(record)))
        live.is_looking = False
        live.looked_at = time.monotonic()
        await self.save(sid)
        self.tell(sid)

    async def _solutions(self, sid: str, record: WorkRecord, facts: Facts) -> bool:
        """Reconcile the journal even on the first look after a restart."""
        root = record.root or record.folder
        if pending := record.pending_solve:
            first = pending[0]
            if facts.tip == first.commit and first.ref == f"refs/heads/{facts.branch}":
                if first not in record.solved:
                    record.solved.extend(pending)
                    await self.save(sid)
                if facts.is_in_main:
                    record.pending_solve, record.undo_solve = [], False
                    await self.save(sid)
                elif record.undo_solve or any(result.state == "failed" for result in facts.results):
                    record.undo_solve = True
                    await self.save(sid, required=record)
                    if await take_back(root, first.commit, first.ref):
                        return True
            if record.undo_solve and facts.tip == first.before and first.ref == f"refs/heads/{facts.branch}":
                record.solved = [s for s in record.solved if s.commit != first.commit]
                record.taken_back.extend(pending)
                record.pending_solve, record.undo_solve = [], False
                await self.save(sid)
        if (facts.clash and facts.target_tip and not facts.is_on_target
                and all(map(git_solve.knows, facts.clash))
                and not any(s.path in facts.clash for s in record.taken_back)
                and not await is_merging(root)):
            files = await solves(root, Path(root), facts.target_tip, facts.clash)
            if set(files) == set(facts.clash):
                facts.same_files = sorted(set(facts.same_files) | set(files))
                facts.clash = []
        return False

    async def _look_now(
        self,
        session_id: str,
        limit: float = 60,
        *,
        run_guard: bool = False,
        update_read_first: bool = True,
    ) -> Facts | None:
        if session_id in self._paused:
            return None
        live, record = self.live(session_id), self._records[session_id]
        if len(record.repos) >= 2:
            await self.refresh_repos(session_id, record)
            return None
        async with self.turn(record.project or record.folder):
            if session_id in self._paused:
                return None
            began, seen = time.monotonic(), set(live.unseen)
            live.is_stale, live.next_look = False, None
            asked: dict[str, Any] = {"path": record.folder, "target": record.target, "from": record.start}
            if not record.is_copy:
                asked["files"] = list(record.touched)
            if live.too_short and limit > _MOST_WAIT:
                asked["seconds"], limit = _LONG_LOOK, _LONG_LOOK * 1.5
            try:
                answer = await self._engine.ask("facts", limit=limit, **asked)
                facts = _facts_in(answer)
                if record.is_copy and facts.is_repo and await self._solutions(session_id, record, facts):
                    answer = await self._engine.ask("facts", limit=limit, **asked)
                    facts = _facts_in(answer)
                    await self._solutions(session_id, record, facts)
                if facts.is_repo and not facts.files and record.proven and record.proven != facts.tip:
                    await self._add_proven(record, facts, limit, asked)
                if facts.is_repo and not facts.is_on_target:
                    facts.takes_requests = await takes_pull_requests(record.folder)
                if left := await with_marks(record.root or record.folder, record.sorted_out):
                    facts.clash = sorted({*left, *(facts.clash or [])})
                if live.typed_at > began:
                    facts.results = []
            except EngineProblem as exc:
                logger.info("The folder of %s was not looked at: %s", session_id, exc)
                answer, facts, live.is_stale = {}, None, True
            last = record.single_landing
            live.undoable = last.id if last and await self.lander.can_undo(record, facts) else None
            live.looked_at, live.look_took = time.monotonic(), time.monotonic() - began
            facts_before_guard = record.facts
        try:
            merged_now = False
            merged_project = ""
            merged_branch: str | None = None
            merged_target: str | None = None
            merged_tip: str | None = None
            merged_target_tip: str | None = None
            if session_id in self._paused or self._records.get(session_id) is not record:
                if session_id in self._paused:
                    live.is_stale = True
                return None  # It was deleted, paused, or works elsewhere now.
            if record.start != asked["from"]:
                # A new piece of work began meanwhile, and this is about the one before.
                self._look_later(session_id)
                return None
            async def _apply_on_replaced_facts(
                pending_guard: tuple[str, list[GuardFinding]] | None,
                pending_rf: tuple[bool, ReadFirst | None] | None,
            ) -> Facts | None:
                before_guard = (record.guard_tree, record.guard_findings)
                before_rf = record.read_first
                if live.typed_at <= began and record.facts is not None:
                    if pending_guard is not None and record.facts.tree == pending_guard[0]:
                        record.guard_tree, record.guard_findings = pending_guard
                    if pending_rf is not None and (
                        pending_rf[1] is None or record.facts.tree == pending_rf[1].tree
                    ):
                        record.read_first = pending_rf[1]
                    if (
                        (record.guard_tree, record.guard_findings) != before_guard
                        or record.read_first != before_rf
                    ):
                        await self.save(session_id)
                if record.facts is None or (facts is not None and record.facts.tree != facts.tree) or live.typed_at > began:
                    self._look_later(session_id)
                self.tell(session_id)
                return record.facts

            guard_update: tuple[str, list[GuardFinding]] | None = None
            session: SessionSummary | None = None
            if run_guard and facts is not None and facts.is_repo and facts.tree:
                session = await self._db.get_session(session_id)
                if session_id in self._paused or self._records.get(session_id) is not record:
                    if session_id in self._paused:
                        live.is_stale = True
                    return None
                if session is not None:
                    guard_input = (record.start, record.is_copy, tuple(record.touched))
                    found = await self.checker.compute_guard(session, record, facts.tree, facts=facts)
                    if session_id in self._paused or self._records.get(session_id) is not record:
                        if session_id in self._paused:
                            live.is_stale = True
                        return None
                    if (record.start, record.is_copy, tuple(record.touched)) != guard_input:
                        self._look_later(session_id)
                        return None
                    if found is not None:
                        guard_update = (facts.tree, found)
                if record.facts is not facts_before_guard:
                    return await _apply_on_replaced_facts(guard_update, None)
                if facts is not None and live.typed_at > began:
                    facts.results = []
                    live.is_stale = True
                    self._look_later(session_id)
            read_first_update: tuple[bool, ReadFirst | None] | None = None
            if update_read_first and facts is not None and facts.is_repo and live.typed_at <= began:
                base = record.start or facts.base or ""
                head = facts.tree or ""
                if not base or not head or (not record.is_copy and not record.touched):
                    if record.read_first is not None:
                        read_first_update = (True, None)
                elif record.read_first is None or record.read_first.base != base or record.read_first.tree != head:
                    if session is None:
                        session = await self._db.get_session(session_id)
                    if session_id in self._paused or self._records.get(session_id) is not record:
                        if session_id in self._paused:
                            live.is_stale = True
                        return None
                    if session is not None:
                        rf_input = (record.start, record.is_copy, tuple(record.touched))
                        computed_rf = await self.compute_read_first(session, record, base, head)
                        if session_id in self._paused or self._records.get(session_id) is not record:
                            if session_id in self._paused:
                                live.is_stale = True
                            return None
                        if (record.start, record.is_copy) != rf_input[:2]:
                            self._look_later(session_id)
                            return None
                        if tuple(record.touched) != rf_input[2]:
                            self._look_later(session_id)
                        elif computed_rf is not None:
                            read_first_update = (True, computed_rf)
                    if record.facts is not facts_before_guard:
                        return await _apply_on_replaced_facts(guard_update, read_first_update)
                    if live.typed_at > began:
                        facts.results = []
                        read_first_update = None
                        live.is_stale = True
                        self._look_later(session_id)
            if facts is not None:
                live.too_short = 0 if facts.landed.is_complete else live.too_short + 1
                live.is_stale = live.is_stale or not facts.landed.is_complete
                if 0 < live.too_short <= _LONG_LOOKS:
                    self._look_later(session_id)
                prev_proven = record.proven
                was_in_main = record.facts is not None and record.facts.is_in_main
                merged_tip = facts.landed.tip or facts.tip
                merged_now = (
                    facts.is_in_main
                    and not was_in_main
                    and (merged_tip is None or merged_tip != prev_proven)
                )
                landed_tip = facts.landed.tip or facts.tip
                if (
                    facts.is_in_main
                    and not was_in_main
                    and landed_tip != prev_proven
                ):
                    await self._record_landed(session_id)
                    if session_id in self._paused or self._records.get(session_id) is not record:
                        if session_id in self._paused:
                            live.is_stale = True
                        return None
                    if record.start != asked["from"]:
                        # A new piece of work started while recording the merge outcome.
                        self._look_later(session_id)
                        return None
                live.unseen -= seen
                _remember_proof(record, facts)
                if facts.is_in_main and not was_in_main and record.is_copy and landed_tip:
                    settle_copy = record.root or record.folder
                    settle_project = answer.get("project") or record.project or settle_copy
                    if settle_copy and settle_project:
                        self.in_background(
                            self.run_on_settled(
                                session_id,
                                settle_project,
                                settle_copy,
                                landed_tip=landed_tip,
                            )
                        )
                if facts.is_in_main and live.landing is None:
                    # The helper ended after the merge and before it could say so.
                    record.landing_pending = False
                if live.not_started and facts.tree:
                    # The previous lookup can predate the edit that triggered the check.
                    for result in live.not_started.values():
                        if not result.tree:
                            result.tree = facts.tree
                    live.not_started = {
                        key: result for key, result in live.not_started.items() if result.tree == facts.tree
                    }
                    facts.results = [c for c in facts.results if c.check not in live.not_started]
                    facts.results.extend(live.not_started.values())
                before, record.facts = record.facts, facts
                before_guard = (record.guard_tree, record.guard_findings)
                if guard_update is not None:
                    record.guard_tree, record.guard_findings = guard_update
                before_rf = record.read_first
                if read_first_update is not None:
                    record.read_first = read_first_update[1]
                before_round = (record.fix_round, record.fix_tree)
                project = answer.get("project") or record.project
                chosen = self._chosen.of(project or "").checks
                if live.typed_at <= began and chosen and facts.is_repo and facts.tree and record.guard_tree == facts.tree:
                    results = {result.check: result for result in facts.results}
                    all_passed = all(check.id in results and results[check.id].state == "passed" for check in chosen)
                    guard_clear = any(finding.clear for finding in active_guard_findings(record))
                    if all_passed and not guard_clear:
                        record.fix_round = record.fix_idle = 0
                        record.fix_tree, record.fix_seen = None, []
                record.project = project
                if before is not None and record.request is not None:
                    # Another branch has a request of its own, and what was merged or closed was about just that commit.
                    is_over = record.request.state != "open" and before.tip != facts.tip
                    record.request = None if is_over or before.branch != facts.branch else record.request
                if _needs_a_person(facts) and not _needs_a_person(before):
                    self.is_news(session_id)
                if (
                    facts != before
                    or (record.guard_tree, record.guard_findings) != before_guard
                    or record.read_first != before_rf
                    or (record.fix_round, record.fix_tree) != before_round
                ):
                    await self.save(session_id)
                    self._watch()
                    if record.project:
                        self.clashes.compare_later(record.project)
                elif record.project:
                    self.clashes.catch_up(record.project)
                if merged_now and record.project:
                    merged_project = record.project
                    merged_branch = facts.branch
                    merged_target = facts.target
                    merged_target_tip = facts.target_tip
                self.requests.begin()
        finally:
            # Clear only after save() finishes so settled reads cannot race a restart.
            live.is_looking = False
        self.tell(session_id)
        if merged_now and merged_project:
            self.in_background(
                self._emit_branch_merged(
                    project=merged_project,
                    branch=merged_branch,
                    target=merged_target,
                    tip=merged_tip,
                    target_tip=merged_target_tip,
                    session_id=session_id,
                )
            )
        return facts

    async def compute_read_first(
        self, session: SessionSummary, record: WorkRecord, base: str, head: str
    ) -> ReadFirst | None:
        """Compute and scrub `read_first` for `(base, head)`, scoped on shared folders."""
        if not base or not head or (not record.is_copy and not record.touched):
            return None
        if not os.path.isdir(session.workspace_path):
            return None
        candidates = (
            (session.workspace_path, session.copy_of)
            if session.copy_of and session.copy_of != session.workspace_path
            else (session.workspace_path,)
        )
        from .work_agreed import _fresh_values, _merge_net_values

        folders = tuple(folder for folder in candidates if os.path.isdir(folder))
        try:
            # Avoid re-running nets.begin on known sessions so unignored .env files are not written
            # into .git/info/exclude behind git_work.commit's secret check.
            if folders and not self._agent.nets.knows(session.id):
                await self._agent.nets.begin(session.id, *folders)
            merged = await _fresh_values(folders)
            _merge_net_values(merged, self._agent.nets, session.id)
        except (OSError, TimeoutError, GitProblem) as exc:
            logger.warning("read_first could not initialize secret net (%s)", type(exc).__name__)
            return None
        project = Path(record.root or record.folder or session.workspace_path)
        if not project.is_dir():
            return None
        only = None if record.is_copy else list(record.touched)
        try:
            reading = await run_read_first(project, base, head, only=only, ignore=looks_secret)
        except (OSError, TimeoutError, GitProblem, subprocess.SubprocessError) as exc:
            logger.info("read_first failed for %s: %s", session.id, type(exc).__name__)
            return None
        if reading is None:
            return None
        scrub = lambda text: str(self._agent.nets.out_of(session.id, merged.out_of(text)))
        return ReadFirst(
            total=reading.total,
            places=[
                ReadPlace(
                    path=place.path,
                    first=place.first,
                    last=place.last,
                    reason=scrub(place.reason),
                    facts=[ReadFact(reason=scrub(fact.reason), weight=fact.weight) for fact in place.facts],
                    weight=place.weight,
                    side=place.side,
                )
                for place in reading.places
            ],
            folded=[
                ReadFolded(
                    path=entry.path,
                    lines=entry.lines,
                    why=entry.why,
                    detail=scrub(entry.detail),
                )
                for entry in reading.folded
            ],
            touches=[
                ReadTouch(
                    kind=touch.kind,
                    path=touch.path,
                    line=touch.line,
                    detail=scrub(touch.detail),
                    callers=[scrub(caller) for caller in touch.callers],
                )
                for touch in reading.touches
            ],
            base=base,
            tree=head,
        )

    async def ensure_read_first(self, session: SessionSummary) -> ReadFirst | None:
        """Return cached `read_first` for `(base, tree)`, computing and saving it when missing or stale."""
        record = self._records.get(session.id)
        if record is None or record.facts is None or not record.facts.is_repo:
            return None
        base = record.start or record.facts.base or ""
        head = record.facts.tree or ""
        if not base or not head or (not record.is_copy and not record.touched):
            return None
        cached = record.read_first
        if cached is not None and cached.base == base and cached.tree == head:
            return cached
        rf_input = (record.start, record.is_copy, tuple(record.touched))
        computed = await self.compute_read_first(session, record, base, head)
        if (
            computed is not None
            and session.id not in self._paused
            and self._records.get(session.id) is record
            and (record.start, record.is_copy, tuple(record.touched)) == rf_input
            and record.facts is not None
            and record.facts.tree == head
        ):
            record.read_first = computed
            await self.save(session.id)
        return computed

    async def _add_proven(self, record: WorkRecord, facts: Facts, limit: float, asked: dict[str, Any]) -> None:
        """The folder shows nothing of the work any more, for example because it was put where main is. What was
        found in main before is asked for with the commit where it ended, since it can still get lost there."""
        try:
            kept = _facts_in(await self._engine.ask("facts", limit=limit, **asked, tip=record.proven))
        except EngineProblem as problem:
            if problem.why is None or record.facts is None:
                raise
            # Git has cleaned that commit away. So nobody can tell what became of it.
            kept = record.facts.model_copy(deep=True)
            kept.landed.state, kept.landed.missing, kept.landed.changed = "unclear", 0, 0
        for name in ("files", "paths", "added", "removed", "commits", "landed"):
            setattr(facts, name, getattr(kept, name))

    @asynccontextmanager
    async def turn(self, project: str) -> AsyncIterator[None]:
        """One question at a time for each project, so that a large one never keeps the Mac busy."""
        async with self._projects.setdefault(project, asyncio.Lock()), self._looks:
            yield

    def _changed(self, folder: str) -> None:
        """The engine says that files or branches in a folder changed."""
        others = []
        for id, record in self._records.items():
            if id in self._paused or not _has_work(record):
                continue
            if folder == record.folder or any(folder in (r.folder, r.path) for r in record.repos):
                self._is_stale(id)
            elif folder == record.project and record.facts is not None:
                others.append(id)
        if others and folder not in self._comparing:
            self._comparing.add(folder)
            self.in_background(self._look_if_main_moved(folder, others))

    def _should_track(self) -> bool:
        return self.feed.listening() or (self.notifications is not None and self.notifications.should_track())

    def _is_night_tracked(self, session_id: str) -> bool:
        return self.night is not None and bool(self.night.tracks(session_id))

    def _is_stale(self, session_id: str) -> None:
        self.live(session_id).is_stale = True
        self.feed.idle_change()
        if (
            self._agent.broadcaster.has_listeners(session_id)
            or self._should_track()
            or self._is_night_tracked(session_id)
        ):
            self._look_later(session_id)

    async def _look_if_main_moved(self, project: str, session_ids: list[str]) -> None:
        """Files that change in the main folder mean nothing for the copies. New commits there do."""
        await asyncio.sleep(_PAUSE)
        self._comparing.discard(project)
        tips: dict[str, str | None] = {}
        for id in session_ids:
            facts = self._records[id].facts if id in self._records else None
            if facts is None or facts.target is None:
                continue
            if facts.target not in tips:
                tips[facts.target] = await tip_of(project, facts.target)
            if tips[facts.target] != facts.target_tip:
                self._is_stale(id)

    def _watch(self) -> None:
        if self._watch_later is None or self._watch_later.done():
            self._watch_later = self.in_background(self._watch_now())

    async def _watch_now(self) -> None:
        await asyncio.sleep(_PAUSE)
        self._watch_later = None
        folders: set[str] = set()
        for id, record in self._records.items():
            if id in self._paused:
                continue
            if _is_open_work(record):
                folders.update(filter(None, (record.folder, record.project)))
                for repo in record.repos:
                    folders.update(filter(None, (repo.path, repo.folder)))
            elif _has_work(record) and record.project:
                # Nothing happens in its own folder any more, but a merge can still drop its lines from main.
                folders.add(record.project)
        if not self._engine.is_there or sorted(folders) == self._watched:
            return
        new, self._watched = folders - set(self._watched), sorted(folders)
        try:
            await self._engine.watch(self._watched)
        except EngineProblem as exc:
            logger.info("Nobody watches the folders: %s", exc)
        for folder in new:
            # Something may have happened before anyone was watching.
            self._changed(folder)
        if self._rounds is None or self._rounds.done():
            self._rounds = self.in_background(self._go_round())

    async def _go_round(self) -> None:
        """While much happens at once, macOS loses some of its notes about changed files and says nothing
        about it (measured on macOS 27.2: 7 of 36). So nothing waits longer than one round."""
        while folders := list(self._watched):
            for folder in folders:
                await asyncio.sleep(_ROUND / len(folders))
                self._changed(folder)

    # Telling and keeping

    async def _broadcast_work(self, session: SessionSummary, work: Work) -> None:
        broadcaster = self._agent.broadcaster
        event = {"type": "work_updated", "work": work.model_dump()}
        if hasattr(broadcaster, "broadcast_work"):
            await broadcaster.broadcast_work(
                session.id, event, lambda: self.work_for(self._agent.with_status(session)).model_dump()
            )
        else:
            await broadcaster.broadcast(session.id, event)

    def tell(self, session_id: str) -> None:
        """Sends the new state to the apps that have the session open, and notifies push devices."""
        if session_id in self._paused:
            return
        live = self.live(session_id)
        self.feed.idle_change()
        if live.is_telling or (
            session_id not in self._later_sessions
            and not self._agent.broadcaster.has_listeners(session_id)
            and not self._should_track()
            and not self._is_night_tracked(session_id)
        ):
            return
        live.is_telling = True

        async def tell() -> None:
            await asyncio.sleep(_TELL_AFTER)
            live.is_telling = False
            if session_id in self._paused:
                return
            session = await self._db.get_session(session_id)
            if session is None:
                self._later_sessions.discard(session_id)
                return
            work = self.work_for(self._agent.with_status(session))
            if session.later_until is not None:
                self._later_sessions.add(session_id)
                entered_needs_you = (
                    live.last_work_state is not None
                    and work.state == "needs_you"
                    and (
                        live.last_work_state != "needs_you"
                        or (work.event_id is not None and work.event_id != live.last_work_event)
                    )
                )
                if entered_needs_you:
                    cleared = await self._db.clear_later(
                        session_id, expected_until=session.later_until
                    )
                    if cleared is None:
                        return
                    self._later_sessions.discard(session_id)
                    session = cleared
            else:
                self._later_sessions.discard(session_id)
            live.last_work_state = work.state
            live.last_work_event = work.event_id
            finished, live.finished = live.finished, 0
            if self.feed.listening():
                kinds = transitions(live.told, work)
                if finished or kinds:
                    self.in_background(self.feed.publish(
                        session, self.project_of(session), work.state, ["finished"] * finished + kinds
                    ))
            else:
                self.feed.idle_change()
            if live.told is None or work.model_copy(update={"order": 0}) != live.told.model_copy(update={"order": 0}):
                live.told = work
                if self._agent.broadcaster.has_listeners(session_id):
                    await self._broadcast_work(session, work)
                if self.notifications is not None:
                    await self.notifications.on_work(session, work)
                if self.night is not None and self.night.tracks(session_id):
                    await self.night.on_work(session, work)

        with i18n.locale("en"):
            self.in_background(tell())

    def tell_project(self, project: str) -> None:
        """Something was chosen that holds for all of its sessions."""
        for id, record in self._records.items():
            if record.project == project:
                self.tell(id)

    def is_news(self, session_id: str) -> None:
        if record := self._records.get(session_id):
            record.seen = False

    async def save(self, session_id: str, *, required: WorkRecord | None = None) -> None:
        # A slower earlier save must never overwrite the start or end of a landing.
        async with self.live(session_id).saving:
            record = self._records.get(session_id)
            if required is not None and (record is not required or session_id in self._paused):
                raise GitProblem(words.BATCH_FILES_CHANGED)
            if record is None or session_id in self._paused:
                return
            try:
                await self._db.save_work(session_id, record.model_dump_json(exclude_defaults=True))
            except sqlite3.IntegrityError:
                if required is not None:
                    raise GitProblem(words.BATCH_FILES_CHANGED) from None

    def live(self, session_id: str) -> Live:
        return self._lives.setdefault(session_id, Live())

    def in_background(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task[None]:
        async def safely() -> None:
            try:
                await work
            except Exception:
                logger.exception("Something went wrong while keeping the state of the work")

        task = asyncio.create_task(safely())
        self._work.add(task)
        task.add_done_callback(self._work.discard)
        # One that is stopped before it began would never be ended.
        task.add_done_callback(lambda _: work.close())
        return task


def _host_of_url(raw_url: str) -> str:
    text = raw_url.strip()
    if not text:
        return "web"
    candidate = text if "://" in text else (f"https:{text}" if text.startswith("//") else f"https://{text}")
    try:
        host = urlparse(candidate).hostname
    except ValueError:
        host = None
    if not host:
        authority = text.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if "@" in authority:
            authority = authority.rsplit("@", 1)[-1]
        if authority.startswith("["):
            host = ""
        else:
            host = authority.split(":", 1)[0]
    cleaned = (host or "").strip().rstrip(".").lower()
    if not cleaned or any(ch.isspace() or ch in ("?", "#", "@", "/", "\\") for ch in cleaned):
        return "web"
    return cleaned


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _has_work(record: WorkRecord) -> bool:
    return record.is_copy or bool(record.touched)


def _has_open_files(record: WorkRecord) -> bool:
    return record.facts is not None and record.facts.files > 0 and not record.is_in_main


def _is_open_work(record: WorkRecord) -> bool:
    # A person may keep editing a copy after the first merge.
    return record.is_copy or (_has_work(record) and not record.is_in_main)


def _remember_proof(record: WorkRecord, facts: Facts) -> None:
    """Once every line was found in main, only a merge, a revert or another history can take them out again.
    The first two are named by the engine."""
    tip = facts.landed.tip or facts.tip
    if facts.is_in_main and facts.landed.is_complete:
        record.proven = tip
    elif tip and tip == record.proven and facts.landed.state == "open" and facts.landed.is_complete and not facts.open_files:
        # Main does not even have the merge any more.
        facts.landed.state, facts.landed.missing, facts.landed.is_replaced = "lost", max(1, facts.landed.lines), True


def _needs_a_person(facts: Facts | None) -> bool:
    return facts is not None and (bool(facts.clash) or facts.landed.state == "lost")


def _below(root: str, folder: str, path: str) -> str | None:
    """A path as seen from the root of the repository, or `None` if it lies elsewhere."""
    whole = os.path.realpath(os.path.join(folder, os.path.expanduser(path)))
    prefix = root.rstrip(os.sep) + os.sep
    if not os.path.normcase(whole).startswith(os.path.normcase(prefix)):
        return None
    return unicodedata.normalize("NFC", whole[len(prefix) :].replace(os.sep, "/"))


async def _is_in_worktree(folder: str, worktree_root: str) -> bool:
    if not folder:
        return False
    real_folder = os.path.realpath(folder)
    real_root = os.path.realpath(worktree_root)
    if real_folder == real_root:
        return True
    if not Path(real_folder).is_relative_to(Path(real_root)):
        return False
    if os.path.isdir(real_folder):
        top = await git_run.ask(real_folder, "rev-parse", "--show-toplevel")
        if top is not None:
            return os.path.realpath(top) == real_root
    return True


def _facts_in(answer: dict[str, Any]) -> Facts:
    if not answer["is_repo"]:
        return Facts(is_repo=False)
    files = answer["files"]
    plain = {
        key: answer.get(key)
        for key in (
            "branch", "is_own_folder", "target", "target_tip", "tip", "tree", "base", "added", "removed", "open_files",
            "commits", "ahead", "behind", "remote", "unpushed", "clash", "same_files",
        )
    }  # fmt: skip
    return Facts(
        **{key: value for key, value in plain.items() if value is not None},
        files=len(files) + answer["more_files"],
        paths=[file["path"] for file in files[:_MOST_PATHS]],
        left_out=LeftOut(**answer["left_out"]) if answer.get("left_out") else None,
        results=[CheckResult(**result) for result in answer.get("results") or ()],
        landed=_landed_in(answer),
    )


def _landed_in(answer: dict[str, Any]) -> Landed:
    given = answer["landed"]
    landed = Landed(**{key: value for key, value in given.items() if key in Landed.model_fields and value is not None})
    if not landed.is_complete and (answer.get("ahead") or answer.get("open_files")):
        # There was no time to look for its lines in the target, and as far as anyone knows they are not there.
        landed.state = "open"
    return landed
