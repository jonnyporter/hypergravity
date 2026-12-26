"""Runs the checks that a person has chosen for a project: tests, types, lint, a build.

They run by themselves when a run of an agent ends with changes, and whenever a person asks. The
engine runs each one in a copy of the folder that is thrown away, so a result belongs to exactly
one content. What the results mean for the work is decided in work.py.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from . import words
from .db import utc_now
from .engine import Engine, EngineProblem
from .models import Asked, SessionSummary
from .projects import MAX_ROUNDS, ChosenCheck, Projects
from .tools import WorkspaceSecurityError, command_profile
from .work import Checking, CheckResult, GuardFinding, said_by

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_MOST_OUTPUT = 8000
# So long nobody has changed a file by hand when checks begin.
_QUIET = 10.0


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


class WorkChecker:
    def __init__(self, agent: AgentRunner, engine: Engine, projects: Projects, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._engine = engine
        self._projects = projects
        self._keeper = keeper
        self._rounds: dict[str, asyncio.Task[None]] = {}
        # Sessions whose checks begin once a person has stopped typing.
        self._waiting: set[str] = set()

    # What there is, and what of it counts

    async def listed(self, session: SessionSummary) -> CheckList:
        found = await self.listed_in(self._keeper.project_of(session), session.workspace_path)
        if run := self._keeper.live(session.id).checking:
            for check in found.checks:
                if any(check.id == one.id for one in run.open_ones):
                    is_waiting = check.id in run.waiting
                    check.result = ListedResult(
                        state="waiting" if is_waiting else "running", at=run.at or None, output=run.output.get(check.id, ""),
                        line=words.WAITS_FOR_CHECKS if is_waiting else words.runs_checks(check.name, 0),
                    )  # fmt: skip
        record = self._keeper.record_of(session.id)
        if record is not None and record.facts is not None and record.facts.tree is not None and record.guard_tree == record.facts.tree:
            found.guard_findings = list(record.guard_findings)
        return found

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

    async def start(self, session: SessionSummary, only: str | None = None) -> None:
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
        self._begin(session, Checking(checks=checks))

    async def run(self, session: SessionSummary, checks: list[ChosenCheck]) -> None:
        """Runs them now, and waits for what they say."""
        self.drop(session.id)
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
        if live.checking is None:
            return
        live.checks_were_stopped = True
        if task := self.drop(session_id):
            await asyncio.wait([task])

    def drop(self, session_id: str) -> asyncio.Task[None] | None:
        """What they would say is of no use any more."""
        self._keeper.live(session_id).checking = None
        if task := self._rounds.pop(session_id, None):
            task.cancel()
        return task

    def after_run(self, session_id: str, project: str | None) -> Checking | None:
        """What is to run now that an agent has ended, probably with changes."""
        live, chosen = self._keeper.live(session_id), self._projects.of(project or "")
        is_wanted, live.checks_follow = live.checks_follow or chosen.checks_by_itself, False
        return Checking(checks=chosen.checks) if is_wanted and chosen.checks and self._engine.is_there else None

    def after_typing(self, session_id: str, project: str | None) -> None:
        """What runs is about files that are other ones now. It runs again once the person has stopped."""
        live, chosen = self._keeper.live(session_id), self._projects.of(project or "")
        if self._agent.is_running(session_id) or live.landing is not None:
            return  # The end of the run or of the landing has checks of its own.
        was_running = live.checking.checks if live.checking is not None else []
        checks = chosen.checks if chosen.checks_by_itself else was_running
        self.drop(session_id)
        if checks and self._engine.is_there and session_id not in self._waiting:
            self._waiting.add(session_id)
            self._keeper.in_background(self._after_quiet(session_id, checks))

    async def _after_quiet(self, session_id: str, checks: list[ChosenCheck]) -> None:
        await self._quiet(session_id)
        # From here on a change needs a wait of its own, also one that we hear about late.
        self._waiting.discard(session_id)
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
            return
        done = {result.check for result in facts.results}
        if left := [check for check in checking.checks if check.id not in done]:
            self._begin(session, Checking(checks=left))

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
            self._keeper.is_news(session.id)
            await self._keeper.look(session.id)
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

    # Letting the agent fix it

    async def fix(self, session: SessionSummary) -> None:
        """Tells the agent what failed, as a message that the person can read. One round, and the
        checks run after it."""
        chosen = {check.id: check for check in self._projects.of(self._keeper.project_of(session)).checks}
        facts = self._keeper.facts_of(session.id)
        failed = [
            words.failed_check(
                chosen[result.check].command, chosen[result.check].folder, result.failed if result.is_counted else 0,
                result.failed + result.passed if result.is_counted else 0, result.first_failure,
            )
            for result in (facts.results if facts else ())
            if result.check in chosen and result.state != "passed"
        ]  # fmt: skip
        if not failed:
            raise CheckProblem(words.NOT_OFFERED)
        self._keeper.live(session.id).checks_follow = True
        await self._agent.handle_user_message(session.id, words.fix_checks_message(failed), asked=Asked(do="fix_checks"))


def _shown(check: ChosenCheck, result: CheckResult, output: str | None, *, is_old: bool) -> ListedResult:
    is_blocked = result.state == "blocked"
    return ListedResult(
        state="failed" if is_blocked else result.state, line=said_by(check, result), is_old=is_old or result.state == "old",
        passed=result.passed, failed=result.failed, skipped=result.skipped, seconds=result.seconds,
        at=result.ended_at or result.started_at or None, first_failure=result.first_failure, where=result.where,
        failures=result.failures or [], reason=result.reason or ("no_start" if is_blocked else None),
        output="" if is_blocked else output or "",
    )  # fmt: skip
