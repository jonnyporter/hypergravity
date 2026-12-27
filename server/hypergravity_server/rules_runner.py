"""Durable rule runner with own copies, taint wrapping, budgets, recovery, and hard gates.

All run and step state goes through the shared write-ahead journal in `rules_store.py`
(`owner_kind = "rule"`). Night-shift rows (`owner_kind = "night"`) are never touched here.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import aiosqlite

from .disk_space import is_disk_full_error
from . import words
from .agents.catalog import LOCAL_AGENT
from .files.hiding import Values, without_secrets
from .files.net import combine_values, get_global_values
from .files.spots import Refused
from .git_run import GitProblem
from .git_run import ask as git_ask
from .git_work import go_back, is_our_copy, look_back, make_copy, take_snapshot
from .night_power import RULES_DISK_FLOOR_GB, PowerProbe, PowerStatus
from .rules_file import RuleFileError, RuleSpec, RuleStep
from .rules_store import DEFAULT_BATCH_LIMIT, MAX_RESULT_JSON_BYTES, RulesStore, read_rule_toml
from .tools import MAX_OUTPUT_CHARS, execute_tool_detailed
from .tools_web import wrap_external_content
from .work import clean_taint_source
from .work_agreed import _fresh_values, _merge_net_values

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .models import SessionSummary
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

DISK_RESUME_HYSTERESIS_GB = 0.5
READ_ONLY_BACKOFF_SECONDS: tuple[float, ...] = (10.0, 30.0)
EXTERNAL_BUDGET_NOTE = words.RULE_EXTERNAL_BUDGET
_MAX_POLL_SECONDS = 0.05


class RuleRunnerError(RuntimeError):
    """Base error raised by rule execution and decision operations."""

    status_code: int = 409

    def __init__(self, detail: str, *, status_code: int | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code


class RulePausedError(RuleRunnerError):
    """Raised when global pause, disk pause, or a changed rule file blocks execution."""


class RuleBudgetError(RuleRunnerError):
    """Raised when a rule hits its daily, time, or token budget."""

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        tokens_used: int = 0,
    ) -> None:
        super().__init__(detail, status_code=status_code)
        self.tokens_used = max(0, int(tokens_used))


class RuleRunConflictError(RuleRunnerError):
    """Raised when a run slot, active rule, or step approval conflicts with current state."""


class RuleNonGitError(RuleRunnerError):
    """Raised when a non-Git project tries to run a rule mode other than read-only ask."""

    status_code = 400


class RuleDiskFullError(RuleRunnerError):
    """Raised when free disk space drops below the floor or writes fail with ENOSPC."""

    status_code = 507


@dataclass(frozen=True)
class RuleAlert:
    kind: str
    rule_id: str
    message: str
    run_id: str | None = None
    step_run_id: str | None = None


@dataclass(frozen=True)
class StepContext:
    rule_id: str
    run_id: str
    step_run_id: str
    spec: RuleSpec
    step: RuleStep
    project_path: str
    work_folder: str
    copy_path: str | None
    session_id: str | None
    external_prompt: str | None
    prior_has_result: bool
    remaining_seconds: float
    remaining_tokens: int
    is_external_cli: bool
    answer: str | None = None


@dataclass(frozen=True)
class StepOutcome:
    succeeded: bool = True
    has_result: bool = False
    summary: str | None = None
    output: dict[str, Any] | None = None
    error: str | None = None
    tokens_used: int = 0
    file_changes: bool = False
    findings: bool = False
    payload: dict[str, Any] | None = None
    note: str | None = None


@dataclass
class RecoveryReport:
    inspected_runs: int = 0
    resumed_runs: list[str] = field(default_factory=list)
    retried_steps: list[str] = field(default_factory=list)
    restored_checkpoints: list[str] = field(default_factory=list)
    uncertain_steps: list[str] = field(default_factory=list)
    paused_steps: list[str] = field(default_factory=list)
    failed_runs: list[str] = field(default_factory=list)
    skipped_because_paused: bool = False


AlertFn = Callable[[RuleAlert], Awaitable[None]]
AgentExecutor = Callable[[StepContext, str], Awaitable[StepOutcome]]
CommandExecutor = Callable[[StepContext], Awaitable[StepOutcome]]
GateExecutor = Callable[[StepContext, Mapping[str, Any]], Awaitable[StepOutcome]]
NotifyFn = Callable[[StepContext, str], Awaitable[None]]
EventFn = Callable[[dict[str, Any]], Awaitable[None]]


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_payload_sha256(payload: Mapping[str, Any]) -> tuple[str, str]:
    """Serialize a hold payload deterministically and return `(json_text, sha256_hex)`."""
    canonical = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return canonical, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def format_external_events(
    events: Sequence[Mapping[str, Any]],
    *,
    source: str,
    max_batch: int = DEFAULT_BATCH_LIMIT,
    max_chars: int = MAX_OUTPUT_CHARS,
) -> str:
    """Wrap bounded external event summaries in `<external_content>` preserving overflow counts."""
    raw_source = source.strip().lower()
    if raw_source in ("github", "webhook"):
        clean_source = raw_source
    else:
        clean_source = clean_taint_source(source) or "external"
    shown_cap = max(0, min(len(events), max_batch))
    wrapper_overhead = len(wrap_external_content("", clean_source, limit=max_chars))
    body_budget = max(0, max_chars - wrapper_overhead)
    lines: list[str] = []
    used = 0
    for idx, item in enumerate(events[:shown_cap]):
        line = json.dumps(dict(item), ensure_ascii=False, separators=(",", ":"))
        remaining_after = len(events) - (idx + 1)
        footer = f"\nand {remaining_after} more events" if remaining_after > 0 else ""
        added = len(line) + (1 if lines else 0)
        if used + added + len(footer) > body_budget:
            break
        lines.append(line)
        used += added
    extra = len(events) - len(lines)
    if extra > 0:
        footer = f"and {extra} more {'event' if extra == 1 else 'events'}"
        if lines:
            body = "\n".join(lines) + "\n" + footer
        else:
            body = footer[:body_budget]
    else:
        body = "\n".join(lines)
    return wrap_external_content(body, clean_source, limit=max_chars)


def build_step_prompt(
    step: RuleStep,
    *,
    external_block: str | None = None,
    prior_summary: str | None = None,
) -> str:
    """Assemble the prompt for one agent step, placing wrapped untrusted data up front."""
    parts: list[str] = []
    if external_block:
        parts.append(external_block)
    if prior_summary:
        parts.append(f"Previous step summary:\n{prior_summary}")
    if step.prompt:
        parts.append(step.prompt)
    return "\n\n".join(parts)


def is_quiet_run(
    *,
    succeeded: bool,
    has_result: bool,
    file_changes: bool,
    findings: bool,
    had_holds: bool,
) -> bool:
    """Return True when a finished rule run did nothing worth alerting or keeping open."""
    return succeeded and not has_result and not file_changes and not findings and not had_holds


def _resolve_target_folder(project_path: str, project_rel: str) -> str:
    root = Path(os.path.realpath(project_path))
    if not root.is_dir():
        raise RuleRunnerError(words.NO_SUCH_FOLDER, status_code=404)
    rel = (project_rel or ".").strip()
    if rel in ("", "."):
        return str(root)
    candidate = Path(os.path.realpath(root / rel))
    if not candidate.is_relative_to(root) or not candidate.is_dir():
        raise RuleRunnerError(words.NO_SUCH_FOLDER, status_code=400)
    return str(candidate)


def _backoff_for(attempt: int) -> float:
    idx = max(0, min(attempt - 1, len(READ_ONLY_BACKOFF_SECONDS) - 1))
    return READ_ONLY_BACKOFF_SECONDS[idx]


def _step_should_run(step: RuleStep, *, prior_has_result: bool, prior_failed: bool) -> bool:
    if step.when == "on_failure":
        return prior_failed
    if step.when == "on_change":
        return not prior_failed and prior_has_result
    return not prior_failed


def _parse_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _latest_steps(step_rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    latest: dict[str, Mapping[str, Any]] = {}
    for row in step_rows:
        sid = str(row["step_id"])
        prev = latest.get(sid)
        if prev is None or int(row["attempt"]) >= int(prev["attempt"]):
            latest[sid] = row
    return latest


def _token_total(rt: Any) -> int:
    return max(0, int(rt.run_tokens_in)) + max(0, int(rt.run_tokens_out))


_SKIP_SCRUB_KEYS: frozenset[str] = frozenset(
    {
        "type",
        "sha256",
        "payload_sha256",
        "idempotency_key",
        "event_kind",
        "owner_kind",
        "state",
        "effect",
        "source",
    }
)


def _should_skip_scrub_key(key: str) -> bool:
    return key in _SKIP_SCRUB_KEYS or key == "id" or key.endswith("_id")


def _scrub_value_local(value: Any, values: Values | None, key: str = "") -> Any:
    if isinstance(value, str):
        if _should_skip_scrub_key(key):
            return value
        out = values.out_of(value) if values is not None else value
        return without_secrets(out)
    if isinstance(value, Mapping):
        return {str(k): _scrub_value_local(v, values, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_value_local(elem, values, key) for elem in value]
    if isinstance(value, tuple):
        return [_scrub_value_local(elem, values, key) for elem in value]
    return value


def _scrub_json_capped(value: Mapping[str, Any] | None, extra_values: Values | None) -> str | None:
    if value is None:
        return None
    values = combine_values(extra_values, get_global_values())
    raw = json.dumps(_scrub_value_local(value, values), ensure_ascii=False)
    encoded = raw.encode("utf-8")
    if len(encoded) <= MAX_RESULT_JSON_BYTES:
        return raw
    size = len(encoded)
    low, high = 0, min(len(raw), MAX_RESULT_JSON_BYTES)
    best = json.dumps({"truncated": True, "size_bytes": size, "preview": ""}, ensure_ascii=False)
    while low <= high:
        mid = (low + high) // 2
        candidate = json.dumps({"truncated": True, "size_bytes": size, "preview": raw[:mid]}, ensure_ascii=False)
        if len(candidate.encode("utf-8")) <= MAX_RESULT_JSON_BYTES:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


def _scrub_text_local(text: str | None, extra_values: Values | None) -> str | None:
    if text is None:
        return None
    values = combine_values(extra_values, get_global_values())
    cleaned = values.out_of(text) if values is not None else text
    return without_secrets(cleaned)


def _scrub_outcome(outcome: StepOutcome, values: Values | None) -> StepOutcome:
    return StepOutcome(
        succeeded=outcome.succeeded,
        has_result=outcome.has_result,
        summary=_scrub_text_local(outcome.summary, values),
        output=_scrub_value_local(outcome.output, values) if outcome.output is not None else None,
        error=_scrub_text_local(outcome.error, values),
        tokens_used=outcome.tokens_used,
        file_changes=outcome.file_changes,
        findings=outcome.findings,
        payload=_scrub_value_local(outcome.payload, values) if outcome.payload is not None else None,
        note=_scrub_text_local(outcome.note, values),
    )


def _verify_step_matches_spec(
    step_row: Mapping[str, Any],
    loaded_spec: RuleSpec,
    *,
    require_action: bool,
) -> RuleStep | None:
    step_def = next((item for item in loaded_spec.steps if item.id == step_row["step_id"]), None)
    if step_def is None or step_def.kind != str(step_row["kind"]):
        return None
    if str(step_row["kind"]) == "gate":
        stored = _parse_json_dict(step_row.get("result_json"))
        payload = stored.get("payload") if isinstance(stored.get("payload"), dict) else {}
        expected_action = payload.get("action")
        if require_action:
            if expected_action is None or step_def.action != expected_action:
                return None
        elif expected_action is not None and step_def.action != expected_action:
            return None
    return step_def


async def _default_is_git_repo(folder: str) -> bool:
    return await git_ask(folder, "rev-parse", "--is-inside-work-tree") == "true"


async def _folder_has_changes(folder: str | None, base_head: str | None) -> bool:
    if not folder or not Path(folder).is_dir():
        return False
    status = await git_ask(folder, "status", "--porcelain")
    if status:
        return True
    if base_head:
        now_head = await git_ask(folder, "rev-parse", "--verify", "HEAD")
        return bool(now_head and now_head != base_head)
    return False


class RulesRunner:
    """Executes declarative rules with durable journaling, budgets, taint, and recovery."""

    def __init__(
        self,
        store: RulesStore,
        *,
        agent: AgentRunner | None = None,
        keeper: WorkKeeper | None = None,
        power_probe: PowerProbe | None = None,
        disk_floor_gb: float = RULES_DISK_FLOOR_GB,
        alert_fn: AlertFn | None = None,
        agent_executor: AgentExecutor | None = None,
        command_executor: CommandExecutor | None = None,
        gate_executor: GateExecutor | None = None,
        notify_fn: NotifyFn | None = None,
        on_event: EventFn | None = None,
        default_model_of: Callable[[str], Awaitable[str]] | None = None,
        is_git_repo_fn: Callable[[str], Awaitable[bool]] | None = None,
        make_copy_fn: Callable[..., Awaitable[str]] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now_fn: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store = store
        self._agent = agent
        self._keeper = keeper
        self._power_probe = power_probe or PowerProbe()
        self._disk_floor_gb = float(disk_floor_gb)
        self._alert_fn = alert_fn
        self._agent_executor = agent_executor
        self._command_executor = command_executor
        self._gate_executor = gate_executor
        self._notify_fn = notify_fn
        self._on_event = on_event
        self._default_model_of = default_model_of
        self._is_git_repo_fn = is_git_repo_fn or _default_is_git_repo
        self._make_copy_fn = make_copy_fn or make_copy
        self._sleep_fn = sleep_fn
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._monotonic_fn = monotonic_fn

        self._active_rules: dict[str, str] = {}
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._active_sessions: dict[str, str] = {}
        self._rule_locks: dict[str, asyncio.Lock] = {}
        self._disk_paused_mem = False
        self._disk_alerted = False

    def _lock_for(self, rule_id: str) -> asyncio.Lock:
        lock = self._rule_locks.get(rule_id)
        if lock is None:
            lock = asyncio.Lock()
            self._rule_locks[rule_id] = lock
        return lock

    def _now(self) -> datetime:
        return self._now_fn().astimezone(UTC)

    def _now_iso(self) -> str:
        return _utc_iso(self._now())

    async def _emit_alert(self, alert: RuleAlert) -> None:
        if self._alert_fn is not None:
            await self._alert_fn(alert)

    async def _emit_event(self, event: dict[str, Any]) -> None:
        if self._on_event is not None:
            await self._on_event(event)

    def _mark_rule_session(self, session_id: str) -> None:
        if self._agent is not None:
            self._agent.mark_rule_session(session_id)
        elif self._keeper is not None:
            self._keeper.mark_rule_session(session_id)

    async def _step_secret_values(
        self,
        project_path: str,
        work_folder: str,
        session_id: str | None,
        extra_values: Values | None,
    ) -> Values | None:
        folders = tuple(
            dict.fromkeys(
                folder for folder in (work_folder, project_path) if folder and os.path.isdir(folder)
            )
        )
        fresh: Values | None = None
        if folders:
            with suppress(Exception):
                fresh = await _fresh_values(folders)
        if self._agent is not None and session_id is not None:
            if fresh is None:
                fresh = Values()
            _merge_net_values(fresh, self._agent.nets, session_id)
        return combine_values(extra_values, fresh, get_global_values())

    async def _pause_file_changed(self, rule_id: str, *, run_id: str | None = None) -> None:
        await self.store.update_rule_state(rule_id, enabled=False, paused_reason="file_changed")
        await self._emit_alert(
            RuleAlert(kind="file_changed", rule_id=rule_id, message=words.RULE_FILE_CHANGED, run_id=run_id)
        )

    # ------------------------------------------------------------------ disk & power

    def check_disk_space(self, project_paths: Sequence[str | Path] = ()) -> PowerStatus:
        """Probe disk readiness via `night_power.PowerProbe` using the 2.0 GB rule floor."""
        return self._power_probe.check(
            project_paths=project_paths,
            data_dir=self.store.db.db_path.parent,
            disk_floor_gb=self._disk_floor_gb,
        )

    async def ensure_disk_ready(
        self,
        project_paths: Sequence[str | Path] = (),
        *,
        rule_id: str | None = None,
        run_id: str | None = None,
    ) -> PowerStatus:
        """Pause globally below the disk floor; resume strictly above floor + 0.5 GB."""
        globals_row = await self.store.get_globals()
        was_paused = bool(globals_row["disk_paused"]) or self._disk_paused_mem
        resume_floor = self._disk_floor_gb + DISK_RESUME_HYSTERESIS_GB

        if was_paused:
            probe_paths = list(project_paths)
            for state in await self.store.list_rule_states():
                if state.get("paused_reason") == "disk_low" and state.get("project_path"):
                    probe_paths.append(str(state["project_path"]))
            probe_paths = list(dict.fromkeys(probe_paths))
            status = await asyncio.to_thread(self.check_disk_space, probe_paths)
            is_low = status.disk_low_path is not None or status.disk_free_gb is None
            if not is_low and status.disk_free_gb is not None and status.disk_free_gb > resume_floor:
                await self.store.set_globals(disk_paused=False)
                for state in await self.store.list_rule_states():
                    if state.get("paused_reason") == "disk_low":
                        await self.store.update_rule_state(str(state["id"]), paused_reason=None)
                self._disk_paused_mem = False
                self._disk_alerted = False
                await self._emit_event({"type": "rules_disk_resumed", "free_gb": status.disk_free_gb})
                return status
            if rule_id is not None or run_id is not None:
                await self.handle_disk_full(rule_id=rule_id, run_id=run_id, reason=words.RULE_DISK_LOW)
            raise RuleDiskFullError(words.RULE_DISK_LOW)

        status = await asyncio.to_thread(self.check_disk_space, project_paths)
        is_low = status.disk_low_path is not None or status.disk_free_gb is None
        if is_low:
            await self.handle_disk_full(rule_id=rule_id, run_id=run_id, reason=words.RULE_DISK_LOW)
            raise RuleDiskFullError(words.RULE_DISK_LOW)
        return status

    async def handle_disk_full(
        self,
        *,
        rule_id: str | None = None,
        run_id: str | None = None,
        step_run_id: str | None = None,
        reason: str = words.RULE_DISK_LOW,
    ) -> None:
        """Pause rules globally on low disk or ENOSPC without counting a rule failure."""
        already_alerted = self._disk_alerted
        self._disk_paused_mem = True
        with suppress(sqlite3.OperationalError, OSError):
            globals_row = await self.store.get_globals()
            if globals_row["disk_paused"]:
                already_alerted = True
            await self.store.set_globals(disk_paused=True)
        if rule_id is not None:
            with suppress(sqlite3.OperationalError, OSError):
                state = await self.store.get_rule_state(rule_id)
                if state is not None and state.get("paused_reason") is None:
                    await self.store.update_rule_state(rule_id, paused_reason="disk_low")
        if step_run_id is not None:
            with suppress(sqlite3.OperationalError, OSError):
                await self.store.update_step(step_run_id, state="paused_disk", error=reason)
        if run_id is not None:
            with suppress(sqlite3.OperationalError, OSError):
                await self.store.update_run(run_id, state="paused_disk", summary=reason)
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id or "",
                    step_run_id=step_run_id,
                    event_kind="disk_paused",
                    detail_json={"reason": reason},
                    created_at=self._now_iso(),
                )
        if not already_alerted:
            self._disk_alerted = True
            await self._emit_alert(
                RuleAlert(kind="disk_low", rule_id=rule_id or "*", message=reason, run_id=run_id, step_run_id=step_run_id)
            )
            await self._emit_event({"type": "rules_disk_paused", "reason": reason})

    # ------------------------------------------------------------------ kill switch

    async def pause_all(self, paused: bool) -> dict[str, Any]:
        """Toggle the global kill switch; cancelling running steps keeps in-flight external_once uncertain."""
        globals_row = await self.store.set_globals(paused_all=paused)
        if not paused:
            await self._emit_event({"type": "rules_paused_changed", "paused_all": False})
            return globals_row

        for event in list(self._cancel_events.values()):
            event.set()
        # Snapshot active session IDs before cancelling tasks because finally blocks pop them.
        session_ids = list(dict.fromkeys(self._active_sessions.values()))
        tasks = list(self._active_tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        if self._agent is not None:
            for session_id in session_ids:
                if self._agent.is_running(session_id):
                    with suppress(Exception):
                        await self._agent.stop(session_id)

        now = self._now_iso()
        open_runs = await self.store.load_open_runs("rule")
        for run in open_runs:
            run_id = str(run["run_id"])
            owner_id = str(run["owner_id"])
            steps = list(run.get("steps") or ())
            saw_uncertain = False
            for step in steps:
                step_id = str(step["step_run_id"])
                state = str(step["state"])
                effect = str(step["effect"])
                if state == "uncertain":
                    saw_uncertain = True
                    continue
                if state == "running" and effect == "external_once":
                    saw_uncertain = True
                    await self.store.update_step(step_id, state="uncertain", error=words.RULE_UNCERTAIN)
                    await self.store.append_journal_event(
                        run_id=run_id,
                        owner_kind="rule",
                        owner_id=owner_id,
                        step_run_id=step_id,
                        event_kind="step_uncertain",
                        detail_json={"step_id": step["step_id"], "reason": "paused_all"},
                        created_at=now,
                    )
                    await self._emit_alert(
                        RuleAlert(
                            kind="uncertain",
                            rule_id=owner_id,
                            message=words.RULE_UNCERTAIN,
                            run_id=run_id,
                            step_run_id=step_id,
                        )
                    )
                elif state in ("waiting_approval", "running"):
                    next_step_state = "denied" if state == "waiting_approval" else "skipped"
                    await self.store.update_step(
                        step_id,
                        state=next_step_state,
                        error=words.RULE_PAUSED_ALL,
                        ended_at=now,
                    )
                elif state == "pending":
                    await self.store.update_step(step_id, state="skipped", ended_at=now)
            if saw_uncertain:
                await self.store.update_run(run_id, state="uncertain", summary=words.RULE_UNCERTAIN)
            else:
                await self.store.update_run(
                    run_id,
                    state="cancelled",
                    summary=words.RULE_PAUSED_ALL,
                    ended_at=now,
                )
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=owner_id,
                    event_kind="run_cancelled",
                    detail_json={"reason": "paused_all"},
                    created_at=now,
                )
        await self._emit_event({"type": "rules_paused_changed", "paused_all": True})
        return globals_row

    async def delete_rule(self, rule_id: str) -> None:
        """Cancel waiting decisions before their rule and project disappear."""
        if rule_id in self._active_rules:
            raise RuleRunConflictError(words.RULE_RUNNING)
        async with self._lock_for(rule_id):
            runs = [run for run in await self.store.load_open_runs("rule") if run["owner_id"] == rule_id]
            for run in runs:
                if run["state"] == "uncertain" or any(
                    step["state"] == "uncertain" or (step["state"] == "running" and step["effect"] == "external_once")
                    for step in run["steps"]
                ):
                    raise RuleRunConflictError(words.RULE_REVIEW_BEFORE_DELETE)
                if run["state"] not in ("waiting_approval", "paused_disk"):
                    raise RuleRunConflictError(words.RULE_RUNNING)
            for run in runs:
                await self._cancel_run_and_steps(run["run_id"], rule_id=rule_id, reason=words.RULE_REMOVED)
            await self.store.delete_rule_state(rule_id)

    async def _cancel_run_and_steps(
        self,
        run_id: str,
        *,
        rule_id: str | None = None,
        reason: str = words.RULE_PAUSED_ALL,
    ) -> None:
        """Close non-external running step rows before marking the run cancelled."""
        now_iso = self._now_iso()
        steps = await self.store.list_steps(run_id)
        saw_uncertain = False
        for step in steps:
            step_run_id = str(step["step_run_id"])
            state = str(step["state"])
            effect = str(step["effect"])
            if state == "uncertain":
                saw_uncertain = True
            elif state == "running" and effect == "external_once":
                saw_uncertain = True
                await self._mark_step_uncertain(
                    rule_id=rule_id or str(step["owner_id"]),
                    run_id=run_id,
                    step_run_id=step_run_id,
                    step_id=str(step["step_id"]),
                    error=words.RULE_UNCERTAIN,
                    reason="paused_all",
                )
            elif state in ("waiting_approval", "running"):
                next_state = "denied" if state == "waiting_approval" else "skipped"
                await self.store.update_step(step_run_id, state=next_state, error=reason, ended_at=now_iso)
            elif state in ("pending", "paused_disk"):
                await self.store.update_step(step_run_id, state="skipped", ended_at=now_iso)
        if saw_uncertain:
            await self.store.update_run(run_id, state="uncertain", summary=words.RULE_UNCERTAIN)
        else:
            await self.store.update_run(run_id, state="cancelled", summary=reason, ended_at=now_iso)

    async def _is_paused_all(self) -> bool:
        globals_row = await self.store.get_globals()
        return bool(globals_row["paused_all"])

    # ------------------------------------------------------------------ budgets & failures

    async def _count_runs_today(self, rule_id: str, spec: RuleSpec, now: datetime) -> int:
        tz = ZoneInfo(spec.when.zone) if spec.when.kind == "schedule" and spec.when.zone else UTC
        day_start = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        cutoff = _utc_iso(day_start)
        async with self.store.db._connect() as conn:
            await self.store.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                """
                SELECT COUNT(*) FROM rule_runs
                WHERE owner_kind = 'rule' AND rule_id = ? AND started_at >= ?
                  AND state NOT IN ('skipped', 'paused_disk')
                """,
                (rule_id, cutoff),
            ) as cur:
                row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def _record_run_failure(
        self,
        rule_id: str,
        spec: RuleSpec,
        run_id: str,
        summary: str,
        *,
        extra_values: Values | None = None,
    ) -> None:
        now = self._now_iso()
        await self.store.update_run(
            run_id,
            state="failed",
            summary=summary,
            ended_at=now,
            extra_values=extra_values,
        )
        state = await self.store.get_rule_state(rule_id)
        if state is None:
            return
        failures = int(state.get("consecutive_failures") or 0) + 1
        limit = spec.stop.max_consecutive_failures
        if failures >= limit:
            already_alerted = bool(state.get("alerted_stop"))
            stop_msg = words.rule_failed_stop(limit)
            await self.store.update_rule_state(
                rule_id,
                enabled=False,
                consecutive_failures=failures,
                paused_reason="failed_three_times",
                alerted_stop=True,
            )
            await self.store.append_journal_event(
                run_id=run_id,
                owner_kind="rule",
                owner_id=rule_id,
                event_kind="stopped_after_failures",
                detail_json={"failures": failures, "last_error": summary},
                created_at=now,
                extra_values=extra_values,
            )
            if not already_alerted:
                await self._emit_alert(
                    RuleAlert(kind="failed_three_times", rule_id=rule_id, message=stop_msg, run_id=run_id)
                )
        else:
            await self.store.update_rule_state(rule_id, consecutive_failures=failures)

    async def _record_run_success(
        self,
        rule_id: str,
        spec: RuleSpec,
        run_id: str,
        *,
        session_id: str | None,
        has_result: bool,
        file_changes: bool,
        findings: bool,
        had_holds: bool,
        summary: str | None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        now = self._now_iso()
        quiet = is_quiet_run(
            succeeded=True,
            has_result=has_result,
            file_changes=file_changes,
            findings=findings,
            had_holds=had_holds,
        )
        final_summary = words.RULE_QUIET_NONE if quiet else (summary or "")
        effective_has_result = False if quiet else True
        updated = await self.store.update_run(
            run_id,
            state="succeeded",
            has_result=effective_has_result,
            summary=final_summary or None,
            ended_at=now,
            extra_values=extra_values,
        )
        state = await self.store.get_rule_state(rule_id)
        if state is not None and (state.get("consecutive_failures") or state.get("alerted_stop")):
            await self.store.update_rule_state(rule_id, consecutive_failures=0, alerted_stop=False)
        if quiet:
            await self.store.append_journal_event(
                run_id=run_id,
                owner_kind="rule",
                owner_id=rule_id,
                event_kind="quiet_run",
                detail_json={"summary": words.RULE_QUIET_NONE},
                created_at=now,
            )
            if session_id is not None:
                with suppress(Exception):
                    await self.store.db.update_session(session_id, archived_at=now)
        else:
            await self.store.append_journal_event(
                run_id=run_id,
                owner_kind="rule",
                owner_id=rule_id,
                event_kind="run_succeeded",
                detail_json={"summary": final_summary},
                created_at=now,
                extra_values=extra_values,
            )
        assert updated is not None
        return updated

    # ------------------------------------------------------------------ run entry

    async def _find_pinned_session(self, rule_id: str) -> tuple[str | None, str | None]:
        async with self.store.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.store.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                """
                SELECT session_id, copy_path FROM rule_runs
                WHERE owner_kind = 'rule' AND rule_id = ? AND session_id IS NOT NULL
                ORDER BY started_at DESC, rowid DESC
                LIMIT 1
                """,
                (rule_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None, None
        return (str(row["session_id"]), str(row["copy_path"]) if row["copy_path"] else None)

    async def _who_works(self, spec: RuleSpec, session: SessionSummary | None) -> dict[str, Any]:
        """Agent, model and level for the session of a run. Only what differs, for one that goes on."""
        agent_id, model_id = spec.who.agent, spec.who.model
        if agent_id == LOCAL_AGENT and model_id == "default":
            # "default" is the name of no model on this Mac. One that has begun with a model keeps it.
            if session is not None and session.agent_id == agent_id:
                model_id = session.model_id
            elif self._default_model_of is not None:
                model_id = await self._default_model_of(agent_id)
        wanted = {"agent_id": agent_id, "model_id": model_id, "reasoning_effort": spec.who.effort}
        if session is None:
            return wanted
        return {key: value for key, value in wanted.items() if value and value != getattr(session, key)}

    async def _prepare_workspace_and_session(
        self,
        spec: RuleSpec,
        target_folder: str,
        run_id: str,
        is_repo: bool,
    ) -> tuple[str, str | None, str | None]:
        reuse_session_id: str | None = None
        reuse_copy_path: str | None = None
        prior_tainted: list[str] = []
        if spec.where.session == "same":
            prev_sid, prev_copy = await self._find_pinned_session(spec.id)
            if prev_sid is not None and self._keeper is not None:
                prior_tainted = self._keeper.tainted_by(prev_sid)
            if prev_sid is not None and prev_copy and Path(prev_copy).is_dir() and is_our_copy(prev_copy):
                reuse_session_id, reuse_copy_path = prev_sid, prev_copy
            elif prev_sid is not None and not is_repo:
                reuse_session_id = prev_sid

        session_id = reuse_session_id or str(uuid.uuid4())
        copy_path = reuse_copy_path
        if is_repo and spec.where.copy and copy_path is None:
            short = session_id.replace("-", "")[:6]
            branch = f"hyg/rule-{spec.id}-{short}"
            copy_path = await self._make_copy_fn(target_folder, session_id, branch_name=branch)
        work_folder = copy_path or target_folder
        base_head = await git_ask(work_folder, "rev-parse", "--verify", "HEAD") if is_repo else None

        if self._agent is not None:
            existing = await self._agent.db.get_session(session_id)
            who = await self._who_works(spec, existing)
            mode = "auto" if spec.may_do.mode == "agent" else spec.may_do.mode
            policy = "read_only" if mode in ("ask", "plan") else "workspace"
            if existing is None:
                created = await self._agent.db.create_session(
                    title=spec.name,
                    workspace_path=work_folder,
                    **who,
                    agent_mode=mode,  # type: ignore[arg-type]
                    sandbox_policy=policy,  # type: ignore[arg-type]
                    auto_approve=False,
                    session_id=session_id,
                    copy_of=target_folder if copy_path else None,
                )
                if self._keeper is not None:
                    await self._keeper.created(created)
            else:
                await self._agent.db.update_session(
                    session_id, agent_mode=mode, bypass=False, sandbox_policy=policy, **who
                )
            self._mark_rule_session(session_id)
            if self._keeper is not None and prior_tainted:
                for source in prior_tainted:
                    await self._keeper.taint(session_id, source)
        else:
            self._mark_rule_session(session_id)
        return session_id, copy_path, base_head

    async def _load_spec(
        self,
        rule_id: str,
        *,
        project_path: str | None,
        spec: RuleSpec | None,
        check_enabled_hash: bool,
    ) -> tuple[str, RuleSpec, dict[str, Any] | None]:
        state = await self.store.get_rule_state(rule_id)
        resolved_project = project_path or (str(state["project_path"]) if state is not None else "")
        if not resolved_project:
            raise RuleRunnerError(words.NO_SUCH_FOLDER, status_code=404)
        loaded_spec = spec
        file_digest: str | None = None
        if loaded_spec is None or (check_enabled_hash and state is not None and state.get("enabled_hash")):
            try:
                disk_spec, _, file_digest = await asyncio.to_thread(read_rule_toml, resolved_project, rule_id)
            except (Refused, RuleFileError, OSError) as exc:
                raise RuleRunnerError(str(exc), status_code=409) from exc
            if loaded_spec is None:
                loaded_spec = disk_spec
        if (
            check_enabled_hash
            and state is not None
            and state.get("enabled_hash")
            and file_digest != state["enabled_hash"]
        ):
            await self._pause_file_changed(rule_id)
            raise RulePausedError(words.RULE_FILE_CHANGED)
        return resolved_project, loaded_spec, state

    async def run_rule(
        self,
        rule_id: str,
        *,
        project_path: str | None = None,
        spec: RuleSpec | None = None,
        trigger_kind: str = "manual",
        slot_key: str | None = None,
        external_events: Sequence[Mapping[str, Any]] = (),
        external_source: str | None = None,
        gate_payloads: Mapping[str, Mapping[str, Any]] | None = None,
        check_enabled_hash: bool = True,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        """Start and execute one durable rule run up to completion, failure, pause, or hold."""
        if rule_id in self._active_rules:
            raise RuleRunConflictError(words.RULE_RUNNING)
        async with self._lock_for(rule_id):
            if await self._is_paused_all():
                raise RulePausedError(words.RULE_PAUSED_ALL)
            if rule_id in self._active_rules:
                raise RuleRunConflictError(words.RULE_RUNNING)

            resolved_project, loaded_spec, _ = await self._load_spec(
                rule_id,
                project_path=project_path,
                spec=spec,
                check_enabled_hash=check_enabled_hash,
            )
            await self.ensure_disk_ready([resolved_project], rule_id=rule_id)

            now = self._now()
            if await self._count_runs_today(rule_id, loaded_spec, now) >= loaded_spec.stop.max_runs_per_day:
                raise RuleBudgetError(words.RULE_DAILY_BUDGET)

            target_folder = _resolve_target_folder(resolved_project, loaded_spec.where.project_rel)
            is_repo = await self._is_git_repo_fn(target_folder)
            if not is_repo and loaded_spec.may_do.mode != "ask":
                raise RuleNonGitError(words.RULE_NON_GIT_ASK_ONLY)

            run_id = uuid.uuid4().hex
            try:
                await self.store.create_run(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    rule_id=rule_id,
                    trigger_kind=trigger_kind,
                    slot_key=slot_key,
                    state="running",
                    started_at=_utc_iso(now),
                    extra_values=extra_values,
                )
            except sqlite3.IntegrityError as exc:
                raise RuleRunConflictError("This rule already ran for this slot.") from exc
            except Exception as exc:
                if is_disk_full_error(exc):
                    await self.handle_disk_full(rule_id=rule_id)
                    raise RuleDiskFullError(words.RULE_DISK_LOW) from exc
                raise

            self._active_rules[rule_id] = run_id
            cancel_event = asyncio.Event()
            self._cancel_events[run_id] = cancel_event
            task = asyncio.current_task()
            if task is not None:
                self._active_tasks[run_id] = task
            try:
                session_id, copy_path, base_head = await self._prepare_workspace_and_session(
                    loaded_spec, target_folder, run_id, is_repo
                )
                self._active_sessions[run_id] = session_id
                await self.store.update_run(run_id, session_id=session_id, copy_path=copy_path)
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    event_kind="run_started",
                    detail_json={
                        "trigger_kind": trigger_kind,
                        "copy_path": copy_path,
                        "read_only": loaded_spec.may_do.mode == "ask",
                    },
                    created_at=self._now_iso(),
                    extra_values=extra_values,
                )

                external_block: str | None = None
                if external_events or external_source:
                    source = external_source or (
                        loaded_spec.when.kind if loaded_spec.when.kind in ("github", "webhook") else "external"
                    )
                    if external_events:
                        external_block = format_external_events(external_events, source=source)
                    if self._keeper is not None:
                        await self._keeper.taint(session_id, source)
                    await self.store.append_journal_event(
                        run_id=run_id,
                        owner_kind="rule",
                        owner_id=rule_id,
                        event_kind="external_input",
                        detail_json={"source": source, "event_count": len(external_events)},
                        created_at=self._now_iso(),
                        extra_values=extra_values,
                    )

                return await self._execute_steps(
                    rule_id=rule_id,
                    run_id=run_id,
                    spec=loaded_spec,
                    project_path=resolved_project,
                    work_folder=copy_path or target_folder,
                    copy_path=copy_path,
                    session_id=session_id,
                    base_head=base_head,
                    start_index=0,
                    deadline=self._monotonic_fn() + loaded_spec.stop.max_minutes * 60.0,
                    external_block=external_block,
                    gate_payloads=gate_payloads,
                    cancel_event=cancel_event,
                    extra_values=extra_values,
                )
            except asyncio.CancelledError:
                await self._cancel_run_and_steps(run_id, rule_id=rule_id)
                raise
            except (RulePausedError, RuleDiskFullError):
                raise
            except Exception as exc:
                if is_disk_full_error(exc):
                    await self.handle_disk_full(rule_id=rule_id, run_id=run_id)
                    raise RuleDiskFullError(words.RULE_DISK_LOW) from exc
                await self._record_run_failure(
                    rule_id, loaded_spec, run_id, str(exc) or words.FAILED, extra_values=extra_values
                )
                row = await self.store.get_run(run_id)
                assert row is not None
                return row
            finally:
                self._active_rules.pop(rule_id, None)
                self._active_tasks.pop(run_id, None)
                self._cancel_events.pop(run_id, None)
                self._active_sessions.pop(run_id, None)

    # ------------------------------------------------------------------ step execution

    async def _execute_steps(
        self,
        *,
        rule_id: str,
        run_id: str,
        spec: RuleSpec,
        project_path: str,
        work_folder: str,
        copy_path: str | None,
        session_id: str | None,
        base_head: str | None,
        start_index: int,
        deadline: float,
        external_block: str | None = None,
        gate_payloads: Mapping[str, Mapping[str, Any]] | None = None,
        cancel_event: asyncio.Event | None = None,
        initial_tokens: int = 0,
        initial_has_result: bool = False,
        initial_file_changes: bool = False,
        initial_findings: bool = False,
        initial_had_holds: bool = False,
        initial_failed: bool = False,
        initial_failure_summary: str | None = None,
        initial_summary: str | None = None,
        initial_answer: str | None = None,
        initial_attempt_overrides: Mapping[str, int] | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        tokens_used = initial_tokens
        has_result = initial_has_result
        file_changes = initial_file_changes
        findings = initial_findings
        had_holds = initial_had_holds
        prior_failed = initial_failed
        failure_summary = initial_failure_summary
        last_summary = initial_summary
        current_answer = initial_answer
        delivered_external = False
        is_external_cli = spec.who.agent != LOCAL_AGENT
        existing_rows = _latest_steps(await self.store.list_steps(run_id))

        for idx in range(start_index, len(spec.steps)):
            step = spec.steps[idx]
            if (cancel_event is not None and cancel_event.is_set()) or await self._is_paused_all():
                await self.store.update_run(
                    run_id, state="cancelled", summary=words.RULE_PAUSED_ALL, ended_at=self._now_iso()
                )
                row = await self.store.get_run(run_id)
                assert row is not None
                return row

            existing = existing_rows.get(step.id)
            if existing is not None and str(existing["state"]) in ("succeeded", "skipped", "denied"):
                continue

            if not _step_should_run(step, prior_has_result=has_result or file_changes or findings, prior_failed=prior_failed):
                await self.store.begin_step(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    step_id=step.id,
                    attempt=1,
                    kind=step.kind,
                    effect=step.effect,
                    state="skipped",
                    started_at=self._now_iso(),
                )
                continue

            remaining_seconds = deadline - self._monotonic_fn()
            if remaining_seconds <= 0:
                await self._record_budget_exceeded(
                    rule_id, spec, run_id, words.RULE_TIME_BUDGET, extra_values=extra_values
                )
                row = await self.store.get_run(run_id)
                assert row is not None
                return row

            remaining_tokens = spec.stop.max_tokens - tokens_used
            if remaining_tokens <= 0:
                msg = (
                    f"{words.RULE_TOKEN_BUDGET} {EXTERNAL_BUDGET_NOTE}"
                    if is_external_cli
                    else words.RULE_TOKEN_BUDGET
                )
                await self._record_budget_exceeded(rule_id, spec, run_id, msg, extra_values=extra_values)
                row = await self.store.get_run(run_id)
                assert row is not None
                return row

            if step.kind in ("gate", "ask"):
                had_holds = True
                held_run = await self._hold_step(
                    rule_id=rule_id,
                    run_id=run_id,
                    spec=spec,
                    step=step,
                    project_path=project_path,
                    session_id=session_id,
                    copy_path=copy_path,
                    summary=last_summary,
                    gate_payload=(gate_payloads or {}).get(step.id),
                    extra_values=extra_values,
                )
                return held_run

            if step.kind == "notify":
                if has_result or file_changes or findings or step.when == "on_failure":
                    text = last_summary or ""
                    step_row = await self.store.begin_step(
                        run_id=run_id,
                        owner_kind="rule",
                        owner_id=rule_id,
                        step_id=step.id,
                        attempt=1,
                        kind=step.kind,
                        effect=step.effect,
                        state="running",
                        started_at=self._now_iso(),
                    )
                    step_run_id = str(step_row["step_run_id"])
                    if self._notify_fn is not None:
                        ctx = StepContext(
                            rule_id=rule_id,
                            run_id=run_id,
                            step_run_id=step_run_id,
                            spec=spec,
                            step=step,
                            project_path=project_path,
                            work_folder=work_folder,
                            copy_path=copy_path,
                            session_id=session_id,
                            external_prompt=None,
                            prior_has_result=True,
                            remaining_seconds=remaining_seconds,
                            remaining_tokens=remaining_tokens,
                            is_external_cli=is_external_cli,
                            answer=current_answer,
                        )
                        await self._notify_fn(ctx, text)
                    await self.store.update_step(
                        step_run_id,
                        state="succeeded",
                        result_json={"notified": True, "summary": text},
                        ended_at=self._now_iso(),
                        extra_values=extra_values,
                    )
                continue

            # `agent` or `command` step with write-ahead attempt rows and bounded retries.
            start_attempt = (
                int(initial_attempt_overrides[step.id])
                if initial_attempt_overrides and step.id in initial_attempt_overrides
                else (int(existing["attempt"]) + 1 if existing is not None and existing["state"] == "failed" else 1)
            )
            max_attempts = 1 + (step.retries if step.effect == "read_only" else 0)
            if existing is not None and existing["state"] == "pending":
                step_run_id = str(existing["step_run_id"])
                attempt = int(existing["attempt"])
                reuse_pending = True
            else:
                attempt = start_attempt
                step_run_id = ""
                reuse_pending = False

            step_succeeded = False
            last_error: str | None = None
            while attempt <= max_attempts or reuse_pending:
                if (cancel_event is not None and cancel_event.is_set()) or await self._is_paused_all():
                    await self.store.update_run(
                        run_id, state="cancelled", summary=words.RULE_PAUSED_ALL, ended_at=self._now_iso()
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row
                await self.ensure_disk_ready([project_path], rule_id=rule_id, run_id=run_id)
                remaining_seconds = deadline - self._monotonic_fn()
                if remaining_seconds <= 0:
                    await self._record_budget_exceeded(
                        rule_id, spec, run_id, words.RULE_TIME_BUDGET, extra_values=extra_values
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row

                checkpoint_ref: str | None = None
                if step.effect == "local_copy" and session_id is not None:
                    ckpt_name = f"rule-{run_id[:8]}-{step.id}-a{attempt}"
                    checkpoint_ref = ckpt_name if await take_snapshot(work_folder, session_id, ckpt_name) is not None else None

                if reuse_pending:
                    reuse_pending = False
                    await self.store.update_step(
                        step_run_id,
                        state="running",
                        checkpoint_ref=checkpoint_ref or (existing["checkpoint_ref"] if existing else None),
                        started_at=self._now_iso(),
                    )
                else:
                    created_step = await self.store.begin_step(
                        run_id=run_id,
                        owner_kind="rule",
                        owner_id=rule_id,
                        step_id=step.id,
                        attempt=attempt,
                        kind=step.kind,
                        effect=step.effect,
                        state="running",
                        checkpoint_ref=checkpoint_ref,
                        started_at=self._now_iso(),
                    )
                    step_run_id = str(created_step["step_run_id"])

                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    step_run_id=step_run_id,
                    event_kind="step_started",
                    detail_json={"step_id": step.id, "attempt": attempt, "kind": step.kind, "effect": step.effect},
                    created_at=self._now_iso(),
                    extra_values=extra_values,
                )

                step_timeout = max(0.05, min(float(step.timeout_seconds), remaining_seconds))
                attach_external = (
                    step.kind == "agent" and bool(external_block) and not delivered_external
                )
                step_external = external_block if attach_external else None
                ctx = StepContext(
                    rule_id=rule_id,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    spec=spec,
                    step=step,
                    project_path=project_path,
                    work_folder=work_folder,
                    copy_path=copy_path,
                    session_id=session_id,
                    external_prompt=step_external,
                    prior_has_result=has_result,
                    remaining_seconds=step_timeout,
                    remaining_tokens=spec.stop.max_tokens - tokens_used,
                    is_external_cli=is_external_cli,
                    answer=current_answer,
                )

                try:
                    async with asyncio.timeout(step_timeout):
                        if step.kind == "command":
                            outcome = await self._run_command_step(ctx, extra_values=extra_values)
                        else:
                            prompt = build_step_prompt(
                                step,
                                external_block=step_external,
                                prior_summary=last_summary,
                            )
                            outcome = await self._run_agent_step(ctx, prompt, extra_values=extra_values)
                except TimeoutError:
                    if self._monotonic_fn() >= deadline:
                        await self.store.update_step(
                            step_run_id,
                            state="failed",
                            error=words.RULE_TIME_BUDGET,
                            ended_at=self._now_iso(),
                        )
                        await self._record_budget_exceeded(
                            rule_id, spec, run_id, words.RULE_TIME_BUDGET, extra_values=extra_values
                        )
                        row = await self.store.get_run(run_id)
                        assert row is not None
                        return row
                    outcome = StepOutcome(succeeded=False, error=f"Step '{step.id}' timed out.")
                except RuleBudgetError as exc:
                    err_values = await self._step_secret_values(project_path, work_folder, session_id, extra_values)
                    if exc.tokens_used:
                        tokens_used += max(0, int(exc.tokens_used))
                        await self.store.update_run(run_id, tokens_used=tokens_used)
                    await self.store.update_step(
                        step_run_id, state="failed", error=exc.detail, ended_at=self._now_iso(), extra_values=err_values
                    )
                    await self._record_budget_exceeded(
                        rule_id, spec, run_id, exc.detail, extra_values=err_values
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row
                except Exception as exc:
                    if is_disk_full_error(exc):
                        await self.handle_disk_full(rule_id=rule_id, run_id=run_id, step_run_id=step_run_id)
                        raise RuleDiskFullError(words.RULE_DISK_LOW) from exc
                    outcome = StepOutcome(succeeded=False, error=str(exc) or words.FAILED)

                step_values = await self._step_secret_values(project_path, work_folder, session_id, extra_values)
                outcome = _scrub_outcome(outcome, step_values)
                tokens_used += max(0, int(outcome.tokens_used))
                await self.store.update_run(run_id, tokens_used=tokens_used)

                if outcome.succeeded:
                    if attach_external:
                        delivered_external = True
                    has_result = has_result or outcome.has_result
                    file_changes = file_changes or outcome.file_changes
                    findings = findings or outcome.findings
                    if outcome.summary:
                        last_summary = outcome.summary
                    result_payload = dict(outcome.output or {})
                    if outcome.has_result:
                        result_payload["has_result"] = True
                    if outcome.note:
                        result_payload["note"] = outcome.note
                    if outcome.summary:
                        result_payload.setdefault("summary", outcome.summary)
                    await self.store.update_step(
                        step_run_id,
                        state="succeeded",
                        result_json=result_payload or None,
                        ended_at=self._now_iso(),
                        extra_values=step_values,
                    )
                    await self.store.append_journal_event(
                        run_id=run_id,
                        owner_kind="rule",
                        owner_id=rule_id,
                        step_run_id=step_run_id,
                        event_kind="step_succeeded",
                        detail_json={"step_id": step.id, "attempt": attempt, "has_result": outcome.has_result},
                        created_at=self._now_iso(),
                        extra_values=step_values,
                    )
                    step_succeeded = True
                    if tokens_used >= spec.stop.max_tokens:
                        msg = (
                            f"{words.RULE_TOKEN_BUDGET} {EXTERNAL_BUDGET_NOTE}"
                            if is_external_cli
                            else words.RULE_TOKEN_BUDGET
                        )
                        await self._record_budget_exceeded(
                            rule_id, spec, run_id, msg, extra_values=step_values
                        )
                        row = await self.store.get_run(run_id)
                        assert row is not None
                        return row
                    break

                last_error = outcome.error or words.FAILED
                await self.store.update_step(
                    step_run_id,
                    state="failed",
                    error=last_error,
                    ended_at=self._now_iso(),
                    extra_values=step_values,
                )
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    step_run_id=step_run_id,
                    event_kind="step_failed",
                    detail_json={"step_id": step.id, "attempt": attempt, "error": last_error},
                    created_at=self._now_iso(),
                    extra_values=step_values,
                )
                # Stop immediately on token budget exhaustion before sleeping or retrying.
                if tokens_used >= spec.stop.max_tokens:
                    msg = (
                        f"{words.RULE_TOKEN_BUDGET} {EXTERNAL_BUDGET_NOTE}"
                        if is_external_cli
                        else words.RULE_TOKEN_BUDGET
                    )
                    await self._record_budget_exceeded(
                        rule_id, spec, run_id, msg, extra_values=step_values
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row
                if attempt < max_attempts:
                    await self._sleep_fn(_backoff_for(attempt))
                attempt += 1

            if not step_succeeded:
                prior_failed = True
                failure_summary = last_error or words.FAILED
                last_summary = failure_summary

        if prior_failed:
            await self._record_run_failure(
                rule_id, spec, run_id, failure_summary or words.FAILED, extra_values=extra_values
            )
            row = await self.store.get_run(run_id)
            assert row is not None
            return row

        if copy_path is not None and not file_changes:
            file_changes = await _folder_has_changes(copy_path, base_head)

        return await self._record_run_success(
            rule_id,
            spec,
            run_id,
            session_id=session_id,
            has_result=has_result,
            file_changes=file_changes,
            findings=findings,
            had_holds=had_holds,
            summary=last_summary,
            extra_values=extra_values,
        )

    async def _record_budget_exceeded(
        self,
        rule_id: str,
        spec: RuleSpec,
        run_id: str,
        message: str,
        *,
        extra_values: Values | None = None,
    ) -> None:
        await self.store.append_journal_event(
            run_id=run_id,
            owner_kind="rule",
            owner_id=rule_id,
            event_kind="budget_exceeded",
            detail_json={"reason": message},
            created_at=self._now_iso(),
            extra_values=extra_values,
        )
        await self._record_run_failure(rule_id, spec, run_id, message, extra_values=extra_values)

    async def _run_command_step(
        self, ctx: StepContext, *, extra_values: Values | None = None
    ) -> StepOutcome:
        if self._command_executor is not None:
            return await self._command_executor(ctx)
        assert ctx.step.command is not None
        policy = "read_only" if ctx.spec.may_do.mode in ("ask", "plan") else "workspace"
        timeout = max(1, min(300, int(ctx.remaining_seconds)))
        result = await execute_tool_detailed(
            ctx.work_folder,
            "run_command",
            {"command": ctx.step.command, "timeout_seconds": timeout},
            sandbox_policy=policy,
            is_alone=True,
            is_rule_run=True,
        )
        # Scrub before slicing summary so a 400-char boundary never exposes a partial secret.
        step_values = await self._step_secret_values(
            ctx.project_path, ctx.work_folder, ctx.session_id, extra_values
        )
        clean_output = _scrub_text_local(result.output, step_values) or ""
        changes = await _folder_has_changes(ctx.copy_path, None)
        return StepOutcome(
            succeeded=not result.is_error,
            has_result=changes,
            file_changes=changes,
            summary=clean_output[:400] if result.is_error or changes else "",
            output={"stdout": clean_output},
            error=clean_output if result.is_error else None,
        )

    async def _run_agent_step(
        self, ctx: StepContext, prompt: str, *, extra_values: Values | None = None
    ) -> StepOutcome:
        if self._agent_executor is not None:
            return await self._agent_executor(ctx, prompt)
        if self._agent is None or ctx.session_id is None:
            raise RuleRunnerError("No agent runner is configured.", status_code=503)

        rt = self._agent._rt(ctx.session_id)
        before_session = await self._agent.db.get_session(ctx.session_id)
        before_last_run = before_session.last_run if before_session is not None else None
        before_started_at = before_last_run.started_at if before_last_run is not None else None
        before_msg_ids = {msg.id for msg in await self._agent.db.list_messages(ctx.session_id)}
        before_rt_run_id = rt.active_run_id
        before_is_running = self._agent.is_running(ctx.session_id)

        base_head = await git_ask(ctx.copy_path, "rev-parse", "--verify", "HEAD") if ctx.copy_path else None
        stopped = False
        peak_tokens = 0
        try:
            await self._agent.handle_user_message(ctx.session_id, prompt)
            after_rt_run_id = rt.active_run_id
            started_new_rt_run = after_rt_run_id is not None and after_rt_run_id != before_rt_run_id
            started_fake_run = not before_is_running and self._agent.is_running(ctx.session_id)
            run_started = started_new_rt_run or started_fake_run
            if before_is_running and not started_new_rt_run:
                return StepOutcome(
                    succeeded=False,
                    error="Agent run did not start for this step.",
                    note=EXTERNAL_BUDGET_NOTE if ctx.is_external_cli else None,
                )
            while self._agent.is_running(ctx.session_id):
                if await self._is_paused_all():
                    stopped = True
                    await self._agent.stop(ctx.session_id)
                    raise asyncio.CancelledError()
                used = _token_total(rt)
                if used > peak_tokens:
                    peak_tokens = used
                if not ctx.is_external_cli and peak_tokens >= ctx.remaining_tokens:
                    stopped = True
                    await self._agent.stop(ctx.session_id)
                    final_tokens = (
                        rt.last_run_tokens
                        if getattr(rt, "last_run_saw_usage", False)
                        else _token_total(rt)
                    )
                    raise RuleBudgetError(
                        words.RULE_TOKEN_BUDGET,
                        tokens_used=max(peak_tokens, final_tokens),
                    )
                await asyncio.sleep(_MAX_POLL_SECONDS)
        except asyncio.CancelledError:
            if not stopped:
                with suppress(Exception):
                    await asyncio.shield(self._agent.stop(ctx.session_id))
            raise

        session = await self._agent.db.get_session(ctx.session_id)
        last_run = session.last_run if session is not None else None
        messages = await self._agent.db.list_messages(ctx.session_id)
        if not run_started:
            after_started_at = last_run.started_at if last_run is not None else None
            has_new_user_msg = any(
                msg.role == "user" and msg.id not in before_msg_ids for msg in messages
            )
            if not (has_new_user_msg or (after_started_at is not None and after_started_at != before_started_at)):
                return StepOutcome(
                    succeeded=False,
                    error="Agent run did not start for this step.",
                    note=EXTERNAL_BUDGET_NOTE if ctx.is_external_cli else None,
                )

        # _close_run snapshots final usage before zeroing rt.run_tokens_* so single/final-turn usage is kept.
        final_tokens = rt.last_run_tokens if getattr(rt, "last_run_saw_usage", False) else _token_total(rt)
        tokens = max(peak_tokens, final_tokens)
        step_values = await self._step_secret_values(
            ctx.project_path, ctx.work_folder, ctx.session_id, extra_values
        )
        raw_last_text = next(
            (msg.content.strip() for msg in reversed(messages) if msg.role == "assistant" and msg.content.strip()),
            "",
        )
        last_text = _scrub_text_local(raw_last_text, step_values) or ""
        changes = await _folder_has_changes(ctx.copy_path, base_head)
        succeeded = last_run is not None and last_run.outcome == "completed"
        note = EXTERNAL_BUDGET_NOTE if ctx.is_external_cli else None
        raw_error = (last_run.detail if last_run and last_run.detail else words.FAILED) if not succeeded else None
        return StepOutcome(
            succeeded=succeeded,
            has_result=bool(last_text or changes),
            file_changes=changes,
            findings=bool(last_text),
            summary=last_text[:400] if last_text else None,
            output={"text": last_text},
            error=_scrub_text_local(raw_error, step_values),
            tokens_used=tokens,
            note=note,
        )

    # ------------------------------------------------------------------ holds & decisions

    async def _hold_step(
        self,
        *,
        rule_id: str,
        run_id: str,
        spec: RuleSpec,
        step: RuleStep,
        project_path: str,
        session_id: str | None,
        copy_path: str | None,
        summary: str | None,
        gate_payload: Mapping[str, Any] | None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "rule_id": rule_id,
            "run_id": run_id,
            "step_id": step.id,
            "kind": step.kind,
        }
        if step.kind == "gate":
            payload["action"] = step.action
            payload["copy_path"] = copy_path
            if summary:
                payload["summary"] = summary
            if gate_payload:
                payload.update(dict(gate_payload))
        else:
            payload["question"] = step.question or ""
            payload["options"] = list(step.options)

        # Scrub before hashing so stored payload bytes always match payload_sha256.
        hold_values = await self._step_secret_values(
            project_path, copy_path or project_path, session_id, extra_values
        )
        payload = _scrub_value_local(payload, hold_values)
        _, payload_sha256 = canonical_payload_sha256(payload)
        now = self._now_iso()
        step_row = await self.store.begin_step(
            run_id=run_id,
            owner_kind="rule",
            owner_id=rule_id,
            step_id=step.id,
            attempt=1,
            kind=step.kind,
            effect=step.effect,
            state="waiting_approval",
            payload_sha256=payload_sha256,
            started_at=now,
        )
        step_run_id = str(step_row["step_run_id"])
        await self.store.update_step(
            step_run_id,
            result_json={"payload": payload},
            extra_values=hold_values,
        )
        hold_summary = (
            f"Waiting to {step.action}"
            if step.kind == "gate"
            else (payload.get("question") or "Waiting for your answer")
        )
        await self.store.update_run(
            run_id,
            state="waiting_approval",
            has_result=True,
            summary=hold_summary,
            extra_values=hold_values,
        )
        await self.store.append_journal_event(
            run_id=run_id,
            owner_kind="rule",
            owner_id=rule_id,
            step_run_id=step_run_id,
            event_kind="step_held",
            detail_json={"step_id": step.id, "kind": step.kind, "action": step.action, "payload_sha256": payload_sha256},
            created_at=now,
            extra_values=hold_values,
        )
        await self._emit_alert(
            RuleAlert(kind="hold", rule_id=rule_id, message=hold_summary, run_id=run_id, step_run_id=step_run_id)
        )
        row = await self.store.get_run(run_id)
        assert row is not None
        return row

    async def _claim_step_for_decision(
        self,
        rule_id: str,
        step_run_id: str,
        *,
        expected_states: tuple[str, ...],
        new_state: str,
        payload_sha256: str,
        side_effect_done: int | None = None,
        ended_at: str | None = None,
        require_unpaused: bool = False,
    ) -> dict[str, Any]:
        now = self._now_iso()

        async def _op() -> dict[str, Any]:
            async with self.store.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.store.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    if require_unpaused:
                        async with conn.execute("SELECT paused_all FROM rule_globals WHERE id = 1") as gcur:
                            grow = await gcur.fetchone()
                        if grow is not None and int(grow[0]):
                            await conn.execute("ROLLBACK")
                            raise RulePausedError(words.RULE_PAUSED_ALL)
                    async with conn.execute(
                        "SELECT * FROM rule_step_runs WHERE step_run_id = ? AND owner_kind = 'rule' AND owner_id = ?",
                        (step_run_id, rule_id),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=404)
                    stored_sha = str(row["payload_sha256"] or "")
                    if not stored_sha or not hmac.compare_digest(stored_sha, payload_sha256):
                        await conn.execute("ROLLBACK")
                        raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                    if str(row["state"]) not in expected_states:
                        await conn.execute("ROLLBACK")
                        raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                    if new_state == "running" and int(row["side_effect_done"]):
                        await conn.execute("ROLLBACK")
                        raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                    marks = ", ".join("?" for _ in expected_states)
                    extra_sql = ""
                    where_extra = " AND side_effect_done = 0" if new_state == "running" else ""
                    params: list[Any] = [new_state, now]
                    if side_effect_done is not None:
                        extra_sql += ", side_effect_done = ?"
                        params.append(side_effect_done)
                    if ended_at is not None:
                        extra_sql += ", ended_at = ?"
                        params.append(ended_at)
                    params.extend((step_run_id, rule_id, stored_sha, *expected_states))
                    cur = await conn.execute(
                        f"""
                        UPDATE rule_step_runs
                        SET state = ?, started_at = COALESCE(started_at, ?){extra_sql}
                        WHERE step_run_id = ? AND owner_kind = 'rule' AND owner_id = ?
                          AND payload_sha256 = ? AND state IN ({marks}){where_extra}
                        """,
                        params,
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                    async with conn.execute(
                        "SELECT * FROM rule_step_runs WHERE step_run_id = ?", (step_run_id,)
                    ) as found:
                        updated = await found.fetchone()
                    await conn.execute("COMMIT")
                    assert updated is not None
                    return dict(updated)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.store.db._run_write(_op)

    async def _update_step_if_state(
        self,
        step_run_id: str,
        *,
        expected_state: str,
        state: str,
        side_effect_done: int | None = None,
        result_json: Mapping[str, Any] | None = None,
        error: str | None = None,
        ended_at: str | None = None,
        extra_values: Values | None = None,
    ) -> bool:
        """Compare-and-swap a step row so late outcomes never overwrite `uncertain`."""
        fields: dict[str, Any] = {"state": state}
        if side_effect_done is not None:
            fields["side_effect_done"] = int(bool(side_effect_done))
        if result_json is not None:
            fields["result_json"] = _scrub_json_capped(result_json, extra_values)
        if error is not None:
            fields["error"] = _scrub_text_local(error, extra_values)
        if ended_at is not None:
            fields["ended_at"] = ended_at

        async def _op() -> bool:
            async with self.store.db._connect(isolation_level=None) as conn:
                await self.store.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE rule_step_runs SET {set_clause} WHERE step_run_id = ? AND state = ?",
                        [*fields.values(), step_run_id, expected_state],
                    )
                    await conn.execute("COMMIT")
                    return bool(cur.rowcount)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.store.db._run_write(_op)

    async def decide_step(
        self,
        rule_id: str,
        step_run_id: str,
        *,
        decision: str,
        payload_sha256: str,
        answer: str | None = None,
        spec: RuleSpec | None = None,
        project_path: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        """Resolve a held or uncertain rule step bound strictly to its `payload_sha256`."""
        if decision not in ("allow", "deny", "mark_done", "cancel"):
            raise RuleRunnerError("Invalid decision.", status_code=400)
        now = self._now_iso()

        if decision in ("deny", "cancel"):
            claimed = await self._claim_step_for_decision(
                rule_id,
                step_run_id,
                expected_states=("waiting_approval", "uncertain"),
                new_state="denied",
                payload_sha256=payload_sha256,
                ended_at=now,
            )
            run_id = str(claimed["run_id"])
            await self.store.update_run(run_id, state="cancelled", ended_at=now)
            await self.store.append_journal_event(
                run_id=run_id,
                owner_kind="rule",
                owner_id=rule_id,
                step_run_id=step_run_id,
                event_kind="step_denied" if decision == "deny" else "run_cancelled",
                detail_json={"step_id": claimed["step_id"]},
                created_at=now,
            )
            row = await self.store.get_run(run_id)
            assert row is not None
            return row

        if decision == "mark_done":
            async with self._lock_for(rule_id):
                if rule_id in self._active_rules:
                    raise RuleRunConflictError(words.RULE_RUNNING)
                step_row = await self.store.get_step(step_run_id)
                if step_row is None or step_row.get("owner_kind") != "rule" or step_row.get("owner_id") != rule_id:
                    raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=404)
                stored_sha = str(step_row.get("payload_sha256") or "")
                if not stored_sha or not hmac.compare_digest(stored_sha, payload_sha256):
                    raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                if str(step_row["state"]) != "uncertain":
                    raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
                run_id = str(step_row["run_id"])
                resolved_project, loaded_spec, _ = await self._load_spec(
                    rule_id,
                    project_path=project_path,
                    spec=spec,
                    check_enabled_hash=True,
                )
                step_def = _verify_step_matches_spec(step_row, loaded_spec, require_action=False)
                if step_def is None:
                    await self._pause_file_changed(rule_id, run_id=run_id)
                    raise RulePausedError(words.RULE_FILE_CHANGED)
                claimed = await self._claim_step_for_decision(
                    rule_id,
                    step_run_id,
                    expected_states=("uncertain",),
                    new_state="succeeded",
                    payload_sha256=payload_sha256,
                    side_effect_done=1,
                    ended_at=now,
                )
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    step_run_id=step_run_id,
                    event_kind="step_marked_done",
                    detail_json={"step_id": claimed["step_id"]},
                    created_at=now,
                )
                return await self._run_resumed_tracked(
                    rule_id,
                    run_id,
                    str(claimed["step_id"]),
                    spec=loaded_spec,
                    project_path=resolved_project,
                    extra_values=extra_values,
                )

        # decision == "allow"
        async with self._lock_for(rule_id):
            if await self._is_paused_all():
                raise RulePausedError(words.RULE_PAUSED_ALL)
            globals_row = await self.store.get_globals()
            if globals_row["disk_paused"] or self._disk_paused_mem:
                raise RuleDiskFullError(words.RULE_DISK_LOW)
            if rule_id in self._active_rules:
                raise RuleRunConflictError(words.RULE_RUNNING)

            # Validate step, run, hash, and spec before claiming so failures leave waiting_approval intact.
            step_row = await self.store.get_step(step_run_id)
            if step_row is None or step_row.get("owner_kind") != "rule" or step_row.get("owner_id") != rule_id:
                raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=404)
            stored_sha = str(step_row.get("payload_sha256") or "")
            if not stored_sha or not hmac.compare_digest(stored_sha, payload_sha256):
                raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
            if str(step_row["state"]) != "waiting_approval":
                raise RuleRunConflictError(words.RULE_DECISION_CONFLICT, status_code=409)
            run_id = str(step_row["run_id"])
            run = await self.store.get_run(run_id)
            if run is None:
                raise RuleRunConflictError("Rule run not found.", status_code=404)
            resolved_project, loaded_spec, _ = await self._load_spec(
                rule_id,
                project_path=project_path,
                spec=spec,
                check_enabled_hash=True,
            )
            step_def = _verify_step_matches_spec(step_row, loaded_spec, require_action=True)
            if step_def is None:
                await self._pause_file_changed(rule_id, run_id=run_id)
                raise RulePausedError(words.RULE_FILE_CHANGED)

            target_folder = _resolve_target_folder(resolved_project, loaded_spec.where.project_rel)
            copy_path = str(run["copy_path"]) if run.get("copy_path") else None
            session_id = str(run["session_id"]) if run.get("session_id") else None

            self._active_rules[rule_id] = run_id
            cancel_event = asyncio.Event()
            self._cancel_events[run_id] = cancel_event
            task = asyncio.current_task()
            if task is not None:
                self._active_tasks[run_id] = task
            if session_id is not None:
                self._active_sessions[run_id] = session_id
            try:
                if cancel_event.is_set() or await self._is_paused_all():
                    raise RulePausedError(words.RULE_PAUSED_ALL)
                claimed = await self._claim_step_for_decision(
                    rule_id,
                    step_run_id,
                    expected_states=("waiting_approval",),
                    new_state="running",
                    payload_sha256=payload_sha256,
                    require_unpaused=True,
                )
                stored_result = _parse_json_dict(claimed.get("result_json"))
                payload = stored_result.get("payload") if isinstance(stored_result.get("payload"), dict) else {}

                if claimed["kind"] == "ask":
                    ask_values = await self._step_secret_values(
                        resolved_project, copy_path or target_folder, session_id, extra_values
                    )
                    clean_answer = _scrub_text_local(answer, ask_values) if answer is not None else None
                    if cancel_event.is_set() or await self._is_paused_all():
                        await self._update_step_if_state(
                            step_run_id, expected_state="running", state="waiting_approval"
                        )
                        raise RulePausedError(words.RULE_PAUSED_ALL)
                    updated = await self._update_step_if_state(
                        step_run_id,
                        expected_state="running",
                        state="succeeded",
                        side_effect_done=1,
                        result_json={"payload": payload, "answer": clean_answer or ""},
                        ended_at=self._now_iso(),
                        extra_values=ask_values,
                    )
                    if not updated:
                        row = await self.store.get_run(run_id)
                        assert row is not None
                        return row
                    try:
                        return await self._resume_after_step(
                            rule_id,
                            run_id,
                            step_def.id,
                            spec=loaded_spec,
                            project_path=resolved_project,
                            cancel_event=cancel_event,
                            answer=clean_answer,
                            initial_summary=f"User answered: {clean_answer}" if clean_answer else None,
                            extra_values=ask_values,
                        )
                    except asyncio.CancelledError:
                        await self._cancel_run_and_steps(run_id, rule_id=rule_id)
                        raise

                # Gate step (`external_once`): verify pause state again right before running the side effect.
                if cancel_event.is_set() or await self._is_paused_all():
                    await self._update_step_if_state(
                        step_run_id, expected_state="running", state="waiting_approval"
                    )
                    raise RulePausedError(words.RULE_PAUSED_ALL)

                ctx = StepContext(
                    rule_id=rule_id,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    spec=loaded_spec,
                    step=step_def,
                    project_path=resolved_project,
                    work_folder=copy_path or target_folder,
                    copy_path=copy_path,
                    session_id=session_id,
                    external_prompt=None,
                    prior_has_result=True,
                    remaining_seconds=float(step_def.timeout_seconds),
                    remaining_tokens=max(0, loaded_spec.stop.max_tokens - int(run.get("tokens_used") or 0)),
                    is_external_cli=loaded_spec.who.agent != LOCAL_AGENT,
                    answer=answer,
                )
                try:
                    if self._gate_executor is None:
                        outcome = StepOutcome(succeeded=True, has_result=True, summary=f"Approved {step_def.action}")
                    else:
                        outcome = await self._gate_executor(ctx, payload)
                except asyncio.CancelledError:
                    await self._mark_step_uncertain(
                        rule_id=rule_id,
                        run_id=run_id,
                        step_run_id=step_run_id,
                        step_id=step_def.id,
                        error=words.RULE_UNCERTAIN,
                        reason="paused_all",
                        extra_values=extra_values,
                    )
                    raise
                except Exception as exc:
                    if is_disk_full_error(exc):
                        await self.handle_disk_full(rule_id=rule_id, run_id=run_id)
                    err = words.RULE_UNCERTAIN if not str(exc).strip() else f"{words.RULE_UNCERTAIN} {exc}"
                    await self._mark_step_uncertain(
                        rule_id=rule_id,
                        run_id=run_id,
                        step_run_id=step_run_id,
                        step_id=step_def.id,
                        error=err,
                        reason=str(exc),
                        extra_values=extra_values,
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row

                if not outcome.succeeded:
                    err = outcome.error or words.RULE_UNCERTAIN
                    await self._mark_step_uncertain(
                        rule_id=rule_id,
                        run_id=run_id,
                        step_run_id=step_run_id,
                        step_id=step_def.id,
                        error=err,
                        reason=err,
                        extra_values=extra_values,
                    )
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row

                updated = await self._update_step_if_state(
                    step_run_id,
                    expected_state="running",
                    state="succeeded",
                    side_effect_done=1,
                    result_json={"payload": payload, **(outcome.output or {})},
                    ended_at=self._now_iso(),
                    extra_values=extra_values,
                )
                if not updated:
                    row = await self.store.get_run(run_id)
                    assert row is not None
                    return row
                await self.store.append_journal_event(
                    run_id=run_id,
                    owner_kind="rule",
                    owner_id=rule_id,
                    step_run_id=step_run_id,
                    event_kind="step_succeeded",
                    detail_json={"step_id": step_def.id, "effect": "external_once"},
                    created_at=self._now_iso(),
                    extra_values=extra_values,
                )
                try:
                    return await self._resume_after_step(
                        rule_id,
                        run_id,
                        step_def.id,
                        spec=loaded_spec,
                        project_path=resolved_project,
                        cancel_event=cancel_event,
                        extra_values=extra_values,
                    )
                except asyncio.CancelledError:
                    await self._cancel_run_and_steps(run_id, rule_id=rule_id)
                    raise
            finally:
                self._active_rules.pop(rule_id, None)
                self._active_tasks.pop(run_id, None)
                self._cancel_events.pop(run_id, None)
                self._active_sessions.pop(run_id, None)

    async def _uncertain_payload_fields(
        self,
        *,
        rule_id: str,
        run_id: str,
        step: Mapping[str, Any],
        project_path: str,
        session_id: str | None,
        copy_path: str | None,
        step_def: RuleStep | None,
        reason: str,
    ) -> tuple[dict[str, Any], Values | None]:
        existing_sha = str(step.get("payload_sha256") or "")
        if existing_sha:
            return {}, None
        payload: dict[str, Any] = {
            "rule_id": rule_id,
            "run_id": run_id,
            "step_id": str(step["step_id"]),
            "kind": str(step["kind"]),
            "effect": str(step["effect"]),
            "reason": reason,
        }
        if copy_path:
            payload["copy_path"] = copy_path
        if step_def is not None and step_def.action is not None:
            payload["action"] = step_def.action
        step_values = await self._step_secret_values(
            project_path, copy_path or project_path, session_id, None
        )
        payload = _scrub_value_local(payload, step_values)
        _, payload_sha = canonical_payload_sha256(payload)
        existing_result = _parse_json_dict(step.get("result_json"))
        return {"payload_sha256": payload_sha, "result_json": {**existing_result, "payload": payload}}, step_values

    async def _mark_step_uncertain(
        self,
        *,
        rule_id: str,
        run_id: str,
        step_run_id: str,
        step_id: str,
        error: str,
        reason: str,
        extra_values: Values | None = None,
    ) -> None:
        await self.store.update_step(step_run_id, state="uncertain", error=error, extra_values=extra_values)
        await self.store.update_run(run_id, state="uncertain", summary=error, extra_values=extra_values)
        await self.store.append_journal_event(
            run_id=run_id,
            owner_kind="rule",
            owner_id=rule_id,
            step_run_id=step_run_id,
            event_kind="step_uncertain",
            detail_json={"step_id": step_id, "error": reason},
            created_at=self._now_iso(),
            extra_values=extra_values,
        )
        await self._emit_alert(
            RuleAlert(kind="uncertain", rule_id=rule_id, message=error, run_id=run_id, step_run_id=step_run_id)
        )

    async def _run_resumed_tracked(
        self,
        rule_id: str,
        run_id: str,
        completed_step_id: str,
        *,
        spec: RuleSpec | None = None,
        project_path: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        run = await self.store.get_run(run_id)
        session_id = str(run["session_id"]) if run and run.get("session_id") else None
        self._active_rules[rule_id] = run_id
        cancel_event = asyncio.Event()
        self._cancel_events[run_id] = cancel_event
        task = asyncio.current_task()
        if task is not None:
            self._active_tasks[run_id] = task
        if session_id is not None:
            self._active_sessions[run_id] = session_id
        try:
            return await self._resume_after_step(
                rule_id,
                run_id,
                completed_step_id,
                spec=spec,
                project_path=project_path,
                cancel_event=cancel_event,
                extra_values=extra_values,
            )
        except asyncio.CancelledError:
            await self._cancel_run_and_steps(run_id, rule_id=rule_id)
            raise
        finally:
            self._active_rules.pop(rule_id, None)
            self._active_tasks.pop(run_id, None)
            self._cancel_events.pop(run_id, None)
            self._active_sessions.pop(run_id, None)

    async def _resume_after_step(
        self,
        rule_id: str,
        run_id: str,
        completed_step_id: str,
        *,
        spec: RuleSpec | None = None,
        project_path: str | None = None,
        cancel_event: asyncio.Event | None = None,
        answer: str | None = None,
        initial_summary: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        run = await self.store.get_run(run_id)
        if run is None:
            raise RuleRunConflictError("Rule run not found.", status_code=404)
        resolved_project, loaded_spec, _ = await self._load_spec(
            rule_id, project_path=project_path, spec=spec, check_enabled_hash=True
        )
        target_folder = _resolve_target_folder(resolved_project, loaded_spec.where.project_rel)
        copy_path = str(run["copy_path"]) if run.get("copy_path") else None
        step_ids = [step.id for step in loaded_spec.steps]
        next_index = (step_ids.index(completed_step_id) + 1) if completed_step_id in step_ids else len(step_ids)
        await self.store.update_run(run_id, state="running")
        return await self._execute_steps(
            rule_id=rule_id,
            run_id=run_id,
            spec=loaded_spec,
            project_path=resolved_project,
            work_folder=copy_path or target_folder,
            copy_path=copy_path,
            session_id=str(run["session_id"]) if run.get("session_id") else None,
            base_head=None,
            start_index=next_index,
            deadline=self._monotonic_fn() + loaded_spec.stop.max_minutes * 60.0,
            cancel_event=cancel_event,
            initial_tokens=int(run.get("tokens_used") or 0),
            initial_has_result=bool(run.get("has_result")),
            initial_had_holds=True,
            initial_summary=initial_summary,
            initial_answer=answer,
            extra_values=extra_values,
        )

    # ------------------------------------------------------------------ restart recovery

    async def recover_runs(
        self,
        *,
        resume: bool = True,
        specs_by_rule: Mapping[str, RuleSpec] | None = None,
    ) -> RecoveryReport:
        """Recover open rule runs only; `owner_kind = "night"` rows are never read or modified."""
        report = RecoveryReport()
        globals_row = await self.store.get_globals()
        is_paused = bool(globals_row["paused_all"] or globals_row["disk_paused"] or self._disk_paused_mem)
        report.skipped_because_paused = is_paused

        # Strictly scoped to owner_kind = "rule".
        open_runs = await self.store.load_open_runs("rule")
        for run in open_runs:
            report.inspected_runs += 1
            run_id = str(run["run_id"])
            rule_id = str(run.get("rule_id") or run["owner_id"])
            async with self._lock_for(rule_id):
                if rule_id in self._active_rules:
                    continue
                steps = list(run.get("steps") or ())
                latest = _latest_steps(steps)
                session_id = str(run["session_id"]) if run.get("session_id") else None
                copy_path = str(run["copy_path"]) if run.get("copy_path") else None
                if session_id is not None:
                    self._mark_rule_session(session_id)

                can_resume = not is_paused and resume
                spec: RuleSpec | None = specs_by_rule.get(rule_id) if specs_by_rule else None
                project_path = ""
                state = await self.store.get_rule_state(rule_id)
                if state is not None:
                    project_path = str(state["project_path"])

                file_changed = False
                if can_resume and project_path and (
                    spec is None or (state is not None and state.get("enabled_hash"))
                ):
                    try:
                        disk_spec, _, file_digest = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
                    except (Refused, RuleFileError, OSError):
                        disk_spec, file_digest = None, None
                    if spec is None:
                        spec = disk_spec
                    if state is not None and state.get("enabled_hash") and file_digest != state["enabled_hash"]:
                        await self.store.update_rule_state(rule_id, enabled=False, paused_reason="file_changed")
                        await self._emit_alert(
                            RuleAlert(kind="file_changed", rule_id=rule_id, message=words.RULE_FILE_CHANGED, run_id=run_id)
                        )
                        file_changed = True
                step_defs = {item.id: item for item in spec.steps} if spec is not None else {}

                halted = file_changed
                retry_overrides: dict[str, int] = {}
                pending_backoff: float = 0.0
                for step in latest.values():
                    step_run_id = str(step["step_run_id"])
                    step_id = str(step["step_id"])
                    step_state = str(step["state"])
                    effect = str(step["effect"])
                    attempt = int(step["attempt"])

                    if step_state in ("succeeded", "skipped", "denied"):
                        continue
                    if step_state in ("waiting_approval", "uncertain", "paused_disk"):
                        halted = True
                        continue
                    if step_state != "running":
                        continue

                    now = self._now_iso()
                    if effect == "external_once":
                        payload_updates, step_values = await self._uncertain_payload_fields(
                            rule_id=rule_id,
                            run_id=run_id,
                            step=step,
                            project_path=project_path,
                            session_id=session_id,
                            copy_path=copy_path,
                            step_def=step_defs.get(step_id),
                            reason="restart",
                        )
                        await self.store.update_step(
                            step_run_id,
                            state="uncertain",
                            error=words.RULE_UNCERTAIN,
                            extra_values=step_values,
                            **payload_updates,
                        )
                        await self.store.update_run(run_id, state="uncertain", summary=words.RULE_UNCERTAIN)
                        await self.store.append_journal_event(
                            run_id=run_id,
                            owner_kind="rule",
                            owner_id=rule_id,
                            step_run_id=step_run_id,
                            event_kind="step_uncertain",
                            detail_json={"step_id": step_id, "reason": "restart"},
                            created_at=now,
                        )
                        await self._emit_alert(
                            RuleAlert(
                                kind="uncertain",
                                rule_id=rule_id,
                                message=words.RULE_UNCERTAIN,
                                run_id=run_id,
                                step_run_id=step_run_id,
                            )
                        )
                        report.uncertain_steps.append(step_run_id)
                        halted = True
                        break

                    # Avoid writing checkpoints, taking snapshots, or failing rules while paused or read-only recovering.
                    if not can_resume or file_changed:
                        halted = True
                        continue

                    if effect == "local_copy":
                        step_def = step_defs.get(step_id)
                        ckpt = str(step["checkpoint_ref"]) if step.get("checkpoint_ref") else None
                        can_retry = (
                            step_def is not None
                            and step_def.retry_from_checkpoint
                            and attempt == 1
                            and ckpt is not None
                            and copy_path is not None
                            and session_id is not None
                            and Path(copy_path).is_dir()
                        )
                        if can_retry and ckpt is not None and copy_path is not None and session_id is not None:
                            try:
                                await look_back(copy_path, session_id, ckpt)
                                await go_back(copy_path, session_id, ckpt)
                            except (GitProblem, OSError):
                                can_retry = False
                        if can_retry:
                            await self.store.update_step(
                                step_run_id,
                                state="failed",
                                error="Interrupted by restart; restored checkpoint.",
                                ended_at=now,
                            )
                            await self.store.begin_step(
                                run_id=run_id,
                                owner_kind="rule",
                                owner_id=rule_id,
                                step_id=step_id,
                                attempt=attempt + 1,
                                kind=str(step["kind"]),
                                effect="local_copy",
                                state="pending",
                                checkpoint_ref=ckpt,
                            )
                            await self.store.append_journal_event(
                                run_id=run_id,
                                owner_kind="rule",
                                owner_id=rule_id,
                                step_run_id=step_run_id,
                                event_kind="step_checkpoint_restored",
                                detail_json={"step_id": step_id, "checkpoint_ref": ckpt, "next_attempt": attempt + 1},
                                created_at=now,
                            )
                            retry_overrides[step_id] = attempt + 1
                            report.restored_checkpoints.append(step_run_id)
                            continue

                        payload_updates, step_values = await self._uncertain_payload_fields(
                            rule_id=rule_id,
                            run_id=run_id,
                            step=step,
                            project_path=project_path,
                            session_id=session_id,
                            copy_path=copy_path,
                            step_def=step_def,
                            reason="restart_mid_step",
                        )
                        await self.store.update_step(
                            step_run_id,
                            state="uncertain",
                            error=words.RULE_RESTART_MID_STEP,
                            extra_values=step_values,
                            **payload_updates,
                        )
                        await self.store.update_run(
                            run_id, state="needs_you", summary=words.RULE_RESTART_MID_STEP
                        )
                        await self.store.append_journal_event(
                            run_id=run_id,
                            owner_kind="rule",
                            owner_id=rule_id,
                            step_run_id=step_run_id,
                            event_kind="step_paused_restart",
                            detail_json={"step_id": step_id},
                            created_at=now,
                        )
                        await self._emit_alert(
                            RuleAlert(
                                kind="needs_you",
                                rule_id=rule_id,
                                message=words.RULE_RESTART_MID_STEP,
                                run_id=run_id,
                                step_run_id=step_run_id,
                            )
                        )
                        report.paused_steps.append(step_run_id)
                        halted = True
                        break

                    # effect == "read_only"
                    step_def = step_defs.get(step_id)
                    retries = step_def.retries if step_def is not None else 0
                    if attempt <= retries:
                        delay = _backoff_for(attempt)
                        await self.store.update_step(
                            step_run_id,
                            state="failed",
                            error="Interrupted by restart; retrying.",
                            ended_at=now,
                        )
                        await self.store.begin_step(
                            run_id=run_id,
                            owner_kind="rule",
                            owner_id=rule_id,
                            step_id=step_id,
                            attempt=attempt + 1,
                            kind=str(step["kind"]),
                            effect="read_only",
                            state="pending",
                        )
                        await self.store.append_journal_event(
                            run_id=run_id,
                            owner_kind="rule",
                            owner_id=rule_id,
                            step_run_id=step_run_id,
                            event_kind="step_retry_scheduled",
                            detail_json={
                                "step_id": step_id,
                                "next_attempt": attempt + 1,
                                "backoff_seconds": delay,
                            },
                            created_at=now,
                        )
                        retry_overrides[step_id] = attempt + 1
                        pending_backoff = max(pending_backoff, delay)
                        report.retried_steps.append(step_run_id)
                    else:
                        await self.store.update_step(
                            step_run_id, state="failed", error=words.RULE_RESTART_MID_STEP, ended_at=now
                        )
                        if spec is not None:
                            await self._record_run_failure(rule_id, spec, run_id, words.RULE_RESTART_MID_STEP)
                        else:
                            await self.store.update_run(
                                run_id, state="failed", summary=words.RULE_RESTART_MID_STEP, ended_at=now
                            )
                        await self.store.append_journal_event(
                            run_id=run_id,
                            owner_kind="rule",
                            owner_id=rule_id,
                            step_run_id=step_run_id,
                            event_kind="step_failed_restart",
                            detail_json={"step_id": step_id},
                            created_at=now,
                        )
                        report.failed_runs.append(run_id)
                        halted = True
                        break

                if halted or not can_resume or spec is None or not project_path:
                    continue

                fresh_globals = await self.store.get_globals()
                if fresh_globals["paused_all"] or fresh_globals["disk_paused"] or self._disk_paused_mem:
                    report.skipped_because_paused = True
                    continue

                target_folder = _resolve_target_folder(project_path, spec.where.project_rel)
                work_folder = copy_path or target_folder
                prior_has_result = bool(run.get("has_result")) or any(
                    str(step["state"]) == "succeeded" and bool(_parse_json_dict(step.get("result_json")).get("has_result"))
                    for step in latest.values()
                )
                self._active_rules[rule_id] = run_id
                cancel_event = asyncio.Event()
                self._cancel_events[run_id] = cancel_event
                task = asyncio.current_task()
                if task is not None:
                    self._active_tasks[run_id] = task
                if session_id is not None:
                    self._active_sessions[run_id] = session_id
                try:
                    if pending_backoff > 0:
                        await self._sleep_fn(pending_backoff)
                    if cancel_event.is_set() or await self._is_paused_all():
                        await self._cancel_run_and_steps(run_id, rule_id=rule_id)
                        continue
                    await self.store.update_run(run_id, state="running")
                    await self._execute_steps(
                        rule_id=rule_id,
                        run_id=run_id,
                        spec=spec,
                        project_path=project_path,
                        work_folder=work_folder,
                        copy_path=copy_path,
                        session_id=session_id,
                        base_head=None,
                        start_index=0,
                        deadline=self._monotonic_fn() + spec.stop.max_minutes * 60.0,
                        cancel_event=cancel_event,
                        initial_tokens=int(run.get("tokens_used") or 0),
                        initial_has_result=prior_has_result,
                        initial_attempt_overrides=retry_overrides,
                    )
                    report.resumed_runs.append(run_id)
                except asyncio.CancelledError:
                    await self._cancel_run_and_steps(run_id, rule_id=rule_id)
                    raise
                finally:
                    self._active_rules.pop(rule_id, None)
                    self._active_tasks.pop(run_id, None)
                    self._cancel_events.pop(run_id, None)
                    self._active_sessions.pop(run_id, None)

        return report
