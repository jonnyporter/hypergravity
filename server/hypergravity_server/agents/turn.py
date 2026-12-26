"""Writes what another agent says and does into a session.

The apps see the same messages, steps, approvals and questions as from a local model, so they
need to know nothing about the agent behind them.
"""

from __future__ import annotations

import asyncio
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

from .. import words
from ..db import utc_now
from ..files import env
from ..git_run import GitProblem
from ..models import (
    ApprovalRequest,
    ChatMessage,
    PlanStep,
    RunOutcome,
    SessionSummary,
    ToolCallItem,
    UserQuestion,
)
from ..tools import starts_programs, truncate_output
from ..work_agreed import AgreedMissing, WorkAgreed
from ..work import clean_taint_source

if TYPE_CHECKING:
    from ..agent import AgentRunner

logger = logging.getLogger(__name__)
_OPEN = ("running", "pending_approval", "waiting_answer")
_CHANGES = ("edit_file", "write_file")
_SAVE_EVERY_SECONDS = 2.0
_AGREED_BY_KEEPER: weakref.WeakKeyDictionary[Any, WorkAgreed] = weakref.WeakKeyDictionary()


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
    # External MCP tools from Claude, Codex, and ACP map to other_tool until 3b separates them.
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

    async def may(self, id: str, *, command: str | None = None, why: str = "") -> bool:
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
        # Check taint before the auto + unrestricted early return so tainted calls always ask.
        if not taint_gated:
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

        summary = why or _in_short(tool)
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
            fresh_session = await self.session_now()
            await runner._wait_pending_taint(session.id)
            fresh_tainted = runner.tainted_by(session.id)
            tainted_meanwhile = not start_tainted and bool(fresh_tainted)
            if (
                fresh_session.agent_mode in ("ask", "plan")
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

    def has_change(self, id: str) -> bool:
        """Whether it is known already what a step does to its file."""
        known = self._steps.get(id)
        return known is not None and known[1].diff_preview is not None

    def _is_harmless_place(self, tool: ToolCallItem) -> bool:
        """In the folder of the session, and nothing that could start programs later on."""
        given = json.loads(tool.arguments_json)
        paths = [given.get("path"), *(given.get("others") or [])]
        return all(path and not starts_programs(str(path), self.folder) for path in paths)

    # The end

    async def settle(self, outcome: RunOutcome, why: str = "Cancelled by user.") -> None:
        """Nothing may look as if it still ran once the work is over."""
        self._prompt_open = False
        self._key_waits.clear()
        for id, (_, tool) in list(self._steps.items()):
            if tool.status in _OPEN:
                await self.refuse_step(id, why)
        await self.end_message(outcome)
        self._status = ("", "")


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
