"""One program may wait for a message. No active run or access to tools yet."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import stat
import uuid
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import no_project
from ..db import utc_now
from ..git_run import GitProblem
from ..models import CreateSessionRequest, ModelReadyRequest, SessionSummary
from .acp import AcpAgent
from .claude_code import ClaudeCode
from .codex import Codex
from .turn import AgentTurn

if TYPE_CHECKING:
    from ..agent import AgentRunner

_IDLE = 120
_TOKEN = "HYPERGRAVITY_WIDGET_TOKEN"
logger = logging.getLogger(__name__)
_OPTIONS = {"agent_id", "model_id", "reasoning_effort", "fast", "agent_mode", "bypass",
            "sandbox_policy", "context_length", "auto_approve"}
Program = Codex | AcpAgent | ClaudeCode


def _options(body: ModelReadyRequest | CreateSessionRequest | SessionSummary) -> dict[str, Any]:
    return {name: getattr(body, name) for name in _OPTIONS} | {"model_id": body.model_id or "default"}


def _place(folder: str) -> tuple[int, int] | None:
    try:
        place = os.stat(folder, follow_symlinks=False)
        return (place.st_dev, place.st_ino) if stat.S_ISDIR(place.st_mode) else None
    except OSError:
        return None


def _tools(turn: AgentTurn) -> tuple[bool, bool, list[dict[str, Any]]]:
    return turn.apps_on(), turn.preview_ready(), turn.helping_tools()


class _Coming(AgentTurn):
    """For the command line and tool descriptions only. The key has no entry in the runner."""

    prepares_live = False

    @property
    def live(self) -> bool:
        return self.prepares_live

    def apps_on(self) -> bool:
        return bool(self._runner.computer and self._runner.computer.is_on(self.session.id))

    async def widget_environment(self) -> dict[str, str]:
        if not self._runner.widget_port:
            return {}
        return {_TOKEN: "hg_widget_" + secrets.token_urlsafe(32), "HYPERGRAVITY_WIDGET_PORT": str(self._runner.widget_port)}


@dataclass
class _Waiting:
    request: ModelReadyRequest
    session: SessionSummary
    place: tuple[int, int] | None
    claimed: bool = False
    ref: str | None = None
    driver: Program | None = None
    tools: tuple[bool, bool, list[dict[str, Any]]] | None = None
    task: asyncio.Task[None] | None = None
    timer: asyncio.TimerHandle | None = None


class EarlyStart:
    def __init__(self, runner: AgentRunner) -> None:
        self._runner = runner
        self._lock = asyncio.Lock()
        self._waiting: _Waiting | None = None
        self._closed = False
        self._expiry_tasks: set[asyncio.Task[None]] = set()

    async def start(self, body: ModelReadyRequest) -> str:
        if (not body.ready_id or body.session_id or body.agent_id not in ("codex", "claude", "antigravity")
                or (body.bypass and body.agent_mode != "auto")):
            return ""
        async with self._lock:
            if self._closed:
                return ""
            old = self._waiting
            if old and old.request == body and not old.claimed:
                self._expire_after_idle(old)
                return "starting"
            await self._end()
            folder = body.workspace_path
            own = folder == no_project.WORK
            if own:
                try:
                    folder = await self._runner.own_folders.make("")
                except GitProblem:
                    return ""
            elif (folder.startswith("~") or os.path.isabs(folder)) and await asyncio.to_thread(Path(folder).expanduser().is_dir):
                folder = str(await asyncio.to_thread(Path(folder).expanduser().resolve))
            else:
                return ""
            now = utc_now()
            session = SessionSummary(id=str(uuid.uuid4()), title="", workspace_path=folder, without_project=own,
                                     created_at=now, updated_at=now, **_options(body))
            self._waiting = slot = _Waiting(body, session, _place(folder))
            slot.task = asyncio.create_task(self._prepare(slot))
            self._expire_after_idle(slot)
            return "starting"

    async def again(self, session: SessionSummary, ref: str) -> None:
        """A live follow-up gets a fresh program. Never reactivate a previous run's widget or bridge key."""
        if (session.agent_id not in ("codex", "claude", "antigravity") or not session.without_project
                or session.worker or session.copy_of or session.helper_of):
            return
        async with self._lock:
            computer = self._runner.computer
            if (self._closed or self._waiting or not computer or session.id not in computer.live
                    or self._runner._rt(session.id).active_run_id):
                return
            request = ModelReadyRequest(live=True, session_id=session.id, **_options(session))
            self._waiting = slot = _Waiting(request, session, _place(session.workspace_path), claimed=True, ref=ref)
            slot.task = asyncio.create_task(self._prepare(slot))
            self._expire_after_idle(slot)

    async def _prepare(self, slot: _Waiting) -> None:
        turn = _Coming(self._runner, slot.session, "")
        turn.prepares_live = slot.request.live
        turn.close_prompt()
        try:
            if slot.ref:
                # An empty folder is normally put away at the end of each run.
                folder = slot.session.workspace_path
                if folder not in await self._runner.db.own_folders() or os.path.realpath(folder) != folder:
                    return
                await self._runner.own_folders.ready(folder)
                slot.place = _place(folder)
                if not slot.place or no_project.has_files(folder):
                    return
            driver = await self._runner.agents.driver(slot.session.agent_id, turn, slot.ref, preparing=True)
            if not isinstance(driver, (ClaudeCode, Codex, AcpAgent)):
                return
            slot.driver = driver
            slot.tools = deepcopy(_tools(turn))
            await driver.prepare()
        except Exception:
            # The real start reports any problem, in the language of that session.
            if slot.driver:
                await slot.driver.close()
                slot.driver = None

    def _expire_after_idle(self, slot: _Waiting) -> None:
        if slot.timer:
            slot.timer.cancel()
        slot.timer = asyncio.get_running_loop().call_later(_IDLE, self._schedule_expire, slot)

    def _schedule_expire(self, slot: _Waiting) -> None:
        task = asyncio.create_task(self._expire(slot))
        self._expiry_tasks.add(task)
        task.add_done_callback(self._on_expire_done)

    def _on_expire_done(self, task: asyncio.Task[None]) -> None:
        self._expiry_tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.warning("Early start idle expiry failed: %s", type(exc).__name__)

    async def _expire(self, slot: _Waiting) -> None:
        async with self._lock:
            if self._waiting is slot:
                await self._end()

    async def cancel(self, ready_id: str | None) -> None:
        async with self._lock:
            slot = self._waiting
            if slot and slot.request.ready_id == ready_id and not slot.claimed:
                await self._end()

    async def shutdown(self) -> None:
        async with self._lock:
            self._closed = True
            await self._end()
        tasks = list(self._expiry_tasks)
        self._expiry_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def discard(self, sid: str) -> None:
        """A stopped or failed first message may never have reached the driver."""
        async with self._lock:
            if self.pending(sid):
                await self._end()

    async def _end(self) -> None:
        slot, self._waiting = self._waiting, None
        if slot:
            closing = asyncio.create_task(self._close(slot))
            try:
                await asyncio.shield(closing)
            except asyncio.CancelledError:
                await closing
                raise

    async def _close(self, slot: _Waiting) -> None:
        if slot.timer:
            slot.timer.cancel()
        if slot.task:
            slot.task.cancel()
            await asyncio.gather(slot.task, return_exceptions=True)
        if slot.driver:
            await slot.driver.close()
        if slot.ref and slot.place:
            folder = slot.session.workspace_path
            if folder in await self._runner.db.own_folders() and _place(folder) == slot.place:
                await self._runner.own_folders.tidy(folder)
        if slot.session.without_project and not slot.claimed:
            folder = slot.session.workspace_path
            if slot.place and _place(folder) == slot.place:
                await self._runner.own_folders.let_go(folder)
            elif not await self._runner.db.has_session_in(folder):
                await self._runner.db.forget_own_folder(folder)

    async def claim(self, body: CreateSessionRequest) -> SessionSummary | None:
        """Only creation can reserve this program. The helper picked both ID and directory."""
        async with self._lock:
            slot = self._waiting
            if not slot or slot.claimed or slot.request.ready_id != body.ready_id:
                return None
            session = slot.session
            folder = session.workspace_path
            if session.without_project:
                same = not no_project.has_files(folder) and not await self._runner.db.has_session_in(folder)
            else:
                same = os.path.realpath(os.path.expanduser(body.workspace_path or "")) == folder
            if (not same or not slot.place or _place(folder) != slot.place or os.path.realpath(folder) != folder
                    or body.own_copy or body.repos is not None or body.issue_number is not None
                    or body.workspace_path != slot.request.workspace_path or _options(body) != _options(session)
                    or (slot.task and slot.task.done() and slot.driver is None)):
                await self._end()
                return None
            slot.claimed = True
            return session

    def pending(self, sid: str) -> bool:
        slot = self._waiting
        return bool(slot and slot.claimed and slot.session.id == sid)

    async def wait(self, sid: str) -> None:
        # Recheck the installation and environment after a slow start.
        slot = self._waiting
        if slot and slot.task and self.pending(sid):
            await asyncio.wait([slot.task])

    async def take(self, turn: AgentTurn, env: dict[str, str], ref: str | None) -> Program | None:
        live = await self._runner.db.get_session(turn.session.id)
        async with self._lock:
            slot = self._waiting
            if not slot or not self.pending(turn.session.id):
                return None
            driver = slot.driver
            if (not live or not driver or slot.ref != ref or slot.request.live != turn.live
                    or not self._matches(slot, driver, turn, live, env)):
                await self._end()
                return None
            if slot.timer:
                slot.timer.cancel()
            self._waiting = None
            driver._turn = turn
            driver._bridge.begin(turn)
            if isinstance(driver, ClaudeCode):
                turn.process = driver._process
                # Keep the new credential in reserve until the file and permission flags also match.
                driver.fresh_environment = env
            else:
                turn.activate_widget(driver._env)
            return driver

    def _matches(
        self, slot: _Waiting, driver: Program, turn: AgentTurn, live: SessionSummary, env: dict[str, str],
    ) -> bool:
        if isinstance(driver, ClaudeCode):
            process = driver._process
        else:
            process = driver._peer.process if driver._peer else None
        if slot.ref and no_project.has_files(turn.folder):
            return False
        if not process or not process.is_running or _tools(turn) != slot.tools:
            return False
        if _TOKEN in env and _TOKEN in driver._env:
            env = {**env, _TOKEN: driver._env[_TOKEN]}
        rt = self._runner._rt(live.id)
        return (rt.active_run_id == turn._run_id and not turn._is_ending()
                and env == driver._env and driver._turn.program_version == turn.program_version
                and _options(turn.session) == _options(live) == _options(slot.session)
                and turn.folder == live.workspace_path == slot.session.workspace_path and _place(turn.folder) == slot.place
                and turn.session.without_project == live.without_project == slot.session.without_project)
