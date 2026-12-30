"""Finds open work that changes the same places, and lets an agent sort it out with main.

Two sessions that change the same lines hear of it long before one of them is merged. That holds
nobody up, because whoever is merged first has no problem. The other one then has it with main, and
only that needs a person.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from . import git_merge, git_solve, git_work, words
from .engine import Engine, EngineProblem
from .files.hiding import without_secrets
from .git_run import GitProblem
from .models import Asked, ClashWith, SessionSummary
from .work import OtherWork, WorkRecord

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# Compared again after two seconds at the earliest, and after several times what it took.
_PAUSE, _PAUSE_TIMES = 2.0, 4.0


class ClashPlace(BaseModel):
    """One place that both have changed, with the lines around it that they share."""

    id: int
    path: str
    before: list[str]
    base: list[str]
    first: list[str]
    second: list[str]
    after: list[str]
    first_start: int | None = None
    second_start: int | None = None


class ClashPlaces(BaseModel):
    """`first` is always the session that was asked about."""

    places: list[ClashPlace]
    # Files that have no lines, or that one of the two deleted.
    whole_files: list[str]


@dataclass
class _Compared:
    """The open work of one project, as it was the last time."""

    states: dict[str, str] = field(default_factory=dict)
    # What was found between two folders: files with the same lines, and files in which only other lines were changed.
    found: dict[frozenset[str], tuple[list[str], list[str]]] = field(default_factory=dict)
    at: float = float("-inf")
    took: float = 0.0
    later: asyncio.Task[None] | None = None


class WorkClashes:
    def __init__(self, agent: AgentRunner, engine: Engine, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._engine = engine
        self._keeper = keeper
        self._projects: dict[str, _Compared] = {}

    # Work against other work

    def others_of(self, record: WorkRecord) -> list[ClashWith]:
        """With the names that the sessions have now."""
        return [
            ClashWith(id=other.id, title=self._keeper.live(other.id).title, files=other.files, kind=other.kind)
            for other in record.others
            if self._keeper.record_of(other.id) is not None
        ]

    def catch_up(self, project: str) -> None:
        """The helper may have ended before it compared what changed last."""
        if project not in self._projects:
            self.compare_later(project)

    def compare_later(self, project: str) -> None:
        """Soon, but not more often than makes sense."""
        known = self._projects.setdefault(project, _Compared())
        if known.later is not None and not known.later.done():
            return

        async def later() -> None:
            due = known.at + max(_PAUSE, known.took * _PAUSE_TIMES)
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            known.later = None
            await self._compare(project, known)

        known.later = self._keeper.in_background(later())

    async def _compare(self, project: str, known: _Compared) -> None:
        records = self._keeper.records_in(project)
        states = {_root(record): f"{record.facts.tip} {record.facts.tree}" for record in records.values() if _is_open(record) and record.facts}
        # Two folders that are both as they were cannot say anything new.
        changed = [root for root, state in states.items() if known.states.get(root) != state]
        found = {pair: clash for pair, clash in known.found.items() if pair <= states.keys() and not pair & set(changed)}
        if changed and len(states) > 1:
            began = time.monotonic()
            try:
                async with self._keeper.turn(project):
                    began = time.monotonic()
                    answer = await self._engine.ask("clashes", paths=sorted(states), changed=changed)
            except EngineProblem as exc:
                # What was known stays, and the next change asks again.
                logger.info("The work in %s was not compared: %s", project, exc)
                return
            finally:
                known.at, known.took = time.monotonic(), time.monotonic() - began
            for clash in answer["clashes"]:
                has_lines = clash["kind"] == "lines"
                if has_lines and all(map(git_solve.knows, clash["files"])):
                    a, b = clash["a"], clash["b"]
                    files = await git_merge.solves(a, Path(a), Path(b), clash["files"])
                    if files and files.keys() == set(clash["files"]):
                        found[frozenset((a, b))] = [], sorted(set(clash["same_files"]) | files.keys())
                        continue
                found[frozenset((clash["a"], clash["b"]))] = (
                    clash["files"] if has_lines else [],
                    clash["same_files"] if has_lines else clash["files"],
                )
        known.states, known.found = states, found
        await self._tell(records, known)

    async def _tell(self, records: dict[str, WorkRecord], known: _Compared) -> None:
        for id, record in records.items():
            others = []
            for other_id, other in records.items():
                if other is record or not _is_open(record) or not _is_open(other):
                    continue
                if _root(other) == _root(record):
                    # They work on the same files, so nothing has to be joined.
                    assert record.facts is not None
                    lines, same = [], record.facts.paths
                else:
                    lines, same = known.found.get(frozenset((_root(record), _root(other))), ([], []))
                # In a folder that is shared, the rest belongs to somebody else.
                lines, same = (
                    [path for path in files if all(one.is_copy or path in one.touched for one in (record, other))]
                    for files in (lines, same)
                )
                if lines or same:
                    others.append(OtherWork(id=other_id, files=lines or same, kind="lines" if lines else "same_file"))
            others.sort(key=lambda other: other.kind != "lines")
            if others != record.others and self._keeper.record_of(id) is record:
                record.others = others
                await self._keeper.save(id)
                self._keeper.tell(id)

    # Both sides of each place

    async def places(self, session: SessionSummary, other_id: str | None, *, repo: str | None = None) -> ClashPlaces:
        """With another session, or with the branch where the work should end up."""
        record = self._keeper.record_of(session.id)
        other = self._keeper.record_of(other_id) if other_id else None
        target = record.facts.target if record is not None and record.facts is not None else None
        root = _root(record) if record else None
        with_what = target if other_id is None else _root(other) if other is not None else None
        if record and len(record.repos) >= 2:
            own = next((r for r in record.repos if r.id == repo and r.folder), None)
            if not own:
                raise GitProblem(words.NOT_OFFERED)
            root = own.folder
            with_what = own.target if not other_id else next(
                (r.folder for r in other.repos if r.path == own.path and r.folder), None
            ) if other else None
        if record is None or with_what is None:
            raise GitProblem(words.ENGINE_SAYS["not_comparable"])
        try:
            answer = await self._engine.ask("clash", path=root, other=with_what)
        except EngineProblem as exc:
            raise GitProblem(str(exc)) from exc

        if (root and record.is_copy and len(record.repos) < 2 and not answer["whole_files"]
                and all(git_solve.knows(place["path"]) for place in answer["places"]) and answer["places"]
                and not await git_merge.is_merging(root)):
            paths = {place["path"] for place in answer["places"]}
            side = Path(with_what) if other else record.facts.target_tip if record.facts else None
            if paths and side and not any(s.path in paths for s in record.taken_back):
                files = await git_merge.solves(root, Path(root), side, paths)
                if files.keys() == paths:
                    return ClashPlaces(places=[], whole_files=[])

        def is_theirs(path: str) -> bool:
            return all(one is None or one.is_copy or path in one.touched for one in (record, other))

        return ClashPlaces(
            places=[ClashPlace(**place) for place in answer["places"] if is_theirs(place["path"])],
            whole_files=[path for path in answer["whole_files"] if is_theirs(path)],
        )

    # Letting the agent sort it out

    async def _scrub_texts(self, session: SessionSummary, record: WorkRecord, texts: Sequence[str]) -> list[str]:
        candidates = (session.workspace_path, session.copy_of, record.project)
        folders = tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))
        if folders:
            await self._agent.nets.begin(session.id, *folders)
        cleaned: list[str] = []
        for text in texts:
            value = without_secrets(str(self._agent.nets.out_of(session.id, text))).strip()
            if value:
                cleaned.append(value)
        return cleaned

    async def fix(
        self, session: SessionSummary, goals: Sequence[str] | None = None, *, interactive: bool = False
    ) -> None:
        """Takes main in, so that the agent sees both sides in its files, and tells it what main
        wanted there. One round, and the checks run after it."""
        record = self._keeper.record_of(session.id)
        if record is None:
            raise GitProblem(words.NOT_OFFERED)
        part = None
        if len(record.repos) >= 2:
            self._keeper.multi.record(session.id)
            await self._keeper.refresh_repos(session.id, record)
            latest = self._keeper.multi.latest.get(session.id)
            part = next((r for r in record.repos if r.folder and not r.read_only and r.facts and (
                r.facts.clash or latest and r.id in latest.clash_repos
            )), None)
            if not part or not part.target:
                raise GitProblem(words.NOT_OFFERED)
            root, branch = part.folder, part.target
        elif record.facts and record.facts.target:
            root, branch = _root(record), record.facts.target
        else:
            raise GitProblem(words.NOT_OFFERED)
        tracking = part or record
        if interactive or record.resolving_clash:
            hook_kwargs = await self._keeper.git_options(session.id, root, git_merge._ALL_MERGE_HOOKS)
        else:
            approved = self._keeper._chosen.of(self._keeper.project_of(session)).approved_hooks
            hook_kwargs = {"approved_hooks": approved} if approved else {}
        excluded = {path: ids for path, ids in record.excluded_parts.items() if ids}
        if excluded:
            total = sum(len(ids) for ids in excluded.values())
            raise GitProblem(words.part_excluded_reason(total, list(excluded)))
        if not await git_merge.is_merging(root):
            try:
                sha = await git_work.commit(
                    root,
                    session.title,
                    only=None if record.is_copy else record.touched,
                    **hook_kwargs,
                )
                if part is None:
                    await self._keeper.committed(session, sha)
            except git_work.NothingToCommit:
                pass
        disputed = await git_merge.begin_merge(root, branch, **hook_kwargs)
        if not disputed:
            left = await git_merge.with_marks(root, tracking.sorted_out)
            disputed = [git_merge.Disputed(path, "marks") for path in left]
        if not disputed:
            # Someone has done it by hand, or main has changed again.
            await self._keeper.look(session.id)
            return
        paths = [file.path for file in disputed]
        titles = await git_merge.titles_of(root, branch, paths)
        clean_goals = await self._scrub_texts(session, record, goals) if goals else []
        if titles:
            titles = await self._scrub_texts(session, record, titles)
        tracking.sorted_out = sorted({*tracking.sorted_out, *paths})
        await self._keeper.save(session.id)
        self._keeper.live(session.id).checks_follow = True
        prefix = part.rel_path + "/" if part and part.rel_path != "." else ""
        disputed_lines = [words.disputed_file(prefix + file.path, file.how, branch) for file in disputed]
        disputed_lines = await self._scrub_texts(session, record, disputed_lines)
        if clean_goals:
            message = words.fix_clash_message(branch, disputed_lines, titles, goals=clean_goals)
        else:
            message = words.fix_clash_message(branch, disputed_lines, titles)
        await self._agent.handle_user_message(session.id, message, asked=Asked(do="fix_clash", branch=branch))

    async def conclude(self, session_id: str) -> None:
        """After a run in which an agent was to sort something out. As long as both sides stand in a
        file, the merge stays open and the session needs a person."""
        record = self._keeper.record_of(session_id)
        if record and len(record.repos) >= 2 and not any(record.excluded_parts.values()):
            for r in record.repos:
                if not r.folder or r.read_only or not r.sorted_out or not await git_merge.is_merging(r.folder):
                    continue
                try:
                    opts = await self._keeper.git_options(session_id, r.folder, git_merge._ALL_MERGE_HOOKS)
                    await git_merge.conclude_merge(r.folder, None, **opts)
                    if not await git_merge.is_merging(r.folder):
                        r.sorted_out = []
                        await self._keeper.multi.resolved(session_id, r.id, checks=False)
                except GitProblem:
                    logger.info("A merge stays open")
            return
        if record is None or not record.sorted_out or any(record.excluded_parts.values()):
            return
        try:
            hook_kwargs = await self._keeper.git_options(session_id, _root(record), (*git_work.COMMIT_HOOKS, *git_work.MERGE_HOOKS))
            await git_merge.conclude_merge(
                _root(record),
                None if record.is_copy else record.touched,
                **hook_kwargs,
            )
        except GitProblem as exc:
            logger.warning("A merge stays open: %s", exc)


def _root(record: WorkRecord) -> str:
    return record.root or record.folder


def _is_open(record: WorkRecord) -> bool:
    facts = record.facts
    return facts is not None and facts.is_repo and bool(facts.files) and not facts.is_in_main
