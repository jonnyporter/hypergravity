"""Brings finished work into main: commits it, takes in what is new there, checks it, merges it, and
looks whether every line has arrived.

One at a time for each project, in the order in which they were sent. No agent has a part in it, and
main stays untouched until everything before that has worked.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import git_merge, git_work, words
from .agents import AGENT_NAMES
from .db import utc_now
from .files.where import bring_keys
from .git_run import GitProblem
from .models import SessionSummary, WorkLanding
from .projects import Projects
from .work import GOES_TO_ITS_END, Facts, WorkRecord

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# So often it begins again when main has moved in the meantime.
_TRIES = 3


class _NotLanded(Exception):
    """It has to wait for a person, for a reason that no other state tells."""


@dataclass(eq=False)
class _Entry:
    session_id: str
    landing: WorkLanding
    task: asyncio.Task[None] | None = None
    started: bool = False
    stopped: bool = False


class WorkLander:
    def __init__(self, agent: AgentRunner, projects: Projects, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._projects = projects
        self._keeper = keeper
        # The ones that wait in each project, behind the one whose turn it is.
        self._lines: dict[str, list[_Entry]] = {}
        self._turns: dict[str, asyncio.Lock] = {}

    async def start(self, session: SessionSummary, message: str | None) -> None:
        """Puts it at the end of the line. What comes of it stands in the state of the session."""
        record = self._keeper.record_of(session.id)
        if record is None or self._entry(session.id) is not None:
            raise GitProblem(words.NOT_OFFERED)
        project = self._keeper.project_of(session)
        if self._keeper.checkpoints.is_restoring(project):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        first = words.compares_with(record.facts.target if record.facts and record.facts.target else "main")
        entry = _Entry(session.id, WorkLanding(step="compare", line=first, at=utc_now()))
        self._lines.setdefault(project, []).append(entry)
        self._keeper.live(session.id).landing = entry.landing
        record.not_landed, record.landing_pending = None, True
        try:
            await self._keeper.save(session.id)
        except (OSError, sqlite3.Error) as exc:
            record.landing_pending = False
            self._finish(project, entry)
            raise GitProblem(str(exc)) from exc
        except BaseException:
            self._finish(project, entry)
            raise
        self._say_who_waits(project)
        entry.task = self._keeper.in_background(self._go(project, entry, (message or "").strip() or session.title))

    async def stop(self, session_id: str) -> None:
        """Takes it out of the line. Once it is being merged, it goes to its end."""
        if task := self.drop(session_id):
            await asyncio.wait([task])

    def is_busy(self, project: str) -> bool:
        """Whether a landing is queued, running, or holds this project's merge lock."""
        canonical = os.path.realpath(project)
        for known, entries in self._lines.items():
            if entries and os.path.realpath(known) == canonical:
                return True
        for known, lock in self._turns.items():
            if lock.locked() and os.path.realpath(known) == canonical:
                return True
        return False

    def drop(self, session_id: str) -> asyncio.Task[None] | None:
        entry = self._entry(session_id)
        if entry is None:
            return None
        if entry.landing.step not in GOES_TO_ITS_END:
            entry.stopped = True
            if entry.started and entry.task:
                entry.task.cancel()
        return entry.task

    # Its own copy, before and after

    async def clean_up(self, session: SessionSummary) -> None:
        """Takes its copy away, and its branch if Git agrees. The conversation stays where it is."""
        record = self._keeper.record_of(session.id)
        if record is None or session.copy_of is None or not record.is_copy:
            raise GitProblem(words.NOT_OFFERED)
        facts = await self._keeper.look(session.id)
        if facts is None or not facts.is_in_main:
            raise GitProblem(words.NOT_OFFERED)
        root = record.root or record.folder
        if await git_work.holds_repositories(root):
            raise GitProblem(words.REPOSITORY_IN_COPY)
        programs = await self._keeper.projects.running([record.project or root])
        if program := next((program for program in programs if program.session == session.id), None):
            raise GitProblem(words.still_runs_there(program.name, program.ports[0] if program.ports else None))
        await self._agent.closed()
        kept_ids: list[str] = []
        if self._agent.losses is not None:
            who = AGENT_NAMES.get(session.agent_id)
            kept_ids = await self._agent.losses.from_copy(
                session.id, root, record.project or session.copy_of, who
            )
        try:
            removed = await git_work.remove_copy(root, has_landed=True)
        except BaseException:
            if self._agent.losses is not None and kept_ids:
                await self._agent.losses.drop(kept_ids)
            raise
        if removed is None:
            if self._agent.losses is not None and kept_ids:
                await self._agent.losses.drop(kept_ids)
            raise GitProblem(words.copy_stays(facts.target or "main"))
        await git_work.forget_snapshots(session.copy_of, session.id)
        await self._agent.db.update_session(session.id, workspace_path=session.copy_of)
        await self._keeper.has_no_copy(session.id, session.copy_of, in_trash=removed.only_there is not None)

    async def made_ready(self, session: SessionSummary) -> SessionSummary:
        """Before a new message. Work that changes again does not go into main, and work whose copy was
        taken away gets a new one. It is in the same place, so that an agent finds its conversation."""
        if self._keeper.checkpoints.is_restoring(session.workspace_path):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        await self.stop(session.id)
        if session.copy_of is None or session.is_in_copy:
            return session
        folder = await git_work.make_copy(session.copy_of, session.id)
        await bring_keys(session.copy_of, folder)
        await git_work.name_copy(folder, session.id, session.title)
        return await self._agent.db.update_session(session.id, workspace_path=folder) or session

    def _entry(self, session_id: str) -> _Entry | None:
        return next((entry for line in self._lines.values() for entry in line if entry.session_id == session_id), None)

    def _say_who_waits(self, project: str) -> None:
        before: _Entry | None = None
        for place, entry in enumerate(self._lines[project], start=1):
            landing = entry.landing
            landing.place = place
            if before is not None:
                landing.step, landing.line = "wait", words.waits_for(self._keeper.live(before.session_id).title)
            before = entry
            self._keeper.tell(entry.session_id)

    def _say(self, entry: _Entry, step: str, line: str) -> None:
        entry.landing.step, entry.landing.line = step, line
        self._keeper.tell(entry.session_id)

    def _finish(self, project: str, entry: _Entry) -> None:
        self._lines[project].remove(entry)
        self._keeper.live(entry.session_id).landing = None
        self._say_who_waits(project)
        self._keeper.tell(entry.session_id)

    async def _go(self, project: str, entry: _Entry, message: str) -> None:
        record = self._keeper.record_of(entry.session_id)
        if record is None:
            self._finish(project, entry)
            return
        entry.started = True
        try:
            if entry.stopped:
                return
            async with self._turns.setdefault(project, asyncio.Lock()):
                if self._keeper.checkpoints.is_restoring(project):
                    raise _NotLanded(words.RESTORE_IN_PROGRESS)
                await self._land(entry, record, message)
                record.landing_pending = False
        except git_merge.Clash:
            # Main has moved on after the last look, so the next one sees it.
            await self._keeper.look(entry.session_id, update_read_first=False)
            self._keeper.is_news(entry.session_id)
            record.landing_pending = False
        except (_NotLanded, GitProblem) as exc:
            logger.info("%s is not in main yet: %s", entry.session_id, exc)
            record.not_landed = _reason(exc)
            await self._keeper.look(entry.session_id, update_read_first=False)
            self._keeper.is_news(entry.session_id)
            record.landing_pending = False
        finally:
            if entry.stopped:
                record.landing_pending = False
            try:
                if not record.landing_pending:
                    await self._keeper.save(entry.session_id)
            finally:
                self._finish(project, entry)

    async def _land(self, entry: _Entry, record: WorkRecord, message: str) -> None:
        id, root = entry.session_id, record.root or record.folder
        branch = "main"

        def abort_if_excluded() -> dict[str, list[str]]:
            excluded = {path: list(ids) for path, ids in record.excluded_parts.items() if ids}
            if excluded:
                total = sum(len(ids) for ids in excluded.values())
                raise _NotLanded(words.part_excluded_reason(total, list(excluded)))
            return excluded

        for _ in range(_TRIES):
            facts = await self._look(id, update_read_first=False)
            branch = facts.target or branch
            if facts.clash:
                # Also a merge that is under way here. Committing it now would take both sides for decided.
                self._keeper.is_news(id)
                return
            abort_if_excluded()
            if not facts.open_files:
                await git_work.check_repositories(root, None if record.is_copy else record.touched)
            if facts.open_files:
                excluded = abort_if_excluded()
                self._say(entry, "commit", words.commits_files(facts.open_files))
                try:
                    await git_work.commit(
                        root, message, only=None if record.is_copy else record.touched, excluded_parts=excluded
                    )
                except git_work.NothingToCommit:
                    pass
                facts = await self._look(id)
            self._say(entry, "compare", words.compares_with(branch))
            if facts.clash or facts.is_in_main or not facts.files:
                self._keeper.is_news(id)
                return
            if facts.behind:
                self._say(entry, "take_in", words.takes_in(facts.behind, branch))
                try:
                    await git_merge.take_in(root, branch)
                except git_merge.Moved:
                    continue
                facts = await self._look(id)
            if facts.behind or facts.open_files or facts.target != branch:
                continue
            if facts.target_tip and facts.tip:
                await git_work.refuse_keys_in(root, facts.target_tip, facts.tip)
            checked = await self._checked(entry, facts)
            if checked is None:
                return
            if checked.tree != facts.tree or checked.tip != facts.tip:
                continue  # Someone has changed files in the meantime.
            if not checked.tip or not facts.target_tip:
                raise _NotLanded(words.COULD_NOT_LOOK)
            abort_if_excluded()
            self._say(entry, "merge", words.merges_into(branch))
            try:
                await git_merge.put_into(root, branch, facts.target_tip, checked.tip)
            except git_merge.Moved:
                continue
            self._say(entry, "prove", words.looks_for_every_line(branch))
            await self._look(id)
            self._keeper.is_news(id)
            return
        raise _NotLanded(words.kept_moving(branch))

    async def _look(self, session_id: str, *, update_read_first: bool = True) -> Facts:
        facts = await self._keeper.look(session_id, update_read_first=update_read_first)
        if facts is None or not facts.is_repo:
            raise _NotLanded(words.COULD_NOT_LOOK)
        return facts

    async def _checked(self, entry: _Entry, facts: Facts) -> Facts | None:
        """Once every chosen check has passed for exactly these files. `None` when one has failed,
        which is a state of its own."""
        self._keeper.live(entry.session_id).auto_fix_eligible = False
        session = await self._agent.db.get_session(entry.session_id)
        assert session is not None
        chosen = self._projects.of(self._keeper.project_of(session)).checks
        known = {result.check for result in facts.results}
        if left := [check for check in chosen if check.id not in known]:
            self._say(entry, "check", words.runs_checks(left[0].name, len(left) - 1))
            before = facts.tree
            await self._keeper.checker.run(session, left)
            facts = await self._look(entry.session_id)
            if facts.tree != before:
                return facts
        results = {result.check: result for result in facts.results}
        if any(check.id in results and results[check.id].state != "passed" for check in chosen):
            self._keeper.is_news(entry.session_id)
            return None
        for check in chosen:
            if check.id not in results:
                raise _NotLanded(words.said_nothing(check.name))
        if facts.tree:
            findings = await self._keeper.checker.guard(session, facts.tree, facts=facts)
            if findings is None:
                raise _NotLanded(words.COULD_NOT_LOOK)
            if any(finding.clear for finding in findings):
                self._keeper.is_news(entry.session_id)
                return None
        return facts


def _reason(problem: Exception) -> str:
    match problem:
        case git_merge.InTheWay():
            return words.open_changes_in(problem.files)
        case git_merge.Busy() | git_work.BothSides():
            return words.IN_THE_MIDDLE
        case git_merge.SameName():
            return words.differ_in_capitals(problem.files)
        case git_work.LooksSecret():
            return words.may_hold_secrets(problem.path)
    return str(problem).split("\n")[0]
