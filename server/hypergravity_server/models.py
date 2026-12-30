"""Pydantic data models matching ARCHITECTURE.md."""

from __future__ import annotations

import math
import re
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    StrictBool,
    AfterValidator,
    BaseModel,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from . import i18n
from .efforts import ReasoningEffort

AGENT_ID_PATTERN = r"^[a-z0-9][a-z0-9_:-]{0,63}$"
_AGENT_ID_RE = re.compile(r"[a-z0-9][a-z0-9_:-]{0,63}", re.ASCII)


def is_valid_agent_id(value: str) -> bool:
    """Whether `value` matches the catalog agent ID format."""
    return bool(_AGENT_ID_RE.fullmatch(value))


def _check_agent_id(value: str) -> str:
    if not is_valid_agent_id(value):
        raise ValueError("Invalid agent ID.")
    return value


AgentID = Annotated[str, Field(pattern=AGENT_ID_PATTERN), AfterValidator(_check_agent_id)]
AgentMode = Literal["ask", "plan", "agent", "auto"]
SandboxPolicy = Literal["workspace", "read_only", "unrestricted"]
PlanStepStatus = Literal["pending", "in_progress", "done", "failed", "skipped"]
SteerMode = Literal["queue", "interrupt"]
ToolCallStatus = Literal[
    "pending_approval",
    "waiting_answer",
    "running",
    "completed",
    "rejected",
    "error",
]
ApprovalDecision = Literal[
    "approve", "reject", "approve_session", "approve_always", "approve_hook", "allow_site"
]
MessageRole = Literal["user", "assistant", "tool", "steer"]
RunOutcome = Literal[
    "completed", "empty", "cut_off", "stopped", "error", "turn_limit", "interrupted"
]


ModelState = Literal[
    "loaded",
    "loading",
    "ready",
    "too_large",
    "downloading",
    "incomplete",
    "drive_missing",
    "no_access",
    "unsupported",
]


class ModelHelper(BaseModel):
    """What guesses the next words for a model, so that it writes faster."""

    state: Literal["there", "missing", "downloading", "built_in"]
    # Whether it is at work, or will be when the model is loaded.
    used: bool = False
    size_bytes: int = 0
    line: str = ""
    download_id: str | None = None


class ContextMemory(BaseModel):
    """What a model needs in memory with a full conversation of this length."""

    tokens: int
    bytes: int


class ModelInfo(BaseModel):
    """A model on this Mac. docs/plan/models.md says what each field means."""

    id: str
    display_name: str
    architecture: str = "unknown"
    params_label: str = ""
    quant_format: str = "MLX"
    size_bytes: int = 0
    loaded: bool = False
    is_abliterated: bool = False
    is_vision: bool = False
    accepts_audio: bool = False
    fits_in_memory: bool = True
    state: ModelState = "ready"
    line: str | None = None
    notes: list[str] = Field(default_factory=list)
    progress: float | None = None
    engine: str | None = None
    uses_tools: bool = True
    thinks: bool = False
    efforts: list[str] = Field(default_factory=list)
    context_max: int | None = None
    context_auto: int | None = None
    context_possible: int | None = None
    context_length: int | None = None
    context_memory: list[ContextMemory] = Field(default_factory=list)
    memory_bytes: int | None = None
    fit: Literal["yes", "tight", "no"] = "yes"
    folder: str | None = None
    owners: list[str] = Field(default_factory=list)
    publisher: str | None = None
    # Its name on huggingface.co, where the rest of it can be fetched.
    repo: str | None = None
    download_id: str | None = None
    helper: ModelHelper | None = None


class PlanStep(BaseModel):
    title: str
    status: PlanStepStatus = "pending"


MessageAttachmentKind = Literal["window", "file"]
MAX_MESSAGE_ATTACHMENTS = 4
MAX_GIVEN_FILES = 20
MAX_MESSAGE_PICTURES = 20
MAX_ATTACHMENT_TEXT_BYTES = 16 * 1024
MAX_ATTACHMENT_TITLE_CHARS = 200
MAX_ATTACHMENT_SOURCE_CHARS = 200
# The whole path of a file, which is of no use without its end.
MAX_GIVEN_SOURCE_CHARS = 4096


def clamp_utf8_bytes(value: str, max_bytes: int = MAX_ATTACHMENT_TEXT_BYTES) -> str:
    """Truncate `value` without splitting a multi-byte UTF-8 character."""
    if max_bytes <= 0:
        return ""
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


class MessageAttachment(BaseModel):
    """Structured context attached to a message or steer, such as a captured window.

    Fields are left unclamped on construction so scrubbing always sees full secrets
    before callers clamp values for storage or display.
    """

    kind: MessageAttachmentKind = "window"
    title: str = ""
    # Of a file, where the agent finds it.
    source: str = ""
    text: str = ""
    # Of a file: its bytes, and what the app that sent it knows it by, so that a message can be taken back and sent again.
    size: int = Field(default=0, ge=0)
    id: str = Field(default="", pattern=r"^([0-9a-f]{32})?$")

    @property
    def longest_source(self) -> int:
        return MAX_GIVEN_SOURCE_CHARS if self.kind == "file" else MAX_ATTACHMENT_SOURCE_CHARS


class GivenFile(BaseModel):
    """A file of a message as an app names it, which it has sent before."""

    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    title: str = ""


def within_limits(attachments: list[MessageAttachment]) -> list[MessageAttachment]:
    """As many as one message takes, of each kind."""
    left = {"window": MAX_MESSAGE_ATTACHMENTS, "file": MAX_GIVEN_FILES}
    kept = []
    for one in attachments:
        if left[one.kind] > 0:
            left[one.kind] -= 1
            kept.append(one)
    return kept


class AudioClip(BaseModel):
    """Metadata for a recorded audio clip attached to a message. Never holds raw bytes."""

    id: str
    mime: str = "audio/mp4"
    duration_seconds: float = Field(default=0.0, ge=0.0)
    size_bytes: int = Field(default=0, ge=0)


class WorkerChoice(BaseModel):
    effort: ReasoningEffort | None = None
    agent_id: AgentID
    model_id: str = Field(min_length=1, max_length=512)


class TurnWorker(WorkerChoice):
    efforts: list[ReasoningEffort] = Field(default_factory=list)
    name: str
    model_name: str
    blocked: str | None = None


class QueuedSteer(BaseModel):
    _arrival: dict[str, float] | None = None
    queue_group: Literal["turn", "following", "paused"] | None = None
    worker: TurnWorker | None = None
    can_change: bool = True
    # A Stop came before it was sent. It waits until a person sends it, and is never sent by itself.
    paused: bool = False
    id: str
    content: str
    mode: SteerMode = "queue"
    image_data_urls: list[str] = Field(default_factory=list)
    audio_clips: list[AudioClip] = Field(default_factory=list)
    created_at: str
    pins: list[PreviewPin] = Field(default_factory=list, max_length=8)
    attachments: list[MessageAttachment] = Field(default_factory=list)

    @field_validator("attachments")
    @classmethod
    def _cap_attachments(cls, value: list[MessageAttachment]) -> list[MessageAttachment]:
        return within_limits(value)


class UserQuestion(BaseModel):
    id: str
    session_id: str
    tool_call_id: str
    question: str
    options: list[str] = Field(default_factory=list)
    allow_custom: bool = True
    purpose: str | None = None
    created_at: str


class ToolCallItem(BaseModel):
    id: str
    name: str
    arguments_json: str
    status: ToolCallStatus = "running"
    diff_preview: str | None = None
    output: str | None = None
    timed_out: bool | None = None
    stop_reason: str | None = None
    approval_id: str | None = None
    question_id: str | None = None
    parent_call_id: str | None = None
    helper_name: str | None = None
    # A file this step emptied, whose text from before is kept and can be put back.
    kept: str | None = None
    kept_path: str | None = None
    kept_after: str | None = None


class Asked(BaseModel):
    """What a button asked the agent for. Its message is a long one that nobody has typed."""

    do: Literal["fix_checks", "fix_clash", "go_on", "hand_over", "help"]
    # Only for `help`: the name of the agent that asks this one. See `agents/helping.py`.
    by: str | None = None
    # Only for `fix_clash`: the branch that changed the same lines.
    branch: str | None = None
    # Only for automatic check fix rounds.
    round: int | None = None
    of_rounds: int | None = None
    auto: bool = False
    # Only for `hand_over`: starts fresh with agreed state and progress, dropping failed tries and earlier thread.
    clean: bool = False

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any, info: Any) -> dict[str, Any]:
        # Omit unset round fields so older clients and payloads stay unchanged.
        out: dict[str, Any] = handler(self)
        if self.by is None:
            out.pop("by", None)
        if self.round is None:
            out.pop("round", None)
        if self.of_rounds is None:
            out.pop("of_rounds", None)
        if not self.auto:
            out.pop("auto", None)
        if not self.clean:
            out.pop("clean", None)
        return out


class Instructions(BaseModel):
    """What the project asks of everybody who works on it, as a model on this Mac was told."""

    # Where it stands. Empty when the project has none any more.
    files: list[str] = Field(default_factory=list)
    # Can be long, and only the model needs it. The apps get the names.
    text: str = Field(default="", exclude=True)


class CatalogSnapshot(BaseModel):
    """Enabled MCP tools and skills as a model on this Mac was told."""

    sha256: str = ""
    # Total enabled entries represented; the body may cap what is listed inline.
    tool_count: int = 0
    skill_count: int = 0
    # Only the model needs the body. The apps get the hash and counts.
    text: str = Field(default="", exclude=True)


CommentSide = Literal["new", "old", "context"]


class LineComment(BaseModel):
    """A comment left on a line in Changes, sent with the next message from the person."""

    id: str
    path: str
    line: int | None = None
    side: CommentSide = "new"
    excerpt: str = ""
    body: str
    created_at: str


PreviewPinKind = Literal["dom", "simulator"]
MAX_PREVIEW_PINS = 8


class PreviewPin(BaseModel):
    """An element or simulator region pointed at in Preview and sent with a message."""

    id: str = ""
    kind: PreviewPinKind = "dom"
    label: str = ""
    source_file: str | None = None
    source_line: int | None = None
    selector: str | None = None
    role: str | None = None
    text: str | None = None
    rect: list[float] | None = None
    image_data_url: str | None = None

    @field_validator("rect")
    @classmethod
    def _check_rect(cls, value: list[float] | None) -> list[float] | None:
        if value is None:
            return None
        if len(value) != 4 or not all(math.isfinite(item) for item in value):
            raise ValueError("rect must contain 4 finite numbers [x, y, w, h].")
        return value


class ChatMessage(BaseModel):
    worker: TurnWorker | None = None
    id: str
    session_id: str
    role: MessageRole
    content: str = ""
    reasoning_content: str | None = None
    thinking_seconds: float | None = None
    image_data_urls: list[str] = Field(default_factory=list)
    audio_clips: list[AudioClip] = Field(default_factory=list)
    tool_calls: list[ToolCallItem] = Field(default_factory=list)
    # The mode that a message of a person was sent in.
    agent_mode: AgentMode | None = None
    created_at: str
    # `None` for what somebody typed.
    asked: Asked | None = None
    # What the model was told along with it. `None` when it knew that already.
    instructions: Instructions | None = None
    # Enabled MCP tools and skills told along with it. `None` when unchanged.
    catalog: CatalogSnapshot | None = None
    # Files that the person had changed by hand since the message before, as seen from the folder of the session.
    # The agent is told their names.
    by_hand: list[str] = Field(default_factory=list)
    # Comments left on changed lines that were sent with this message.
    comments: list[LineComment] = Field(default_factory=list)
    # Elements or simulator regions pointed at in Preview and sent with this message.
    pins: list[PreviewPin] = Field(default_factory=list)
    # Structured attachments (such as captured windows) sent with this message.
    attachments: list[MessageAttachment] = Field(default_factory=list)

    @field_validator("pins")
    @classmethod
    def _cap_pins(cls, value: list[PreviewPin]) -> list[PreviewPin]:
        return value[:MAX_PREVIEW_PINS]

    @field_validator("attachments")
    @classmethod
    def _cap_attachments(cls, value: list[MessageAttachment]) -> list[MessageAttachment]:
        return within_limits(value)


class ApprovalRequest(BaseModel):
    id: str
    session_id: str
    tool_call_id: str
    tool_name: str
    summary: str
    arguments_json: str
    diff_preview: str | None = None
    command: str | None = None
    sandboxed: bool | None = None
    serious: bool = False
    hook_name: str | None = None
    hook_summary: str | None = None
    hook_sha256: str | None = None
    created_at: str


# The name until the first message gives a better one. Older helpers used the second.
NEW_SESSION_TITLE = "New session"
UNNAMED_TITLES = (NEW_SESSION_TITLE, "New Chat")
_LONGEST_TITLE = 48


def title_for(text: str) -> str:
    """A name for what was asked: its first sentence, or as many whole words as fit."""
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    sentence = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
    if len(sentence) >= 12:
        line = sentence
    if len(line) > _LONGEST_TITLE:
        start = line[: _LONGEST_TITLE + 1]
        return (start.rsplit(None, 1)[0] if " " in start else start[:-1]).rstrip(" ,;:.-") + "..."
    return line if line.endswith("..") else line.removesuffix(".")


def _automatic_or_useful(length: int) -> int:
    if 0 < length < 1024:
        raise ValueError("A conversation needs at least 1024 tokens. 0 is automatic.")
    return length


# In tokens. 0 means as much as there is room for.
ContextLength = Annotated[int, Field(ge=0, le=1048576), AfterValidator(_automatic_or_useful)]


class LastRun(BaseModel):
    """How the work on the last message ended, so that no screen has to guess.

    completed: it said it was done. empty: it stopped without a word. cut_off: its answer reached
    the length limit. stopped: a person stopped it. error: something failed, `detail` says what.
    turn_limit: it used all its steps. interrupted: the helper ended while it worked.
    """

    outcome: RunOutcome
    detail: str | None = None
    detail_copy: dict[str, Any] | None = Field(default=None, exclude=True)
    started_at: str | None = None
    ended_at: str | None = None


WorkState = Literal["needs_you", "working", "ready", "done"]


class WorkStep(BaseModel):
    do: str
    title: str
    note: str | None = None
    # Plain words instead of the filled button.
    quiet: bool = False
    # Who takes over, for `switch`.
    agent: str | None = None


class OtherStep(BaseModel):
    do: str
    title: str


class WorkAsks(BaseModel):
    kind: Literal["approval", "question", "secret"]
    id: str
    at_stake: bool = False
    fits_banner: bool = False
    same_count: int = 0
    is_command: bool = Field(False, exclude=True)


class LeftOut(BaseModel):
    """New files in the thousands, or very large ones. They are counted and not read."""

    files: int
    places: list[str] = Field(default_factory=list)


class WorkChanges(BaseModel):
    files: int
    # Nobody knows them in a folder without Git.
    added: int | None = None
    removed: int | None = None
    open_files: int = 0
    commits: int = 0
    left_out: LeftOut | None = None


class WorkChecks(BaseModel):
    state: Literal["none", "looking", "waiting", "running", "passed", "failed", "old", "stopped"] = "none"
    name: str | None = None
    passed: int = 0
    failed: int = 0
    seconds: float | None = None
    at: str | None = None
    first_failure: str | None = None
    where: Literal["copy", "folder"] | None = None
    guard_blocked: int = 0
    guard_warned: int = 0
    fix_round: int = 0
    fix_rounds: int = 3
    has_proof: bool = False
    proof_stale: bool = False


class ProofStatus(BaseModel):
    """Proof availability and freshness emitted on Work even when checks are absent."""

    has_proof: bool = False
    proof_stale: bool = False
    had_sign_in: bool = False


class ProofSummary(BaseModel):
    """API summary of before, after, and recording proof captures for a session."""

    before_url: str | None = None
    after_url: str | None = None
    recording_url: str | None = None
    before_tree: str | None = None
    after_tree: str | None = None
    is_stale: bool = False
    captured_at: str | None = None
    had_sign_in: bool = False


class ClashWith(BaseModel):
    id: str | None = None
    title: str
    files: list[str]
    kind: Literal["lines", "same_file"]
    is_main: bool = False


class WorkClash(BaseModel):
    state: Literal["none", "lines", "same_file", "looking"] = "none"
    others: list[ClashWith] = Field(default_factory=list)

    @model_serializer
    def _with(self) -> dict[str, Any]:
        return {"state": self.state, "with": [other.model_dump() for other in self.others]}


class SolvedPlace(BaseModel):
    path: str
    first_line: int
    ours: int
    theirs: int
    commit: str
    before: str
    ref: str


class WorkMain(BaseModel):
    solutions: list[str] = Field(default_factory=list)
    solved: list[SolvedPlace] = Field(default_factory=list)
    taken_back: list[SolvedPlace] = Field(default_factory=list)
    state: Literal["open", "in_main", "lost", "unclear", "looking"]
    branch: str | None = None
    ahead: int = 0
    behind: int = 0
    lines: int = 0
    missing: int = 0
    # Lines that arrived and were changed there by something later.
    changed: int = 0
    at: str | None = None
    piece: str | None = None


class WorkLimit(BaseModel):
    agent: str
    name: str
    until: str | None = None
    goes_on: bool = False


GuardKind = Literal["same_error", "no_progress", "stall", "file_emptied", "disk_low"]


class WorkGuard(BaseModel):
    """A stop triggered outside the model."""

    kind: GuardKind
    count: int = 0
    at: str
    file: str | None = None
    saved: bool = True
    line: str


class WorkHandover(BaseModel):
    """A hand-over from one agent to another."""

    from_agent: str
    to_agent: str
    step: str | None = None
    kept_attempts: int = 0
    clean: bool = False
    auto: bool = False
    at: str


class WorkRequest(BaseModel):
    """A pull request that belongs to the work."""

    number: int
    url: str
    state: Literal["open", "merged", "closed"] = "open"
    # Checks that failed there.
    failed: int = 0
    # Checks or a review: others are at work. Changes, a clash or a draft: a person has to do something. Without any of
    # them it can be merged.
    waits_for: Literal["checks", "review", "changes", "clash", "draft"] | None = None


class WorkLanding(BaseModel):
    class Step(StrEnum):
        COMMIT = "commit"
        COMPARE = "compare"
        TAKE_IN = "take_in"
        CHECK = "check"
        PREPARE_MERGES = "prepare_merges"
        APPLY_LOCAL = "apply_local"
        MERGE = "merge"
        PROVE = "prove"

    step: str
    line: str
    landing_id: str | None = None
    # 1 is its turn.
    place: int = 1
    at: str | None = None


class WorkRace(BaseModel):
    """Links a session to the race it belongs to."""

    id: str
    recommended: bool = False
    kept: bool = False


RepoKind = Literal["git", "submodule", "plain"]


class WorkRepo(BaseModel):
    """Per-repository state inside a multi-repository session."""

    id: str
    name: str
    rel_path: str
    kind: RepoKind = "git"
    read_only: bool = False
    remote: str | None = None
    changes: WorkChanges | None = None
    checks: WorkChecks | None = None
    clash: WorkClash | None = None
    main: WorkMain | None = None
    request: WorkRequest | None = None
    push_state: str | None = None
    push_error: str | None = None
    tip: str | None = None
    tree: str | None = None
    target_tip: str | None = None
    landing_state: str | None = None
    parent_repo_id: str | None = None


class WorkGroup(BaseModel):
    """Links a session to the split-plan group it belongs to."""

    id: str
    title: str
    part: int
    of: int
    waits_for: str | None = None


class Work(BaseModel):
    """The state of a session's work: one of four, with the reason, one line and the next step."""

    state: WorkState
    why: str
    line: str
    next: WorkStep | None = None
    also: list[OtherStep] = Field(default_factory=list)
    order: int = 0
    seen: bool = True
    asks: WorkAsks | None = None
    changes: WorkChanges | None = None
    checks: WorkChecks | None = None
    proof: ProofStatus | None = None
    clash: WorkClash | None = None
    main: WorkMain | None = None
    request: WorkRequest | None = None
    limit: WorkLimit | None = None
    guard: WorkGuard | None = None
    handover: WorkHandover | None = None
    landing: WorkLanding | None = None
    race: WorkRace | None = None
    group: WorkGroup | None = None
    # Files that the person has changed by hand since the last message. The next one takes them along.
    by_hand: list[str] = Field(default_factory=list)
    # External sources read in this session, such as web hosts or MCP servers.
    outside_read: list[str] = Field(default_factory=list)
    event_id: str | None = None
    # Always `None` for 0 or 1 repository so single-repo payloads stay unchanged.
    repos: list[WorkRepo] | None = None
    landing_id: str | None = None

    undo_tips: dict[str, str] | None = None

    @field_validator("repos")
    @classmethod
    def _single_repo_is_none(cls, value: list[WorkRepo] | None) -> list[WorkRepo] | None:
        if value is None or len(value) <= 1:
            return None
        return value

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any, info: Any) -> dict[str, Any]:
        # Omit `repos` when unset so single-repo JSON matches the existing format byte-for-byte.
        out: dict[str, Any] = handler(self)
        if self.repos is None:
            out.pop("repos", None)
        # An explicit grant from an older client can still be understood. Never
        # suggest one for a command that Decisions sends to review.
        if self.asks and self.asks.is_command and self.asks.at_stake and "also" in out:
            out["also"] = [step for step in out["also"] if step.get("do") != "always_allow"]
        return out


MoveState = Literal[
    "idle",
    "preparing",
    "transferring",
    "verifying",
    "awaiting_finalize",
    "committed",
    "moved",
    "rolled_back",
]


class SessionMove(BaseModel):
    """Fenced ownership state for moving a session between places."""

    held_by: str
    epoch: int = 0
    move_id: str | None = None
    move_state: MoveState = "idle"
    target_id: str | None = None
    missing_env_keys: list[str] = Field(default_factory=list)
    forked_from: str | None = None
    forked_to: str | None = None
    finalize_sent: bool = False


class SessionSummary(BaseModel):
    worker: TurnWorker | None = Field(default=None, exclude=True)

    def for_turn(self, worker: TurnWorker | None) -> SessionSummary:
        if worker is None:
            return self
        return self.model_copy(update={
            "reasoning_effort": worker.effort or self.reasoning_effort,
            "agent_id": worker.agent_id, "model_id": worker.model_id, "worker": worker, "fast": False,
            "bypass": self.bypass and self.agent_id == worker.agent_id,
        })

    id: str
    title: str
    title_key: str | None = Field(default=None, exclude=True)

    def is_unnamed(self) -> bool:
        if self.title_key is None:
            return self.title in UNNAMED_TITLES
        return self.title_key == "new_session"

    def display_title(self) -> str:
        if self.is_unnamed() and self.title == NEW_SESSION_TITLE:
            return i18n.t("new_session", NEW_SESSION_TITLE)
        return self.title

    workspace_path: str
    # Who works in it: "local" for a model on this Mac, or another agent such as "claude".
    agent_id: str = "local"
    # For imported iPhone sessions, the label of the model used there.
    origin_label: str | None = None
    # The repository a copy of its own was made from. Then `workspace_path` is that copy.
    copy_of: str | None = None
    # For another agent, the name that agent has for its model, or "default".
    model_id: str
    reasoning_effort: ReasoningEffort = "medium"
    fast: StrictBool = False
    agent_mode: AgentMode = "agent"
    bypass: StrictBool = False
    sandbox_policy: SandboxPolicy = "workspace"
    context_length: int = 32768
    auto_approve: bool = False
    plan_steps: list[PlanStep] = Field(default_factory=list)
    current_focus: str | None = None
    created_at: str
    updated_at: str
    message_count: int = 0
    context_cut: str | None = Field(default=None, exclude=True)
    has_pending_approval: bool = False
    has_pending_question: bool = False
    is_active: bool = False
    active_state: str = "idle"
    active_started_at: str | None = None
    # `None` for a session from an older helper, or one that has not worked yet.
    last_run: LastRun | None = None
    work: Work | None = None
    pinned: bool = False
    later_until: str | None = None
    archived_at: str | None = None
    project_path: str | None = None
    branch: str | None = None
    move: SessionMove | None = None
    # `workspace_path` was made for this work and belongs to no project. See `OwnFolders`.
    without_project: bool = False
    # The session whose agent asked for this one's help. It works in the same folder. See `agents/helping.py`.
    helper_of: str | None = None

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any, info: Any) -> dict[str, Any]:
        # Omit what few sessions have, so all others match the existing JSON format.
        out: dict[str, Any] = handler(self)
        if self.move is None:
            out.pop("move", None)
        if not self.without_project:
            out.pop("without_project", None)
        if self.helper_of is None:
            out.pop("helper_of", None)
        return out

    @property
    def is_in_copy(self) -> bool:
        """Once its work is in main, the copy can be taken away. Then it is in the original folder
        until the next message, which gets a new one."""
        return self.copy_of is not None and self.copy_of != self.workspace_path


class SessionDetail(BaseModel):
    session: SessionSummary
    messages: list[ChatMessage]
    pending_approvals: list[ApprovalRequest]
    pending_questions: list[UserQuestion] = Field(default_factory=list)
    queued_steers: list[QueuedSteer] = Field(default_factory=list)
    is_active: bool = False
    active_state: str = "idle"
    # What it does at this moment, in words, such as "Reading 42K tokens".
    active_detail: str | None = None
    active_started_at: str | None = None


class CreateSessionRequest(BaseModel):
    ready_id: str | None = Field(default=None, max_length=64)
    issue_number: int | str | None = None
    tracker: str | None = Field(default=None, max_length=100)
    title: str | None = None
    workspace_path: str | None = None
    agent_id: AgentID = "local"
    # Works in a second folder of the same repository, on a branch of its own.
    own_copy: bool = False
    model_id: str | None = None
    reasoning_effort: ReasoningEffort = "medium"
    fast: StrictBool = False
    agent_mode: AgentMode = "agent"
    bypass: StrictBool = False
    sandbox_policy: SandboxPolicy = "workspace"
    context_length: ContextLength = 0
    auto_approve: bool = False
    # Optional repository IDs from `Project.repos`; omitted selects all writable Git repos.
    repos: list[str] | None = None
    # The start of the first message. Work without a project names its folder after it.
    first_words: str | None = Field(default=None, max_length=2000)


class RepoCommit(BaseModel):
    expected_tip: str | None = Field(default=None, min_length=1, max_length=64)
    expected_tree: str | None = Field(default=None, min_length=1, max_length=64)
    repo_id: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=20_000)

    @field_validator("repo_id")
    @classmethod
    def _non_blank_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("repo_id must not be empty.")
        return cleaned

    @field_validator("message")
    @classmethod
    def _non_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be empty.")
        return value


class CommitRequest(BaseModel):
    message: str | None = Field(default=None, max_length=20_000)
    push: bool = False
    repo_commits: list[RepoCommit] | None = None

    @model_validator(mode="after")
    def _require_message_or_repo_commits(self) -> CommitRequest:
        has_message = bool(self.message and self.message.strip())
        has_repo_commits = bool(self.repo_commits)
        if not has_message and not has_repo_commits:
            raise ValueError("Provide a non-empty message or repo_commits.")
        if self.repo_commits:
            seen: set[str] = set()
            for entry in self.repo_commits:
                if entry.repo_id in seen:
                    raise ValueError(f"Duplicate repo_id in repo_commits: {entry.repo_id}")
                seen.add(entry.repo_id)
        return self


class BranchRequest(BaseModel):
    name: str = Field(max_length=200)


class PullRequestRequest(BaseModel):
    title: str = Field(max_length=300)
    body: str = Field(default="", max_length=60_000)
    draft: bool = False


class RestoreRequest(BaseModel):
    # A message, for how the files were before it, or "undo" for before the last time.
    message_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")


class UpdateSessionRequest(BaseModel):
    title: str | None = None
    agent_id: AgentID | None = None
    model_id: str | None = None
    reasoning_effort: ReasoningEffort | None = None
    fast: StrictBool | None = None
    agent_mode: AgentMode | None = None
    bypass: StrictBool | None = None
    sandbox_policy: SandboxPolicy | None = None
    context_length: ContextLength | None = None
    auto_approve: bool | None = None
    workspace_path: str | None = None
    pinned: bool | None = None
    later: str | None = None
    archived: bool | None = None


class LoadModelRequest(BaseModel):
    model_id: str = Field(min_length=1)
    context_length: ContextLength = 0


class ModelReadyRequest(BaseModel):
    """Somebody types: in a session, or in a new one that will be made when the message is sent."""

    session_id: str | None = Field(default=None, max_length=64)
    ready_id: str | None = Field(default=None, max_length=64)
    cancel: StrictBool = False
    live: StrictBool = False
    agent_id: AgentID = "local"
    sandbox_policy: SandboxPolicy = "workspace"
    bypass: StrictBool = False
    fast: StrictBool = False
    auto_approve: bool = False
    model_id: str = Field(default="", max_length=512)
    workspace_path: str = Field(default="", max_length=4096)
    agent_mode: AgentMode = "agent"
    reasoning_effort: ReasoningEffort = "medium"
    context_length: ContextLength = 0


class ApprovalDecisionRequest(BaseModel):
    decision: ApprovalDecision
    hook_sha256: str | None = Field(default=None, max_length=64)


class QuestionAnswerRequest(BaseModel):
    answer: str
