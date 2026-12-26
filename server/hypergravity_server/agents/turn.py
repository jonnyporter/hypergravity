"""Writes what another agent says and does into a session.

The apps see the same messages, steps, approvals and questions as from a local model, so they
need to know nothing about the agent behind them.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import sqlite3
import time
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import tools_web, words
from ..db import utc_now
from ..files import env
from ..git_run import GitProblem
from ..hyg.words import plain, web_place
from ..mcp_client import McpError, sanitize_error
from ..mcp_secrets import SecretStoreError
from ..models import (
    ApprovalRequest,
    ChatMessage,
    PlanStep,
    RunOutcome,
    SessionSummary,
    ToolCallItem,
    UserQuestion,
)
from ..skills import SkillSecurityError, SkillSummary, discover_skills, use_skill
from ..tools import MAX_OUTPUT_CHARS, is_rule_protected_path, starts_programs, truncate_output
from ..work_agreed import AgreedMissing, WorkAgreed
from ..work import clean_taint_source
from .bridge import redact_secrets

if TYPE_CHECKING:
    from ..agent import AgentRunner

logger = logging.getLogger(__name__)
_OPEN = ("running", "pending_approval", "waiting_answer")
_CHANGES = ("edit_file", "write_file")
_SAVE_EVERY_SECONDS = 2.0
_PROXY_APPROVAL_TTL_SECONDS = 60.0
_AGREED_BY_KEEPER: weakref.WeakKeyDictionary[Any, WorkAgreed] = weakref.WeakKeyDictionary()


@dataclass
class _ProxyApproval:
    step_id: str
    tool_name: str
    args_digest: str
    schema_hash: str
    tainted: bool
    agent_mode: str
    sandbox_policy: str
    workspace_path: str
    policy_revision: int
    session_policy_revision: int
    expires_at: float


def _proxy_args_digest(tool_name: str, arguments: dict[str, Any]) -> str:
    encoded = json.dumps(
        {"tool": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _agreed_for(runner: AgentRunner, keeper: Any) -> WorkAgreed:
    agreed = _AGREED_BY_KEEPER.get(keeper)
    if agreed is None or agreed._agent is not runner:
        agreed = WorkAgreed(runner, keeper._chosen, keeper)
        _AGREED_BY_KEEPER[keeper] = agreed
    return agreed


def _failed_try_details(tool: ToolCallItem) -> tuple[str, str, list[str], str]:
    try:
        loaded = json.loads(tool.arguments_json or "{}")
        given = loaded if isinstance(loaded, dict) else {}
    except ValueError:
        given = {}
    raw_others = given.get("others")
    others = raw_others if isinstance(raw_others, list) else ()
    files = [
        str(path)
        for path in (given.get("path"), *others)
        if isinstance(path, str) and path.strip()
    ]
    if tool.name == "run_command":
        detail = str(given.get("command") or "").strip()
    else:
        detail = files[0] if files else ""
    # Defer length clipping until after `.env` values are scrubbed so no prefix survives.
    summary = words.clean_said(f"{tool.name}: {detail}" if detail else tool.name)
    reason = words.clean_said(tool.output or "")
    return summary, reason, list(dict.fromkeys(files)), tool.name
TAINT_GATED_TOOLS = frozenset({"run_command", "web_search", "web_fetch", "call_tool", "git push"})


def is_taint_gated(tool_name: str, *, command: str | None = None) -> bool:
    """Whether an action needs fresh approval whenever outside text has been read."""
    # Third-party external MCP tools map to other_tool; proxied calls use canonical names.
    return tool_name in TAINT_GATED_TOOLS or tool_name == "other_tool" or command is not None


@dataclass
class Ending:
    """How a prompt to an agent ended."""

    outcome: RunOutcome = "completed"
    detail: str | None = None
    tokens_in: int | None = None
    tokens_cached: int | None = None
    tokens_out: int | None = None


class AgentTurn:
    def __init__(self, runner: AgentRunner, session: SessionSummary, run_id: str) -> None:
        self._runner = runner
        self.session = session
        self._run_id = run_id
        self._message: ChatMessage | None = None
        self._saved_at = 0.0
        self._thought_since: float | None = None
        # Agents tell their thoughts in short once they had them, so the time counts from here.
        self._quiet_since = time.monotonic()
        self._steps: dict[str, tuple[ChatMessage, ToolCallItem]] = {}
        self._status = ("", "")
        self._has_spoken = False
        self._prompt_open = True
        self._key_waits: list[tuple[str, str]] = []
        self._proxy_approvals: list[_ProxyApproval] = []

    @property
    def folder(self) -> str:
        return self.session.workspace_path

    @property
    def has_spoken(self) -> bool:
        """Whether it said anything since the last prompt."""
        return self._has_spoken

    def begins(self, session: SessionSummary) -> None:
        """Before each prompt. What may be done can have changed since the last one."""
        self.session = session
        self._has_spoken = False
        self._prompt_open = True

    def close_prompt(self) -> None:
        """Marks the current prompt as ending so late tool calls cannot open new key cards."""
        self._prompt_open = False
        self._proxy_approvals.clear()

    def _is_ending(self) -> bool:
        rt = self._runner._rt(self.session.id)
        return (
            not self._prompt_open
            or rt.stopping_run_id == self._run_id
            or rt.pending_interrupt
            or (rt.active_run_id is not None and rt.active_run_id != self._run_id)
        )

    async def _tell(self, event: dict[str, Any]) -> None:
        await self._runner.broadcaster.broadcast(self.session.id, event)

    async def status(self, state: str, words: str) -> None:
        words = self._runner.nets.out_of(self.session.id, words)
        if self._key_waits and state not in ("waiting_answer", "waiting_approval"):
            state, words = "waiting_answer", self._key_waits[0][1]
        if self._status == (state, words):
            return
        if state == "thinking" and self._status[0] != "thinking":
            self._quiet_since = time.monotonic()
        self._status = (state, words)
        await self._runner._set_status_and_broadcast(self.session.id, state, words)

    # What it says

    async def think(self, words: str) -> None:
        if not words:
            return
        message = self._message
        if message is None or message.content or message.tool_calls:
            message = await self._begin_message()
        if self._thought_since is None:
            self._thought_since = self._quiet_since
        await self.status("thinking", "Thinking")
        message.reasoning_content = (message.reasoning_content or "") + words
        await self._tell({"type": "reasoning_delta", "message_id": message.id, "delta": words})
        await self._save_now_and_then(message)

    async def say(self, words: str) -> None:
        if not words:
            return
        message = self._message
        if message is None or message.tool_calls:
            message = await self._begin_message()
        self._end_thought(message)
        self._has_spoken = self._has_spoken or bool(words.strip())
        await self.status("streaming", "Writing")
        message.content += words
        await self._tell({"type": "content_delta", "message_id": message.id, "delta": words})
        await self._save_now_and_then(message)

    async def new_paragraph(self) -> None:
        """Before another piece of text that belongs to the same message."""
        if self._message is not None and self._message.content and not self._message.tool_calls:
            await self.say("\n\n")

    async def _ensure_nets(self) -> None:
        if self._runner.nets.knows(self.session.id):
            return
        record = (
            self._runner.keeper.record_of(self.session.id)
            if self._runner.keeper is not None
            else None
        )
        candidates = (
            self.session.workspace_path,
            self.session.copy_of,
            record.project if record is not None else None,
        )
        folders = tuple(
            dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
        )
        if folders:
            await self._runner.nets.begin(self.session.id, *folders)

    async def _begin_message(self) -> ChatMessage:
        await self.end_message()
        await self._ensure_nets()
        message = ChatMessage(
            id=str(uuid.uuid4()), session_id=self.session.id, role="assistant", created_at=utc_now()
        )
        self._message = message
        await self._runner.db.add_message(message)
        await self._tell({"type": "message_created", "message": message.model_dump()})
        return message

    async def end_message(self, outcome: RunOutcome = "completed") -> None:
        message, self._message = self._message, None
        if message is None:
            return
        self._end_thought(message)
        await self._runner.db.update_message(message)
        await self._tell(
            {"type": "turn_completed", "message": message.model_dump(), "outcome": outcome}
        )

    def _end_thought(self, message: ChatMessage) -> None:
        if self._thought_since is not None:
            message.thinking_seconds = round(max(0.1, time.monotonic() - self._thought_since), 1)
            self._thought_since = None

    async def _save_now_and_then(self, message: ChatMessage) -> None:
        if time.monotonic() - self._saved_at > _SAVE_EVERY_SECONDS:
            self._saved_at = time.monotonic()
            await self._runner.db.update_message(message)

    # What it does

    def has_step(self, id: str) -> bool:
        """Whether a step with this ID is already known in this turn."""
        return id in self._steps

    def parent_of(self, id: str) -> str | None:
        """The spawning helper call ID for a step, if it belongs to one."""
        known = self._steps.get(id)
        return known[1].parent_call_id if known is not None else None

    async def attach_parent(
        self,
        id: str,
        parent_call_id: str | None,
        helper_name: str | None = None,
    ) -> bool:
        """Backfills missing parent metadata without mutating tool arguments or status."""
        known = self._steps.get(id)
        if known is None:
            return False
        message, tool = known
        parent = parent_call_id if parent_call_id and parent_call_id != id else None
        helper = helper_name.strip() or None if isinstance(helper_name, str) else None
        changed = False
        if tool.parent_call_id is None and parent is not None:
            tool.parent_call_id = parent
            changed = True
        if tool.helper_name is None and helper is not None and tool.parent_call_id == parent:
            tool.helper_name = helper
            changed = True
        if changed:
            await self._changed(message, tool)
        return changed

    async def step(
        self,
        id: str,
        name: str,
        arguments: dict[str, Any],
        *,
        diff: str | None = None,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
    ) -> None:
        """A tool it uses. Called again for one that is known, it completes what is known."""
        await self._ensure_nets()
        self._runner.nets.hear(self.session.id, arguments)
        written = json.dumps(arguments, ensure_ascii=False)
        parent = parent_call_id if parent_call_id and parent_call_id != id else None
        helper = helper_name.strip() or None if isinstance(helper_name, str) else None
        if known := self._steps.get(id):
            message, tool = known
            # What someone is being asked about stays what it is.
            if tool.status != "running":
                return
            next_diff = diff or tool.diff_preview
            next_parent = tool.parent_call_id or parent
            next_helper = tool.helper_name or helper
            if (tool.name, tool.arguments_json, next_diff, next_parent, next_helper) == (
                name,
                written,
                tool.diff_preview,
                tool.parent_call_id,
                tool.helper_name,
            ):
                return
            tool.name, tool.arguments_json = name, written
            tool.diff_preview = next_diff
            tool.parent_call_id = next_parent
            tool.helper_name = next_helper
            await self._changed(message, tool)
            return
        message = self._message or await self._begin_message()
        self._end_thought(message)
        tool = ToolCallItem(
            id=id,
            name=name,
            arguments_json=written,
            diff_preview=diff,
            parent_call_id=parent,
            helper_name=helper,
        )
        message.tool_calls.append(tool)
        self._steps[id] = (message, tool)
        await self._runner.db.update_message(message)
        await self._tell(
            {
                "type": "tool_call_started",
                "message_id": message.id,
                "tool_call": tool.model_dump(),
            }
        )
        if self._status[0] not in ("waiting_answer", "waiting_approval"):
            await self.status("running_tool", name)

    async def step_output(self, id: str, words: str) -> None:
        if (known := self._steps.get(id)) and words:
            message, tool = known
            tool.output = truncate_output((tool.output or "") + words)
            event: dict[str, Any] = {
                "type": "tool_output_delta",
                "message_id": message.id,
                "tool_call_id": id,
                "delta": words,
            }
            if tool.parent_call_id is not None:
                event["parent_call_id"] = tool.parent_call_id
            await self._tell(event)

    async def end_step(
        self, id: str, *, output: str | None = None, worked: bool = True, diff: str | None = None
    ) -> None:
        known = self._steps.get(id)
        if known is None or known[1].status not in _OPEN:
            return
        message, tool = known
        tool.status = "completed" if worked else "error"
        if output is not None:
            tool.output = truncate_output(output)
        tool.diff_preview = diff or tool.diff_preview
        await self._changed(message, tool)
        if not worked:
            await self._record_failed_try(tool)

    async def _record_failed_try(self, tool: ToolCallItem) -> None:
        keeper = self._runner.keeper
        if keeper is None or keeper.is_paused(self.session.id):
            return
        raw_summary, raw_reason, files, kind = _failed_try_details(tool)
        try:
            # Ensure the record exists in keeper._records because WorkAgreed._ensure_record writes to a copy.
            if keeper.record_of(self.session.id) is None:
                if await self._runner.db.get_session(self.session.id) is None:
                    return
                await keeper.created(self.session)
            agreed = _agreed_for(self._runner, keeper)
            scrub = await agreed._scrubber(self.session)
            summary = words.clean_error(scrub(raw_summary), 200)
            reason = words.clean_error(scrub(raw_reason), 300)
            await agreed.record_failed_try(
                self.session,
                summary=summary,
                reason=reason,
                files=files,
                kind=kind,
                agent_id=self.session.agent_id,
            )
        except (AgreedMissing, GitProblem, OSError, sqlite3.OperationalError) as exc:
            logger.warning("Could not record failed tool call: %s", type(exc).__name__)

    async def refuse_step(self, id: str, why: str) -> None:
        known = self._steps.get(id)
        if known is None or known[1].status not in _OPEN:
            return
        message, tool = known
        tool.status = "rejected"
        tool.output = why
        await self._changed(message, tool)

    async def _changed(self, message: ChatMessage, tool: ToolCallItem) -> None:
        await self._runner.db.update_message(message)
        await self._tell(
            {
                "type": "tool_call_updated",
                "message_id": message.id,
                "tool_call": tool.model_dump(),
            }
        )

    async def plan(self, steps: list[PlanStep]) -> None:
        await self._runner.db.update_plan(self.session.id, steps)
        await self._tell({"type": "plan_updated", "steps": [s.model_dump() for s in steps]})

    # What it asks

    async def session_now(self) -> SessionSummary:
        """With what was changed in it since the turn began."""
        return await self._runner.db.get_session(self.session.id) or self.session

    async def may(
        self,
        id: str,
        *,
        command: str | None = None,
        why: str = "",
        always_ask: bool = False,
    ) -> bool:
        """Whether the person allows a step, which has to be known already."""
        session = await self.session_now()
        known = self._steps.get(id)
        if known is None:
            return False
        message, tool = known
        if session.agent_mode in ("ask", "plan"):
            await self.refuse_step(id, "Blocked: this session may only look.")
            return False
        is_change = tool.name in _CHANGES
        if session.sandbox_policy == "read_only" and is_change:
            await self.refuse_step(id, "Blocked: this session may not change files.")
            return False
        await self._runner._wait_pending_taint(session.id)
        tainted = self._runner.tainted_by(session.id)
        start_tainted = bool(tainted)
        taint_gated = start_tainted and is_taint_gated(tool.name, command=command)
        is_rule = await self._runner.is_rule_session(session.id)
        touches_protected = is_change and self._is_rule_protected(tool)
        # Check taint, always-ask, rule-session, and protected-path gates before bypasses.
        if not taint_gated and not always_ask and not is_rule and not touches_protected:
            # Alone it may do everything only where nothing holds it back. Otherwise the agent
            # has settled by itself what is safe, and what it still asks about goes to the person.
            if session.agent_mode == "auto" and session.sandbox_policy == "unrestricted":
                return True
            if is_change and self._is_harmless_place(tool) and (
                session.auto_approve or session.agent_mode == "auto"
            ):
                return True
            if tool.name == "run_command" and self._runner.is_always_allowed(session, command):
                return True

        # Escape invisible/bidi chars and collapse newlines before storing or broadcasting.
        raw_summary = why or (self._protected_summary(tool) if touches_protected else _in_short(tool))
        summary = " ".join(plain(raw_summary, strict=True).split())
        if tainted:
            source = clean_taint_source(self._runner.nets.out_of(session.id, tainted[0]))
            if source:
                summary = words.after_reading(source, summary)
        runner = self._runner
        start_policy_rev = runner._rt(session.id).policy_revision
        start_session_policy_rev = runner._rt(session.id).session_policy_revision
        approval = ApprovalRequest(
            id=str(uuid.uuid4()),
            session_id=session.id,
            tool_call_id=id,
            tool_name=tool.name,
            summary=summary,
            arguments_json=tool.arguments_json,
            diff_preview=tool.diff_preview,
            command=command,
            # Its own rules hold it, not our sandbox. So the whole command has to be looked at.
            sandboxed=False if command is not None else None,
            created_at=utc_now(),
        )
        tool.status = "pending_approval"
        tool.approval_id = approval.id
        future = await runner.wait_for_approval(
            approval,
            self._run_id,
            expected_policy_rev=start_policy_rev,
            expected_session_policy_rev=start_session_policy_rev,
            was_tainted=start_tainted,
        )
        created_in_db = False
        shown = False
        try:
            if future.done():
                if future.cancelled():
                    raise asyncio.CancelledError()
                decision = future.result()
            else:
                await runner.db.create_approval(approval)
                created_in_db = True
                if future.done():
                    if future.cancelled():
                        raise asyncio.CancelledError()
                    decision = future.result()
                else:
                    await self._changed(message, tool)
                    await self._tell(
                        {
                            "type": "approval_required",
                            "message_id": message.id,
                            "approval": approval.model_dump(),
                        }
                    )
                    shown = True
                    await self.status("waiting_approval", approval.summary)
                    decision = await future
        except BaseException:
            await runner.db.cancel_approval(approval.id)
            raise
        finally:
            runner.approvals.cleanup(approval.id)
        if decision in ("approve", "approve_session", "approve_always"):
            if is_rule and decision != "approve":
                await self.refuse_step(id, words.NOT_OFFERED)
                return False
            fresh_session = await self.session_now()
            await runner._wait_pending_taint(session.id)
            fresh_tainted = runner.tainted_by(session.id)
            tainted_meanwhile = not start_tainted and bool(fresh_tainted)
            became_rule = not is_rule and await runner.is_rule_session(session.id)
            if (
                became_rule
                or fresh_session.agent_mode in ("ask", "plan")
                or (fresh_session.sandbox_policy == "read_only" and is_change)
                or fresh_session.workspace_path != session.workspace_path
                or fresh_session.sandbox_policy != session.sandbox_policy
                or runner._rt(session.id).session_policy_revision != start_session_policy_rev
                or runner._rt(session.id).policy_revision != start_policy_rev
                or tainted_meanwhile
            ):
                await self.refuse_step(
                    id,
                    "Blocked: this session read outside content before this step ran."
                    if tainted_meanwhile
                    else "Blocked: what this session may do was changed meanwhile.",
                )
                return False
            tool.status = "running"
            await self._changed(message, tool)
            await self.status("running_tool", tool.name)
            await runner._wait_pending_taint(session.id)
            if not start_tainted and runner.tainted_by(session.id):
                await self.refuse_step(
                    id, "Blocked: this session read outside content before this step ran."
                )
                return False
            return True
        if decision == "reject":
            refusal = "Rejected by user."
        else:
            if created_in_db and await runner.db.cancel_approval(approval.id):
                await self._tell({"type": "approval_cancelled", "approval_id": approval.id})
            if not shown:
                tool.approval_id = None
            await runner._wait_pending_taint(session.id)
            refusal = (
                "Blocked: this session read outside content before this step ran."
                if not start_tainted and runner.tainted_by(session.id)
                else "Blocked: what this session may do was changed meanwhile."
            )
        await self.refuse_step(id, refusal)
        return False

    async def answer_to(
        self,
        id: str,
        question: str,
        options: list[str],
        *,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
        on_step: Callable[[str], None] | None = None,
    ) -> str:
        """Asks the person and gives back what they said."""
        # Each question is a step of its own, also where the agent asked several at once.
        step = f"{id}_{uuid.uuid4().hex[:6]}"
        await self.step(
            step,
            "ask_user",
            {"question": question, "options": options},
            parent_call_id=parent_call_id,
            helper_name=helper_name,
        )
        if on_step is not None:
            on_step(step)
        message, tool = self._steps[step]
        asked = UserQuestion(
            id=str(uuid.uuid4()),
            session_id=self.session.id,
            tool_call_id=step,
            question=question,
            options=options,
            created_at=utc_now(),
        )
        tool.status = "waiting_answer"
        tool.question_id = asked.id
        runner = self._runner
        future = await runner.wait_for_answer(asked, self._run_id)
        try:
            await runner.db.create_question(asked)
            await self._changed(message, tool)
            await self._tell(
                {
                    "type": "question_required",
                    "message_id": message.id,
                    "question": asked.model_dump(),
                }
            )
            await self.status("waiting_answer", question)
            answer = str(await future)
        except BaseException:
            await runner.db.cancel_question(asked.id)
            raise
        finally:
            runner.questions.cleanup(asked.id)
        # The person has seen the options without the values of `.env`.
        shown = {self._runner.nets.out_of(self.session.id, option): option for option in options}
        answer = shown.get(answer, answer)
        await self.end_step(step, output=f"User answered: {answer}")
        await self.status("thinking", "Thinking")
        return answer

    async def ask_for_key(self, name: str, why: str, who: str | None = None) -> str:
        """Asks the person for a key, which goes straight to `.env` without returning here."""
        asked = self._runner.asked
        if asked is None:
            return self._runner.nets.out_of(self.session.id, "Asking for keys is not available.")
        if self._is_ending():
            return self._runner.nets.out_of(self.session.id, "Stopped before the person answered.")
        if who is None:
            from .checks import AGENT_NAMES

            who = AGENT_NAMES.get(self.session.agent_id)
        allowed = env.may_be_new(name) and not env.is_risky(name)
        waiting = self._runner.nets.out_of(self.session.id, words.wants_a_key(name))
        wait_entry: tuple[str, str] | None = None
        try:
            if allowed:
                wait_entry = (uuid.uuid4().hex, waiting)
                self._key_waits.append(wait_entry)
                await self.status("waiting_answer", waiting)
                # Re-check right before asked.ask registers _Pending with no await in between.
                if self._is_ending():
                    return self._runner.nets.out_of(
                        self.session.id, "Stopped before the person answered."
                    )
            answer = await asked.ask(self.session.id, name, why, who)
        finally:
            if wait_entry is not None and wait_entry in self._key_waits:
                self._key_waits.remove(wait_entry)
        if allowed and not self._is_ending():
            if self._key_waits:
                await self.status("waiting_answer", self._key_waits[0][1])
            elif self._status[0] == "waiting_answer":
                await self.status("thinking", "Thinking")
        return self._runner.nets.out_of(self.session.id, answer)

    def _tools_store(self) -> Any | None:
        return getattr(self._runner, "tools", None)

    def scrub_text(self, text: str) -> str:
        """Scrubs session `.env` values, MCP secrets, and targeted secret patterns."""
        if not text:
            return text
        cleaned = self._runner.nets.out_of(self.session.id, text)
        store = self._tools_store()
        if store is not None and hasattr(store, "secrets") and hasattr(store.secrets, "scrubber"):
            cleaned = store.secrets.scrubber.out_of(cleaned)
        return redact_secrets(cleaned)

    def _prune_proxy_approvals(self) -> None:
        now = time.monotonic()
        self._proxy_approvals = [entry for entry in self._proxy_approvals if entry.expires_at > now]

    def _record_proxy_approval(
        self,
        *,
        step_id: str,
        tool_name: str,
        digest_args: dict[str, Any],
        schema_hash: str,
        tainted: bool,
        session: SessionSummary,
        policy_revision: int,
        session_policy_revision: int,
    ) -> None:
        self._prune_proxy_approvals()
        self._proxy_approvals.append(
            _ProxyApproval(
                step_id=step_id,
                tool_name=tool_name,
                args_digest=_proxy_args_digest(tool_name, digest_args),
                schema_hash=schema_hash,
                tainted=tainted,
                agent_mode=session.agent_mode,
                sandbox_policy=session.sandbox_policy,
                workspace_path=session.workspace_path,
                policy_revision=policy_revision,
                session_policy_revision=session_policy_revision,
                expires_at=time.monotonic() + _PROXY_APPROVAL_TTL_SECONDS,
            )
        )

    def _take_proxy_approval(
        self,
        *,
        tool_name: str,
        digest_args: dict[str, Any],
        schema_hash: str,
        tainted: bool,
        session: SessionSummary,
    ) -> str | None:
        self._prune_proxy_approvals()
        digest = _proxy_args_digest(tool_name, digest_args)
        rt = self._runner._rt(session.id)
        for index, entry in enumerate(self._proxy_approvals):
            if (
                entry.tool_name != tool_name
                or entry.args_digest != digest
                or entry.schema_hash != schema_hash
                or entry.agent_mode != session.agent_mode
                or entry.sandbox_policy != session.sandbox_policy
                or entry.workspace_path != session.workspace_path
                or entry.policy_revision != rt.policy_revision
                or entry.session_policy_revision != rt.session_policy_revision
            ):
                continue
            if not entry.tainted and tainted:
                continue
            self._proxy_approvals.pop(index)
            return entry.step_id
        return None

    async def approve_outer_proxy_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        parent_call_id: str | None = None,
        helper_name: str | None = None,
    ) -> bool:
        """Runs one authoritative approval for a proxied call and reuses the step inside PermissionBridge."""
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return False
        store = self._tools_store()
        if tool_name == "web_search":
            query = str(arguments.get("query") or "").strip()
            if not query or store is None or not store.config.web.enabled:
                return False
            step_args: dict[str, Any] = {"query": query}
            digest_args: dict[str, Any] = {"query": query}
            schema_hash = ""
            why = words.wants_to_search_web(query)
            always_ask = False
        elif tool_name == "web_fetch":
            url = str(arguments.get("url") or "").strip()
            if not url or store is None or not store.config.web.enabled:
                return False
            place = web_place(url) or url
            step_args = {"url": url}
            digest_args = {"url": url}
            schema_hash = ""
            why = words.wants_to_open(place)
            always_ask = False
        elif tool_name == "call_tool":
            server_ref = str(arguments.get("server") or "").strip()
            tool_ref = str(arguments.get("tool") or "").strip()
            raw_args = arguments.get("arguments")
            if not server_ref or not tool_ref or store is None:
                return False
            if raw_args is None:
                tool_args: dict[str, Any] = {}
            elif isinstance(raw_args, dict):
                tool_args = raw_args
            else:
                return False
            server = self._find_server(store, server_ref)
            tool = self._find_tool(server, tool_ref) if server is not None else None
            if (
                server is None
                or tool is None
                or not tool.enabled
                or tool.mode == "blocked"
                or store._clients.get(server.id) is None
            ):
                return False
            await self._runner._wait_pending_taint(session.id)
            if self._tool_is_pre_allowed(session, server, tool):
                return True
            step_args = {
                "server_id": server.id,
                "server": server.name,
                "tool": tool.name,
                "schema_hash": tool.schema_hash,
                "arguments": tool_args,
            }
            digest_args = {"server_id": server.id, "tool": tool.name, "arguments": tool_args}
            schema_hash = tool.schema_hash
            why = words.wants_to_run_tool(tool.name, server.name)
            always_ask = True
        else:
            return False

        proxy_id = f"proxy_{uuid.uuid4().hex[:8]}"
        await self.step(
            proxy_id,
            tool_name,
            step_args,
            parent_call_id=parent_call_id,
            helper_name=helper_name,
        )
        try:
            await self._runner._wait_pending_taint(session.id)
            start_tainted = bool(self._runner.tainted_by(session.id))
            if not await self.may(proxy_id, why=why, always_ask=always_ask):
                return False
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, "Blocked: this session may only look.")
                return False
            await self._runner._wait_pending_taint(session.id)
            fresh_tainted = bool(self._runner.tainted_by(session.id))
            if not start_tainted and fresh_tainted:
                await self.refuse_step(
                    proxy_id, "Blocked: this session read outside content before this step ran."
                )
                return False
            if tool_name == "call_tool":
                assert store is not None
                fresh_server = self._find_server(store, digest_args["server_id"])
                fresh_tool = (
                    self._find_tool(fresh_server, digest_args["tool"])
                    if fresh_server is not None
                    else None
                )
                if (
                    fresh_server is None
                    or fresh_tool is None
                    or not fresh_tool.enabled
                    or fresh_tool.mode == "blocked"
                    or fresh_tool.schema_hash != schema_hash
                    or store._clients.get(fresh_server.id) is None
                ):
                    await self.refuse_step(
                        proxy_id, "Blocked: this tool changed or became unavailable before it ran."
                    )
                    return False
            rt = self._runner._rt(session.id)
            self._record_proxy_approval(
                step_id=proxy_id,
                tool_name=tool_name,
                digest_args=digest_args,
                schema_hash=schema_hash,
                tainted=start_tainted,
                session=fresh,
                policy_revision=rt.policy_revision,
                session_policy_revision=rt.session_policy_revision,
            )
            return True
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.")
            raise

    def _project_root(self) -> str:
        if self._runner.keeper is not None:
            return os.path.realpath(self._runner.keeper.project_of(self.session))
        return os.path.realpath(self.session.copy_of or self.session.workspace_path)

    def _servers_in_scope(self, store: Any) -> list[Any]:
        project = self._project_root()
        return [
            server
            for server in store.config.servers
            if server.enabled and (server.scope == "global" or project in server.projects)
        ]

    def _find_server(self, store: Any, ref: str) -> Any | None:
        servers = self._servers_in_scope(store)
        exact = next((server for server in servers if server.id == ref), None)
        if exact is not None:
            return exact
        ref_cf = ref.casefold()
        return next((server for server in servers if server.name.casefold() == ref_cf), None)

    def _find_tool(self, server: Any, tool_name: str) -> Any | None:
        exact = next((tool for tool in server.tools if tool.name == tool_name), None)
        if exact is not None:
            return exact
        name_cf = tool_name.casefold()
        return next((tool for tool in server.tools if tool.name.casefold() == name_cf), None)

    def _skills_in_scope(self, store: Any) -> list[SkillSummary]:
        project = self._project_root()
        result = discover_skills(
            project=project,
            extra_folders=store.config.skill_folders,
            overrides=store._skill_overrides(),
        )
        return [
            skill
            for skill in result.skills
            if skill.scope == "global" or not skill.projects or project in skill.projects
        ]

    async def _record_taint_now(self, session_id: str, source: str) -> None:
        if self._runner.keeper is not None:
            await self._runner.keeper.taint(session_id, source)

    def _tool_is_pre_allowed(self, session: SessionSummary, server: Any, tool: Any) -> bool:
        if self._runner.tainted_by(session.id):
            return False
        if not tool.schema_hash or tool.schema_changed:
            return False
        if tool.mode == "allow" and tool.allowed_schema_hash == tool.schema_hash:
            return True
        return bool(
            self._runner.keeper is not None
            and self._runner.keeper.is_tool_always_allowed(
                session, server.id, tool.name, tool.schema_hash
            )
        )

    async def call_proxy_tool(self, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Executes one of the 5 proxied tools over PermissionBridge with taint and secret scrubbing."""
        if name == "describe_tool":
            return await self._proxy_describe_tool(arguments)
        if name == "use_skill":
            return await self._proxy_use_skill(arguments)
        if name == "web_search":
            return await self._proxy_web_search(arguments)
        if name == "web_fetch":
            return await self._proxy_web_fetch(arguments)
        if name == "call_tool":
            return await self._proxy_call_tool(arguments)
        return f"Unknown tool: {self.scrub_text(name)}.", True

    async def _proxy_describe_tool(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        await self._ensure_nets()
        store = self._tools_store()
        if store is None:
            return "No external MCP servers are configured.", False
        server_ref = str(arguments.get("server") or "").strip()
        tool_ref = str(arguments.get("tool") or "").strip()
        query = str(arguments.get("query") or "").strip()
        if server_ref:
            match = self._find_server(store, server_ref)
            if match is None:
                return f"Server not found: {self.scrub_text(server_ref)}.", True
            servers = [match]
        else:
            servers = self._servers_in_scope(store)
        if tool_ref:
            for server in servers:
                tool = self._find_tool(server, tool_ref)
                if tool is not None and tool.enabled:
                    return self.scrub_text(truncate_output(_format_tool_detail(server, tool), MAX_OUTPUT_CHARS)), False
            return f"Tool not found: {self.scrub_text(tool_ref)}.", True
        terms = query.casefold().split()
        matches: list[tuple[tuple[int, str, str], str]] = []
        for server in servers:
            scope_rank = 0 if server.scope == "project" else 1
            for tool in server.tools:
                if not tool.enabled:
                    continue
                haystack = f"{server.name} {tool.name} {tool.description}".casefold()
                if terms and not all(term in haystack for term in terms):
                    continue
                line = f"- {server.name} / {tool.name} (mode: {tool.mode})"
                if tool.description:
                    line += f": {tool.description}"
                if tool.schema_changed:
                    line += " [schema changed, review before allowing]"
                matches.append(((scope_rank, server.name.casefold(), tool.name.casefold()), line))
        if not matches:
            return (
                f"No enabled MCP tools matched {self.scrub_text(query)!r}."
                if query
                else "No enabled MCP tools are available."
            ), False
        matches.sort(key=lambda item: item[0])
        output = "\n".join(line for _, line in matches)
        return self.scrub_text(truncate_output(output, MAX_OUTPUT_CHARS)), False

    async def _proxy_use_skill(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        await self._ensure_nets()
        store = self._tools_store()
        if store is None:
            return "No skills are available.", False
        name = arguments.get("name")
        path = arguments.get("path")
        query = arguments.get("query")
        skills = await asyncio.to_thread(self._skills_in_scope, store)
        try:
            output = await asyncio.to_thread(
                use_skill,
                skills,
                name=name if isinstance(name, str) else None,
                path=path if isinstance(path, str) else None,
                query=query if isinstance(query, str) else None,
                max_chars=MAX_OUTPUT_CHARS,
            )
        except (SkillSecurityError, PermissionError, FileNotFoundError, IsADirectoryError, ValueError, OSError) as exc:
            return self.scrub_text(str(exc)), True
        return self.scrub_text(output), False

    async def _proxy_web_search(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return words.WEB_READ_ONLY, True
        query = str(arguments.get("query") or "").strip()
        if not query:
            return "Enter search words first.", True
        store = self._tools_store()
        if store is None or not store.config.web.enabled:
            return words.WEB_DISABLED, True
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="web_search",
            digest_args={"query": query},
            schema_hash="",
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(proxy_id, "web_search", {"query": query})
        try:
            if reused_id is None and not await self.may(proxy_id, why=words.wants_to_search_web(query)):
                fresh = await self.session_now()
                if fresh.agent_mode in ("ask", "plan"):
                    return words.WEB_READ_ONLY, True
                return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, words.WEB_READ_ONLY)
                return words.WEB_READ_ONLY, True
            web = store.config.web
            if not web.enabled:
                await self.refuse_step(proxy_id, words.WEB_DISABLED)
                return words.WEB_DISABLED, True
            await self._ensure_nets()
            api_key: str | None = None
            if web.provider == "custom" and store.secrets.has_web_key():
                try:
                    api_key = await asyncio.to_thread(store.secrets.get_web_key)
                except SecretStoreError as exc:
                    msg = self.scrub_text(str(exc))
                    await self.refuse_step(proxy_id, msg)
                    return msg, True
            try:
                result = await tools_web.web_search(
                    query,
                    provider=web.provider,
                    custom_url=web.custom_url,
                    api_key=api_key,
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    allow_loopback=(web.provider == "custom" and _is_loopback_url(web.custom_url)),
                    transport=store._http_transport,
                    resolver=store._ip_resolver,
                )
            except tools_web.UnsafeURLError as exc:
                msg = self.scrub_text(str(exc))
                # Refuse pre-request blocks so WorkKeeper does not taint on hosts never read.
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except tools_web.WebError as exc:
                msg = self.scrub_text(str(exc))
                await self.end_step(proxy_id, output=msg, worked=False)
                return msg, True
            cleaned = self.scrub_text(truncate_output(result.content, MAX_OUTPUT_CHARS))
            await self._record_taint_now(session.id, "web search")
            await self.end_step(proxy_id, output=cleaned, worked=True)
            return cleaned, False
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.")
            raise

    async def _proxy_web_fetch(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return words.WEB_READ_ONLY, True
        url = str(arguments.get("url") or "").strip()
        if not url:
            return "Enter a web address first.", True
        store = self._tools_store()
        if store is None or not store.config.web.enabled:
            return words.WEB_DISABLED, True
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="web_fetch",
            digest_args={"url": url},
            schema_hash="",
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(proxy_id, "web_fetch", {"url": url})
        try:
            place = web_place(url) or url
            if reused_id is None and not await self.may(proxy_id, why=words.wants_to_open(place)):
                fresh = await self.session_now()
                if fresh.agent_mode in ("ask", "plan"):
                    return words.WEB_READ_ONLY, True
                return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh = await self.session_now()
            if fresh.agent_mode in ("ask", "plan"):
                await self.refuse_step(proxy_id, words.WEB_READ_ONLY)
                return words.WEB_READ_ONLY, True
            web = store.config.web
            if not web.enabled:
                await self.refuse_step(proxy_id, words.WEB_DISABLED)
                return words.WEB_DISABLED, True
            await self._ensure_nets()
            try:
                result = await tools_web.web_fetch(
                    url,
                    allowed_domains=web.allowed_domains,
                    blocked_domains=web.blocked_domains,
                    transport=store._http_transport,
                    resolver=store._ip_resolver,
                )
            except tools_web.UnsafeURLError as exc:
                msg = self.scrub_text(str(exc))
                # Refuse pre-request blocks so WorkKeeper does not taint on hosts never read.
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except tools_web.WebError as exc:
                msg = self.scrub_text(str(exc))
                await self.end_step(proxy_id, output=msg, worked=False)
                return msg, True
            cleaned = self.scrub_text(truncate_output(result.content, MAX_OUTPUT_CHARS))
            await self._record_taint_now(session.id, result.source or "web")
            await self.end_step(proxy_id, output=cleaned, worked=True)
            return cleaned, False
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.")
            raise

    async def _proxy_call_tool(self, arguments: dict[str, Any]) -> tuple[str, bool]:
        session = await self.session_now()
        if session.agent_mode in ("ask", "plan"):
            return "External tool calls aren’t allowed in Ask or Plan mode.", True  # words: draft
        server_ref = str(arguments.get("server") or "").strip()
        tool_ref = str(arguments.get("tool") or "").strip()
        raw_args = arguments.get("arguments")
        if not server_ref or not tool_ref:
            return "Specify both server and tool.", True  # words: draft
        if raw_args is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            tool_args = raw_args
        else:
            return "Tool arguments must be an object.", True  # words: draft
        store = self._tools_store()
        if store is None:
            return "No external MCP servers are configured.", True  # words: draft
        server = self._find_server(store, server_ref)
        if server is None:
            return f"Server not found: {self.scrub_text(server_ref)}.", True  # words: draft
        tool = self._find_tool(server, tool_ref)
        if tool is None or not tool.enabled:
            return (
                f"Tool not found on {self.scrub_text(server.name)}: {self.scrub_text(tool_ref)}.",  # words: draft
                True,
            )
        if tool.mode == "blocked":
            return (
                f"{self.scrub_text(tool.name)} is blocked on {self.scrub_text(server.name)}.",  # words: draft
                True,
            )
        client = store._clients.get(server.id)
        if client is None:
            return (
                f"{self.scrub_text(server.name)} isn’t ready right now. Retry it under This Mac, Tools.",  # words: draft
                True,
            )
        orig_schema_hash = tool.schema_hash
        await self._runner._wait_pending_taint(session.id)
        start_tainted = bool(self._runner.tainted_by(session.id))
        reused_id = self._take_proxy_approval(
            tool_name="call_tool",
            digest_args={"server_id": server.id, "tool": tool.name, "arguments": tool_args},
            schema_hash=orig_schema_hash,
            tainted=start_tainted,
            session=session,
        )
        proxy_id = reused_id or f"proxy_{uuid.uuid4().hex[:8]}"
        if reused_id is None:
            await self.step(
                proxy_id,
                "call_tool",
                {
                    "server_id": server.id,
                    "server": server.name,
                    "tool": tool.name,
                    "schema_hash": orig_schema_hash,
                    "arguments": tool_args,
                },
            )
        try:
            pre_allowed = reused_id is None and self._tool_is_pre_allowed(session, server, tool)
            if reused_id is None and not pre_allowed:
                if not await self.may(
                    proxy_id,
                    why=words.wants_to_run_tool(tool.name, server.name),
                    always_ask=True,
                ):
                    return self.scrub_text(self._steps[proxy_id][1].output or "Rejected by user."), True
            fresh_session = await self.session_now()
            if fresh_session.agent_mode in ("ask", "plan"):
                msg = "External tool calls aren’t allowed in Ask or Plan mode."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            fresh_server = self._find_server(store, server.id)
            fresh_tool = self._find_tool(fresh_server, tool.name) if fresh_server is not None else None
            fresh_client = store._clients.get(server.id) if fresh_server is not None else None
            if (
                fresh_server is None
                or fresh_tool is None
                or not fresh_tool.enabled
                or fresh_tool.mode == "blocked"
                or fresh_tool.schema_hash != orig_schema_hash
                or fresh_client is None
            ):
                msg = "Blocked: this tool changed or became unavailable before it ran."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            await self._runner._wait_pending_taint(session.id)
            if not start_tainted and self._runner.tainted_by(session.id):
                msg = "Blocked: this session read outside content before this step ran."
                await self.refuse_step(proxy_id, msg)
                return msg, True
            if pre_allowed and not self._tool_is_pre_allowed(fresh_session, fresh_server, fresh_tool):
                msg = "Blocked: this tool’s permission changed before it ran."  # words: draft
                await self.refuse_step(proxy_id, msg)
                return msg, True
            await self._ensure_nets()
            try:
                result = await fresh_client.call_tool(
                    fresh_tool.name, tool_args, timeout=fresh_server.timeout_seconds
                )
            except TimeoutError:
                msg = "The tool call timed out."  # words: draft
                # No remote reply arrived, so refuse instead of triggering taint via status="error".
                await self.refuse_step(proxy_id, msg)
                return msg, True
            except McpError as exc:
                raw_msg = str(exc)
                msg = self.scrub_text(sanitize_error(raw_msg, scrubber=self.scrub_text))
                if raw_msg.startswith("Server error:"):
                    await self._record_taint_now(session.id, fresh_server.name)
                    await self.end_step(proxy_id, output=msg, worked=False)
                else:
                    await self.refuse_step(proxy_id, msg)
                return msg, True
            except Exception:
                await self.end_step(proxy_id, output="Tool call failed.", worked=False)
                raise
            scrubbed = self.scrub_text(result.output)
            safe_source = self.scrub_text(fresh_server.name)
            wrapped = tools_web.wrap_external_content(scrubbed, safe_source, limit=MAX_OUTPUT_CHARS)
            await self._record_taint_now(session.id, fresh_server.name)
            await self.end_step(proxy_id, output=wrapped, worked=not result.is_error)
            return wrapped, bool(result.is_error)
        except asyncio.CancelledError:
            await self.refuse_step(proxy_id, "Stopped before this step finished.")
            raise

    def has_change(self, id: str) -> bool:
        """Whether it is known already what a step does to its file."""
        known = self._steps.get(id)
        return known is not None and known[1].diff_preview is not None

    def _is_harmless_place(self, tool: ToolCallItem) -> bool:
        """In the folder of the session, and nothing that could start programs later on."""
        given = json.loads(tool.arguments_json)
        paths = [given.get("path"), *(given.get("others") or [])]
        return all(
            path and not starts_programs(str(path), self.folder) and not is_rule_protected_path(str(path), self.folder)
            for path in paths
        )

    def _is_rule_protected(self, tool: ToolCallItem) -> bool:
        try:
            given = json.loads(tool.arguments_json or "{}")
        except ValueError:
            return True
        if not isinstance(given, dict):
            return True
        paths = [path for path in (given.get("path"), *(given.get("others") or [])) if path is not None]
        if not paths:
            return True
        return any(is_rule_protected_path(str(path), self.folder) for path in paths)

    def _protected_summary(self, tool: ToolCallItem) -> str:
        try:
            given = json.loads(tool.arguments_json or "{}")
        except ValueError:
            return _in_short(tool)
        if not isinstance(given, dict):
            return _in_short(tool)
        for raw in (given.get("path"), *(given.get("others") or [])):
            if raw is not None and is_rule_protected_path(str(raw), self.folder):
                return words.rule_protected_change(str(raw))
        return _in_short(tool)

    # The end

    async def settle(self, outcome: RunOutcome, why: str = "Cancelled by user.") -> None:
        """Nothing may look as if it still ran once the work is over."""
        self._prompt_open = False
        self._key_waits.clear()
        self._proxy_approvals.clear()
        for id, (_, tool) in list(self._steps.items()):
            if tool.status in _OPEN:
                await self.refuse_step(id, why)
        await self.end_message(outcome)
        self._status = ("", "")


def _is_loopback_url(url: str | None) -> bool:
    origin = tools_web.origin_of(url or "")
    if origin is None:
        return False
    _, host, _ = origin
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def _format_tool_detail(server: Any, tool: Any) -> str:
    lines = [
        f"Server: {server.name} ({server.id})",
        f"Tool: {tool.name}",
        f"Mode: {tool.mode}",
    ]
    if tool.description:
        lines.append(f"Description: {tool.description}")
    if tool.schema_hash:
        lines.append(f"Schema hash: {tool.schema_hash}")
    if tool.schema_changed:
        lines.append("Warning: This tool changed since you allowed it. Review before allowing again.")
    if tool.annotations.read_only_hint:
        lines.append("Note: Server claims read-only (hint only).")
    return "\n".join(lines)


def _in_short(tool: ToolCallItem) -> str:
    given = json.loads(tool.arguments_json)
    match tool.name:
        case "edit_file":
            return f"Change {given.get('path') or 'a file'}"
        case "write_file":
            return f"Write {given.get('path') or 'a file'}"
        case "run_command":
            return "Run a command"
        case "web_fetch":
            return f"Read {given.get('url') or 'a web page'}"
        case "web_search":
            return f"Search the web for {given.get('query') or 'something'}"
        case "call_tool":
            server = given.get("server")
            name = given.get("tool") or "a tool"
            return f"Run {name} on {server}" if server else f"Run {name}"
    return f"Use {given.get('tool') or tool.name.replace('_', ' ')}"


def short_path(path: str, folder: str) -> str:
    """The path as seen from the session's folder, or whole if it lies elsewhere."""
    try:
        return str(Path(path).relative_to(folder))
    except ValueError:
        pass
    try:
        return str(Path(path).resolve().relative_to(Path(folder).resolve()))
    except (OSError, ValueError):
        return path


async def read_text(path: Path, limit: int = 2_000_000) -> str | None:
    """A file for a comparison. `None` if it is missing, too big or not text."""

    def _read() -> str | None:
        try:
            if path.stat().st_size > limit:
                return None
            return path.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    return await asyncio.to_thread(_read)
