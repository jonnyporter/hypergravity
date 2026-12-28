"""The state of a session's work: one of four, with the reason, one line and the next step.

All of it is put together here from what is known, without asking anyone, so a list of sessions
never waits. The rules are in docs/plan/engine.md, and every text is in words.py.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, field_validator

from . import i18n, plan_limits, words
from .asked.types import AskedCheck
from .hyg.words import plain
from .models import (
    ClashWith,
    LeftOut,
    OtherStep,
    RepoKind,
    ProofStatus,
    SessionSummary,
    SolvedPlace,
    ToolCallItem,
    Work,
    WorkAsks,
    WorkChanges,
    WorkChecks,
    WorkClash,
    WorkGuard,
    WorkLanding,
    WorkLimit,
    WorkMain,
    WorkRequest,
    WorkState,
    WorkStep,
)
from .preview.store import normalize_origin
from .projects import MAX_ROUNDS, ChosenCheck, normalize_rel_path
from .work_details import LONGEST, Guard, Limit, clock, doing, failure, folder_name, line_of, moment, step_of_plan

if TYPE_CHECKING:
    from .multi_state import MultiLandingState, RepoNow

# What is kept about a session's work


class Landed(BaseModel):
    state: Literal["nothing", "open", "arrived", "lost", "unclear"] = "nothing"
    lines: int = 0
    missing: int = 0
    changed: int = 0
    at: str | None = None
    # The commit where the work ended. The folder can be further on, with the work of others.
    tip: str | None = None
    is_complete: bool = True
    # The history of the target was replaced by one that does not have the merge.
    is_replaced: bool = False


# Fixing goes on as long as a round comes closer. So many in a row that do not, and it is the person's turn.
IDLE_ROUNDS = 2


class CheckResult(BaseModel):
    """What a check said about exactly one content."""

    check: str
    name: str
    # `blocked` could not start. `old` ran in the folder itself while files changed there.
    state: Literal["passed", "failed", "stopped", "blocked", "old"]
    reason: Literal["time", "no_folder", "no_program"] | None = None
    # Whether the tool said how many tests there were. Without that the three numbers are 0.
    is_counted: bool = False
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    seconds: float = 0
    started_at: str = ""
    ended_at: str | None = None
    first_failure: str | None = None
    failures: list[str] | None = None
    where: Literal["copy", "folder"] = "copy"
    tree: str = ""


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
    # What checks said about exactly the content of `tree`.
    results: list[CheckResult] = Field(default_factory=list)
    # The repository is on GitHub, and there is a program that can make a pull request.
    takes_requests: bool = False

    @property
    def is_on_target(self) -> bool:
        return self.target is not None and self.branch == self.target

    @property
    def is_in_main(self) -> bool:
        return (
            self.landed.state == "arrived" and self.landed.is_complete
            and not self.landed.missing and not self.open_files
        )

    @property
    def is_pushed(self) -> bool:
        """All of it is on the server, on a branch of its own."""
        is_there = self.remote is not None and self.commits > 0 and not self.unpushed and not self.open_files
        return is_there and self.branch is not None and not self.is_on_target


class OtherWork(BaseModel):
    """Another session of the project that has changed the same files and is not in main yet."""

    id: str
    files: list[str]
    kind: Literal["lines", "same_file"]


FAILED_TRIES_LIMIT = 50


class Agreed(BaseModel):
    """What the person and agent agreed this piece of work is for."""

    goal: str = ""
    decisions: list[str] = Field(default_factory=list)
    boundaries: list[str] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    revision: int = 1
    updated_at: str = ""


class FailedTry(BaseModel):
    """One approach that was tried and failed, kept so later workers do not repeat it."""

    id: str
    at: str
    agent_id: str = ""
    summary: str = ""
    reason: str = ""
    files: list[str] = Field(default_factory=list)
    kind: str = ""


class GuardFinding(BaseModel):
    """One finding from tests_guard with a stable id."""

    id: str
    path: str
    name: str
    kind: str
    clear: bool
    before: str = ""
    after: str = ""
    before_line: int | None = None
    after_line: int | None = None
    fact: str = ""


class ReadFact(BaseModel):
    reason: str
    weight: int


class ReadPlace(BaseModel):
    path: str
    first: int
    last: int
    reason: str
    facts: list[ReadFact] = Field(default_factory=list)
    weight: int = 0
    side: Literal["base", "head"] = "head"


class ReadFolded(BaseModel):
    path: str
    lines: int
    why: str
    detail: str = ""


class ReadTouch(BaseModel):
    kind: str
    path: str
    line: int
    detail: str = ""
    callers: list[str] = Field(default_factory=list)


class ReadFirst(BaseModel):
    total: int = 0
    places: list[ReadPlace] = Field(default_factory=list)
    folded: list[ReadFolded] = Field(default_factory=list)
    touches: list[ReadTouch] = Field(default_factory=list)
    base: str | None = None
    tree: str | None = None


class ReviewNote(BaseModel):
    path: str
    line: int | None = None
    kind: str = ""
    text: str = ""


class ChangeReview(BaseModel):
    state: str = "done"
    agent_id: str = ""
    tree: str = ""
    is_stale: bool = False
    summary: str = ""
    notes: list[ReviewNote] = Field(default_factory=list)


class ProofRecord(BaseModel):
    """Persisted metadata for before, after, and recording proof captures."""

    before_id: str | None = None
    after_id: str | None = None
    recording_id: str | None = None
    before_tree: str | None = None
    after_tree: str | None = None
    recording_tree: str | None = None
    source: str | None = None
    size: str | None = None
    captured_at: str | None = None
    had_sign_in: bool = False

    @property
    def has_proof(self) -> bool:
        return bool(self.before_id or self.after_id or self.recording_id)


def is_proof_stale(proof: ProofRecord | None, current_tree: str | None) -> bool:
    """Whether an after capture or recording no longer matches `current_tree`."""
    if proof is None or not proof.has_proof or not current_tree:
        return False
    if proof.after_tree and proof.after_tree != current_tree:
        return True
    if proof.recording_tree and proof.recording_tree != current_tree:
        return True
    return False


# Max unique external sources kept on a session's taint list.
MAX_TAINT_SOURCES = 10
_MAX_TAINT_SOURCE_CHARS = 120


def clean_taint_source(source: str) -> str:
    """Normalize an external taint source label for storage and display."""
    cleaned = " ".join(plain(source, strict=True).split()).strip()
    if len(cleaned) > _MAX_TAINT_SOURCE_CHARS:
        return cleaned[: _MAX_TAINT_SOURCE_CHARS - 1].rstrip() + "…"
    return cleaned


class RepoRecord(BaseModel):
    """What the helper keeps about one repository or plain folder inside a multi-repo session."""

    id: str
    name: str
    rel_path: str
    path: str
    kind: RepoKind = "git"
    folder: str = ""
    target: str | None = None
    start: str | None = None
    touched: list[str] = Field(default_factory=list)
    facts: Facts | None = None
    guard_tree: str | None = None
    guard_findings: list[GuardFinding] = Field(default_factory=list)
    proven: str | None = None
    sorted_out: list[str] = Field(default_factory=list)
    request: WorkRequest | None = None
    remote: str | None = None
    read_only: bool = False
    push_state: str | None = None
    push_error: str | None = None
    parent_repo_id: str | None = None

    @field_validator("rel_path")
    @classmethod
    def _clean_rel_path(cls, value: str) -> str:
        return normalize_rel_path(value)

    @property
    def is_in_main(self) -> bool:
        return self.facts is not None and self.facts.is_in_main


class SingleLanding(BaseModel):
    id: str
    branch: str
    before: str
    merge: str
    source: str


class WorkRecord(BaseModel):
    """What the helper keeps about the work of a session. A session from before there were
    records has none, and counts as read."""

    solved: list[SolvedPlace] = Field(default_factory=list)
    pending_solve: list[SolvedPlace] = Field(default_factory=list)
    taken_back: list[SolvedPlace] = Field(default_factory=list)
    undo_solve: bool = False

    folder: str = ""
    is_copy: bool = False
    # A pushed branch can have work to review before the first local turn.
    imported_branch: bool = False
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
    guard: Guard | None = None
    # Why it did not get into main the last time, in words.
    not_landed: str | None = None
    landing_reason: dict[str, Any] | None = None

    # Written before it joins the queue. Only a known outcome clears it.
    landing_pending: bool = False
    others: list[OtherWork] = Field(default_factory=list)
    # What GitHub said the last time.
    request: WorkRequest | None = None
    # The files were noted before the last message.
    can_go_back: bool = True
    # The commit of this work whose lines were all found in main.
    proven: str | None = None
    # Its copy was taken away, and is in the Trash because of files that were only there.
    in_trash: bool = False
    # Files in which the agent had to bring two changes together. Both sides must not be left in them.
    sorted_out: list[str] = Field(default_factory=list)
    # Files that the person changed by hand since the last message, as seen from `folder`, the last one at the end,
    # each with its version before that. `None` when it was not there.
    by_hand: dict[str, str | None] = Field(default_factory=dict)
    # Automatic check fix rounds used so far, and the tree that started the last one.
    fix_round: int = 0
    fix_tree: str | None = None
    # Rounds in a row that came no closer, what the checks have said so far, and the fewest failures seen.
    fix_idle: int = 0
    fix_seen: list[str] = Field(default_factory=list)
    fix_best: int = 0
    agreed: Agreed | None = None
    failed_tries: list[FailedTry] = Field(default_factory=list)
    seen_tests: list[str] = Field(default_factory=list)
    guard_tree: str | None = None
    guard_findings: list[GuardFinding] = Field(default_factory=list)
    read_first: ReadFirst | None = None
    review: ChangeReview | None = None
    # The last check of the work against the person's words, and the points they set aside.
    asked: AskedCheck | None = None
    asked_fine: list[str] = Field(default_factory=list)
    # Path to sha256 of the file content that the person marked fine.
    fine_marks: dict[str, str] = Field(default_factory=dict)
    # Path to canonical part ids left out of commits and merges.
    excluded_parts: dict[str, list[str]] = Field(default_factory=dict)
    # External sources read in this session (max 10 unique), shared across t5 and s4.
    tainted_by: list[str] = Field(default_factory=list)
    # Per-repository records for multi-repository sessions; empty for single-repo sessions.
    repos: list[RepoRecord] = Field(default_factory=list)
    single_landing: SingleLanding | None = None
    # Active or latest `multi_landings` row id for multi-repository sessions.
    landing_id: str | None = None
    # Per-repository files changed by hand since the last message, keyed by `RepoRecord.id`.
    repo_by_hand: dict[str, dict[str, str | None]] = Field(default_factory=dict)
    # Preview state and proof metadata for this session.
    preview_url: str | None = None
    allowed_origins: list[str] = Field(default_factory=list)
    simulator_udid: str | None = None
    proof: ProofRecord | None = None

    def failed_landing(self, reason: str, scrub: Callable[[str], str]) -> None:
        clean = scrub(reason)
        self.landing_reason = i18n.recipe(reason, clean)
        with i18n.locale("en"):
            self.not_landed = scrub(i18n.render(self.landing_reason, clean))

    def left_out(self) -> bool:
        if not self.not_landed:
            return False
        if self.landing_reason:
            return self.landing_reason.get("key") == "part_excluded_reason"
        return " discarded in " in self.not_landed or " left out in " in self.not_landed  # Older records have only the line.

    @field_validator("allowed_origins")
    @classmethod
    def _clean_allowed_origins(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            origin = normalize_origin(raw)
            if origin is not None and origin not in cleaned:
                cleaned.append(origin)
        return cleaned
    # Active batch merge id, auto-clash resolution round count, and detached resolution marker.
    landed_branch: str | None = None
    batch_id: str | None = None
    resolve_round: int = 0
    resolving_clash: bool = False
    # UTC timestamp when this session's copy moved to the Trash.
    trashed_at: str | None = None
    # How often a watched pull request has woken the agent, and whether it has stopped because nothing moves.
    watch_rounds: int = 0
    watch_stopped: bool = False
    # Rounds in a row that came no closer, the fewest things wrong, what was wrong before, and what was said.
    watch_idle: int = 0
    watch_best: int = 0
    watch_seen: list[str] = Field(default_factory=list)
    watch_said: list[str] = Field(default_factory=list)
    # The same for a merge that clashes.
    resolve_idle: int = 0
    resolve_best: int = 0
    resolve_seen: list[str] = Field(default_factory=list)
    # Linked host issue metadata when a session starts from an issue.
    issue: dict[str, Any] | None = None

    @field_validator("failed_tries")
    @classmethod
    def _cap_failed_tries(cls, value: list[FailedTry]) -> list[FailedTry]:
        return value[-FAILED_TRIES_LIMIT:]

    @field_validator("tainted_by")
    @classmethod
    def _clean_tainted_by(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw_source in value:
            source = clean_taint_source(raw_source)
            if source and source not in cleaned:
                cleaned.append(source)
                if len(cleaned) >= MAX_TAINT_SOURCES:
                    break
        return cleaned

    @property
    def is_in_main(self) -> bool:
        return self.facts is not None and self.facts.is_in_main


@dataclass
class Checking:
    """Checks that are under way for a session, all of them asked for at the same time."""

    checks: list[ChosenCheck]
    # When they began. Empty while the folder is still looked at after a run.
    at: str = ""
    # Those that wait until others on this Mac are done.
    waiting: set[str] = field(default_factory=set)
    ended: dict[str, CheckResult] = field(default_factory=dict)
    # What each of them has written so far.
    output: dict[str, str] = field(default_factory=dict)

    @property
    def open_ones(self) -> list[ChosenCheck]:
        """Those that run first, then those that wait."""
        left = [check for check in self.checks if check.id not in self.ended]
        return sorted(left, key=lambda check: check.id in self.waiting)

    @property
    def is_waiting(self) -> bool:
        left = self.open_ones
        return bool(left) and left[0].id in self.waiting


@dataclass
class Now:
    """What is only true at this moment, and not kept."""

    has_engine: bool = True
    # The folder was changed since the engine has looked at it, and so many files are new in it.
    is_looking: bool = False
    unseen: int = 0
    # What it does, from the last status and the last step that has not ended.
    detail: str | None = None
    step: ToolCallItem | None = None
    asks: WorkAsks | None = None
    asks_line: str = ""
    may_always: bool = False
    is_hook: bool = False
    may_allow_site: bool = False
    allow_once: bool = False
    same_count: int | None = None
    # The checks a person has chosen for the project, those that run now, and whether a person stopped them.
    checks: list[ChosenCheck] = field(default_factory=list)
    checking: Checking | None = None
    checks_were_stopped: bool = False
    rounds: int = MAX_ROUNDS
    # It is on its way into main, or waits for its turn.
    landing: WorkLanding | None = None
    # The project prefers pull requests to merging right away.
    lands_by_request: bool = False
    # Other work in the same project that changes the same files.
    others: list[ClashWith] = field(default_factory=list)
    # Who could take over when a limit is used up: id, name, part that is left.
    helpers: list[tuple[str, str, float | None]] = field(default_factory=list)
    # Somebody has chosen another agent since the limit was used up. That one can go on right away.
    has_other_agent: bool = False
    # Optional per-repository runtime state keyed by `RepoRecord.id` for multi-repo sessions.
    repo_now: dict[str, RepoNow] = field(default_factory=dict)
    # Optional summary of the session's `multi_landings` row for multi-repo sessions.
    multi_landing: MultiLandingState | None = None
    # Current Git tree or non-Git folder digest when known outside `record.facts`.
    current_tree: str | None = None


_ORDER = (
    "approval", "question", "secret", "limit", "guard", "lost", "tests_bent", "not_landed", "clash", "checks_failed", "failed", "stopped",
)  # fmt: skip
_READY, _WORKING, _DONE = len(_ORDER), len(_ORDER) + 1, len(_ORDER) + 2
_FAR = 10**13


def can_bundle_approval(tool_name: str | None, command: str | None, sandboxed: bool | None) -> bool:
    """Whether an approval is a sandboxed command eligible for same-project batching."""
    return tool_name == "run_command" and sandboxed is True and bool(command and command.strip())


def test_notice(findings: list[GuardFinding]) -> str:
    return words.TEST_REVERSED if any(f.kind == "reversed" for f in findings) else words.TEST_CHANGED


def test_differences(findings: list[GuardFinding]) -> str:
    first = min(findings, key=lambda f: f.kind != "reversed")
    lines = [str(test_notice(findings)), plain(first.path, strict=True)]
    for sign, code in (("-", first.before), ("+", first.after)):
        if code.strip():
            lines.append(f"{sign} {plain(code, strict=True).strip()}")
    if len(findings) > 1:
        lines.append(words.more_tests(len(findings) - 1))
    return "\n".join(lines)


def active_guard_findings(record: WorkRecord | None) -> list[GuardFinding]:
    """Findings stored for the exact content tree in `record.facts`."""
    if record and len(record.repos) >= 2:
        return [f for repo in record.repos if repo.facts and repo.guard_tree
                and repo.guard_tree == repo.facts.tree for f in repo.guard_findings]
    if record is None or record.facts is None or not record.facts.tree:
        return []
    if record.guard_tree != record.facts.tree:
        return []
    return list(record.guard_findings)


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


# The steps on the way into main that nobody can stop any more. They take a moment.
GOES_TO_ITS_END = ("merge", "apply_local", "prove")

def _stop_step() -> WorkStep:
    return WorkStep(do="stop", title=words.STOP)


def _go_on_step() -> WorkStep:
    return WorkStep(do="go_on", title=words.GO_ON)


def _retry_step() -> WorkStep:
    return WorkStep(do="retry", title=words.TRY_AGAIN)


def _show_changes_step() -> WorkStep:
    return WorkStep(do="show_changes", title=words.SHOW_CHANGES)


def _go_back_step() -> OtherStep:
    return OtherStep(do="go_back", title=words.UNDO_CHANGES)


def _choose_checks_step() -> OtherStep:
    return OtherStep(do="choose_checks", title=words.CHOOSE_CHECKS)


def _run_checks_step() -> WorkStep:
    return WorkStep(do="check", title=words.RUN_CHECKS)


def _fix_checks_step() -> WorkStep:
    return WorkStep(do="fix_checks", title=words.FIX_CHECKS)


def _show_checks_step() -> OtherStep:
    return OtherStep(do="show_checks", title=words.SHOW_CHECKS)


def _pull_request_step() -> OtherStep:
    return OtherStep(do="pull_request", title=words.PULL_REQUEST)


def _open_request_step() -> WorkStep:
    return WorkStep(do="open_request", title=words.OPEN_REQUEST)


def work_of(
    session: SessionSummary,
    record: WorkRecord | None,
    now: Now,
    *,
    scrub: Callable[[str], str] | None = None,
) -> Work:
    # Without a record nothing is known about which changes are its own, so none are claimed.
    known = record or WorkRecord()
    is_multi = len(known.repos) >= 2
    if is_multi:
        from .multi_state import multi_event_id, multi_work_of

        work = multi_work_of(session, known, now, scrub=scrub)
    else:
        if now.unseen and known.facts is not None:
            known = known.model_copy(update={"facts": _with_unseen(known.facts, now.unseen)})
        work = _case(session, known, now, is_from_before=record is None, scrub=scrub)
    if work.proof is None and (proof_status := _proof_status(known, now)) is not None:
        work.proof = proof_status
    work.order = order_of(work.state, work.why, session.updated_at)
    work.seen = known.seen
    if is_multi and not known.by_hand and known.repo_by_hand:
        rel_by_id = {repo.id: repo.rel_path for repo in known.repos}
        work.by_hand = [
            path if (rel := rel_by_id.get(repo_id, repo_id)) == "." else f"{rel}/{path}"
            for repo_id, files in known.repo_by_hand.items()
            for path in files
        ]
    else:
        work.by_hand = list(known.by_hand)
    outside: list[str] = []
    for raw_source in known.tainted_by:
        source = clean_taint_source(scrub(raw_source) if scrub is not None else raw_source)
        if source and source not in outside:
            outside.append(source)
            if len(outside) >= MAX_TAINT_SOURCES:
                break
    work.outside_read = outside
    findings = active_guard_findings(known)
    if work.state == "ready" and findings and known.seen_tests != [f.id for f in findings]:
        work.line = test_notice(findings)
    raw_line = work.line
    clean_line = scrub(raw_line) if scrub is not None else raw_line
    if clean_line != raw_line and work.asks is not None and work.asks.fits_banner:
        work.asks = work.asks.model_copy(update={"fits_banner": False})
    work.line = line_of(clean_line)
    if work.guard is not None:
        clean_file = scrub(work.guard.file) if scrub is not None and work.guard.file is not None else work.guard.file
        work.guard = work.guard.model_copy(update={"line": work.line, "file": clean_file})
    work.event_id = multi_event_id(session, known, work) if is_multi else _event_id(session, known, work)
    if work.next is not None and work.also:
        work.also = [other for other in work.also if other.do != work.next.do][:2]
    return work


def _event_id(session: SessionSummary, record: WorkRecord, work: Work) -> str | None:
    if work.asks is not None:
        return f"{work.asks.kind}:{work.asks.id}"
    if work.state not in ("needs_you", "ready"):
        return None
    facts = record.facts
    run = session.last_run
    match work.why:
        case "limit" if record.limit is not None:
            raw = f"{record.limit.agent}:{record.limit.until or (run.ended_at if run else '')}"
        case "guard" if record.guard is not None:
            raw = (
                f"{record.guard.kind}:{record.guard.at}:{record.guard.count}:{record.guard.file or ''}:"
                f"{record.guard.before}:{record.guard.free_gb}:{record.guard.drop_gb}:{record.guard.seconds}"
            )
        case "lost" if facts is not None:
            raw = f"{facts.target or ''}:{facts.landed.tip or facts.tip or ''}:{facts.landed.missing}"
        case "tests_bent" if facts is not None:
            ids = ",".join(sorted(finding.id for finding in active_guard_findings(record) if finding.clear))
            raw = f"{facts.tree or facts.tip or ''}:{ids}"
        case "not_landed" if facts is not None:
            raw = f"{facts.target or ''}:{facts.tip or ''}:{record.not_landed or ('pending' if record.landing_pending else '')}"
        case "clash" if facts is not None:
            raw = f"{facts.target or ''}:{facts.target_tip or ''}:{','.join(sorted(facts.clash or []))}"
        case "checks_failed" if facts is not None:
            at = work.checks.at if work.checks and work.checks.at else ""
            failed = work.checks.failed if work.checks else 0
            raw = f"{facts.tree or facts.tip or ''}:{at}:{failed}"
        case "failed" if run is not None:
            raw = f"{run.ended_at or run.started_at or ''}:{run.outcome}"
        case "stopped" if run is not None:
            raw = f"{run.ended_at or run.started_at or ''}:stopped"
        case "request_open" if record.request is not None:
            tip = facts.tip or "" if facts is not None else ""
            raw = f"{record.request.number}:{record.request.waits_for or ''}:{tip}"
        case "answered":
            raw = f"{run.ended_at if run and run.ended_at else session.message_count}"
        case "checked" if facts is not None:
            raw = f"{facts.tree or facts.tip or ''}:{work.checks.at if work.checks and work.checks.at else ''}"
        case "committed" if facts is not None:
            raw = f"{facts.tip or ''}:{facts.unpushed}"
        case _:
            tree = facts.tree or facts.tip or "" if facts is not None else ""
            files = work.changes.files if work.changes is not None else 0
            raw = f"{tree}:{files}:{work.line}"
    key = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"work:{session.id}:{work.why}:{key}"


def _case(
    session: SessionSummary,
    record: WorkRecord,
    now: Now,
    *,
    is_from_before: bool,
    scrub: Callable[[str], str] | None = None,
) -> Work:
    if now.asks is not None:
        return _asking(record, now)
    facts = _facts(record, now)
    if now.landing is not None:
        return _landing(now.landing, now, facts)
    if session.is_active:
        plan = step_of_plan(session.plan_steps)
        return Work(
            state="working", why="writing", line=doing(session.active_state, now.detail, now.step, plan, scrub=scrub),
            next=_stop_step(), **facts,
        )  # fmt: skip
    if now.checking is not None:
        return _checking(now.checking, facts)
    if session.last_run is None and session.message_count:
        # Older helpers did not write down how it ended.
        return Work(state="done", why="answered", line=words.ANSWERED)
    has_changes = (record.by_hand or record.imported_branch) and record.facts and record.facts.files
    if session.last_run is None and not has_changes:
        return Work(state="done", why="new", line=words.NOTHING_ASKED)

    # Without a run the changes came from the person or an imported branch.
    outcome = session.last_run.outcome if session.last_run else "completed"
    if record.limit is not None and record.limit.goes_on:
        return _waiting_for_limit(record.limit, facts)
    if work := _lost(record, facts):
        return work
    if work := _tests_bent(record, facts):
        return work
    if work := _not_landed(record, facts):
        return work
    if record.limit is not None:
        return _limit(record.limit, now, facts)
    if record.guard is not None:
        return _guard(record.guard, record, facts)
    if work := _clash_with_main(record, facts) or _failed_checks(record, now, facts):
        return work
    if session.last_run and outcome in ("error", "cut_off", "turn_limit", "interrupted", "empty"):
        line, is_retry = failure(session.last_run)
        step = _retry_step() if is_retry else _go_on_step()
        if is_from_before:
            return Work(state="done", why="stopped", line=line, next=_quiet(step), **facts)
        return Work(state="needs_you", why="failed", line=line, next=step, **facts)
    if outcome == "stopped":
        if record.run_files:
            line = words.you_stopped_it(record.run_files, step_of_plan(session.plan_steps))
            also = [_go_back_step()] if record.can_go_back else []
            return Work(state="needs_you", why="stopped", line=line, next=_go_on_step(), also=also, **facts)
        if work := _own_work(session, record, now, facts):
            return work
        line = words.YOU_STOPPED_IT if is_from_before else words.YOU_STOPPED_IT_EARLY
        return Work(state="done", why="stopped", line=line, next=_quiet(_go_on_step()), **facts)
    if work := _own_work(session, record, now, facts):
        return work
    looking = WorkChecks(state="looking") if now.is_looking else None
    if record.seen:
        return Work(state="done", why="answered", line=words.ANSWERED, checks=looking)
    return Work(state="ready", why="answered", line=words.ANSWERED_UNREAD, checks=looking)


def _with_unseen(facts: Facts, files: int) -> Facts:
    """What the last look has seen, with the files that were changed after it."""
    if _has_arrived(facts):
        # That was the work before.
        return facts.model_copy(
            update={"files": files, "open_files": files, "landed": Landed(state="open"), "results": [], "tree": None}
        )
    both = {"files": facts.files + files, "open_files": facts.open_files + files}
    return facts.model_copy(update={**both, "results": [], "tree": None})


def _quiet(step: WorkStep) -> WorkStep:
    return step.model_copy(update={"quiet": True})


def _asking(record: WorkRecord, now: Now) -> Work:
    assert now.asks is not None
    facts = _facts(record, now)
    if now.asks.kind in ("question", "secret"):
        return Work(
            state="needs_you", why=now.asks.kind, line=now.asks_line, asks=now.asks,
            next=WorkStep(do="answer", title=words.ANSWER), **facts,
        )  # fmt: skip
    also = [OtherStep(do="refuse", title=words.REFUSE)]
    asks = now.asks if now.same_count is None else now.asks.model_copy(update={"same_count": now.same_count})
    if now.may_allow_site and not record.tainted_by and not now.allow_once:
        also.append(OtherStep(do="allow", title=words.ALLOW_ONCE))
        return Work(
            state="needs_you", why="approval", line=now.asks_line, asks=asks,
            next=WorkStep(do="allow_site", title=words.ALLOW_SITE), also=also, **facts,
        )  # fmt: skip
    if now.allow_once:
        return Work(
            state="needs_you", why="approval", line=now.asks_line, asks=asks,
            next=WorkStep(do="allow", title=words.ALLOW_ONCE), also=also, **facts,
        )  # fmt: skip
    if now.may_always and not record.tainted_by:
        also.append(OtherStep(do="always_allow", title=words.TRUST_HOOK if now.is_hook else words.ALWAYS_ALLOW))
    return Work(
        state="needs_you", why="approval", line=now.asks_line, asks=asks,
        next=WorkStep(do="allow", title=words.ALLOW), also=also, **facts,
    )  # fmt: skip


def has_unseen_proof_changes(
    record: WorkRecord,
    *,
    unseen_count: int = 0,
    is_looking: bool = False,
) -> bool:
    """Whether pending edits mean tracked proof captures are already out of date."""
    return unseen_count > 0 or (
        record.facts is not None
        and not record.facts.files
        and is_looking
        and bool(record.touched)
    )


def _proof_status(record: WorkRecord, now: Now) -> ProofStatus | None:
    proof = record.proof
    if proof is None or not proof.has_proof:
        return None
    has_tracked = bool(proof.after_tree or proof.recording_tree)
    unseen_changes = has_unseen_proof_changes(
        record,
        unseen_count=now.unseen,
        is_looking=now.is_looking,
    )
    current_tree = (
        now.current_tree
        if now.current_tree is not None
        else (record.facts.tree if record.facts is not None else None)
    )
    return ProofStatus(
        has_proof=True,
        proof_stale=has_tracked and (unseen_changes or is_proof_stale(proof, current_tree)),
        had_sign_in=proof.had_sign_in,
    )


def _facts(record: WorkRecord, now: Now) -> dict[str, Any]:
    """The four facts, only for a session that changed files. Without the engine nobody knows."""
    proof_status = _proof_status(record, now)
    base: dict[str, Any] = {"proof": proof_status} if proof_status is not None else {}
    facts = record.facts
    if not now.has_engine:
        return base
    if facts is None or (record.touched and not facts.files and now.is_looking):
        if not record.touched:
            return base
        changes = WorkChanges(files=len(record.touched), open_files=len(record.touched))
        if not now.is_looking or (facts is not None and not facts.is_repo):
            return {**base, "changes": changes}
        looking: dict[str, Any] = {
            **base,
            "changes": changes,
            "checks": WorkChecks(
                state="looking",
                has_proof=proof_status.has_proof if proof_status is not None else False,
                proof_stale=proof_status.proof_stale if proof_status is not None else False,
            ),
            "clash": WorkClash(state="looking"),
            "main": WorkMain(state="looking"),
        }
        return looking
    if not facts.is_repo:
        return {**base, "changes": WorkChanges(files=facts.files)} if facts.files else base
    if not facts.files:
        return base
    others = list(now.others)
    if facts.clash or facts.same_files:
        others.insert(0, ClashWith(
            title=facts.target or words.TARGET_BRANCH, files=facts.clash or facts.same_files,
            kind="lines" if facts.clash else "same_file", is_main=True,
        ))  # fmt: skip
    kinds = {other.kind for other in others}
    states: dict[str, Any] = {"nothing": "open", "arrived": "in_main" if record.is_in_main else "open"}
    return {
        **base,
        "request": record.request,
        "changes": WorkChanges(
            files=facts.files, added=facts.added, removed=facts.removed, open_files=facts.open_files,
            commits=facts.commits, left_out=facts.left_out,
        ),
        "checks": _checks(facts, now, record, proof_status),
        "clash": WorkClash(
            state="lines" if "lines" in kinds else "same_file" if kinds else "looking" if now.is_looking else "none",
            others=others,
        ),
        "main": WorkMain(
            solved=record.solved, taken_back=record.taken_back,
            solutions=([words.SOLVE_WAITING] if record.undo_solve else []) + [
                words.joined_clash(s.path, s.first_line, s.ours, s.theirs, s.commit[:10], undone)
                for places, undone in ((record.solved, False), (record.taken_back, True)) for s in places
            ],
            state="looking" if now.is_looking or not facts.landed.is_complete else states.get(facts.landed.state, facts.landed.state),
            branch=facts.target, ahead=facts.ahead, behind=facts.behind, lines=facts.landed.lines,
            missing=facts.landed.missing, changed=facts.landed.changed, at=facts.landed.at, piece=_piece(record, facts),
        ),
    }  # fmt: skip


def _piece(record: WorkRecord, facts: Facts) -> str | None:
    """How the engine calls this piece of work."""
    if facts.is_own_folder and record.root:
        return f"worktree:{record.root}"
    if record.start and facts.tip and record.start != facts.tip:
        return f"range:{record.start}..{facts.tip}"
    return f"branch:{facts.branch}" if facts.branch and not facts.is_on_target else None


def _known_results(facts: Facts, now: Now) -> list[CheckResult]:
    """What the chosen checks said about exactly these files, in the order they were chosen."""
    found = {result.check: result for result in facts.results}
    if now.checking is not None:
        found |= now.checking.ended
    return [found[check.id] for check in now.checks if check.id in found]


def _checks(
    facts: Facts,
    now: Now,
    record: WorkRecord | None = None,
    proof_status: ProofStatus | None = None,
) -> WorkChecks:
    has_proof = proof_status.has_proof if proof_status is not None else False
    proof_stale = proof_status.proof_stale if proof_status is not None else False
    known = _known_results(facts, now)
    bad = [result for result in known if result.state != "passed"]
    findings = active_guard_findings(record)
    blocked = sum(1 for finding in findings if finding.clear)
    warned = sum(1 for finding in findings if not finding.clear)
    fix_round = record.fix_round if record is not None else 0
    fix_rounds = now.rounds
    seen = WorkChecks(
        passed=sum(result.passed if result.is_counted else result.state == "passed" for result in known),
        failed=sum(max(result.failed, 1) for result in bad),
        first_failure=next((result.first_failure for result in bad if result.first_failure), None),
        where=None if not known else "folder" if any(result.where == "folder" for result in known) else "copy",
        guard_blocked=blocked,
        guard_warned=warned,
        fix_round=fix_round,
        fix_rounds=fix_rounds,
        has_proof=has_proof,
        proof_stale=proof_stale,
    )
    if (run := now.checking) is not None:
        seen.state, seen.at = "waiting" if run.is_waiting else "running", run.at or None
        seen.name = (run.open_ones or run.checks)[0].name
        return seen
    if not now.checks and not blocked and not warned:
        return WorkChecks(
            fix_round=fix_round,
            fix_rounds=fix_rounds,
            has_proof=has_proof,
            proof_stale=proof_stale,
        )
    if now.is_looking:
        return WorkChecks(
            state="looking",
            guard_blocked=blocked,
            guard_warned=warned,
            fix_round=fix_round,
            fix_rounds=fix_rounds,
            has_proof=has_proof,
            proof_stale=proof_stale,
        )
    if not now.checks:
        seen.state = "failed" if blocked else "none"
        return seen
    seen.name = bad[0].name if bad else now.checks[0].name if len(now.checks) == 1 else None
    seen.seconds = round(sum(result.seconds for result in known), 1) if known else None
    seen.at = max((result.ended_at or "" for result in known), default="") or None
    if blocked or bad:
        seen.state = "failed"
    elif len(known) == len(now.checks):
        seen.state = "passed"
    else:
        seen.state = "stopped" if now.checks_were_stopped else "old"
    return seen


def _checking(run: Checking, facts: dict[str, Any]) -> Work:
    why = "waiting" if run.is_waiting else "checking"
    return Work(state="working", why=why, line=_what_runs(run), next=_stop_step(), **facts)


def _what_runs(run: Checking) -> str:
    if run.is_waiting:
        return words.WAITS_FOR_CHECKS
    left = run.open_ones or run.checks[-1:]
    return words.runs_checks(left[0].name, len(left) - 1)


def _landing(landing: WorkLanding, now: Now, facts: dict[str, Any]) -> Work:
    line = landing.line if now.checking is None else _what_runs(now.checking)
    return Work(
        state="working", why="landing" if landing.place == 1 else "waiting", line=line,
        next=None if landing.step in GOES_TO_ITS_END and now.checking is None else _stop_step(),
        landing=landing.model_copy(update={"line": line}), **facts,
    )  # fmt: skip


def _not_landed(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if record.landing_pending and not (known and _has_arrived(known)):
        return Work(
            state="needs_you", why="not_landed", line=words.LANDING_INTERRUPTED,
            next=WorkStep(do="land", title=words.TRY_AGAIN), **facts,
        )
    if record.not_landed is None or known is None or "main" not in facts or _has_arrived(known) or known.clash:
        return None
    has_excluded = any(ids for ids in record.excluded_parts.values())
    also = [_beside(_show_changes_step())] if has_excluded else [_pull_request_step()] if known.takes_requests else []
    return Work(
        state="needs_you", why="not_landed", line=words.not_landed(known.target, i18n.label(record.not_landed, record.landing_reason)),
        next=WorkStep(do="land", title=words.TRY_AGAIN), also=also, **facts,
    )  # fmt: skip


def said_by(check: ChosenCheck, result: CheckResult) -> str:
    """One result in words."""
    match result.state, result.reason:
        case _, "time":
            return words.check_took_too_long(check.name)
        case _, "no_program":
            return words.not_installed(check.command.split(maxsplit=1)[0] if check.command.strip() else check.name)
        case _, "no_folder":
            return words.check_folder_is_gone(check.folder)
        case "blocked", _:
            return words.check_did_not_start(check.name)
        case "stopped", _:
            return words.check_was_stopped(check.name)
        case "old", _:
            return words.changed_while_checking(check.name)
    if result.state == "passed":
        return words.checks_passed(result.passed) if result.is_counted else words.check_passed(check.name)
    if result.is_counted:
        failed = max(result.failed, 1)
        return words.checks_failed(failed, result.passed + failed)
    return words.check_failed(check.name, 0)


def _tests_bent(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if known is None or _has_arrived(known):
        return None
    blocked = [finding for finding in active_guard_findings(record) if finding.clear]
    if not blocked:
        return None
    paths = list(dict.fromkeys(finding.path for finding in blocked))
    return Work(
        state="needs_you",
        why="tests_bent",
        line=words.tests_bent(len(blocked), paths, {f.kind for f in blocked}),
        next=_fix_checks_step(),
        also=[_beside(_show_changes_step()), _show_checks_step()],
        **facts,
    )


def _failed_checks(record: WorkRecord, now: Now, facts: dict[str, Any]) -> Work | None:
    checks: WorkChecks | None = facts.get("checks")
    known = record.facts
    if checks is None or checks.state != "failed" or known is None or _has_arrived(known):
        return None
    chosen = {check.id: check for check in now.checks}
    bad = [result for result in _known_results(known, now) if result.state != "passed"]
    if not bad:
        return None
    given_up = now.rounds > 0 and record.fix_idle >= IDLE_ROUNDS
    if given_up and any(result.is_counted for result in bad):
        line = words.rounds_exhausted(checks.failed, checks.passed + checks.failed, record.fix_round)
    elif given_up:
        line = words.rounds_exhausted(len(bad), len(now.checks), record.fix_round)
    elif any(result.is_counted for result in bad):
        line = words.checks_failed(checks.failed, checks.passed + checks.failed)
    elif len(bad) == 1:
        line = said_by(chosen[bad[0].check], bad[0])
    else:
        line = words.check_failed(chosen[bad[0].check].name, len(bad) - 1)
    return Work(state="needs_you", why="checks_failed", line=line, next=_fix_checks_step(), also=[_show_checks_step()], **facts)


def _has_arrived(facts: Facts) -> bool:
    """It is where it was meant to go. What is right on main and not on the server yet is not."""
    if facts.landed.state not in ("arrived", "unclear") or facts.open_files:
        return False
    return not (facts.is_on_target and facts.remote and facts.unpushed)


def _lost(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if known is None or known.landed.state != "lost" or "main" not in facts:
        return None
    branch, step = known.target, WorkStep(do="show_lost", title=words.SHOW_LOST)
    line, also = words.lines_lost(known.landed.missing, branch), []
    if known.landed.is_replaced:
        # So the same merge can be made again.
        step, also = WorkStep(do="land", title=words.merge_into(branch)), [_beside(step)]
    return Work(state="needs_you", why="lost", line=line, next=step, also=also, **facts)


def _clash_with_main(record: WorkRecord, facts: dict[str, Any]) -> Work | None:
    known = record.facts
    if known is None or not known.clash or "clash" not in facts:
        return None
    return Work(
        state="needs_you", why="clash", line=words.main_changed_same_lines(known.target, known.clash),
        next=WorkStep(do="fix_clash", title=words.FIX_CLASH),
        also=[OtherStep(do="show_clash", title=words.SHOW_CLASH)], **facts,
    )  # fmt: skip


def _limit(limit: Limit, now: Now, facts: dict[str, Any]) -> Work:
    state = WorkLimit(agent=limit.agent, name=limit.name, until=limit.until)
    if now.has_other_agent:
        line = words.limit_used_up(limit.name)
        return Work(state="needs_you", why="limit", line=line, next=_go_on_step(), limit=state, **facts)
    if (until := moment(limit.until)) and until <= datetime.now().astimezone():
        line = words.limit_is_over(limit.name)
        return Work(state="needs_you", why="limit", line=line, next=_go_on_step(), limit=state, **facts)
    at = plan_limits.reset(until.timestamp(), datetime.now().astimezone()) if until else None
    line = words.limit_starts_again(limit.name, at) if at else words.limit_used_up(limit.name)
    wait = OtherStep(do="wait", title=words.go_on_at(at)) if at else None
    if not now.helpers:
        step = WorkStep(do="wait", title=wait.title) if wait else _retry_step()
        return Work(state="needs_you", why="limit", line=line, next=step, limit=state, **facts)
    helper, name, left = now.helpers[0]
    percent = None if left is None else plan_limits.used(1 - left)
    if at and percent is not None and len(both := words.limit_and_usage(limit.name, at, name, percent)) <= LONGEST:
        line = both
    note = None if percent is None else words.usage_note(name, percent)
    return Work(
        state="needs_you", why="limit", line=line, limit=state, also=[wait] if wait else [],
        next=WorkStep(do="switch", title=words.use_agent(name), note=note, agent=helper), **facts,
    )  # fmt: skip


def _waiting_for_limit(limit: Limit, facts: dict[str, Any]) -> Work:
    until = moment(limit.until)
    line = words.still_used_up if limit.is_again else words.goes_on_at
    return Work(
        state="working", why="waiting", line=line(plan_limits.reset(until.timestamp(), datetime.now().astimezone()) if until else ""), next=_stop_step(),
        limit=WorkLimit(agent=limit.agent, name=limit.name, until=limit.until, goes_on=True), **facts,
    )  # fmt: skip


def _guard(guard: Guard, record: WorkRecord, facts: dict[str, Any]) -> Work:
    saved = bool(guard.saved and record.can_go_back)
    at = clock(guard.at, past=True) or ""
    match guard.kind:
        case "same_error":
            if saved and len(both := words.guard_same_error_saved(at, guard.count)) <= LONGEST:
                line = both
            else:
                line = words.guard_same_error(at, guard.count)
        case "no_progress":
            line = words.guard_no_progress(at, guard.count)
        case "stall":
            line = words.guard_stall(at, guard.seconds if guard.seconds is not None else guard.count)
        case "file_emptied":
            line = words.guard_file_emptied(guard.file or "", guard.before)
        case "disk_low":
            if guard.drop_gb is not None:
                line = words.guard_disk_dropped(at, guard.drop_gb)
            else:
                line = words.guard_disk_low(at, guard.free_gb if guard.free_gb is not None else 0.0)
    state = WorkGuard(
        kind=guard.kind,
        count=guard.count,
        at=guard.at,
        file=guard.file,
        saved=saved,
        line=line_of(line),
    )
    also = [_go_back_step()] if saved else []
    return Work(state="needs_you", why="guard", line=line, next=_go_on_step(), also=also, guard=state, **facts)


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
        return Work(state="ready", why="no_checks", line=words.changed(files), next=_show_changes_step(), **given)
    return Work(
        state="done" if record.seen else "ready", why="changed",
        line=words.changed_in_folder(files, folder_name(session)),
        next=_quiet(_show_changes_step()) if record.seen else _show_changes_step(), also=[_go_back_step()] if record.can_go_back else [], **given,
    )  # fmt: skip


def _in_repository(record: WorkRecord, facts: Facts, now: Now, given: dict[str, Any]) -> Work:
    branch = facts.target
    checks: WorkChecks = given["checks"]
    is_open = checks.state in ("old", "stopped")
    if facts.landed.state in ("arrived", "unclear") and not facts.open_files:
        if not _has_arrived(facts):
            return Work(
                state="ready", why="committed", line=words.only_on_this_mac(facts.unpushed),
                next=WorkStep(do="push", title=words.PUSH), also=[_beside(_run_checks_step())] if is_open else [], **given,
            )  # fmt: skip
        landed = facts.landed
        if not landed.is_complete:
            return Work(state="done", why="in_main", line=words.merged_and_looks(branch), **given)
        if landed.state == "unclear":
            line = words.merged_but_unclear(branch)
        elif landed.changed and landed.lines:
            line = words.in_main_and_changed(landed.lines, min(landed.changed, landed.lines), branch)
        else:
            line = words.all_in_main(landed.lines, branch)
        if record.in_trash and len(both := words.and_in_trash(line)) <= LONGEST:
            line = both
        push = OtherStep(do="push", title=words.push_branch(branch))
        return Work(
            state="done", why="in_main", line=line,
            next=WorkStep(do="clean_up", title=words.REMOVE_COPY, quiet=True) if record.is_copy and facts.is_in_main else None,
            also=[push] if facts.remote and facts.unpushed else [], **given,
        )  # fmt: skip

    if record.request is not None and record.request.state != "closed" and facts.is_pushed:
        return _requested(record.request, branch, [_beside(_run_checks_step())] if is_open else [], given)

    others: list[OtherStep] = []
    clash = None
    if facts.is_on_target or facts.target is None:
        land = WorkStep(do="commit", title=words.COMMIT)
    else:
        clash = next((other for other in now.others if other.kind == "lines"), None)
        note = words.OTHER_TAKES_IT_IN if clash else None
        if note is None and facts.behind:
            note = words.takes_in_first(facts.behind, branch)
        land = WorkStep(do="land", title=words.merge_into(branch), note=note)
        if facts.takes_requests:
            others = [_pull_request_step()]
            if now.lands_by_request:
                others, land = [_beside(land)], WorkStep(do=_pull_request_step().do, title=_pull_request_step().title)
    if checks.state == "passed":
        only = facts.results[0] if len(now.checks) == 1 and len(facts.results) == 1 else None
        line = said_by(now.checks[0], only) if only else words.checks_passed(checks.passed)
        if clash is not None:
            line = words.but_clashes(line, clash.title)
        elif land.do != "commit" and not now.is_looking:
            line = words.and_no_clash(line)
        return Work(state="ready", why="checked", line=line, next=land, also=others, **given)
    if is_open:
        line = (words.changed_checks_stopped if checks.state == "stopped" else words.changed_not_checked)(facts.files)
        return Work(
            state="ready", why="unchecked", line=line, next=_run_checks_step(), also=[_beside(land), *others], **given
        )
    # None are chosen, or it is not known yet what they said.
    if checks.state == "none":
        line, first = words.changed_without_checks(facts.files), _choose_checks_step()
    else:
        line, first = words.changed(facts.files), _beside(_run_checks_step())
    return Work(state="ready", why="no_checks", line=line, next=land, also=[first, *others], **given)


def _requested(request: WorkRequest, branch: str | None, also: list[OtherStep], given: dict[str, Any]) -> Work:
    """Everything is on GitHub, so what is said there counts."""
    number = request.number
    if request.state == "merged":
        return Work(state="done", why="in_main", line=words.request_was_merged(number), **given)
    if request.failed:
        line = words.request_checks_failed(request.failed, number)
        return Work(state="needs_you", why="checks_failed", line=line, next=_open_request_step(), also=also, **given)
    match request.waits_for:
        case "checks" | "review":
            say = words.request_waits_for_checks if request.waits_for == "checks" else words.request_waits_for_review
            return Work(state="working", why="request_open", line=say(number), next=_quiet(_open_request_step()), also=also, **given)
        case "changes" | "clash":
            line = words.request_needs_changes(number) if request.waits_for == "changes" else words.request_clashes(number, branch)
            return Work(state="needs_you", why="request_open", line=line, next=_open_request_step(), also=also, **given)
    line = words.request_is_draft(number) if request.waits_for == "draft" else words.request_can_be_merged(number)
    return Work(state="ready", why="request_open", line=line, next=_open_request_step(), also=also, **given)


def _beside(step: WorkStep) -> OtherStep:
    return OtherStep(do=step.do, title=step.title)
