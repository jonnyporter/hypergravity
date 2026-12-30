"""Runs the checks that a person has chosen for a project: tests, types, lint, a build.

They run by themselves when a run of an agent ends with changes, and whenever a person asks. The
engine runs each one in a copy of the folder that is thrown away, so a result belongs to exactly
one content. What the results mean for the work is decided in work.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from . import git_run, words
from .db import utc_now
from .engine import Engine, EngineProblem
from .files.hiding import looks_secret, without_secrets
from .git_run import GitProblem
from .git_run import ask as git_ask
from .models import Asked, ProofSummary, SessionSummary
from .preview.proof import folder_tree_digest, proof_summary
from .projects import MAX_ROUNDS, ChosenCheck, Projects
from .tests_guard import Finding, compare
from .tests_guard.compare import _CODE, _HELPS, _SHELL, _is_test
from .tools import WorkspaceSecurityError, command_profile
from .week_report import CheckEventDraft, WeekStore
from .work import RepoRecord
from .work import (
    IDLE_ROUNDS,
    Checking,
    CheckResult,
    Facts,
    GuardFinding,
    WorkRecord,
    active_guard_findings,
    has_unseen_proof_changes,
    said_by,
)

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_agreed import WorkAgreed
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_MOST_OUTPUT = 8000
# So long nobody has changed a file by hand when checks begin.
_QUIET = 10.0
_MAX_GUARD_BLOB_BYTES = 2 * 1024 * 1024
_MAX_UNCHANGED_TEST_BYTES = 16 * 1024 * 1024
_HEAP_MOST_FILES = 500
_HEAP_MOST_BYTES = 100_000_000
_HEAP_TOOL_FOLDERS = frozenset({
    ".build", ".cache", ".dart_tool", ".gradle", ".mypy_cache", ".next", ".nuxt", ".pytest_cache", ".ruff_cache",
    ".svelte-kit", ".terraform", ".tox", ".turbo", ".venv", "DerivedData", "Pods", "__pycache__", "bower_components",
    "build", "coverage", "dist", "node_modules", "out", "target", "vendor", "venv",
})
_ZERO_OID = re.compile(rb"^0+$")
_NO_AUTO_FIX_REASONS = ("no_program", "no_folder", "time", "old", "stopped")


class CheckProblem(RuntimeError):
    """Why something with the checks cannot be done, in words for the person."""


class WrittenCheck(BaseModel):
    """A command that a person wrote."""

    command: str = Field(min_length=1, max_length=2000)
    name: str | None = Field(default=None, max_length=80)
    folder: str = Field(default="", max_length=400)


class ListedResult(BaseModel):
    """How a check stands."""

    state: Literal["waiting", "running", "passed", "failed", "stopped", "old"]
    line: str
    # Files have changed since.
    is_old: bool = False
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    seconds: float | None = None
    # When it ended, or when it began while it runs.
    at: str | None = None
    first_failure: str | None = None
    # The names of the tests that failed, 20 at most, where the tool tells them.
    failures: list[str] = Field(default_factory=list)
    # Why there are no tests: it took too long, or its program or folder is not there.
    reason: str | None = None
    where: Literal["copy", "folder"] | None = None
    # What it has written so far, or the end of it.
    output: str = ""


class ListedCheck(ChosenCheck):
    # A person wrote it. The others were found in the project.
    is_ours: bool = False
    is_chosen: bool = False
    result: ListedResult | None = None


class CheckList(BaseModel):
    checks: list[ListedCheck]
    # They run after every run with changes.
    by_itself: bool
    rounds: int = MAX_ROUNDS
    guard_findings: list[GuardFinding] = Field(default_factory=list)
    proof: ProofSummary | None = None


class WorkChecker:
    def __init__(
        self,
        agent: AgentRunner,
        engine: Engine,
        projects: Projects,
        keeper: WorkKeeper,
        agreed: WorkAgreed | None = None,
        week_store: WeekStore | None = None,
    ) -> None:
        from .work_agreed import WorkAgreed as _WorkAgreed

        self._agent = agent
        self._engine = engine
        self._projects = projects
        self._keeper = keeper
        self._agreed = agreed or _WorkAgreed(agent, projects, keeper)
        self._week_store = week_store
        self._recorded_guards: dict[str, tuple[str, tuple[str, ...]]] = {}
        self._rounds: dict[str, asyncio.Task[None]] = {}
        # Sessions whose checks begin once a person has stopped typing.
        self._waiting: dict[str, list[ChosenCheck]] = {}
        self.on_check_failed: Callable[..., Any] | None = None

    # What there is, and what of it counts

    async def listed(self, session: SessionSummary) -> CheckList:
        found = await self.listed_in(self._keeper.project_of(session), session.workspace_path)
        live = self._keeper.live(session.id)
        for check in found.checks:
            if blocked := live.not_started.get(check.id):
                check.result = _shown(check, blocked, None, is_old=False)
        if run := live.checking:
            for check in found.checks:
                if any(check.id == one.id for one in run.open_ones):
                    is_waiting = check.id in run.waiting
                    check.result = ListedResult(
                        state="waiting" if is_waiting else "running", at=run.at or None, output=run.output.get(check.id, ""),
                        line=words.WAITS_FOR_CHECKS if is_waiting else words.runs_checks(check.name, 0),
                    )  # fmt: skip
        record = self._keeper.record_of(session.id)
        found.guard_findings = active_guard_findings(record)
        found.proof = await self.proof_for(session)
        return found

    async def proof_for(self, session: SessionSummary) -> ProofSummary | None:
        record = self._keeper.record_of(session.id)
        if record is None or record.proof is None or not record.proof.has_proof:
            return None
        live = self._keeper.live(session.id)
        has_tracked = bool(record.proof.after_tree or record.proof.recording_tree)
        unseen_changes = has_tracked and has_unseen_proof_changes(
            record,
            unseen_count=len(live.unseen),
            is_looking=bool(live.is_looking),
        )
        current_tree = (
            None if unseen_changes or not has_tracked else await self.current_tree_for_proof(session, record)
        )
        summary = proof_summary(session.id, record.proof, current_tree=current_tree)
        if summary is not None and unseen_changes:
            summary = summary.model_copy(update={"is_stale": True})
        return summary

    async def listed_in(self, root: str, folder: str) -> CheckList:
        """What can be run in one of the folders of a project, and how it went there."""
        project = self._projects.of(root)
        chosen = {check.id: check for check in project.checks}
        answer = await self._ask("checks", path=folder)
        found = [ListedCheck(**entry, is_chosen=entry["id"] in chosen) for entry in answer["checks"]]
        for check, entry in zip(found, answer["checks"], strict=True):
            if last := entry.get("last"):
                check.result = _shown(check, CheckResult(**last), last.get("output"), is_old=not entry.get("is_current"))
        known = {check.id for check in found}
        gone = [ListedCheck(**check.model_dump(), is_chosen=True) for check in project.checks if check.id not in known]
        return CheckList(checks=[*gone, *found], by_itself=bool(chosen) and project.checks_by_itself, rounds=project.rounds)

    async def choose(self, session: SessionSummary, wanted: list[str | WrittenCheck]) -> list[ChosenCheck]:
        return await self.choose_in(self._keeper.project_of(session), session.workspace_path, wanted)

    async def resolve_in(
        self,
        root: str,
        folder: str,
        wanted: list[str | WrittenCheck],
        *,
        scrub_name: Callable[[str], str] | None = None,
    ) -> list[ChosenCheck]:
        """Resolves and saves written checks in the engine without changing the project yet."""
        known = {check.id: check for check in (await self.listed_in(root, folder)).checks}
        chosen: dict[str, ChosenCheck] = {}
        for entry in wanted:
            if isinstance(entry, WrittenCheck):
                saved = await self._ask("save_check", path=folder, **entry.model_dump())
                if scrub_name is not None and isinstance(saved.get("name"), str):
                    saved = {**saved, "name": scrub_name(saved["name"])}
                chosen[saved["id"]] = ChosenCheck(**saved)
            elif entry in known:
                picked = known[entry].model_dump()
                if scrub_name is not None:
                    picked["name"] = scrub_name(picked["name"])
                chosen[entry] = ChosenCheck(**picked)
            else:
                raise CheckProblem(words.NO_SUCH_CHECK)
        return list(chosen.values())

    async def choose_in(
        self,
        root: str,
        folder: str,
        wanted: list[str | WrittenCheck],
        *,
        scrub_name: Callable[[str], str] | None = None,
    ) -> list[ChosenCheck]:
        """These and no others count for the project from now on."""
        chosen = await self.resolve_in(root, folder, wanted, scrub_name=scrub_name)
        await self._projects.change(root, checks=[check.model_dump() for check in chosen])
        self._keeper.tell_project(root)
        return chosen

    # Running

    async def listed_repo(self, sid: str, repo: RepoRecord) -> CheckList:
        listed = await self.listed_in(repo.path, repo.folder)
        run = self._keeper.live(sid).repo_checks.get(repo.id)
        results = {result.check: result for result in repo.facts.results} if repo.facts else {}
        for check in listed.checks:
            if run and check.id in {one.id for one in run.open_ones}:
                check.result = ListedResult(
                    state="waiting" if check.id in run.waiting else "running", at=run.at or None,
                    output=run.output.get(check.id, ""), line=words.runs_checks(check.name, 0),
                )
            elif (result := results.get(check.id)) and (check.result is None or result.state == "blocked"):
                check.result = _shown(check, result, None, is_old=False)
        return listed

    async def start_multi(
        self, session: SessionSummary, repo: str | None, only: str | None, *, automatic: bool = False
    ) -> None:
        sid = session.id
        record = self._keeper.records[sid]
        if not record.is_copy or sid in self._rounds or sid in self._keeper.multi.tasks or self._agent.is_running(sid):
            raise CheckProblem(words.CHECKS_ARE_RUNNING)
        await self._keeper.refresh_repos(sid, record)
        choices = {}
        for r in record.repos:
            if not r.folder or r.read_only or r.kind == "plain" or (repo and repo != r.id):
                continue
            project = self._projects.of(r.path)
            if automatic and not project.checks_by_itself:
                continue
            checks = [c for c in project.checks if only is None or c.id == only]
            if checks and r.facts and (r.facts.files or r.facts.commits):
                choices[r.id] = Checking(checks=checks)
        if not choices:
            raise CheckProblem(words.NO_CHECKS_CHOSEN)
        if sid in self._rounds:
            raise CheckProblem(words.CHECKS_ARE_RUNNING)
        live = self._keeper.live(sid)
        live.repo_checks = choices
        live.checking = next(iter(choices.values()))
        live.checks_were_stopped = False

        async def run_all() -> None:
            try:
                await self._agent.nets.begin(sid, *(p for r in record.repos for p in (r.path, r.folder) if p))
                for r in record.repos:
                    if checking := choices.get(r.id):
                        live.checking = checking
                        sub = session.model_copy(update={"workspace_path": r.folder})
                        tree = r.facts.tree if r.facts else None
                        for check in checking.checks:
                            await self._one(sub, checking, check)
                        blocked = {k: c for k, c in checking.ended.items() if c.state == "blocked"}
                        live.blocked_checks[r.id] = (tree, blocked)
                        if only is None and all(c.state == "passed" for c in checking.ended.values()):
                            await self._keeper.multi.resolved(sid, r.id, checks=True)
            finally:
                await self._keeper.refresh_repos(sid, record)

        task = self._rounds[sid] = self._keeper.in_background(run_all())

        def done(_: object) -> None:
            if self._rounds.get(sid) is task:
                del self._rounds[sid]
                live.repo_checks = {}
                live.checking = None
                self._keeper.tell(sid)

        task.add_done_callback(done)
        self._keeper.tell(sid)

    async def start(self, session: SessionSummary, only: str | None = None) -> None:
        if (record := self._keeper.record_of(session.id)) and len(record.repos) >= 2:
            await self.start_multi(session, None, only)
            return
        """Those of the chosen ones that have not passed, all of them if they have, or one of the
        list. What they say comes later."""
        if session.id in self._rounds:
            raise CheckProblem(words.CHECKS_ARE_RUNNING)
        if only is not None:
            checks = [ChosenCheck(**check.model_dump()) for check in (await self.listed(session)).checks if check.id == only]
            if not checks:
                raise CheckProblem(words.NO_SUCH_CHECK)
        else:
            chosen = self._projects.of(self._keeper.project_of(session)).checks
            if not chosen:
                raise CheckProblem(words.NO_CHECKS_CHOSEN)
            facts = self._keeper.facts_of(session.id)
            passed = {result.check for result in facts.results if result.state == "passed"} if facts else set()
            checks = [check for check in chosen if check.id not in passed] or chosen
        self._keeper.live(session.id).auto_fix_eligible = False
        self._begin(session, Checking(checks=checks))

    async def run(self, session: SessionSummary, checks: list[ChosenCheck]) -> None:
        """Runs them now, and waits for what they say."""
        self.drop(session.id)
        self._keeper.live(session.id).auto_fix_eligible = False
        self._begin(session, Checking(checks=checks))
        task = self._rounds[session.id]
        try:
            await asyncio.wait([task])
        except asyncio.CancelledError:
            task.cancel()
            raise

    async def stop(self, session_id: str) -> None:
        """Because a person said so."""
        live = self._keeper.live(session_id)
        live.auto_fix_eligible = False
        if live.checking is None and session_id not in self._waiting:
            return
        live.checks_were_stopped = True
        if task := self.drop(session_id):
            await asyncio.wait([task])

    def drop(self, session_id: str) -> asyncio.Task[None] | None:
        """What they would say is of no use any more."""
        self._waiting.pop(session_id, None)
        self._keeper.live(session_id).checking = None
        task = self._rounds.pop(session_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        return task

    def after_run(self, session_id: str, project: str | None) -> Checking | None:
        """What is to run now that an agent has ended, probably with changes."""
        live, chosen = self._keeper.live(session_id), self._projects.of(project or "")
        is_wanted, live.checks_follow = live.checks_follow or chosen.checks_by_itself, False
        if is_wanted and chosen.checks and self._engine.is_there:
            live.auto_fix_eligible = True
            return Checking(checks=chosen.checks)
        live.auto_fix_eligible = False
        return None

    def after_typing(self, session_id: str, project: str | None) -> None:
        """What runs is about files that are other ones now. It runs again once the person has stopped."""
        live, chosen = self._keeper.live(session_id), self._projects.of(project or "")
        live.auto_fix_eligible = False
        if self._agent.is_running(session_id) or live.landing is not None:
            return  # The end of the run or of the landing has checks of its own.
        was_running = live.checking.checks if live.checking is not None else []
        checks = chosen.checks if chosen.checks_by_itself else was_running
        if session_id in self._waiting and live.checking is None:
            return
        self.drop(session_id)
        if checks and self._engine.is_there:
            checks = list(checks)
            self._waiting[session_id] = checks
            self._keeper.in_background(self._after_quiet(session_id, checks))

    async def _after_quiet(self, session_id: str, checks: list[ChosenCheck]) -> None:
        await self._quiet(session_id)
        # From here on a change needs a wait of its own, also one that we hear about late.
        if self._waiting.get(session_id) is not checks:
            return  # Stopped or replaced while waiting for typing to end.
        del self._waiting[session_id]
        live = self._keeper.live(session_id)
        if self._agent.is_running(session_id) or live.checking is not None or live.landing is not None:
            return
        live.checking = checking = Checking(checks=checks)
        await self._keeper.look(session_id)
        await self.go_on(session_id, checking)

    async def _quiet(self, session_id: str) -> bool:
        """Until the person has stopped typing for a while. Whether that took any time."""
        live, has_waited = self._keeper.live(session_id), False
        while (left := live.typed_at + _QUIET - time.monotonic()) > 0:
            has_waited = True
            await asyncio.sleep(left)
        return has_waited

    async def go_on(self, session_id: str, checking: Checking) -> None:
        """The agent has ended and its folder was looked at. Runs what has no result for this content."""
        if await self._quiet(session_id):
            await self._keeper.look(session_id)
        live, facts = self._keeper.live(session_id), self._keeper.facts_of(session_id)
        session = await self._agent.db.get_session(session_id)
        if live.checking is not checking:
            return
        live.checking = None
        # With a clash the content will be another one soon.
        if session is None or facts is None or not facts.is_repo or not facts.files or facts.clash or facts.is_in_main:
            live.auto_fix_eligible = False
            return
        done = {result.check for result in facts.results if result.check not in live.not_started}
        if left := [check for check in checking.checks if check.id not in done]:
            self._begin(session, Checking(checks=left))
            return
        if not facts.tree:
            live.auto_fix_eligible = False
            return
        record = self._keeper.record_of(session_id)
        if record is None or record.guard_tree != facts.tree:
            refreshed = await self._keeper.look(session_id, run_guard=True)
            if refreshed is not None:
                facts = refreshed
        if live.checking is not None or self._agent.is_running(session_id) or not facts.tree:
            live.auto_fix_eligible = False
            return
        chosen_ids = {check.id for check in checking.checks}
        cached = Checking(
            checks=checking.checks,
            ended={result.check: result for result in facts.results if result.check in chosen_ids},
        )
        if live.auto_fix_eligible:
            await self._record_failures(session, facts, cached)
        if not live.checks_were_stopped:
            self._keeper.in_background(self._emit_check_failed(session, facts, cached))
        await self._maybe_auto_fix(session, facts, cached)

    def _begin(self, session: SessionSummary, checking: Checking) -> None:
        live = self._keeper.live(session.id)
        live.checking, live.checks_were_stopped, checking.at = checking, False, utc_now()
        task = self._rounds[session.id] = self._keeper.in_background(self._round(session, checking))

        def ended(_: object) -> None:
            if self._rounds.get(session.id) is task:
                del self._rounds[session.id]

        task.add_done_callback(ended)
        self._keeper.tell(session.id)

    async def _round(self, session: SessionSummary, checking: Checking) -> None:
        live = self._keeper.live(session.id)
        try:
            if not self._agent.nets.knows(session.id):  # What a check prints can have a value of `.env` in it.
                candidates = (
                    (session.workspace_path, session.copy_of)
                    if session.copy_of and session.copy_of != session.workspace_path
                    else (session.workspace_path,)
                )
                if folders := tuple(folder for folder in candidates if os.path.isdir(folder)):
                    await self._agent.nets.begin(session.id, *folders)
            await asyncio.gather(*(self._one(session, checking, check) for check in checking.checks))
            # A check refused before launch has no result in the engine.
            for key, result in checking.ended.items():
                if result.state == "blocked" and not result.tree:
                    live.not_started[key] = result
                else:
                    live.not_started.pop(key, None)
            self._keeper.is_news(session.id)
            facts = await self._keeper.look(session.id, run_guard=True)
            await self._record_week_events(session, facts, checking)
            if facts is not None and facts.is_repo and facts.tree:
                await self._record_failures(session, facts, checking)
                self._keeper.in_background(self._emit_check_failed(session, facts, checking))
                await self._maybe_auto_fix(session, facts, checking)
            else:
                live.auto_fix_eligible = False
        finally:
            if live.checking is checking:
                live.checking = None
            self._keeper.tell(session.id)

    async def _one(self, session: SessionSummary, checking: Checking, check: ChosenCheck) -> None:
        def heard(event: str, text: str) -> None:
            if event == "output":
                checking.output[check.id] = (checking.output.get(check.id, "") + text)[-_MOST_OUTPUT:]
                told = {"type": "check_output", "check": check.id, "text": text}
                self._keeper.in_background(self._agent.broadcaster.broadcast(session.id, told))
                return
            (checking.waiting.add if event == "waiting" else checking.waiting.discard)(check.id)
            self._keeper.tell(session.id)

        # It may do what the commands of the session may do, and write only into its copy.
        try:
            answer = await self._engine.ask(
                "run_check", limit=None, on_event=heard, path=session.workspace_path, check=check.id, name=check.name,
                command=check.command, folder=check.folder, sandbox=command_profile(session.sandbox_policy),
            )  # fmt: skip
        except (EngineProblem, WorkspaceSecurityError) as exc:
            # The name can be the whole command. The engine may repeat it too.
            logger.warning("A project check could not start (%s)", type(exc).__name__)
            checking.waiting.discard(check.id)
            answer = {"check": check.id, "name": check.name, "state": "blocked"}
        checking.ended[check.id] = CheckResult(**answer)
        self._keeper.tell(session.id)

    async def _ask(self, what: str, **given: Any) -> dict[str, Any]:
        try:
            return await self._engine.ask(what, **given)
        except EngineProblem as exc:
            raise CheckProblem(str(exc)) from exc

    # Guarding tests and automatic fix rounds

    async def compute_guard(
        self, session: SessionSummary, record: WorkRecord, tree: str, *, facts: Facts | None = None
    ) -> list[GuardFinding] | None:
        """Compares test files from `record.start` (or merged `target_tip`) to `tree` and returns scrubbed findings."""
        candidates = (
            (session.workspace_path, session.copy_of)
            if session.copy_of and session.copy_of != session.workspace_path
            else (session.workspace_path,)
        )
        folders = tuple(folder for folder in candidates if os.path.isdir(folder))
        if not folders:
            return None
        try:
            await self._agent.nets.begin(session.id, *folders)
        except (OSError, TimeoutError, GitProblem) as exc:
            logger.warning("tests_guard could not initialize secret net (%s)", type(exc).__name__)
            return None
        if record.start in (None, ""):
            return []
        root = record.root or record.folder or session.workspace_path
        only = None if record.is_copy else set(record.touched)
        if only is not None and not only:
            return []
        if facts is None and record.facts is not None and record.facts.tree == tree:
            facts = record.facts
        try:
            before_ref = await _guard_base(root, record, facts)
            before, after = await _load_guard_blobs(root, before_ref, tree, only)
        except (OSError, TimeoutError, GitProblem) as exc:
            logger.warning("tests_guard could not read tree snapshots (%s)", type(exc).__name__)
            return None
        if not before and not after:
            return []
        task = await self._guard_task(session.id, record)
        report = await asyncio.to_thread(compare, before, after, task)
        scrub = lambda text: str(self._agent.nets.out_of(session.id, text))
        # A second edit in the same test file renews the notice even if the assertion stayed put.
        found = [_guard_finding(finding, scrub) for finding in report.findings]
        versions: dict[str, str] = {}
        for raw, item in zip(report.findings, found, strict=True):
            if raw.path not in versions:
                versions[raw.path] = hashlib.sha256(after.get(raw.path, b"")).hexdigest()[:16]
            item.id += versions[raw.path]
        return found

    async def guard(
        self, session: SessionSummary, tree: str, *, facts: Facts | None = None
    ) -> list[GuardFinding] | None:
        """Runs `tests_guard` for `tree` and stores `guard_tree` and `guard_findings`, or returns `None` on failure."""
        record = self._keeper.record_of(session.id)
        if record is None or not tree:
            return None
        guard_input = (record.start, record.is_copy, tuple(record.touched))
        findings = await self.compute_guard(session, record, tree, facts=facts)
        if findings is None:
            return None
        if (
            self._keeper.record_of(session.id) is not record
            or (record.start, record.is_copy, tuple(record.touched)) != guard_input
        ):
            return None
        record.guard_tree = tree
        record.guard_findings = findings
        await self._keeper.save(session.id)
        await self._record_guard_events(session, tree, findings)
        self._keeper.tell(session.id)
        return findings

    def _week_store_for(self) -> WeekStore | None:
        db = getattr(self._agent, "db", None)
        if db is None or not callable(getattr(db, "_run_write", None)):
            return None
        if self._week_store is None or self._week_store._db is not db:
            self._week_store = WeekStore(db)
        return self._week_store

    async def _record_week_events(
        self, session: SessionSummary, facts: Facts | None, checking: Checking
    ) -> None:
        store = self._week_store_for()
        if store is None:
            return
        round_at = _round_timestamp(checking, utc_now())
        drafts: list[CheckEventDraft] = []
        for check in checking.checks:
            result = checking.ended.get(check.id)
            if result is None:
                continue
            failed_count = max(int(result.failed or 0), 1) if result.state == "failed" else 0
            # Stamp every event in the round with the round completion time so concurrent
            # checks in one round never look like a later fix round.
            drafts.append(
                CheckEventDraft(
                    check_name=check.name or result.name,
                    state=result.state,
                    failed_count=failed_count,
                    guard_kind=None,
                    clear=False,
                    at=round_at,
                )
            )
        guard_update: tuple[str, tuple[str, ...]] | None = None
        if facts is not None and facts.is_repo and facts.tree:
            record = self._keeper.record_of(session.id)
            if record is not None and record.guard_tree == facts.tree:
                if not record.guard_findings:
                    self._recorded_guards.pop(session.id, None)
                else:
                    key = _guard_snapshot_key(facts.tree, record.guard_findings)
                    if self._recorded_guards.get(session.id) != key:
                        drafts.extend(_guard_event_drafts(record.guard_findings, round_at))
                        guard_update = key
        if not drafts:
            return
        extra = tuple(
            dict.fromkeys(
                path for path in (session.workspace_path, session.copy_of) if path and os.path.isdir(path)
            )
        )
        try:
            await store.record_check_events(
                session_id=session.id,
                project=self._keeper.project_of(session),
                events=drafts,
                extra_folders=extra,
                nets=getattr(self._agent, "nets", None),
            )
        except Exception as exc:
            logger.warning("Could not record week check events (%s)", type(exc).__name__)
            return
        if guard_update is not None:
            self._recorded_guards[session.id] = guard_update

    async def _record_guard_events(
        self, session: SessionSummary, tree: str, findings: list[GuardFinding]
    ) -> None:
        if not findings:
            self._recorded_guards.pop(session.id, None)
            return
        store = self._week_store_for()
        if store is None:
            return
        key = _guard_snapshot_key(tree, findings)
        if self._recorded_guards.get(session.id) == key:
            return
        extra = tuple(
            dict.fromkeys(
                path for path in (session.workspace_path, session.copy_of) if path and os.path.isdir(path)
            )
        )
        try:
            await store.record_check_events(
                session_id=session.id,
                project=self._keeper.project_of(session),
                events=_guard_event_drafts(findings, utc_now()),
                extra_folders=extra,
                nets=getattr(self._agent, "nets", None),
            )
        except Exception as exc:
            logger.warning("Could not record tests_guard week events (%s)", type(exc).__name__)
            return
        self._recorded_guards[session.id] = key

    async def _guard_task(self, session_id: str, record: WorkRecord) -> str:
        if record.agreed is not None and record.agreed.goal.strip():
            return record.agreed.goal.strip()
        return await self._agent.db.first_user_text(session_id)

    async def _record_failures(self, session: SessionSummary, facts: Facts, checking: Checking) -> None:
        from .work_agreed import AgreedMissing

        bad = [result for result in checking.ended.values() if result.state in ("failed", "blocked")]
        if not bad:
            return
        check_map = {check.id: check for check in checking.checks}
        if len(bad) == 1 and bad[0].check in check_map:
            reason = said_by(check_map[bad[0].check], bad[0])
            summary = bad[0].first_failure or reason
        elif any(result.is_counted for result in bad):
            failed_count = sum(max(result.failed, 1) for result in bad)
            passed_count = sum(result.passed if result.is_counted else int(result.state == "passed") for result in checking.ended.values())
            reason = words.checks_failed(failed_count, passed_count + failed_count)
            names = ", ".join(check_map[result.check].name for result in bad[:3] if result.check in check_map)
            summary = next((result.first_failure for result in bad if result.first_failure), names or reason)
        else:
            first_name = check_map[bad[0].check].name if bad[0].check in check_map else bad[0].name
            reason = words.check_failed(first_name, len(bad) - 1)
            names = ", ".join(check_map[result.check].name for result in bad[:3] if result.check in check_map)
            summary = next((result.first_failure for result in bad if result.first_failure), names or reason)
        record = self._keeper.record_of(session.id)
        files = list(record.touched) if record is not None and record.touched else list(facts.paths[:20])
        try:
            await self._agreed.record_failed_try(
                session,
                summary=summary,
                reason=reason,
                files=files,
                kind="check",
            )
        except AgreedMissing:
            return

    def _scrub_check_text(self, session_id: str, text: str | None) -> str | None:
        if text is None:
            return None
        cleaned = text
        nets = getattr(self._agent, "nets", None)
        if nets is not None:
            try:
                # Nets.out_of also applies helper-wide global secrets when nets.knows(session_id) is false.
                cleaned = str(nets.out_of(session_id, cleaned))
            except Exception as exc:
                logger.warning("Could not scrub check text: %s", type(exc).__name__)
        return without_secrets(cleaned)

    async def _emit_check_failed(
        self, session: SessionSummary, facts: Facts | None, checking: Checking
    ) -> None:
        callback = self.on_check_failed
        if callback is None or facts is None:
            return
        if await self._keeper.is_rule_session_async(session.id):
            return
        live = self._keeper.live(session.id)
        if live.checks_were_stopped:
            return
        bad = [result for result in checking.ended.values() if result.state in ("failed", "blocked")]
        if not bad:
            return
        record = self._keeper.record_of(session.id)
        project = self._keeper.project_of(session)
        branch = facts.branch if facts is not None else None
        target = (
            (facts.target if facts is not None and facts.target else None)
            or (record.target if record is not None else None)
        )
        is_copy = bool(record.is_copy) if record is not None else bool(session.is_in_copy)
        failed_checks = [
            {
                "check": result.check,
                "name": self._scrub_check_text(session.id, result.name) or "",
                "state": result.state,
                "failed": result.failed,
                "reason": result.reason,
                "first_failure": self._scrub_check_text(session.id, result.first_failure),
            }
            for result in bad
        ]
        try:
            outcome = callback(
                project=project,
                branch=branch,
                target=target,
                session_id=session.id,
                is_copy=is_copy,
                tree=facts.tree if facts is not None else None,
                target_tip=facts.target_tip if facts is not None else None,
                failed_checks=failed_checks,
            )
            if asyncio.iscoroutine(outcome):
                await outcome
        except Exception as exc:
            logger.warning("check_failed trigger callback failed: %s", type(exc).__name__)

    async def _maybe_auto_fix(self, session: SessionSummary, facts: Facts, checking: Checking) -> None:
        live = self._keeper.live(session.id)
        record = self._keeper.record_of(session.id)
        if not live.auto_fix_eligible or live.checks_were_stopped or record is None:
            live.auto_fix_eligible = False
            return
        fresh = await self._agent.db.get_session(session.id)
        if fresh is None or fresh.agent_mode in ("ask", "plan"):
            live.auto_fix_eligible = False
            return
        session = fresh
        record = self._keeper.record_of(session.id)
        if not live.auto_fix_eligible or live.checks_were_stopped or record is None:
            live.auto_fix_eligible = False
            return
        if record.facts is not facts:
            return  # A later check or edit superseded this result.
        project = self._projects.of(self._keeper.project_of(session))
        chosen = {check.id: check for check in project.checks}
        bad = [result for result in facts.results if result.check in chosen and result.state != "passed"]
        eligible = (
            project.rounds > 0
            and session.agent_mode not in ("ask", "plan")
            and record.limit is None
            and bool(facts.tree)
            and record.guard_tree == facts.tree
            and not any(finding.clear for finding in active_guard_findings(record))
            and not facts.clash
            and not facts.is_in_main
            and not self._agent.is_running(session.id)
            and bool(bad)
            and all(_can_auto_fix_result(result) for result in bad)
            and all(_can_auto_fix_result(result) for result in checking.ended.values())
        )
        if not eligible:
            live.auto_fix_eligible = False
            return
        mark, failures = _failure_mark(bad)
        is_closer = mark not in record.fix_seen or failures < record.fix_best
        idle = 0 if record.fix_round == 0 or is_closer else record.fix_idle + 1
        if idle >= IDLE_ROUNDS:
            record.fix_idle = idle
            live.auto_fix_eligible = False
            await self._keeper.save(session.id)
            return
        failed = [
            words.failed_check(
                chosen[result.check].command, chosen[result.check].folder, result.failed if result.is_counted else 0,
                result.failed + result.passed if result.is_counted else 0, result.first_failure,
            )
            for result in bad
        ]  # fmt: skip
        findings = _guard_notes(active_guard_findings(record))
        prev_round, prev_tree = record.fix_round, record.fix_tree
        prev_progress = (record.fix_idle, record.fix_seen, record.fix_best)
        prev_follow, prev_eligible = live.checks_follow, live.auto_fix_eligible
        record.fix_round += 1
        record.fix_tree = facts.tree
        is_first = record.fix_round == 1
        record.fix_idle = idle
        record.fix_seen = [mark] if is_first else [*record.fix_seen[-49:], mark]
        record.fix_best = failures if is_first else min(record.fix_best, failures)
        attempted_round, attempted_tree = record.fix_round, record.fix_tree
        live.checks_follow = True
        live.auto_fix_eligible = True
        asked = Asked(do="fix_checks", round=record.fix_round, auto=True)
        message = words.fix_checks_message(failed, findings or None, record.fix_round)
        await self._keeper.save(session.id)
        # Drop our task handle before handle_user_message enters before_message in a gather child task,
        # otherwise checker.drop would cancel this coroutine mid-launch and strand active_run_id.
        if self._rounds.get(session.id) is asyncio.current_task():
            self._rounds.pop(session.id, None)
        try:
            with self._keeper.sending(session.id, asked) as send:
                await self._agent.handle_user_message(session.id, message, asked=asked)
        except Exception:
            if (
                self._keeper.record_of(session.id) is record
                and record.fix_round == attempted_round
                and record.fix_tree == attempted_tree
            ):
                record.fix_round, record.fix_tree = prev_round, prev_tree
                record.fix_idle, record.fix_seen, record.fix_best = prev_progress
                live.checks_follow, live.auto_fix_eligible = prev_follow, prev_eligible
                await self._keeper.save(session.id)
            raise
        if (
            send.failed
            and not send.started
            and self._keeper.record_of(session.id) is record
            and record.fix_round == attempted_round
            and record.fix_tree == attempted_tree
        ):
            record.fix_round, record.fix_tree = prev_round, prev_tree
            record.fix_idle, record.fix_seen, record.fix_best = prev_progress
            live.checks_follow, live.auto_fix_eligible = prev_follow, False
            await self._keeper.save(session.id)

    # Letting the agent fix it

    async def fix(self, session: SessionSummary) -> None:
        """Tells the agent what failed, as a message that the person can read. One round, and the
        checks run after it."""
        chosen = {check.id: check for check in self._projects.of(self._keeper.project_of(session)).checks}
        record = self._keeper.record_of(session.id)
        facts = record.facts if record is not None else None
        failed = [
            words.failed_check(
                chosen[result.check].command, chosen[result.check].folder, result.failed if result.is_counted else 0,
                result.failed + result.passed if result.is_counted else 0, result.first_failure,
            )
            for result in (facts.results if facts else ())
            if result.check in chosen and result.state != "passed"
        ]  # fmt: skip
        if record and len(record.repos) >= 2:
            if session.id in self._keeper.multi.tasks:
                raise CheckProblem(words.NOT_OFFERED)
            failed.clear()
            latest = self._keeper.multi.latest.get(session.id)
            for r in record.repos:
                if not r.folder or r.read_only or not r.facts:
                    continue
                selected = self._projects.of(r.path).checks
                bad = {result.check for result in r.facts.results if result.state != "passed"}
                for check in selected:
                    if check.id in bad or latest and r.id in latest.failed_check_repos:
                        failed.append(words.failed_check(check.command, os.path.join(r.rel_path, check.folder or ""), 0, 0, None))
            failed = [self._keeper._scrub_text(session.id, line) for line in failed]
        findings = _guard_notes(active_guard_findings(record))
        if not failed and not findings:
            raise CheckProblem(words.NOT_OFFERED)
        self._keeper.live(session.id).checks_follow = True
        asked = Asked(do="fix_checks")
        message = words.fix_checks_message(failed, findings or None)
        with self._keeper.sending(session.id, asked):
            await self._agent.handle_user_message(session.id, message, asked=asked)

    async def current_tree_for_proof(self, session: SessionSummary, record: WorkRecord) -> str | None:
        proof = record.proof
        facts = record.facts
        if facts is not None:
            if not facts.is_repo:
                return await asyncio.to_thread(folder_tree_digest, session.workspace_path)
            if facts.tree:
                return facts.tree
            return await self._ask_engine_tree(session, record)
        has_dir = proof is not None and any(
            tree and tree.startswith("dir:")
            for tree in (proof.after_tree, proof.recording_tree)
        )
        if has_dir:
            return await asyncio.to_thread(folder_tree_digest, session.workspace_path)
        if not os.path.isdir(session.workspace_path):
            return None
        if await git_ask(session.workspace_path, "rev-parse", "--show-toplevel") is None:
            return await asyncio.to_thread(folder_tree_digest, session.workspace_path)
        return await self._ask_engine_tree(session, record)

    async def _ask_engine_tree(self, session: SessionSummary, record: WorkRecord) -> str | None:
        if not self._engine.is_there:
            return None
        folder = record.folder or session.workspace_path
        if not folder or not os.path.isdir(folder):
            return None
        asked: dict[str, Any] = {"path": folder}
        if record.target is not None:
            asked["target"] = record.target
        if record.start is not None:
            asked["from"] = record.start
        if not record.is_copy and record.touched:
            asked["files"] = list(record.touched)
        try:
            answer = await self._engine.ask("facts", limit=5, **asked)
        except EngineProblem as exc:
            logger.info("Could not read proof tree for %s: %s", session.id, exc)
            return None
        if not isinstance(answer, dict):
            return None
        if answer.get("is_repo") is False:
            return await asyncio.to_thread(folder_tree_digest, session.workspace_path)
        tree = answer.get("tree")
        return tree if isinstance(tree, str) and tree else None


def _failure_mark(bad: list[CheckResult]) -> tuple[str, int]:
    """What the checks said, without the numbers that differ on every run, and how much failed."""
    said = [
        [r.check, r.state, r.failed, sorted(r.failures or []) or [re.sub(r"\d+", "", r.first_failure or "")]]
        for r in sorted(bad, key=lambda r: r.check)
    ]
    mark = hashlib.sha256(json.dumps(said).encode("utf-8", "replace")).hexdigest()[:16]
    return mark, sum(max(1, r.failed) for r in bad)


def _can_auto_fix_result(result: CheckResult) -> bool:
    if result.state == "passed":
        return True
    if result.state in ("blocked", "old", "stopped"):
        return False
    return result.reason not in _NO_AUTO_FIX_REASONS


def _parse_iso_utc(raw: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _round_timestamp(checking: Checking, fallback: str) -> str:
    stamps = [
        (parsed, raw)
        for result in checking.ended.values()
        if (raw := result.ended_at or result.started_at) and (parsed := _parse_iso_utc(raw)) is not None
    ]
    if not stamps:
        return fallback
    return max(stamps, key=lambda item: item[0])[1]


def _guard_snapshot_key(tree: str, findings: list[GuardFinding]) -> tuple[str, tuple[str, ...]]:
    return (tree, tuple(sorted(finding.id for finding in findings)))


def _guard_event_drafts(findings: list[GuardFinding], at: str) -> list[CheckEventDraft]:
    return [
        CheckEventDraft(
            check_name="tests_guard",
            state="blocked" if finding.clear else "warned",
            failed_count=1 if finding.clear else 0,
            guard_kind=finding.kind,
            clear=finding.clear,
            at=at,
        )
        for finding in findings
    ]


def _guard_notes(findings: list[GuardFinding]) -> list[str]:
    return [
        words.guard_finding_note(
            finding.path,
            finding.name,
            finding.kind,
            finding.clear,
            finding.after_line if finding.after_line is not None else finding.before_line,
            finding.before,
            finding.after,
            finding.fact,
        )
        for finding in findings
    ]


def _guard_finding(finding: Finding, scrub: Callable[[str], str]) -> GuardFinding:
    path = scrub(finding.path)
    name = scrub(finding.name)
    before = scrub(finding.before)
    after = scrub(finding.after)
    fact = scrub(finding.fact)
    raw = json.dumps(
        [
            path,
            name,
            finding.kind,
            finding.clear,
            finding.before_line,
            finding.after_line,
            before,
            after,
            fact,
        ],
        separators=(",", ":"),
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return GuardFinding(
        id=digest,
        path=path,
        name=name,
        kind=finding.kind,
        clear=finding.clear,
        before=before,
        after=after,
        before_line=finding.before_line,
        after_line=finding.after_line,
        fact=fact,
    )


def _is_valid_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and "\n" not in ref and "\0" not in ref


async def _is_ancestor(root: str, older: str, newer: str) -> bool:
    code, _, err = await git_run.run(["git", "merge-base", "--is-ancestor", older, newer], root)
    if code == 0:
        return True
    if code == 1:
        return False
    raise GitProblem(git_run.in_words(err))


async def _guard_base(root: str, record: WorkRecord, facts: Facts | None) -> str:
    start = record.start or ""
    if (
        not start
        or facts is None
        or facts.is_on_target
        or not facts.target_tip
        or not facts.tip
        or facts.target_tip == start
        or not _is_valid_ref(start)
        or not _is_valid_ref(facts.target_tip)
        or not _is_valid_ref(facts.tip)
    ):
        return start
    if await _is_ancestor(root, start, facts.target_tip) and await _is_ancestor(root, facts.target_tip, facts.tip):
        return facts.target_tip
    return start


def _heap_paths(untracked: list[str], root: str) -> set[str]:
    """Mirrors engine `FileHeaps` so worktree snapshots match `facts.tree`."""
    folders: dict[str, int] = {}
    files: set[str] = set()
    left = sorted(path for path in untracked if not path.endswith("/"))
    if len(left) > _HEAP_MOST_FILES:
        kept: list[str] = []
        for path in left:
            parts = [part for part in path.split("/") if part]
            tool_idx = next((idx for idx, part in enumerate(parts[:-1]) if part in _HEAP_TOOL_FOLDERS), None)
            if tool_idx is None:
                kept.append(path)
                continue
            key = "/".join(parts[: tool_idx + 1])
            folders[key] = folders.get(key, 0) + 1
        left = kept
        while len(left) > _HEAP_MOST_FILES:
            folder = _largest_heap_folder(left)
            if folder is None:
                break
            prefix = folder + "/"
            before = len(left)
            left = [path for path in left if not path.startswith(prefix)]
            folders[folder] = before - len(left)
        files.update(left[_HEAP_MOST_FILES:])
        left = left[:_HEAP_MOST_FILES]
    sizes: list[tuple[str, int]] = []
    for path in left:
        try:
            info = os.lstat(os.path.join(root, path))
        except OSError:
            continue
        sizes.append((path, info.st_size))
    total = sum(size for _, size in sizes)
    if total > _HEAP_MOST_BYTES:
        sizes.sort(key=lambda item: (-item[1], item[0]))
        for path, size in sizes:
            if total <= _HEAP_MOST_BYTES:
                break
            total -= size
            files.add(path)
    if not folders and not files:
        return set()
    excluded: set[str] = set()
    for path in untracked:
        if path in files:
            excluded.add(path)
            continue
        folder = path
        while (slash := folder.rfind("/")) >= 0:
            folder = folder[:slash]
            if folder in folders:
                excluded.add(path)
                break
    return excluded


def _largest_heap_folder(paths: list[str]) -> str | None:
    per_folder: dict[str, int] = {}
    for path in paths:
        folder = path
        while (slash := folder.rfind("/")) >= 0:
            folder = folder[:slash]
            per_folder[folder] = per_folder.get(folder, 0) + 1
    outer = [(count, key) for key, count in per_folder.items() if "/" not in key]
    if not outer:
        return None
    count, folder = max(outer)
    inside = sorted(
        ((key, val) for key, val in per_folder.items() if key.startswith(folder + "/") and val * 10 >= count * 9),
        key=lambda item: len(item[0].encode("utf-8")),
    )
    for inner, inner_count in inside:
        if inner.startswith(folder + "/") and inner_count * 10 >= count * 9:
            folder, count = inner, inner_count
    return folder


async def _load_guard_blobs(
    root: str, before_ref: str, after_tree: str, only: set[str] | None
) -> tuple[dict[str, bytes], dict[str, bytes]]:
    if not after_tree or after_tree.startswith("-") or "\n" in after_tree or "\0" in after_tree:
        raise GitProblem("invalid guard tree reference")
    info = await _git_bytes(root, ["cat-file", "--batch-check"], given=after_tree.encode("utf-8") + b"\n")
    first = info.splitlines()[0].split() if info else []
    if len(first) == 2 and first[1] == b"missing":
        return await _snapshot_worktree_to_tree(root, before_ref, after_tree, only)
    if len(first) >= 3 and first[1] in (b"tree", b"commit"):
        return await _read_tree_blobs(root, before_ref, after_tree, only)
    raise GitProblem("unexpected guard tree object")


async def _snapshot_worktree_to_tree(
    root: str, before_ref: str, expected_tree: str, only: set[str] | None
) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """Rebuilds the engine's ephemeral tree in a private object dir and verifies it still matches `expected_tree`."""
    dirs = (await _git_bytes(root, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"])).splitlines()
    if len(dirs) < 2:
        raise GitProblem("could not locate git directories")
    git_dir, common_dir = os.fsdecode(dirs[0]), os.fsdecode(dirs[1])
    with tempfile.TemporaryDirectory(prefix="hg-guard-") as scratch:
        objects = os.path.join(scratch, "objects")
        info_dir = os.path.join(objects, "info")
        os.makedirs(info_dir, exist_ok=True)
        with open(os.path.join(info_dir, "alternates"), "w", encoding="utf-8", newline="\n") as alternates:
            alternates.write(f"{common_dir}/objects\n")
        index_path = os.path.join(scratch, "index")
        live_index = os.path.join(git_dir, "index")
        has_live_index = os.path.isfile(live_index)
        if has_live_index:
            await asyncio.to_thread(shutil.copy2, live_index, index_path)
        env = {"GIT_OBJECT_DIRECTORY": objects, "GIT_INDEX_FILE": index_path}
        if has_live_index:
            await _clear_hiding_flags(root, env)
            await _remove_secret_index_entries(root, env)
        untracked_raw = await _git_bytes(root, ["ls-files", "-o", "--exclude-standard", "-z"], env=env)
        visible = [
            raw for raw in untracked_raw.split(b"\0")
            if raw and not raw.endswith(b"/") and not looks_secret(unicodedata.normalize("NFC", os.fsdecode(raw)))
        ]
        if visible:
            heaps = await asyncio.to_thread(_heap_paths, [os.fsdecode(raw) for raw in visible], root)
            if heaps:
                visible = [raw for raw in visible if os.fsdecode(raw) not in heaps]
        if has_live_index:
            await _git_bytes(root, ["add", "-u", "--sparse"], env=env)
        if visible:
            await _git_bytes(
                root,
                ["add", "--sparse", "--pathspec-from-file=-", "--pathspec-file-nul"],
                given=b"\0".join(visible) + b"\0",
                env=env,
            )
        observed_tree = (await _git_bytes(root, ["write-tree"], env=env)).decode("ascii", "replace").strip()
        if observed_tree != expected_tree:
            raise GitProblem("worktree changed since facts snapshot")
        return await _read_tree_blobs(root, before_ref, observed_tree, only, env=env)


async def _clear_hiding_flags(root: str, env: dict[str, str]) -> None:
    tagged = await _git_bytes(root, ["ls-files", "-v", "-z"], env=env)
    assumed: list[bytes] = []
    skipped: list[bytes] = []
    for entry in tagged.split(b"\0"):
        if len(entry) < 3 or entry[1:2] != b" ":
            continue
        tag, path_raw = entry[:1], entry[2:]
        if tag.islower():
            assumed.append(path_raw)
        if tag in (b"S", b"s") and os.path.lexists(os.path.join(root, os.fsdecode(path_raw))):
            skipped.append(path_raw)
    if assumed:
        await _git_bytes(root, ["update-index", "--no-assume-unchanged", "-z", "--stdin"], given=b"\0".join(assumed) + b"\0", env=env)
    if skipped:
        await _git_bytes(root, ["update-index", "--no-skip-worktree", "-z", "--stdin"], given=b"\0".join(skipped) + b"\0", env=env)


async def _remove_secret_index_entries(root: str, env: dict[str, str]) -> None:
    tracked = await _git_bytes(root, ["ls-files", "-z"], env=env)
    secrets = sorted({
        raw for raw in tracked.split(b"\0")
        if raw and looks_secret(unicodedata.normalize("NFC", os.fsdecode(raw)))
    })
    if secrets:
        await _git_bytes(root, ["update-index", "--force-remove", "-z", "--stdin"], given=b"\0".join(secrets) + b"\0", env=env)


async def _read_tree_blobs(
    root: str, before_ref: str, after_ref: str, only: set[str] | None, *, env: dict[str, str] | None = None
) -> tuple[dict[str, bytes], dict[str, bytes]]:
    if only is not None and not only:
        return {}, {}
    out = await _git_bytes(
        root,
        [
            "diff-tree", "-r", "--no-renames", "--raw", "-z", "--no-abbrev",
            "--end-of-options", f"{before_ref}^{{tree}}", f"{after_ref}^{{tree}}", "--",
        ],
        env=env,
    )
    if not out:
        return {}, {}
    parts = out.split(b"\0")
    changed_paths: set[str] = set()
    entries: list[tuple[str, bytes, bytes]] = []
    oids: dict[bytes, None] = {}
    idx = 0
    while idx + 1 < len(parts):
        meta = parts[idx]
        raw_path = parts[idx + 1]
        idx += 2
        if not meta.startswith(b":") or not raw_path:
            continue
        fields = meta[1:].split()
        if len(fields) < 5:
            continue
        old_mode, new_mode, old_oid, new_oid = fields[:4]
        path = unicodedata.normalize("NFC", os.fsdecode(raw_path))
        changed_paths.add(path)
        if only is not None and path not in only:
            continue
        if looks_secret(path):
            continue
        old_keep = old_mode not in (b"000000", b"160000", b"120000") and not _ZERO_OID.fullmatch(old_oid)
        new_keep = new_mode not in (b"000000", b"160000", b"120000") and not _ZERO_OID.fullmatch(new_oid)
        keep_old = old_oid if old_keep else b""
        keep_new = new_oid if new_keep else b""
        if not keep_old and not keep_new:
            continue
        entries.append((path, keep_old, keep_new))
        if keep_old:
            oids[keep_old] = None
        if keep_new:
            oids[keep_new] = None
    if not oids:
        return {}, {}
    blobs, oversized = await _cat_blobs(root, list(oids), env=env)
    before: dict[str, bytes] = {}
    after: dict[str, bytes] = {}
    has_source_change = False
    for path, old_oid, new_oid in entries:
        if (old_oid and old_oid in oversized) or (new_oid and new_oid in oversized):
            continue
        if old_oid in blobs:
            before[path] = blobs[old_oid]
        if new_oid in blobs:
            after[path] = blobs[new_oid]
            raw = blobs[new_oid]
            if not has_source_change and path.rsplit(".", 1)[-1] in _CODE and b"\0" not in raw:
                if not _is_test(path, raw.decode("utf-8-sig", "replace")):
                    has_source_change = True
    if has_source_change:
        await _load_unchanged_tests(root, after_ref, changed_paths, before, after, env=env)
    return before, after


async def _load_unchanged_tests(
    root: str,
    after_ref: str,
    changed_paths: set[str],
    before: dict[str, bytes],
    after: dict[str, bytes],
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Adds unchanged test files to both sides so `source.scan` can detect branches tailored to them."""
    listed = await _git_bytes(
        root,
        ["ls-tree", "-r", "-z", "--no-abbrev", "--end-of-options", f"{after_ref}^{{tree}}"],
        env=env,
    )
    candidates: list[tuple[str, bytes]] = []
    oids: dict[bytes, None] = {}
    for entry in listed.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta, raw_path = entry.split(b"\t", 1)
        fields = meta.split()
        if len(fields) < 3:
            continue
        mode, kind, oid = fields[:3]
        if kind != b"blob" or mode in (b"000000", b"160000", b"120000"):
            continue
        path = unicodedata.normalize("NFC", os.fsdecode(raw_path))
        if path in changed_paths or looks_secret(path) or not _is_candidate_test_path(path):
            continue
        candidates.append((path, oid))
        oids[oid] = None
    if not oids:
        return
    blobs, oversized = await _cat_blobs(root, list(oids), env=env, total_limit=_MAX_UNCHANGED_TEST_BYTES)
    for path, oid in candidates:
        if oid in oversized or oid not in blobs:
            continue
        raw = blobs[oid]
        if b"\0" in raw:
            continue
        if _is_test(path, raw.decode("utf-8-sig", "replace")):
            before[path] = raw
            after[path] = raw


def _is_candidate_test_path(path: str) -> bool:
    ext = path.rsplit(".", 1)[-1]
    if ext not in _CODE and ext not in _SHELL:
        return False
    if _HELPS.search(path):
        return True
    name = path.rsplit("/", 1)[-1].lower()
    if ext == "py" and name.startswith("test"):
        return True
    return bool(re.search(r"(^|[._-])(tests?|specs?)([._-]|$)", name)) or name.endswith(
        ("test.swift", "tests.swift", "test.rs", "test.java", "test.kt", "test.kts", "spec.rb", "_spec.rb")
    )


async def _cat_blobs(
    root: str,
    oids: list[bytes],
    *,
    env: dict[str, str] | None = None,
    total_limit: int | None = None,
) -> tuple[dict[bytes, bytes], set[bytes]]:
    """Checks object sizes first so oversized blobs are never buffered into memory."""
    check_data = await _git_bytes(root, ["cat-file", "--batch-check"], given=b"\n".join(oids) + b"\n", env=env)
    oversized: set[bytes] = set()
    small_oids: list[bytes] = []
    total = 0
    lines = check_data.splitlines()
    if len(lines) != len(oids):
        raise GitProblem("git cat-file --batch-check returned incomplete output")
    for line in lines:
        header = line.split()
        if len(header) == 2 and header[1] == b"missing":
            raise GitProblem("git object missing during guard snapshot")
        if len(header) < 3:
            raise GitProblem("unexpected git cat-file --batch-check header")
        oid, kind, size_raw = header[:3]
        if kind != b"blob":
            continue
        try:
            size = int(size_raw)
        except ValueError as exc:
            raise GitProblem("invalid blob size from git cat-file") from exc
        if size > _MAX_GUARD_BLOB_BYTES or (total_limit is not None and total + size > total_limit):
            oversized.add(oid)
            continue
        total += size
        small_oids.append(oid)
    if not small_oids:
        return {}, oversized
    data = await _git_bytes(root, ["cat-file", "--batch"], given=b"\n".join(small_oids) + b"\n", env=env)
    blobs: dict[bytes, bytes] = {}
    pos = 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        if nl < 0:
            raise GitProblem("truncated git cat-file --batch output")
        header = data[pos:nl].split()
        pos = nl + 1
        if len(header) == 2 and header[1] == b"missing":
            raise GitProblem("git object missing during guard snapshot")
        if len(header) < 3:
            raise GitProblem("unexpected git cat-file --batch header")
        oid, kind, size_raw = header[:3]
        try:
            size = int(size_raw)
        except ValueError as exc:
            raise GitProblem("invalid blob size from git cat-file") from exc
        end = pos + size
        if end > len(data):
            raise GitProblem("truncated git cat-file --batch body")
        if kind == b"blob":
            blobs[oid] = data[pos:end]
        pos = end + 1
    if len(blobs) != len(small_oids):
        raise GitProblem("git cat-file --batch returned incomplete output")
    return blobs, oversized


async def _git_bytes(
    root: str,
    args: list[str],
    *,
    given: bytes | None = None,
    env: dict[str, str] | None = None,
) -> bytes:
    proc = await git_run.start(
        ["git", "-c", "core.safecrlf=false", "-c", "core.splitIndex=false", "--literal-pathspecs", *args],
        root,
        takes_input=given is not None,
        env=env,
    )
    try:
        out, err = await asyncio.wait_for(git_run.talk(proc, given), 30)
    except BaseException:
        await git_run.end(proc)
        raise
    if proc.returncode != 0:
        raise GitProblem(git_run.in_words(err.decode("utf-8", "replace") or out.decode("utf-8", "replace")))
    return out


def _shown(check: ChosenCheck, result: CheckResult, output: str | None, *, is_old: bool) -> ListedResult:
    is_blocked = result.state == "blocked"
    line = said_by(check, result)
    if result.state == "passed":
        line = words.checked_files_only(line)
    return ListedResult(
        state="failed" if is_blocked else result.state, line=line, is_old=is_old or result.state == "old",
        passed=result.passed, failed=result.failed, skipped=result.skipped, seconds=result.seconds,
        at=result.ended_at or result.started_at or None, first_failure=result.first_failure, where=result.where,
        failures=result.failures or [], reason=result.reason or ("no_start" if is_blocked else None),
        output="" if is_blocked else output or "",
    )  # fmt: skip
