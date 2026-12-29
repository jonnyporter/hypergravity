"""One piece of work of another agent, from a message to the end."""

from __future__ import annotations

import asyncio
import os
import re
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..computer.local import FirstLook
from ..computer.tools import PROMPT
from ..conversation import (
    AGREED_MAX_CHARS,
    attachment_source,
    pin_images,
    told_agreed,
    told_attachments,
    told_by_hand,
    told_comments,
    told_files,
    told_pins,
)
from ..files.hiding import without_secrets
from ..models import ChatMessage, PlanStep, SessionSummary
from .catalog import AGENT_NAMES, Driver
from .process import SessionGone
from .remote_api import resolve_endpoint, run_remote_api
from .turn import AgentTurn, Ending

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..work import Agreed, FailedTry

# What was said with others before is told in at most this many characters, the newest first.
_MOST_CATCHING_UP = 40_000
_MOST_PROGRESS = 4_000
_MOST_FAILED_TRIES = 6_000
_MOST_TOUCHED = 30
PROGRESS_BEGIN = "<progress>"
PROGRESS_END = "</progress>"
FAILED_TRIES_BEGIN = "<failed_tries>"
FAILED_TRIES_END = "</failed_tries>"
IMPORTED_BEGIN = "<imported_conversation>"
IMPORTED_END = "</imported_conversation>"
_TRUNCATED = "[...]"
_TAG_OPEN_RE = re.compile(
    r"<(?=\s*/?\s*(?:agreed|progress|failed_tries|earlier|imported_conversation)\b)",
    re.IGNORECASE,
)


def _is_handover(msg: ChatMessage) -> bool:
    return msg.role == "user" and msg.asked is not None and msg.asked.do == "hand_over"


def _is_clean_handover(msg: ChatMessage) -> bool:
    return _is_handover(msg) and msg.asked is not None and msg.asked.clean


def _latest_clean_index(messages: Sequence[ChatMessage]) -> int | None:
    return next(
        (i for i in range(len(messages) - 1, -1, -1) if _is_clean_handover(messages[i])),
        None,
    )


def _timestamp(value: str) -> float | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _after_clean_tries(
    failed_tries: Sequence[FailedTry], messages: Sequence[ChatMessage]
) -> tuple[FailedTry, ...]:
    """Keep only failed attempts recorded after the latest clean hand-over message."""
    clean_at = _latest_clean_index(messages)
    if clean_at is None:
        return tuple(failed_tries)
    cutoff = _timestamp(messages[clean_at].created_at)
    if cutoff is None:
        return ()
    return tuple(
        item
        for item in failed_tries
        if (when := _timestamp(item.at)) is not None and when > cutoff
    )


def _clean_block_text(value: str) -> str:
    spaced = "".join(" " if ch.isspace() else ch for ch in value)
    cleaned = "".join(
        ch
        for ch in spaced
        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    return _TAG_OPEN_RE.sub("&lt;", " ".join(cleaned.split()))


def _clean_imported_line(value: str) -> str:
    cleaned = "".join(
        ch
        for ch in value
        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    return _TAG_OPEN_RE.sub("&lt;", " ".join(cleaned.split()))


def _source_uri(path: str) -> str:
    cleaned = "".join(
        ch
        for ch in path.strip()
        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    if not cleaned:
        return ""
    if cleaned.startswith("file://"):
        return _TAG_OPEN_RE.sub("&lt;", cleaned)
    if os.path.isabs(cleaned):
        try:
            return Path(cleaned).as_uri()
        except ValueError:
            pass
    return _TAG_OPEN_RE.sub("&lt;", cleaned)


def told_imported(
    summary: str | None,
    source_path: str | None,
    *,
    scrub: Callable[[str], str] | None = None,
    scrub_link: Callable[[str], str] | None = None,
) -> str:
    """Scrubbed summary and source link for an imported conversation."""
    apply_scrub = scrub or (lambda text: text)
    apply_link_scrub = scrub_link or (lambda text: text)
    parts: list[str] = []
    if summary and summary.strip():
        lines = [
            line
            for raw_line in apply_scrub(summary).splitlines()
            if (line := _clean_imported_line(raw_line))
        ]
        if lines:
            parts.append("\n".join(lines))
    if source_path and source_path.strip():
        link = _source_uri(apply_link_scrub(source_path))
        if link:
            parts.append(f"Original transcript: {link}")
    if not parts:
        return ""
    return (
        "This continues an earlier conversation from another tool. "
        "Files may have changed since.\n\n"
        f"{IMPORTED_BEGIN}\n"
        + "\n\n".join(parts)
        + f"\n{IMPORTED_END}\n\nThe person now says:\n\n"
    )


def _is_claude_agent(runner: AgentRunner, agent_id: str) -> bool:
    if agent_id == "claude":
        return True
    known = getattr(getattr(runner, "agents", None), "_known", None)
    entry = known.get(agent_id) if isinstance(known, dict) else None
    info = getattr(entry, "info", None)
    return getattr(info, "parent_id", None) == "claude"


def _has_assistant_reply(messages: Sequence[ChatMessage]) -> bool:
    return any(
        m.role == "assistant" and (bool(m.content.strip()) or bool(m.tool_calls))
        for m in messages
    )


def _bounded_block(begin: str, end: str, blocks: list[str], max_chars: int) -> str:
    full = f"{begin}\n" + "\n".join(blocks) + f"\n{end}"
    if len(full) <= max_chars:
        return full
    overhead = len(begin) + len(end) + len(_TRUNCATED) + 4
    budget = max(0, max_chars - overhead)
    kept: list[str] = []
    used = 0
    for line in (sub for block in blocks for sub in block.splitlines()):
        need = len(line) + (1 if kept else 0)
        if used + need <= budget:
            kept.append(line)
            used += need
        elif not kept and budget > 0:
            kept.append(line[:budget].rstrip())
            break
        else:
            break
    if kept and kept[-1] == "Plan:":
        kept.pop()
    kept.append(_TRUNCATED)
    return f"{begin}\n" + "\n".join(kept) + f"\n{end}"


def told_progress(
    plan_steps: Sequence[PlanStep] = (),
    touched: Sequence[str] = (),
    *,
    max_chars: int = _MOST_PROGRESS,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """Current plan progress and changed files for a hand-over."""
    apply_scrub = scrub or (lambda text: text)
    blocks: list[str] = []
    step_lines = [
        f"- [{step.status}] {title}"
        for step in plan_steps
        if (title := _clean_block_text(apply_scrub(step.title)))
    ]
    if step_lines:
        blocks.append("Plan:\n" + "\n".join(step_lines))
    file_names = [
        name for raw in touched[:_MOST_TOUCHED] if (name := _clean_block_text(apply_scrub(raw)))
    ]
    if file_names:
        extra = len(touched) - _MOST_TOUCHED
        suffix = f" (+{extra} more)" if extra > 0 else ""
        blocks.append("Changed files: " + ", ".join(file_names) + suffix)
    if not blocks:
        return ""
    return _bounded_block(PROGRESS_BEGIN, PROGRESS_END, blocks, max_chars)


def told_failed_tries(
    failed_tries: Sequence[FailedTry] = (),
    *,
    max_chars: int = _MOST_FAILED_TRIES,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """Recent failed attempts so the next agent avoids repeating them."""
    if not failed_tries:
        return ""
    apply_scrub = scrub or (lambda text: text)
    entries: list[str] = []
    for item in reversed(failed_tries):
        head_parts = [
            part
            for part in (
                _clean_block_text(apply_scrub(item.kind)),
                _clean_block_text(apply_scrub(item.summary)),
            )
            if part
        ]
        line = f"- {': '.join(head_parts) if head_parts else 'Failed attempt'}"
        if reason := _clean_block_text(apply_scrub(item.reason)):
            line += f": {reason}"
        files = [
            name for raw in item.files[:10] if (name := _clean_block_text(apply_scrub(raw)))
        ]
        if files:
            line += f" (files: {', '.join(files)})"
        entries.append(line)
    overhead = len(FAILED_TRIES_BEGIN) + len(FAILED_TRIES_END) + len(_TRUNCATED) + 4
    budget = max(0, max_chars - overhead)
    kept: list[str] = []
    used = 0
    truncated = False
    for line in entries:
        need = len(line) + (1 if kept else 0)
        if used + need <= budget:
            kept.append(line)
            used += need
        elif not kept and budget > 0:
            kept.append(line[:budget].rstrip())
            truncated = True
            break
        else:
            truncated = True
            break
    kept.reverse()
    if truncated:
        kept.insert(0, _TRUNCATED)
    return f"{FAILED_TRIES_BEGIN}\n" + "\n".join(kept) + f"\n{FAILED_TRIES_END}"


def catching_up(
    messages: list[ChatMessage],
    seen: str | None,
    *,
    agreed: Agreed | None = None,
    plan_steps: Sequence[PlanStep] = (),
    touched: Sequence[str] = (),
    failed_tries: Sequence[FailedTry] = (),
    clean: bool = False,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """What was said since this agent was last asked, for one that joins or comes back."""
    apply_scrub = scrub or (lambda text: text)
    agreed_text = told_agreed(agreed, max_chars=AGREED_MAX_CHARS)
    progress_text = told_progress(plan_steps, touched, scrub=scrub)
    if clean:
        parts = [part for part in (agreed_text, progress_text) if part]
        return ("\n\n".join(parts) + "\n\n") if parts else ""

    filtered_tries = _after_clean_tries(failed_tries, messages)
    clean_at = _latest_clean_index(messages)
    if clean_at is not None:
        messages = messages[clean_at:]
    start = next((n + 1 for n, m in enumerate(messages) if m.id == seen), 0)
    lines: list[str] = []
    size = 0
    for message in reversed(messages[start:]):
        words = "\n\n".join(
            part
            for part in (
                told_comments(message),
                told_pins(message),
                told_attachments(message, scrub=apply_scrub),
                told_files(message, is_earlier=True),
                message.content.strip(),
            )
            if part
        )
        done = [
            f"{tool.name} {tool.arguments_json[:200]}"
            for tool in message.tool_calls
            if tool.name in ("edit_file", "write_file", "run_command") and tool.status == "completed"
        ]
        if done:
            words = "\n".join([words, *(f"[did: {d}]" for d in done)]).strip()
        if not words:
            continue
        words = _TAG_OPEN_RE.sub("&lt;", apply_scrub(words))
        who = "Assistant" if message.role == "assistant" else "Person"
        if message.worker and message.role == "assistant":
            who += f" ({message.worker.agent_id})"
        line = f"{who}: {words}"
        size += len(line)
        if size > _MOST_CATCHING_UP:
            lines.append("[Earlier parts are left out.]")
            break
        lines.append(line)

    failed_text = told_failed_tries(filtered_tries, scrub=scrub)
    head_parts = [part for part in (agreed_text, progress_text, failed_text) if part]
    prefix = ("\n\n".join(head_parts) + "\n\n") if head_parts else ""
    if not lines:
        return prefix
    return (
        prefix
        + "Another assistant worked in this folder before you. This is what was said, and what it "
        "did. Files may have changed since.\n\n<earlier>\n"
        + "\n\n".join(reversed(lines))
        + "\n</earlier>\n\nThe person now says:\n\n"
    )


async def _ensure_nets(runner: AgentRunner, session: SessionSummary) -> None:
    if runner.nets.knows(session.id):
        return
    record = runner.keeper.record_of(session.id) if runner.keeper is not None else None
    candidates = (session.workspace_path, session.copy_of, record.project if record else None)
    folders = tuple(
        dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
    )
    if folders:
        await runner.nets.begin(session.id, *folders)


async def _handover_context(
    runner: AgentRunner,
    session: SessionSummary,
    *,
    include_failed: bool,
    messages: Sequence[ChatMessage] = (),
) -> tuple[
    tuple[PlanStep, ...],
    tuple[str, ...],
    tuple[FailedTry, ...],
    Callable[[str], str],
] | None:
    def net_scrub(text: str) -> str:
        return runner.nets.out_of(session.id, text)

    record = runner.keeper.record_of(session.id) if runner.keeper is not None else None
    plan_steps = tuple(session.plan_steps)
    touched = tuple(record.touched) if record is not None else ()
    failed_tries = (
        _after_clean_tries(record.failed_tries, messages)
        if include_failed and record is not None
        else ()
    )
    if not (plan_steps or touched or failed_tries):
        return (), (), (), net_scrub
    fresh_values = await runner._refresh_comment_nets(session)
    if await runner.db.get_session(session.id) is None:
        runner.nets.forget(session.id)
        return None
    if fresh_values is None:
        return (), (), (), net_scrub

    def scrub(text: str) -> str:
        return runner.nets.out_of(session.id, fresh_values.out_of(text))

    return plan_steps, touched, failed_tries, scrub


async def _session_gone(runner: AgentRunner, session_id: str) -> bool:
    if await runner.db.get_session(session_id) is None:
        runner.nets.forget(session_id)
        return True
    return False


async def _taint_attachments(
    runner: AgentRunner, session_id: str, messages: Sequence[ChatMessage]
) -> None:
    if runner.keeper is None:
        return
    for msg in messages:
        for attachment in msg.attachments:
            await runner.keeper.taint(session_id, attachment_source(attachment))


async def run_agent(runner: AgentRunner, session: SessionSummary, run_id: str) -> str | None:
    """Raises what goes wrong. The caller writes it down, as it does for a local model."""
    session_id, agent_id = session.id, session.agent_id
    endpoint = resolve_endpoint(runner, agent_id)
    if endpoint is not None:
        await _ensure_nets(runner, session)
        history = await runner.db.list_messages(session_id)
        await _taint_attachments(runner, session_id, history[-1:])
        await run_remote_api(runner, session, run_id, endpoint)
        return
    turn = AgentTurn(runner, session, run_id)
    # Finish scanning `.env` values before any run status or transcript text is stored.
    await _ensure_nets(runner, session)
    await turn.status("thinking", f"Starting {AGENT_NAMES.get(agent_id, agent_id)}")
    history = await runner.db.list_messages(session_id)
    new, before = history[-1:], history[:-1]
    imported_from, imported_summary, imported_source_path = await runner.db.get_imported_context(
        session_id
    )
    has_imported = bool(imported_summary or imported_source_path)
    ref, seen = await runner.db.get_agent_ref(session_id, agent_id)
    # Never pass an imported Claude session ID to `claude --resume` inside a separate copy.
    if (
        session.copy_of
        and imported_from
        and imported_from.startswith("claude:")
        and _is_claude_agent(runner, agent_id)
        and ref is not None
        and (ref == imported_from.removeprefix("claude:") or seen is None)
    ):
        ref, seen = None, None
    is_clean_start = any(_is_clean_handover(m) for m in new)
    clean_index = _latest_clean_index(before)
    seen_index = (
        next((i for i, m in enumerate(before) if m.id == seen), None)
        if seen is not None
        else None
    )
    if is_clean_start:
        ref, seen = None, None
        await runner.db.clear_agent_ref(session_id)
    elif clean_index is not None and (seen_index is None or seen_index < clean_index):
        ref, seen = None, None
        await runner.db.clear_agent_ref(session_id, agent_id)
    early = getattr(runner, "early", None)
    first = not before and not ref and not seen
    turn.use_prepared = bool(early and early.pending(session_id) and new and not has_imported
                             and (first or turn.live) and not session.worker and not session.copy_of and not session.helper_of)
    watch = bool(new and turn.apps_note())
    looking = FirstLook(runner, session, new[-1:]) if watch and (turn.use_prepared or turn.live) else None
    try:
        if turn.use_prepared:
            await runner.early.wait(session_id)
        driver: Driver = await runner.agents.driver(agent_id, turn, ref)
    except BaseException:
        if looking:
            await looking.close()
        raise
    turn.use_prepared = False
    injected_imported = False

    async def prompt(new: list[ChatMessage], before: list[ChatMessage]) -> Ending | None:
        nonlocal driver, injected_imported, looking
        agreed = await runner._prepare_agreed(turn.session)
        # Abort before sending anything when the session was deleted and nets were forgotten.
        if agreed is None and await _session_gone(runner, session_id):
            return None
        agreed_text = told_agreed(agreed, max_chars=AGREED_MAX_CHARS)
        is_clean_turn = any(_is_clean_handover(m) for m in new)
        is_handover_turn = any(_is_handover(m) for m in new)
        has_missed = bool(before) and (seen is None or before[-1].id != seen)
        include_context = is_clean_turn or is_handover_turn or has_missed
        if include_context:
            context = await _handover_context(
                runner,
                turn.session,
                include_failed=not is_clean_turn,
                messages=before,
            )
            if context is None:
                return None
            plan_steps, touched, failed_tries, scrub = context
        else:
            plan_steps, touched, failed_tries = (), (), ()
            scrub = lambda text: runner.nets.out_of(session_id, text)
        await _taint_attachments(runner, session_id, new)
        looks = await looking.result() if looking else {}
        note = turn.apps_note() if new else ""
        look = looks.pop(new[-1].id, "") if note else ""
        body = "\n\n".join(
            part
            for m in new
            for part in (
                told_by_hand(m),
                told_comments(m),
                told_pins(m),
                told_attachments(m, scrub=scrub),
                told_files(m),
                m.content,
                looks.get(m.id) if note else "",
            )
            if part
        )
        if is_handover_turn:
            body = scrub(body)
        if note:
            body = f"{body}\n\n({scrub(note)})"
            if look:
                if not turn.live:
                    body += f"\n\n{PROMPT}"
                body += f"\n\n{look}"
        if looking:
            await looking.close()
            looking = None

        if len(new) == 1 and new[0].role == "user" and new[0].asked is None and not turn.live:
            context_note = await runner.helping.collaborate(turn, new[0].content)
            if context_note:
                body += "\n\n" + turn.scrub_text(context_note)

        def _full(earlier: str) -> str:
            return "\n\n".join(part for part in (agreed_text, earlier + body) if part)

        images = [url for m in new for url in (*m.image_data_urls, *pin_images(m))]
        try:
            earlier = catching_up(
                [] if is_clean_turn else before,
                None if is_clean_turn else seen,
                plan_steps=plan_steps,
                touched=touched,
                failed_tries=failed_tries,
                clean=is_clean_turn,
                scrub=scrub,
            )
            if (
                not injected_imported
                and not is_clean_turn
                and ref is None
                and not seen
                and not _has_assistant_reply(before)
                and has_imported
            ):
                injected_imported = True
                earlier += told_imported(
                    imported_summary,
                    imported_source_path,
                    scrub=lambda text: without_secrets(scrub(text)),
                    scrub_link=scrub,
                )
            return await driver.prompt(_full(earlier), images)
        except SessionGone:
            await driver.close()
            if await _session_gone(runner, session_id):
                return None
            if is_clean_turn:
                if not include_context:
                    context = await _handover_context(
                        runner, turn.session, include_failed=False
                    )
                    if context is None:
                        return None
                    plan_steps, touched, failed_tries, scrub = context
                if await _session_gone(runner, session_id):
                    return None
                driver = await runner.agents.driver(agent_id, turn, None)
                await driver.open()
                if await _session_gone(runner, session_id):
                    return None
                return await driver.prompt(
                    _full(
                        catching_up(
                            [],
                            None,
                            plan_steps=plan_steps,
                            touched=touched,
                            clean=True,
                            scrub=scrub,
                        )
                    ),
                    images,
                )
            ids = {m.id for m in new}
            before = [m for m in await runner.db.list_messages(session_id) if m.id not in ids]
            if not include_context:
                context = await _handover_context(
                    runner, turn.session, include_failed=True, messages=before
                )
                if context is None:
                    return None
                plan_steps, touched, failed_tries, scrub = context
            else:
                failed_tries = _after_clean_tries(failed_tries, before)
            if await _session_gone(runner, session_id):
                return None
            driver = await runner.agents.driver(agent_id, turn, None)
            await driver.open()
            if await _session_gone(runner, session_id):
                return None
            fallback_earlier = catching_up(
                before,
                None,
                plan_steps=plan_steps,
                touched=touched,
                failed_tries=failed_tries,
                clean=False,
                scrub=scrub,
            )
            if (
                not fallback_earlier
                or not before
                or (ref is None and not seen and not _has_assistant_reply(before))
            ) and has_imported:
                injected_imported = True
                fallback_earlier += told_imported(
                    imported_summary,
                    imported_source_path,
                    scrub=lambda text: without_secrets(scrub(text)),
                    scrub_link=scrub,
                )
            return await driver.prompt(_full(fallback_earlier), images)

    async def next_prompt() -> Ending | None:
        # An interrupt during driver startup can close this step before it starts.
        return await turn.until_plan(prompt(new, before))

    async def remember() -> None:
        nonlocal seen
        if driver.ref:
            messages = await runner.db.list_messages(session_id)
            # The driver was interrupted before this answer. Catch it up on the next request.
            if turn.answered_plan:
                messages = messages[:-1]
            seen = messages[-1].id if messages else None
            await runner.db.set_agent_ref(session_id, agent_id, driver.ref, seen)

    try:
        if watch and not looking:
            looking = FirstLook(runner, session, new[-1:])
        await driver.open()
        while True:
            fresh = await runner.db.get_session(session_id)
            if fresh is None:
                return
            turn.begins(fresh)
            turn.timeline = runner._rt(session_id).timeline
            if turn.timeline:
                turn.timeline.mark("ready")
            if not looking and new and turn.apps_note():
                looking = FirstLook(runner, fresh, new)
            interrupted, ending = await runner._run_cancellable_step(
                session_id, run_id, next_prompt()
            )
            if not interrupted and ending is None:
                return
            if runner.has_guard_trip(session_id, run_id):
                raise asyncio.CancelledError()
            if interrupted:
                if runner.asked is not None:
                    await runner.asked.stop(session_id)
                await turn.settle("stopped", "Interrupted by user steering.")
            else:
                if (disk_guard := runner.check_guard_disk(session_id, run_id)) is not None:
                    await runner.trip_guard(session_id, run_id, disk_guard, cancel_run=False)
                    raise asyncio.CancelledError()
                await turn.settle(ending.outcome, "Interrupted.")
                if ending.outcome == "error":
                    # Perhaps the person has signed out meanwhile.
                    runner.agents.recheck(agent_id)
            await remember()
            before = []
            if not interrupted and await runner.finish_run(
                session_id, run_id, ending.outcome, ending.detail
            ):
                return driver.ref if ending.outcome == "completed" and turn.live else None
            if looking:
                await looking.close()
                looking = None
            new = await runner._drain_steers(session_id)
            if not new:  # The message was taken back in the meantime.
                await runner.finish_run(session_id, run_id, "stopped", None)
                return
    except asyncio.CancelledError:
        why = (
            runner.guard_line(session_id, tripped)
            if (tripped := runner.guard_trip_of(session_id, run_id)) is not None
            else "Cancelled by user."
        )
        await turn.settle("stopped", why)
        await asyncio.shield(remember())
        raise
    except Exception:
        await turn.settle("error", "Interrupted.")
        runner.agents.recheck(agent_id)
        raise
    finally:
        if looking:
            await looking.close()
        await runner.let_close(driver.close())
