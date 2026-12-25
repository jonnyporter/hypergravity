"""The state of a session's work: one of four, with the reason, one line and the next step.

All of it is put together here from what is known, without asking anyone, so a list of sessions
never waits. The rules are in docs/plan/engine.md, and every text is in words.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import words
from .models import (
    ClashWith,
    LeftOut,
    OtherStep,
    SessionSummary,
    ToolCallItem,
    Work,
    WorkAsks,
    WorkChanges,
    WorkChecks,
    WorkClash,
    WorkLimit,
    WorkMain,
    WorkState,
    WorkStep,
)
from .work_details import LONGEST, Limit, clock, doing, failure, folder_name, line_of, moment, step_of_plan

# What is kept about a session's work


class Landed(BaseModel):
    state: Literal["nothing", "open", "arrived", "lost", "unclear"] = "nothing"
    lines: int = 0
    missing: int = 0
    at: str | None = None
    is_complete: bool = True


class Facts(BaseModel):
    """What the engine said about the folder the last time."""

    is_repo: bool = True
    branch: str | None = None
    is_own_folder: bool = False
    target: str | None = None
    target_tip: str | None = None
    tip: str | None = None
    tree: str | None = None
    base: str | None = None
    files: int = 0
    added: int = 0
    removed: int = 0
    open_files: int = 0
    commits: int = 0
    ahead: int = 0
    behind: int = 0
    remote: str | None = None
    unpushed: int = 0
    left_out: LeftOut | None = None
    # `None` when Git could not try it.
    clash: list[str] | None = None
    same_files: list[str] = Field(default_factory=list)
    landed: Landed = Field(default_factory=Landed)
    # The first of the files, for the ones who want to know which.
    paths: list[str] = Field(default_factory=list)

    @property
    def is_on_target(self) -> bool:
        return self.target is not None and self.branch == self.target


class WorkRecord(BaseModel):
    """What the helper keeps about the work of a session. A session from before there were
    records has none, and counts as read."""

    folder: str = ""
    is_copy: bool = False
    # The repository the folder belongs to, and its main folder.
    root: str | None = None
    project: str | None = None
    # For a copy: the branch it was made from.
    target: str | None = None
    # The commit the folder was on when this piece of work began. Empty before the first commit.
    start: str | None = None
    # Files this session itself changed, as seen from `root`.
    touched: list[str] = Field(default_factory=list)
    # How many of them in the last run.
    run_files: int = 0
    seen: bool = True
    facts: Facts | None = None
    limit: Limit | None = None

    @property
    def is_in_main(self) -> bool:
        facts = self.facts
        return facts is not None and facts.landed.state == "arrived" and not facts.open_files


@dataclass
class Now:
    """What is only true at this moment, and not kept."""

    has_engine: bool = True
    # The folder was changed since the engine has looked at it.
    is_looking: bool = False
    # What it does, from the last status and the last step that has not ended.
    detail: str | None = None
    step: ToolCallItem | None = None
    asks: WorkAsks | None = None
    asks_line: str = ""
    may_always: bool = False
    # Other work in the same project that changes the same files.
    others: list[ClashWith] = field(default_factory=list)
    # Who could take over when a limit is used up: id, name, part that is left.
    helpers: list[tuple[str, str, float | None]] = field(default_factory=list)


_ORDER = (
    "approval", "question", "limit", "lost", "not_landed", "clash", "checks_failed", "failed", "stopped",
)  # fmt: skip
_READY, _WORKING, _DONE = len(_ORDER), len(_ORDER) + 1, len(_ORDER) + 2
_FAR = 10**13


def order_of(state: WorkState, why: str, updated_at: str) -> int:
    """Smaller is higher in the list: what needs a person, the quick ones first, and within the
    same kind the newest."""
    place = {"ready": _READY, "working": _WORKING, "done": _DONE}.get(state)
    if place is None:
        place = _ORDER.index(why) if why in _ORDER else len(_ORDER) - 1
    try:
        at = int(datetime.fromisoformat(updated_at.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        at = 0
    return place * _FAR + (_FAR - at)


_STOP = WorkStep(do="stop", title=words.STOP)
_GO_ON = WorkStep(do="go_on", title=words.GO_ON)
_RETRY = WorkStep(do="retry", title=words.TRY_AGAIN)
_SHOW_CHANGES = WorkStep(do="show_changes", title=words.SHOW_CHANGES)
_GO_BACK = OtherStep(do="go_back", title=words.UNDO_CHANGES)
_CHOOSE_CHECKS = OtherStep(do="choose_checks", title=words.CHOOSE_CHECKS)


def work_of(session: SessionSummary, record: WorkRecord | None, now: Now) -> Work:
    # Without a record nothing is known about which changes are its own, so none are claimed.
    known = record or WorkRecord()
    work = _case(session, known, now, is_from_before=record is None)
    work.order = order_of(work.state, work.why, session.updated_at)
    work.seen = known.seen
    work.line = line_of(work.line)
    if work.next is not None and work.also:
        work.also = [other for other in work.also if other.do != work.next.do][:2]
    return work


def _case(session: SessionSummary, record: WorkRecord, now: Now, *, is_from_before: bool) -> Work:
    if now.asks is not None:
        return _asking(record, now)
    facts = _facts(record, now)
    if session.is_active:
        plan = step_of_plan(session.plan_steps)
        return Work(
            state="working", why="writing", line=doing(session.active_state, now.detail, now.step, plan),
            next=_STOP, **facts,
        )  # fmt: skip
    if session.last_run is None:
        # Older helpers did not write down how it ended.
        if session.message_count == 0:
            return Work(state="done", why="new", line=words.NOTHING_ASKED)
        return Work(state="done", why="answered", line=words.ANSWERED)

    outcome = session.last_run.outcome
    if record.limit is not None and record.limit.goes_on:
        return _waiting_for_limit(record.limit, facts)
    if work := _lost(record, facts):
        return work
    if record.limit is not None:
        return _limit(record.limit, now, facts)
    if work := _clash_with_main(record, facts):
        return work
    if outcome in ("error", "cut_off", "turn_limit", "interrupted", "empty"):
        line, is_retry = failure(session.last_run)
        step = _RETRY if is_retry else _GO_ON
        if is_from_before:
            return Work(state="done", why="stopped", line=line, next=_quiet(step), **facts)
        return Work(state="needs_you", why="failed", line=line, next=step, **facts)
    if outcome == "stopped":
        if record.run_files:
            line = words.you_stopped_it(record.run_files, step_of_plan(session.plan_steps))
            return Work(state="needs_you", why="stopped", line=line, next=_GO_ON, also=[_GO_BACK], **facts)
        if work := _own_work(session, record, now, facts):
            return work
        line = words.YOU_STOPPED_IT if is_from_before else words.YOU_STOPPED_IT_EARLY
        return Work(state="done", why="stopped", line=line, next=_quiet(_GO_ON), **facts)
    if work := _own_work(session, record, now, facts):
        return work
    if record.seen:
        return Work(state="done", why="answered", line=words.ANSWERED)
    return Work(state="ready", why="answered", line=words.ANSWERED_UNREAD)


def _quiet(step: WorkStep) -> WorkStep:
    return step.model_copy(update={"quiet": True})


def _asking(record: WorkRecord, now: Now) -> Work:
    assert now.asks is not None
    facts = _facts(record, now)
    if now.asks.kind == "question":
        return Work(
            state="needs_you", why="question", line=now.asks_line, asks=now.asks,
            next=WorkStep(do="answer", title=words.ANSWER), **facts,
        )  # fmt: skip
    also = [OtherStep(do="refuse", title=words.REFUSE)]
    if now.may_always:
        also.append(OtherStep(do="always_allow", title=words.ALWAYS_ALLOW))
    return Work(
        state="needs_you", why="approval", line=now.asks_line, asks=now.asks,
        next=WorkStep(do="allow", title=words.ALLOW), also=also, **facts,
    )  # fmt: skip


def _facts(record: WorkRecord, now: Now) -> dict[str, Any]:
    """The four facts, only for a session that changed files. Without the engine nobody knows."""
    facts = record.facts
    if not now.has_engine:
        return {}
    if facts is None or (record.touched and not facts.files and now.is_looking):
        if not record.touched:
            return {}
        changes = WorkChanges(files=len(record.touched), open_files=len(record.touched))
        if facts is not None and not facts.is_repo:
            return {"changes": changes}
        looking: dict[str, Any] = {
            "changes": changes,
            "checks": WorkChecks(state="looking"),
            "clash": WorkClash(state="looking"),
            "main": WorkMain(state="looking"),
        }
        return looking
    if not facts.is_repo:
        return {"changes": WorkChanges(files=facts.files)} if facts.files else {}
    if not facts.files:
        return {}
    others = list(now.others)
    if facts.clash or facts.same_files:
        others.insert(0, ClashWith(
            title=facts.target or "main", files=facts.clash or facts.same_files,
            kind="lines" if facts.clash else "same_file", is_main=True,
        ))  # fmt: skip
    kinds = {other.kind for other in others}
    states: dict[str, Any] = {"nothing": "open", "arrived": "in_main" if record.is_in_main else "open"}
    return {
        "changes": WorkChanges(
            files=facts.files, added=facts.added, removed=facts.removed, open_files=facts.open_files,
            commits=facts.commits, left_out=facts.left_out,
        ),
        "checks": WorkChecks(),
        "clash": WorkClash(
            state="lines" if "lines" in kinds else "same_file" if kinds else "looking" if now.is_looking else "none",
            others=others,
        ),
        "main": WorkMain(
            state="looking" if now.is_looking else states.get(facts.landed.state, facts.landed.state),
            branch=facts.target, ahead=facts.ahead, behind=facts.behind, lines=facts.landed.lines,
            missing=facts.landed.missing, at=facts.landed.at, piece=_piece(record, facts),
        ),
    }  # fmt: skip


def _piece(record: WorkRecord, facts: Facts) -> str | None:
    """How the engine calls this piece of work."""
    if facts.is_own_folder and record.root:
        return f"worktree:{record.root}"
    if record.start and facts.tip and record.start != facts.tip:
        return f"range:{record.start}..{facts.tip}"
    return f"branch:{facts.branch}" if facts.branch and not facts.is_on_target else None


def _lost(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if known is None or known.landed.state != "lost" or "main" not in facts:
        return None
    return Work(
        state="needs_you", why="lost", line=words.lines_lost(known.landed.missing, known.target or "main"),
        next=WorkStep(do="show_lost", title=words.SHOW_LOST), **facts,
    )  # fmt: skip


def _clash_with_main(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if known is None or not known.clash or "clash" not in facts:
        return None
    return Work(
        state="needs_you", why="clash", line=words.main_changed_same_lines(known.target or "main", known.clash),
        next=WorkStep(do="fix_clash", title=words.FIX_CLASH),
        also=[OtherStep(do="show_clash", title=words.SHOW_CLASH)], **facts,
    )  # fmt: skip


def _limit(limit: Limit, now: Now, facts: dict[str, Any]) -> Work:
    state = WorkLimit(agent=limit.agent, name=limit.name, until=limit.until)
    if (until := moment(limit.until)) and until <= datetime.now().astimezone():
        line = words.limit_is_over(limit.name)
        return Work(state="needs_you", why="limit", line=line, next=_GO_ON, limit=state, **facts)
    at = clock(limit.until)
    line = words.limit_starts_again(limit.name, at) if at else words.limit_used_up(limit.name)
    wait = OtherStep(do="wait", title=words.go_on_at(at)) if at else None
    if not now.helpers:
        step = WorkStep(do="wait", title=wait.title) if wait else _RETRY
        return Work(state="needs_you", why="limit", line=line, next=step, limit=state, **facts)
    helper, name, left = now.helpers[0]
    percent = None if left is None else round(left * 100)
    if at and percent is not None and len(both := words.limit_and_who_is_left(limit.name, at, name, percent)) <= LONGEST:
        line = both
    note = None if percent is None else words.has_left(name, percent)
    return Work(
        state="needs_you", why="limit", line=line, limit=state, also=[wait] if wait else [],
        next=WorkStep(do="switch", title=words.use_agent(name), note=note, agent=helper), **facts,
    )  # fmt: skip


def _waiting_for_limit(limit: Limit, facts: dict[str, Any]) -> Work:
    line = words.still_used_up if limit.is_again else words.goes_on_at
    return Work(
        state="working", why="waiting", line=line(clock(limit.until) or ""), next=_STOP,
        limit=WorkLimit(agent=limit.agent, name=limit.name, until=limit.until, goes_on=True), **facts,
    )  # fmt: skip


def _own_work(session: SessionSummary, record: WorkRecord, now: Now, given: dict[str, Any]) -> Work | None:
    """What it changed, and what is to be done with it. `None` if there is nothing of its own."""
    facts = record.facts
    touched = len(record.touched)
    if now.has_engine and facts is not None and facts.is_repo and not (touched and now.is_looking and not facts.files):
        return _in_repository(record, facts, now, given) if facts.files else None
    files = facts.files if now.has_engine and facts is not None and facts.files else touched
    if not files:
        return None
    if now.has_engine and (facts is None or facts.is_repo):
        # The engine is about to say more.
        return Work(state="ready", why="no_checks", line=words.changed(files), next=_SHOW_CHANGES, **given)
    return Work(
        state="done" if record.seen else "ready", why="changed",
        line=words.changed_in_folder(files, folder_name(session)),
        next=_quiet(_SHOW_CHANGES) if record.seen else _SHOW_CHANGES, also=[_GO_BACK], **given,
    )  # fmt: skip


def _in_repository(record: WorkRecord, facts: Facts, now: Now, given: dict[str, Any]) -> Work:
    branch = facts.target or facts.branch or "main"
    if facts.landed.state in ("arrived", "unclear") and not facts.open_files:
        if facts.is_on_target and facts.remote and facts.unpushed:
            return Work(
                state="ready", why="committed", line=words.only_on_this_mac(facts.unpushed),
                next=WorkStep(do="push", title=words.PUSH), **given,
            )  # fmt: skip
        is_unclear = facts.landed.state == "unclear"
        push = OtherStep(do="push", title=words.push_branch(branch))
        return Work(
            state="done", why="in_main",
            line=words.merged_but_unclear(branch) if is_unclear else words.all_in_main(facts.landed.lines, branch),
            next=WorkStep(do="clean_up", title=words.REMOVE_COPY, quiet=True) if record.is_copy else None,
            also=[push] if facts.remote and facts.unpushed else [], **given,
        )  # fmt: skip

    if facts.is_on_target or facts.target is None:
        land, others = WorkStep(do="commit", title=words.COMMIT), [_CHOOSE_CHECKS]
    else:
        clash = next((other for other in now.others if other.kind == "lines"), None)
        note = words.other_takes_it_in(clash.title) if clash else None
        if note is None and facts.behind:
            note = words.takes_in_first(facts.behind, branch)
        land = WorkStep(do="land", title=words.merge_into(branch), note=note)
        others = [_CHOOSE_CHECKS, OtherStep(do="pull_request", title=words.PULL_REQUEST)]
    return Work(
        state="ready", why="no_checks", line=words.changed_without_checks(facts.files), next=land, also=others, **given
    )
