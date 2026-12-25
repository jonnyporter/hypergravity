"""Keeps what GitHub says about the pull requests of the sessions.

It asks with `gh`, where the person is signed in: only about branches that are on the server and not in
main yet, one after the other, and more often while an app has the session open."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING, Any

from .git_run import GitProblem, run
from .git_work import PullRequest
from .models import WorkRequest
from .work import Facts, WorkRecord

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_WHILE_OPEN, _OTHERWISE = 60.0, 600.0
# How long it sleeps at most, so that it notices when an app opens a session.
_LONGEST_SLEEP = 10.0
_FIELDS = "number,url,state,isDraft,mergeable,reviewDecision,statusCheckRollup,headRefOid"
_STATES = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED", "CANCELLED"}


class WorkRequests:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._keeper = keeper
        self._asked: dict[str, float] = {}
        self._loop: asyncio.Task[None] | None = None

    def begin(self) -> None:
        """Whenever more is known about a folder. As long as there is nothing to ask, nothing runs."""
        if (self._loop is None or self._loop.done()) and self._next() is not None:
            self._loop = self._keeper.in_background(self._ask_again_and_again())

    async def opened(self, session_id: str, made: PullRequest) -> None:
        """A person has just opened one, or pushed to it."""
        self._asked.pop(session_id, None)
        if self._keeper.record_of(session_id) is not None:
            await self._keep(session_id, WorkRequest(number=made.number, url=made.url, waits_for="checks"))
        self._keeper.look_soon(session_id)

    def _next(self) -> tuple[float, str] | None:
        """The one to ask about first, and when."""
        times = []
        for id, record in self._keeper.records.items():
            is_open = self._agent.broadcaster.has_listeners(id)
            if _can_be_asked(record, is_open):
                times.append((self._asked.get(id, float("-inf")) + (_WHILE_OPEN if is_open else _OTHERWISE), id))
        return min(times, default=None)

    async def _ask_again_and_again(self) -> None:
        while (following := self._next()) is not None:
            at, id = following
            if (left := at - time.monotonic()) > 0:
                await asyncio.sleep(min(left, _LONGEST_SLEEP))
                continue
            self._asked[id] = time.monotonic()
            record = self._keeper.record_of(id)
            assert record is not None and record.facts is not None
            facts = record.facts
            try:
                found = await _ask(record.folder, facts)
            except GitProblem as exc:
                logger.info("GitHub was not asked about %s: %s", id, exc)
                continue
            if self._keeper.record_of(id) is record and record.facts is not None and record.facts.tip == facts.tip:
                await self._keep(id, found)

    async def _keep(self, session_id: str, request: WorkRequest | None) -> None:
        record = self._keeper.record_of(session_id)
        if record is None or record.request == request:
            return
        before, record.request = record.request, request
        if request is not None and _is_a_persons_turn(request) and (before is None or _said(before) != _said(request)):
            self._keeper.is_news(session_id)
        await self._keeper.save(session_id)
        self._keeper.tell(session_id)


def _said(request: WorkRequest) -> tuple[int, str | None]:
    return request.failed, request.waits_for


def _is_a_persons_turn(request: WorkRequest) -> bool:
    return request.state == "open" and (request.failed > 0 or request.waits_for not in ("checks", "review"))


def _can_be_asked(record: WorkRecord, is_open: bool) -> bool:
    facts, request = record.facts, record.request
    if facts is None or not facts.takes_requests or not facts.is_pushed:
        return False
    if request is not None and request.state != "open":
        return False  # Nothing comes after that.
    # What arrived some other way is only of interest to someone who looks at it.
    return facts.landed.state == "open" or (is_open and request is not None)


async def _ask(folder: str, facts: Facts) -> WorkRequest | None:
    """Raises when it was not to be found out."""
    code, out, err = await run(["gh", "pr", "view", facts.branch or "", "--json", _FIELDS], folder, limit=20)
    if code != 0:
        if "no pull requests found" in err.lower():
            return None
        raise GitProblem(err.strip()[:200] or "gh said nothing")
    try:
        return read(json.loads(out), facts.tip)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise GitProblem("gh said something unknown") from exc


def read(answer: dict[str, Any], tip: str | None) -> WorkRequest | None:
    """What `gh pr view` says, or `None` if it is about work from before."""
    state = _STATES[answer["state"]]
    if state != "open" and answer["headRefOid"] != tip:
        return None
    request = WorkRequest(number=answer["number"], url=answer["url"], state=state)  # type: ignore[arg-type]
    if state != "open":
        return request
    # A check that ran again is there several times. The last one counts.
    last: dict[tuple[str, str], tuple[str, str]] = {}
    for check in answer.get("statusCheckRollup") or []:
        name = (check.get("workflowName") or "", check.get("name") or check.get("context") or "")
        at = check.get("startedAt") or check.get("completedAt") or ""
        if name not in last or at >= last[name][0]:
            last[name] = (at, (check.get("conclusion") or check.get("state") or "").upper())
    ends = [end for _, end in last.values()]
    request.failed = sum(end in _FAILED for end in ends)
    decision = answer.get("reviewDecision")
    if decision == "CHANGES_REQUESTED":
        request.waits_for = "changes"
    elif answer.get("mergeable") == "CONFLICTING":
        request.waits_for = "clash"
    elif any(end not in _PASSED | _FAILED for end in ends):
        request.waits_for = "checks"
    elif answer.get("isDraft"):
        request.waits_for = "draft"
    elif decision == "REVIEW_REQUIRED":
        request.waits_for = "review"
    return request
