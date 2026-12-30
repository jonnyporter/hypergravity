"""Holds finished work against the person's own words, and says what is missing.

A second model that did not do the work reads the request and what was made. The rules of what
counts are in `asked/judge.py`. This file gathers, decides when and with whom, asks, and keeps the
answer. It never blocks anything else. See docs/plan/asked.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import words
from .agents.catalog import LOCAL_AGENT
from .agents.process import AgentProblem
from .asked.judge import Changed, Check, Material, in_order, judge, open_points, parse, verdict
from .asked.pack import SYSTEM, bounded, files_mark, prompt, said_in, words_mark
from .asked.types import AskedCheck
from .docs.extract import document_format, extract_document
from .engine import EngineProblem
from .files.hiding import looks_secret
from .git_run import GitProblem, ask
from .lmstudio import LMStudioError
from .localmodels.process import EngineError
from .models import SessionSummary
from .tools import get_workspace_git_changes, resolve_workspace_path
from .work import ChangeReview, WorkRecord
from .work_review import ReviewConflict, ReviewMissing, ReviewProblem, _ephemeral_tree, parse_review_response
from .work_texts import _cheap_model

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper
    from .work_review import WorkReviewer

logger = logging.getLogger(__name__)

SETTINGS = ("off", "free", "always")
_TIMEOUT = 240.0
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_WRITING_TOOLS = ("edit_file", "write_file", "write_document")
_MOST_BYTES = 400_000
# Without files, a shorter answer than this is a chat and not a piece of work.
_A_PIECE_OF_WORK = 600
# How long it waits for the checks of a finished piece of work before it looks without them.
_WAIT_FOR_CHECKS = 600.0


def lowest_effort(efforts: list[str]) -> str | None:
    known = [effort for effort in _EFFORTS if effort in efforts]
    return known[0] if known else (efforts[0] if efforts else None)


def is_tiny(material: Material) -> bool:
    """Nothing that is worth a second look by itself: a question, a short answer."""
    if material.changes:
        return False
    last = material.said[-1].text.strip() if material.said else ""
    return len(material.reply) < _A_PIECE_OF_WORK or last.endswith("?")


def _read_made(root: str, path: str) -> Changed | None:
    """A made file that Git does not show as a difference: a letter, a table, a plan."""
    try:
        full = resolve_workspace_path(root, path)
        if not full.is_file():
            return None
        if document_format(full) not in (None, "csv", "tsv"):
            return Changed(path=path, status="M", text=extract_document(full, page_end=50, row_end=400).text)
        if full.stat().st_size > _MOST_BYTES:
            return Changed(path=path, status="M", binary=True)
        data = full.read_bytes()
        if b"\x00" in data:
            return Changed(path=path, status="M", binary=True)
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Changed(path=path, status="M", binary=True)
    except Exception as exc:
        logger.info("Could not read a made file: %s", type(exc).__name__)
        return None
    return Changed(path=path, status="M", text=text, lines=text.count("\n") + 1)


def _lines_of(root: str, path: str) -> int | None:
    try:
        full = resolve_workspace_path(root, path)
        if full.stat().st_size > _MOST_BYTES:
            return None
        return full.read_bytes().count(b"\n") + 1
    except Exception:
        return None


def _wrote(messages: list[Any], root: str) -> list[str]:
    """The files that tools of the session wrote, as seen from its folder."""
    found: dict[str, None] = {}
    base = Path(os.path.realpath(root))
    for message in messages:
        for call in message.tool_calls:
            if call.name not in _WRITING_TOOLS or call.status != "completed":
                continue
            try:
                path = json.loads(call.arguments_json).get("path")
                full = Path(os.path.realpath(base / os.path.expanduser(path)))
                found[full.relative_to(base).as_posix()] = None
            except (ValueError, TypeError, AttributeError, OSError):
                continue
    return list(found)


class WorkAsked:
    def __init__(
        self, agent: AgentRunner, keeper: WorkKeeper, reviewer: WorkReviewer, setting: Callable[[], str]
    ) -> None:
        self._agent = agent
        self._keeper = keeper
        self._reviewer = reviewer
        self.setting = setting
        # The runs under way, each with what the apps are shown meanwhile.
        self._runs: dict[str, tuple[asyncio.Task[None], AskedCheck, bool]] = {}
        self._waiting: dict[str, asyncio.Task[None]] = {}
        told = agent.broadcaster.on_event

        def hear(session_id: str, event: dict[str, Any]) -> None:
            if told is not None:
                told(session_id, event)
            self.hear(session_id, event)

        agent.broadcaster.on_event = hear

    # When

    def hear(self, session_id: str, event: dict[str, Any]) -> None:
        if event.get("type") != "status":
            return
        if event.get("state") != "idle":
            # The work goes on, or somebody waits for the model of this Mac.
            self._stop_waiting(session_id)
            for other, (task, _, local) in list(self._runs.items()):
                if other == session_id or (local and self._runs[other][1].by_itself):
                    task.cancel()
            return
        last = event.get("last_run")
        if isinstance(last, dict) and last.get("outcome") == "completed" and self.setting() != "off":
            self._stop_waiting(session_id)
            self._waiting[session_id] = self._keeper.in_background(self._by_itself(session_id))

    def _stop_waiting(self, session_id: str) -> None:
        task = self._waiting.pop(session_id, None)
        if task is not None:
            task.cancel()

    async def _by_itself(self, session_id: str) -> None:
        try:
            # Checks that really ran count more than any opinion, so it waits for them.
            waited = 0.0
            await asyncio.sleep(1)
            while self._keeper.live(session_id).checking is not None and waited < _WAIT_FOR_CHECKS:
                await asyncio.sleep(2)
                waited += 2
            session = await self._agent.db.get_session(session_id)
            if session is None or self._agent.is_running(session_id) or self._keeper.is_paused(session_id):
                return
            await self.start(session, by_itself=True)
        except (ReviewProblem, AgentProblem, GitProblem, EngineProblem, LMStudioError) as exc:
            logger.info("Finished work was not checked: %s", type(exc).__name__)
        finally:
            if self._waiting.get(session_id) is asyncio.current_task():
                self._waiting.pop(session_id, None)

    # With whom

    async def _free_local_model(self, session: SessionSummary) -> str | None:
        """A model that is in memory and that nobody waits for."""
        lm = self._agent.lmstudio
        if lm.is_busy or any(task_local for _, _, task_local in self._runs.values()):
            return None
        for other in list(self._agent._runtimes):
            if self._agent.is_running(other):
                running = await self._agent.db.get_session(other)
                if running is not None and running.agent_id == LOCAL_AGENT:
                    return None
        try:
            loaded = await asyncio.wait_for(lm.get_loaded_models(), timeout=3)
        except Exception as exc:
            logger.info("Could not see what is loaded: %s", type(exc).__name__)
            return None
        if not loaded:
            return None
        return session.model_id if session.model_id in loaded else loaded[0]

    async def who(self, session: SessionSummary, *, by_itself: bool = False) -> dict[str, Any] | None:
        """Which model would read it, as it is said before the tap. `None` when there is none."""
        local = await self._free_local_model(session)
        if local is not None:
            return {"agent_id": LOCAL_AGENT, "model_id": local, "name": local.split("/")[-1], "effort": None, "free": True}
        if by_itself and self.setting() != "always":
            return None
        if session.agent_id == LOCAL_AGENT:
            # A conversation that stays on this Mac is not sent anywhere.
            if by_itself:
                return None
            try:
                model = await self._reviewer._pick_local_model(session)
            except (ReviewProblem, LMStudioError, EngineError):
                return None
            return {"agent_id": LOCAL_AGENT, "model_id": model, "name": model.split("/")[-1], "effort": None, "free": True}
        ready = [i for i in self._agent.agents.infos() if i.state == "ready" and i.kind != "api"]
        if not ready:
            return None
        info = sorted(ready, key=lambda i: (i.id == session.agent_id, _cheap_model(i) is None))[0]
        model_id = _cheap_model(info) or info.default_model or "default"
        model = next((m for m in info.models if m.id == model_id), None)
        name = f"{info.name}, {model.name}" if model is not None else info.name
        effort = lowest_effort(model.efforts) if model is not None else None
        return {"agent_id": info.id, "model_id": model_id, "name": name, "effort": effort, "free": False}

    # What

    async def gather(
        self, session: SessionSummary
    ) -> tuple[Material, WorkRecord, Callable[[str], str], str]:
        record = self._keeper.record_of(session.id)
        if record is None:
            await self._keeper.created(session)
            record = self._keeper.record_of(session.id)
        if record is None:
            raise ReviewMissing()
        scrub = await self._reviewer._scrubber(session, self._reviewer._secret_folders(session, record))
        messages = await self._agent.db.list_messages(session.id)
        said = said_in(messages, record.agreed, scrub)
        last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=-1)
        reply = next((m.content for m in reversed(messages[last_user + 1:]) if m.role == "assistant" and m.content.strip()), "")
        changes = await self._changes(session, record, messages)
        changes = [
            Changed(c.path, c.status, scrub(c.text), c.binary, c.lines)
            for c in changes if not looks_secret(c.path)
        ]
        tree = await _ephemeral_tree(session.workspace_path) or ""
        checks = [
            Check(r.name, r.state == "passed", scrub(r.first_failure or ""))
            for r in (record.facts.results if record.facts is not None and record.facts.tree == tree else [])
            if r.state in ("passed", "failed")
        ]
        material = Material(said=said, changes=changes, reply=scrub(reply.strip()), checks=checks)
        return material, record, scrub, tree

    async def _changes(self, session: SessionSummary, record: WorkRecord, messages: list[Any]) -> list[Changed]:
        root = session.workspace_path
        try:
            found = await get_workspace_git_changes(root)
        except (RuntimeError, OSError) as exc:
            logger.info("No differences to read: %s", type(exc).__name__)
            found = {"is_git_repo": False, "files": []}
        wrote = _wrote(messages, root)
        changes: dict[str, Changed] = {}
        for entry in found.get("files") or ():
            path = str(entry["path"])
            if not session.is_in_copy and path not in wrote and self._keeper.is_own(session, path) is not True:
                continue
            status = str(entry.get("status") or "M")[:1]
            diff = str(entry.get("diff") or "")
            changes[path] = Changed(
                path, "A" if status == "?" else status, diff, binary="Binary files" in diff[:400],
                lines=await asyncio.to_thread(_lines_of, root, path),
            )
        # A copy keeps what it has committed since the work began.
        if found.get("is_git_repo") and record.is_copy and record.start:
            named = await ask(root, "diff", "--no-renames", "--name-status", "--relative", record.start, "--", ".")
            for line in (named or "").splitlines()[:200]:
                status, _, path = line.partition("\t")
                if not path or path in changes or looks_secret(path):
                    continue
                diff = await ask(root, "diff", "--no-ext-diff", "--no-textconv", "--relative", record.start, "--", path)
                changes[path] = Changed(
                    path, status[:1], diff or "", binary="Binary files" in (diff or "")[:400],
                    lines=await asyncio.to_thread(_lines_of, root, path),
                )
        for path in wrote:
            if found.get("is_git_repo") and path in changes and document_format(path) in (None, "csv", "tsv"):
                continue
            if not found.get("is_git_repo") or path in changes:
                made = await asyncio.to_thread(_read_made, root, path)
                if made is not None:
                    changes[path] = made
        return list(changes.values())

    # Asking

    async def start(self, session: SessionSummary, *, by_itself: bool = False) -> AskedCheck | None:
        running = self._runs.get(session.id)
        if running is not None:
            return running[1]
        material, record, scrub, tree = await self.gather(session)
        if not material.said:
            if by_itself:
                return None
            raise ReviewConflict(words.ASKED_NOTHING_ASKED)
        if by_itself and is_tiny(material):
            return None
        marks = (files_mark(material.changes, material.reply), words_mark(material.said))
        key = ":".join(marks)
        if record.asked is not None and record.asked.state == "done" and record.asked.key == key:
            return record.asked
        who = await self.who(session, by_itself=by_itself)
        if who is None:
            if by_itself:
                return None
            raise ReviewConflict(words.ASKED_NO_MODEL)
        if session.id in self._runs:
            return self._runs[session.id][1]
        shown = AskedCheck(
            state="running", agent_id=who["agent_id"], model_id=who["model_id"], key=key,
            files_mark=marks[0], words_mark=marks[1], by_itself=by_itself,
        )
        task = asyncio.create_task(
            self._run(session, record, material, scrub, who, shown, tree), name=f"hg-asked-{session.id}"
        )
        self._runs[session.id] = (task, shown, who["agent_id"] == LOCAL_AGENT)
        task.add_done_callback(lambda done: self._over(session.id, done))
        await self._tell(session.id, shown)
        return shown

    def _over(self, session_id: str, task: asyncio.Task[None]) -> None:
        current = self._runs.get(session_id)
        if current is None or current[0] is not task:
            return
        self._runs.pop(session_id)
        if task.cancelled():
            record = self._keeper.record_of(session_id)
            self._keeper.in_background(self._tell(session_id, record.asked if record else None))

    async def _run(
        self, session: SessionSummary, record: WorkRecord, material: Material, scrub: Callable[[str], str],
        who: dict[str, Any], shown: AskedCheck, tree: str,
    ) -> None:
        first = [p.path for p in record.read_first.places] if record.read_first is not None else []
        packed = bounded(material, first)
        code = any(document_format(c.path) is None and not c.path.endswith((".md", ".txt")) for c in packed.changes)
        text = scrub(prompt(packed, also_code=code))
        problem, raw, found = "", "", None
        try:
            async with asyncio.timeout(_TIMEOUT):
                if who["agent_id"] == LOCAL_AGENT:
                    raw = await self._reviewer._call_local_model(session, who["model_id"], text, system=SYSTEM)
                else:
                    raw = await self._reviewer._call_external_agent(
                        session, who["agent_id"], text, scrub=scrub, model_id=who["model_id"], effort=who["effort"]
                    )
            found = parse(scrub(raw))
            if found is None:
                problem = words.ASKED_UNREADABLE
        except TimeoutError:
            problem = words.ASKED_TIMED_OUT
        except (AgentProblem, EngineError, LMStudioError, ReviewProblem) as exc:
            problem = words.clean_error(scrub(str(exc))) or words.ASKED_FAILED
        except Exception as exc:
            logger.warning("Checking finished work failed for %s (%s)", session.id, type(exc).__name__)
            problem = words.ASKED_FAILED
        if found is None and shown.by_itself:
            # Nobody asked for this look, so nothing is said when it does not work out.
            self._runs.pop(session.id, None)
            await self._tell(session.id, record.asked)
            return
        if found is None:
            done = shown.model_copy(update={"state": "failed", "problem": str(problem)})
            review = None
        else:
            # Judged against what was sent: a place that the model has not seen is no proof.
            judged = judge(found, packed, record.asked_fine)
            done = judged.model_copy(update={
                "agent_id": shown.agent_id, "model_id": shown.model_id, "key": shown.key,
                "files_mark": shown.files_mark, "words_mark": shown.words_mark, "by_itself": shown.by_itself,
            })
            review = None
            if code and ("summary" in found or "notes" in found):
                summary, notes = parse_review_response(raw, scrub=scrub)
                review = ChangeReview(state="done", agent_id=shown.agent_id, tree=tree, summary=summary, notes=notes)
        update: dict[str, Any] = {"asked": done}
        if review is not None and not (record.review is not None and record.review.state == "running"):
            update["review"] = review
        if await self._save(session.id, record, **update):
            self._runs.pop(session.id, None)
            await self._tell(session.id, done)
            if "review" in update:
                await self._agent.broadcaster.broadcast(
                    session.id, {"type": "review_updated", "review": review.model_dump()}
                )

    async def _save(self, session_id: str, record: WorkRecord, **update: Any) -> bool:
        if self._keeper.is_paused(session_id) or self._keeper.record_of(session_id) is not record:
            return False
        if await self._agent.db.get_session(session_id) is None:
            return False
        async with self._keeper.live(session_id).saving:
            candidate = record.model_copy(update=update)
            try:
                await self._agent.db.save_work(session_id, candidate.model_dump_json(exclude_defaults=True))
            except sqlite3.IntegrityError:
                return False
            for name, value in update.items():
                setattr(record, name, value)
        return True

    async def cancel(self, session: SessionSummary) -> None:
        self._stop_waiting(session.id)
        current = self._runs.get(session.id)
        if current is not None:
            current[0].cancel()
            await asyncio.wait({current[0]}, timeout=5)

    async def close(self) -> None:
        for task in [*self._waiting.values(), *(run[0] for run in self._runs.values())]:
            task.cancel()

    async def set_aside(self, session: SessionSummary, point_id: str, fine: bool) -> AskedCheck:
        """"Fine like this" for one point, remembered for this work."""
        record = self._keeper.record_of(session.id)
        check = record.asked if record is not None else None
        point = next((p for p in check.points if p.id == point_id), None) if check is not None else None
        if record is None or check is None or point is None:
            raise ReviewMissing()
        aside = [quote for quote in record.asked_fine if quote != point.quote]
        if fine:
            aside.append(point.quote)
        changed = check.model_copy(update={
            "points": [p.model_copy(update={"set_aside": fine}) if p.id == point_id else p for p in check.points]
        })
        if not await self._save(session.id, record, asked=changed, asked_fine=aside[-100:]):
            raise ReviewConflict(words.ASKED_FAILED)
        await self._tell(session.id, changed)
        return changed

    # Showing

    def shown(self, check: AskedCheck) -> dict[str, Any]:
        info = next((i for i in self._agent.agents.infos() if i.id == check.agent_id), None)
        model = next((m for m in info.models if m.id == check.model_id), None) if info is not None else None
        if check.agent_id == LOCAL_AGENT or info is None:
            name = check.model_id.split("/")[-1]
        else:
            name = f"{info.name}, {model.name}" if model is not None else info.name
        return {
            **check.model_dump(exclude={"key", "files_mark", "words_mark", "points"}),
            "points": [p.model_dump() for p in in_order(check.points)],
            "agent_name": name,
            "verdict": verdict(check),
            "open": [p.id for p in open_points(check)],
        }

    async def answer(self, session: SessionSummary) -> dict[str, Any]:
        """`GET /api/sessions/{id}/asked`."""
        record = self._keeper.record_of(session.id)
        running = self._runs.get(session.id)
        check = running[1] if running is not None else (record.asked if record is not None else None)
        offer = True
        if check is None:
            # A question and a short answer are no piece of work, so nothing is offered under them.
            offer = False
            if record is not None:
                material = (await self.gather(session))[0]
                offer = bool(material.said) and not is_tiny(material)
        if check is not None and check.state == "done":
            material, _, _, _ = await self.gather(session)
            stale = (files_mark(material.changes, material.reply), words_mark(material.said)) != (
                check.files_mark, check.words_mark
            )
            check = check.model_copy(update={"is_stale": stale})
        who = await self.who(session) if offer else None
        return {
            "asked": self.shown(check) if check is not None else None,
            "with": {k: who[k] for k in ("agent_id", "model_id", "name", "free")} if who else None,
        }

    async def _tell(self, session_id: str, check: AskedCheck | None) -> None:
        await self._agent.broadcaster.broadcast(
            session_id, {"type": "asked_updated", "asked": self.shown(check) if check is not None else None}
        )
