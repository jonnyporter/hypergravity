"""One piece of work of another agent, from a message to the end."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ..conversation import AGREED_MAX_CHARS, told_agreed, told_by_hand, told_comments
from ..models import ChatMessage, SessionSummary
from .catalog import AGENT_NAMES, Driver
from .process import SessionGone
from .remote_api import resolve_endpoint, run_remote_api
from .turn import AgentTurn, Ending

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from ..work import Agreed

# What was said with others before is told in at most this many characters, the newest first.
_MOST_CATCHING_UP = 40_000


def catching_up(
    messages: list[ChatMessage], seen: str | None, *, agreed: Agreed | None = None
) -> str:
    """What was said since this agent was last asked, for one that joins or comes back."""
    start = next((n + 1 for n, m in enumerate(messages) if m.id == seen), 0)
    lines: list[str] = []
    size = 0
    for message in reversed(messages[start:]):
        words = "\n\n".join(
            part for part in (told_comments(message), message.content.strip()) if part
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
        line = f"{'Assistant' if message.role == 'assistant' else 'Person'}: {words}"
        size += len(line)
        if size > _MOST_CATCHING_UP:
            lines.append("[Earlier parts are left out.]")
            break
        lines.append(line)
    agreed_text = told_agreed(agreed, max_chars=AGREED_MAX_CHARS)
    if not lines:
        return f"{agreed_text}\n\n" if agreed_text else ""
    prefix = f"{agreed_text}\n\n" if agreed_text else ""
    return (
        prefix
        + "Another assistant worked in this folder before you. This is what was said, and what it "
        "did. Files may have changed since.\n\n<earlier>\n"
        + "\n\n".join(reversed(lines))
        + "\n</earlier>\n\nThe person now says:\n\n"
    )


async def run_agent(runner: AgentRunner, session: SessionSummary, run_id: str) -> None:
    """Raises what goes wrong. The caller writes it down, as it does for a local model."""
    session_id, agent_id = session.id, session.agent_id
    endpoint = resolve_endpoint(runner, agent_id)
    if endpoint is not None:
        await run_remote_api(runner, session, run_id, endpoint)
        return
    turn = AgentTurn(runner, session, run_id)
    await turn.status("thinking", f"Starting {AGENT_NAMES.get(agent_id, agent_id)}")
    ref, seen = await runner.db.get_agent_ref(session_id, agent_id)
    driver: Driver = await runner.agents.driver(agent_id, turn, ref)

    async def prompt(new: list[ChatMessage], before: list[ChatMessage]) -> Ending:
        nonlocal driver
        agreed_text = told_agreed(
            await runner._prepare_agreed(turn.session), max_chars=AGREED_MAX_CHARS
        )
        body = "\n\n".join(
            part
            for m in new
            for part in (told_by_hand(m), told_comments(m), m.content)
            if part
        )

        def _full(earlier: str) -> str:
            return "\n\n".join(part for part in (agreed_text, earlier + body) if part)

        images = [url for m in new for url in m.image_data_urls]
        try:
            return await driver.prompt(_full(catching_up(before, seen)), images)
        except SessionGone:
            # It has forgotten the conversation, so it hears about all of it.
            await driver.close()
            driver = await runner.agents.driver(agent_id, turn, None)
            await driver.open()
            ids = {m.id for m in new}
            before = [m for m in await runner.db.list_messages(session_id) if m.id not in ids]
            return await driver.prompt(_full(catching_up(before, None)), images)

    async def remember() -> None:
        nonlocal seen
        if driver.ref:
            messages = await runner.db.list_messages(session_id)
            seen = messages[-1].id if messages else None
            await runner.db.set_agent_ref(session_id, agent_id, driver.ref, seen)

    try:
        await driver.open()
        history = await runner.db.list_messages(session_id)
        new, before = history[-1:], history[:-1]
        while True:
            fresh = await runner.db.get_session(session_id)
            if fresh is None:
                return
            turn.begins(fresh)
            interrupted, ending = await runner._run_cancellable_step(
                session_id, run_id, prompt(new, before)
            )
            if interrupted:
                if runner.asked is not None:
                    await runner.asked.stop(session_id)
                await turn.settle("stopped", "Interrupted by user steering.")
            else:
                await turn.settle(ending.outcome, "Interrupted.")
                if ending.outcome == "error":
                    # Perhaps the person has signed out meanwhile.
                    runner.agents.recheck(agent_id)
            await remember()
            before = []
            if not interrupted and await runner.finish_run(
                session_id, run_id, ending.outcome, ending.detail
            ):
                return
            new = await runner._drain_steers(session_id)
            if not new:  # The message was taken back in the meantime.
                await runner.finish_run(session_id, run_id, "stopped", None)
                return
    except asyncio.CancelledError:
        await turn.settle("stopped")
        await asyncio.shield(remember())
        raise
    except Exception:
        await turn.settle("error", "Interrupted.")
        runner.agents.recheck(agent_id)
        raise
    finally:
        await runner.let_close(driver.close())
