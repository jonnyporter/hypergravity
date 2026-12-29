"""One agent asks another one for help, when the person has named that one in the conversation.

"Let Codex write the tests" is all a person says. The agent that reads it has two tools: `ask_agent` hands over a
task and waits for the answer, `wait_for_agent` waits on for one that takes long. The other agent works in a session
of its own, which can be opened like any other, and in the same folder. So there is nothing to bring together
afterwards: one at a time changes files there, others may read meanwhile.

Nobody's plan is used unasked: without an agent's name in the person's own words nothing begins.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .. import git_work, words
from ..db import utc_now
from ..models import Asked, SessionSummary, title_for
from .adapters import ADAPTERS
from .bridge import ASK_AGENT, WAIT_FOR_AGENT
from .catalog import AGENT_NAMES, LOCAL_AGENT

if TYPE_CHECKING:
    from ..agent import AgentRunner
    from .checks import AgentInfo, AgentModel
    from .turn import AgentTurn

logger = logging.getLogger(__name__)

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# A call that takes longer is taken for stuck by some agents. The answer then says how to wait on.
PATIENCE = 600.0
_EVERY = 0.25
_MOST_AT_ONCE = 3
_LONGEST_TASK, _LONGEST_ANSWER = 32_000, 24_000
_MOST_FILES = 60
# Answers that nobody has fetched yet.
_MOST_KEPT = 20

# These are for agents, so they stay in English. A person sees them when they open the step.
_BRIEF = (
    "Another agent asks you for help with a part of its work in this folder. What it has changed so far is there, "
    "maybe not committed yet. Do only this:"
)
_ONLY_READ = "Only read. Don't change any files."
_ENDING = (
    "Don't commit, push or start other agents. End with a short answer: what you did, what you checked, what is still open."
)
_NOBODY_NAMED = "The person hasn't asked for that agent here. Go on without it, or ask them first."
_NOT_RUNNING = "No agent with this id is working for you."
_TOO_LONG = "The task is too long. Put the details into a file and name it."
_TOO_MANY = f"{_MOST_AT_ONCE} agents are already working here. Wait for one of them first."
_STOPPED = "Stopped."

# The same in every session, so that no agent has to begin anew when the person names another one halfway through.
_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": ASK_AGENT,
        "description": (
            "Let another AI agent on this Mac (such as Codex, Claude Code, Antigravity with Gemini, or a local model) do a "
            "part of the work, and get its answer. Use it whenever the person asks for one by name, such as \"let Codex "
            "write the tests\" or \"ask Gemini to review this\", instead of starting its program yourself. It uses that "
            "agent's own plan, so never use it on an idea of your own. It works in this same folder and sees your uncommitted "
            "changes, but not this conversation: say everything it needs in the task. Leave the files alone until it has "
            "finished, then look at what it changed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "string", "description": "The agent or model as the person named it, such as codex, claude, gemini or local."},
                "task": {"type": "string", "description": "The whole task in plain words, with the files it is about."},
                "model": {"type": "string", "description": "Only if the person named one of its models."},
                "effort": {"type": "string", "enum": list(EFFORTS), "description": "Only if the person said how hard it should think."},
                "changes_files": {
                    "type": "boolean",
                    "description": "false when it should only read, such as for a review or an answer. Up to 3 of those can run at once.",
                    "default": True,
                },
            },
            "required": ["agent", "task"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": WAIT_FOR_AGENT,
        "description": "Wait on for an agent that ask_agent said is still working.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The id that ask_agent gave."}},
            "required": ["id"],
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
]

# What people say for an agent beside its own name.
_ALSO_CALLED = {
    "claude": ("claude", "anthropic"),
    "codex": ("codex", "chatgpt", "gpt", "openai"),
    "antigravity": ("antigravity", "gemini"),
}
# Parts of the names of models that are ordinary words, or stand for the agent itself.
_ORDINARY = frozenset(
    "agent auto claude codex coder code default extra fast flash gemini high instruct large latest lite long medium "
    "mini model nano older plus preview small thinking turbo xhigh".split()
)
_ANYBODY = re.compile(r"\b(?:another|other|second|different) (?:ai )?agents?\b|\bsub-?agents?\b|\bdelegate\b", re.IGNORECASE)
_LOCAL = re.compile(r"\blocal (?:ai |llm |language )?(?:model|agent)s?\b|\bmodel on (?:this|my|the) mac\b", re.IGNORECASE)


def _is_said(word: str, text: str) -> bool:
    """As a word of its own. A file such as `CLAUDE.md` or a folder such as `~/.codex` names nobody."""
    return re.search(rf"(?<![\w./-]){re.escape(word)}(?![\w/]|\.\w|-\w+\.\w)", text) is not None


def _model_words(model: AgentModel) -> set[str]:
    return {word for word in re.split(r"[^a-z]+", f"{model.id} {model.name}".lower()) if len(word) > 3 and word not in _ORDINARY}


def named_in(said: Iterable[str], infos: Iterable[AgentInfo], own: SessionSummary) -> dict[str, str]:
    """The agents that somebody has named, by id, with the names that people know. The one at work only counts
    when another of its models was named."""
    text = "\n".join(said).lower()
    found: dict[str, str] = {}
    is_anybody = _ANYBODY.search(text) is not None
    for info in infos:
        current = next((m for m in info.models if m.id == (info.default_model if own.model_id == "default" else own.model_id)), None)
        known = _model_words(current) if info.id == own.agent_id and current is not None else set()
        others = {word for model in info.models for word in _model_words(model)} - known
        names = set() if info.id == own.agent_id else {info.id.lower(), info.name.lower(), *_ALSO_CALLED.get(info.id, ())}
        if (is_anybody and info.id != own.agent_id) or any(_is_said(word, text) for word in names | others):
            found[info.id] = info.name
    if own.agent_id != LOCAL_AGENT and _LOCAL.search(text):
        found[LOCAL_AGENT] = "a model on this Mac"
    return found


def _adapter_id_for(called: str) -> str | None:
    """Resolves a built-in adapter id from an id, display name, program name, or alias."""
    text = called.strip().lower()
    if not text or text == LOCAL_AGENT:
        return None
    if text in ADAPTERS:
        return text
    for spec in ADAPTERS.values():
        if text in (spec.name.lower(), spec.program.lower()):
            return spec.id
    for agent_id, aliases in _ALSO_CALLED.items():
        if text in aliases and agent_id in ADAPTERS:
            return agent_id
    for spec in ADAPTERS.values():
        names = (spec.id.lower(), spec.name.lower(), spec.program.lower(), *_ALSO_CALLED.get(spec.id, ()))
        if any(_is_said(word, text) for word in names):
            return spec.id
    return None


def _find(called: str, infos: list[AgentInfo], own: SessionSummary) -> str | None:
    """The id of the agent that is called like this."""
    called = called.strip().lower()
    if called == LOCAL_AGENT:
        return LOCAL_AGENT
    if (same := next((info.id for info in infos if called in (info.id.lower(), info.name.lower())), None)) is not None:
        return same
    return next(iter(named_in([called], infos, own)), None)


@dataclass
class Help:
    id: str
    asked_by: str
    who: str
    folder: str
    reads_only: bool
    task: str = ""
    provider: str = ""
    agent_id: str = ""
    model: str = ""
    step: str = field(default_factory=lambda: f"help_{uuid.uuid4().hex}")
    # What it has to say, once it has ended: the text, and whether it went well.
    answer: asyncio.Task[tuple[str, bool]] | None = None

    def step_arguments(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "agent": self.who,
            "session": self.id,
            **({"provider": self.provider} if self.provider else {}),
            **({"agent_id": self.agent_id} if self.agent_id else {}),
            **({"model": self.model} if self.model else {}),
        }


class Helping:
    def __init__(self, runner: AgentRunner) -> None:
        self._runner = runner
        self._helps: dict[str, Help] = {}
        self._begin = asyncio.Lock()
        # Set by the server.
        self.default_model_of: Callable[[str], Awaitable[str]] | None = None

    def definitions(self, session: SessionSummary) -> list[dict[str, Any]]:
        """Not for one that helps itself, nor for rules, whose limits only count for their own session."""
        keeper = self._runner.keeper
        if session.helper_of is not None or (keeper is not None and keeper.is_rule_session(session.id)):
            return []
        return _DEFINITIONS

    async def call(self, turn: AgentTurn, tool: str, asked: dict[str, Any]) -> tuple[str, bool]:
        session = await turn.session_now()
        if tool == WAIT_FOR_AGENT:
            help = self._helps.get(str(asked["id"]).strip())
            if help is None or help.asked_by != session.id:
                return _NOT_RUNNING, True
            step_id = help.step
            if (
                callable(getattr(turn, "has_step", None))
                and callable(getattr(turn, "step", None))
                and not turn.has_step(step_id)
            ):
                step_id = f"help_{uuid.uuid4().hex}"
                help.step = step_id
                await turn.step(step_id, "helper", help.step_arguments())
            return await self._wait(turn, help, step_id=step_id)
        try:
            help = await self._start(session, asked)
        except _No as no:
            return str(no), True
        await turn.step(help.step, "helper", help.step_arguments())
        return await self._wait(turn, help, step_id=help.step)

    async def stop_for(self, session_id: str) -> None:
        """Whoever stops an agent also means those that it has asked."""
        for help in [help for help in self._helps.values() if help.asked_by == session_id]:
            if help.answer is not None and not help.answer.done():
                await self._runner.stop(help.id)
                with suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(help.answer), 10)
            self._helps.pop(help.id, None)

    async def close(self) -> None:
        helps = list(self._helps.values())
        self._helps.clear()
        tasks: list[asyncio.Task[Any]] = []
        for help in helps:
            if (help.answer is not None and not help.answer.done()) or self._runner.is_running(help.id):
                with suppress(Exception):
                    await self._runner.stop(help.id)
            if help.answer is not None:
                help.answer.cancel()
                tasks.append(help.answer)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def recover(self) -> None:
        """After a start: whoever was helping has ended with the helper."""
        await self._runner.db.archive_helpers(utc_now())

    async def _start(self, session: SessionSummary, asked: dict[str, Any]) -> Help:
        runner, task = self._runner, str(asked["task"]).strip()
        if len(task) > _LONGEST_TASK:
            raise _No(_TOO_LONG)
        called = str(asked["agent"])
        if (resolved := _adapter_id_for(called)) is not None:
            await runner.agents.knows(resolved)
        elif (known := called.strip().lower()) and known != LOCAL_AGENT:
            await runner.agents.knows(known)
        infos = [info for info in runner.agents.infos() if info.state != "missing"]
        agent = _find(called, infos, session)
        if agent is None or agent not in named_in(await runner.db.said_by_person(session.id), infos, session):
            raise _No(_NOBODY_NAMED)
        who, model, effort = await self._worker(agent, called, asked)
        reads_only = session.agent_mode in ("ask", "plan") or asked.get("changes_files") is False
        async with self._begin:
            here = [
                other for other in self._helps.values()
                if other.folder == session.workspace_path and other.answer is not None and not other.answer.done()
            ]
            if len(here) >= _MOST_AT_ONCE:
                raise _No(_TOO_MANY)
            if not reads_only and (busy := next((other for other in here if not other.reads_only), None)):
                raise _No(
                    f"{busy.who} is still changing files here. Wait with {WAIT_FOR_AGENT} and id {busy.id}, "
                    "or ask for reading only."
                )
            helper = await runner.db.create_session(
                title=title_for(runner.nets.out_of(session.id, task)),
                workspace_path=session.workspace_path,
                agent_id=agent,
                model_id=model,
                reasoning_effort=effort,  # type: ignore[arg-type]
                agent_mode="ask" if reads_only else session.agent_mode,
                sandbox_policy=session.sandbox_policy,
                helper_of=session.id,
            )
            runner.without_apps(helper.id)
            matched_info = next((info for info in infos if info.id == agent), None)
            provider = "local" if agent == LOCAL_AGENT else (matched_info.parent_id or agent if matched_info else agent)
            help = Help(
                id=helper.id,
                asked_by=session.id,
                who=who,
                folder=session.workspace_path,
                reads_only=reads_only,
                task=task,
                provider=provider,
                agent_id=agent,
                model=model,
            )
            help.answer = asyncio.create_task(self._see_through(help, _message(task, reads_only), session))
            self._helps[help.id] = help
            for old in [id for id, one in self._helps.items() if one.answer is not None and one.answer.done()][:-_MOST_KEPT]:
                self._helps.pop(old, None)
        return help

    async def _worker(self, agent: str, called: str, asked: dict[str, Any]) -> tuple[str, str, str]:
        effort = asked.get("effort") if asked.get("effort") in EFFORTS else None
        if agent == LOCAL_AGENT:
            model = ""
            if self.default_model_of is not None:
                with suppress(Exception):
                    model = await self.default_model_of(LOCAL_AGENT)
            if not model:
                raise _No(words.AGENT_NOT_AVAILABLE)
            return "A model on this Mac", model, effort or "medium"
        info = next((info for info in self._runner.agents.infos() if info.id == agent), None)
        if info is not None and info.state == "checking":
            info = next((info for info in await self._runner.agents.settled() if info.id == agent), None)
        if info is None:
            raise _No(words.AGENT_NOT_AVAILABLE)
        if info.state != "ready":
            raise _No(info.detail or words.AGENT_NOT_AVAILABLE)
        if any(usage.used >= 1 and not usage.is_for_one_model for usage in info.usage):
            raise _No(f"The plan of {info.name} is used up for now. Tell the person, and go on without it.")
        wanted = str(asked.get("model") or "").strip().lower()
        same = [m for m in info.models if wanted and wanted in (m.id.lower(), m.name.lower())]
        near = same or [m for m in info.models if set(re.split(r"[^a-z]+", wanted or called.lower())) & _model_words(m)]
        if wanted and not near:
            raise _No(f"{info.name} has no such model. It has {', '.join(m.id for m in info.models)}.")
        model = near[0].id if near else info.default_model
        known = next((m for m in info.models if m.id == model), None)
        if known is not None and known.efforts and (effort or "medium") not in known.efforts:
            effort = known.default_effort or known.efforts[0]
        return info.name, model, effort or "medium"

    async def _wait(self, turn: AgentTurn, help: Help, *, step_id: str | None = None) -> tuple[str, bool]:
        assert help.answer is not None
        done, _ = await asyncio.wait({help.answer}, timeout=PATIENCE)
        if not done:
            return f"{help.who} is still working. Wait on with {WAIT_FOR_AGENT} and id {help.id}.", False
        text, is_good = (_STOPPED, False) if help.answer.cancelled() else help.answer.result()
        self._helps.pop(help.id, None)
        await turn.end_step(step_id or help.step, output=text, worked=is_good)
        return text, not is_good

    async def _see_through(self, help: Help, message: str, asker: SessionSummary) -> tuple[str, bool]:
        """From its first message until it is out of the list again, whether or not somebody waits for it."""
        runner = self._runner
        try:
            await self._pass_on_sources(help.asked_by, help.id)
            by = AGENT_NAMES.get(asker.agent_id, asker.agent_id)
            await runner.handle_user_message(help.id, message, asked=Asked(do="help", by=by))
            await runner.wait_run_finished(help.id)
            return await self._answer(help)
        except Exception as problem:
            logger.warning("An agent that was asked for help broke off: %s", type(problem).__name__)
            return f"{help.who} ended early.", False
        finally:
            # In the list it would only be in the way. The step that asked for it still opens it.
            with suppress(Exception):
                await asyncio.shield(runner.db.update_session(help.id, archived_at=utc_now()))

    async def _answer(self, help: Help) -> tuple[str, bool]:
        runner = self._runner
        session, messages = await asyncio.gather(runner.db.get_session(help.id), runner.db.list_messages(help.id))
        if session is None:
            return _STOPPED, False
        # What it has read may have told it what to say. Whoever goes on with its answer has read that, too.
        await self._pass_on_sources(help.id, help.asked_by)
        said = next((m.content.strip() for m in reversed(messages) if m.role == "assistant" and m.content.strip()), "")
        if len(said) > _LONGEST_ANSWER:
            said = said[:_LONGEST_ANSWER].rstrip() + "\n…"
        changed: list[str] | None = None
        first = next((m.id for m in messages if m.role == "user"), None)
        if first is not None and not help.reads_only:
            with suppress(git_work.GitProblem, OSError, TimeoutError):
                changed = [file.path for file in (await git_work.look_back(help.folder, help.id, first)).files]
        if changed and runner.keeper is not None:
            runner.keeper.helped(help.asked_by, [os.path.join(help.folder, path) for path in changed])
        run = session.last_run
        is_good = run is not None and run.outcome == "completed"
        parts = [f"{help.who} has finished." if is_good else f"{help.who} ended early. {(run and run.detail) or ''}".strip()]
        if changed:
            more = len(changed) - _MOST_FILES
            parts.append("\n".join(["Changed files:", *changed[:_MOST_FILES], *([f"… and {more} more"] if more > 0 else [])]))
        elif changed is not None:
            parts.append("It changed no files.")
        if said:
            parts.append(said)
        return "\n\n".join(parts), is_good

    async def _pass_on_sources(self, giver: str, taker: str) -> None:
        if (keeper := self._runner.keeper) is None:
            return
        for source in keeper.tainted_by(giver):
            await keeper.taint(taker, source)


class _No(Exception):
    """Why it doesn't begin, for the agent that asked."""


def _message(task: str, reads_only: bool) -> str:
    return "\n\n".join([
        _BRIEF, task, *([_ONLY_READ] if reads_only else []), _ENDING,
    ])
