"""Prepare every target before moving one. After a crash inspect Git, never replay a write."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from . import git_merge, git_multi, git_work, multi_repos, words
from .engine import EngineProblem
from .git_run import GitProblem, ask, do
from .git_work import tip_of
from .models import SessionSummary, WorkLanding
from .multi_state import LandingPhase, MultiLandingState
from .work import Facts, RepoRecord, WorkRecord

if TYPE_CHECKING:
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)
_NO_HOOKS = ("-c", "core.hooksPath=/dev/null")
_TRIES = 3


class Expected(BaseModel, extra="forbid"):
    tip: str
    tree: str
    target_tip: str | None = None

    def matches(self, facts: Facts) -> bool:
        return (self.tip, self.tree, self.target_tip) == (facts.tip, facts.tree, facts.target_tip)


class Journal(BaseModel):
    reviewed: dict[str, list[str]] = Field(default_factory=dict, exclude=True)
    landing_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    session_id: str
    project: str
    phase: LandingPhase = "preparing"
    repos: list[str]
    targets: dict[str, str] = {}
    before_target_tips: dict[str, str] = {}
    before_source_tips: dict[str, str] = {}
    sources: dict[str, str] = {}
    prepared_merges: dict[str, str] = {}
    manifests: dict[str, list[git_multi.ManifestEntry]] = {}
    detached: dict[str, str] = {}
    applied_repos: list[str] = []
    reverted_repos: list[str] = []
    states: dict[str, str] = {}
    errors: dict[str, str] = {}
    clash_repos: list[str] = []
    failed_check_repos: list[str] = []
    push_results: dict[str, str] = {}
    interrupted: bool = False

    def summary(self) -> MultiLandingState:
        return MultiLandingState(
            landing_id=self.landing_id, phase=self.phase, interrupted=self.interrupted,
            applied_repos=self.applied_repos, reverted_repos=self.reverted_repos, errors=self.errors,
            clash_repos=self.clash_repos, failed_check_repos=self.failed_check_repos,
            unsafe_repos=[key for key, state in self.states.items() if state in ("dirty", "moved")],
        )


def writable(record: WorkRecord) -> list[RepoRecord]:
    return [r for r in git_multi._sort_submodules_first(record.repos) if not r.read_only and r.kind != "plain"]


async def _with_links(folder: str, commit: str, links: dict[str, str]) -> str:
    """Build a new tree, without borrowing the person's index."""
    if not links:
        return commit
    tree = await do(folder, "rev-parse", f"{commit}^{{tree}}")
    for path, sha in links.items():
        parts = path.split("/")
        parents = []
        here = tree
        for part in parts[:-1]:
            parents.append((here, part))
            here = await do(folder, "rev-parse", f"{here}:{part}")
        mode, kind = "160000", "commit"
        name = parts[-1]
        while True:
            entries = (await do(folder, "ls-tree", "-z", here)).split("\0")
            for i, entry in enumerate(entries):
                if entry.partition("\t")[2] == name and entry.startswith(f"{mode} {kind} "):
                    entries[i] = f"{mode} {kind} {sha}\t{name}"
                    break
            else:
                raise GitProblem(words.NOT_OFFERED)
            sha = await do(folder, "mktree", "-z", given="\0".join(entries))
            if not parents:
                tree = sha
                break
            here, name = parents.pop()
            mode, kind = "040000", "tree"
    return tree


class WorkMultiLander:
    def __init__(self, keeper: WorkKeeper) -> None:
        self.keeper = keeper
        self.db = keeper._db
        self.latest: dict[str, Journal] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self._starting: set[str] = set()

    async def copies(self, root: str, sid: str, ids: list[str] | None) -> tuple[str, list[RepoRecord], str]:
        project = self.keeper._chosen.of(root)
        try:
            selected = multi_repos.select_session_repos(project.repos, ids)
            if ids is None:
                selected.extend(r for r in project.repos if r.read_only or r.kind == "plain")
            if not any(not r.read_only and r.kind != "plain" for r in selected):
                raise GitProblem(words.NOT_OFFERED)
            if len(selected) == 1:
                r = selected[0]
                if r.read_only or r.kind != "git":
                    raise GitProblem(words.NOT_OFFERED)
                base = await git_work.newest_known(r.path, r.target) if project.fetch_before_merge else None
                folder = await git_work.make_copy(r.path, sid, base_commit=base)
                await self.keeper.setup_copy(r.path, folder, session_id=sid, allow_missing=True)
                return folder, [], r.path
            result = await git_multi.make_multi_copy(
                root, sid, selected, nets=self.keeper._agent.nets, fetch_first=project.fetch_before_merge,
                approved_actions={r.id: self.keeper._chosen.of(r.path).approved_actions for r in selected},
                copy_folders={r.id: self.keeper._chosen.of(r.path).copy_folders for r in selected},
                approved_layout={r.id: self.keeper._chosen.of(r.path).approved_layout for r in selected},
            )
        except multi_repos.RepoError as exc:
            raise GitProblem(words.NOT_OFFERED) from exc
        lines = [run.line for run in result.setup_runs.values() if run.state == "ready" and run.line]
        if lines:
            await self.db.save_copy_setup_run(
                session_id=sid, copy_path=result.copy_root, state="ready", line=" ".join(lines),
            )
        repos = []
        for r in selected:
            folder = result.folders.get(r.id, "")
            start = await git_work.tip_of(folder, "HEAD") if folder else None
            repos.append(RepoRecord(**r.model_dump(), folder=folder, start=start))
        return result.copy_root, repos, root

    async def recreate(self, session: SessionSummary, record: WorkRecord) -> SessionSummary:
        sid = session.id
        if sid in self.tasks or record.landing_pending:
            raise GitProblem(words.MERGE_IN_PROGRESS)
        if session.is_in_copy:
            return session
        project = session.copy_of
        if not project:
            raise GitProblem(words.NOT_OFFERED)
        chosen = {r.id: r for r in self.keeper._chosen.of(project).repos}
        repos = writable(record)
        if any(r.id not in chosen or r.path != chosen[r.id].path or r.target != chosen[r.id].target for r in repos):
            raise GitProblem(words.NOT_OFFERED)
        folder, children, _ = await self.copies(project, sid, [r.id for r in repos])
        updated = await self.db.update_session(sid, workspace_path=folder)
        if not updated:
            raise GitProblem(words.NOT_OFFERED)
        if not children:
            await self.keeper.created(updated)
            return updated
        record.folder, record.repos, record.is_copy = folder, children, True
        record.landing_id, record.root, record.in_trash = None, None, False
        self.latest.pop(sid, None)
        self.keeper.live(sid).folder = folder
        await self.keeper.refresh_repos(sid, record)
        self.keeper._watch()
        return updated

    async def resolved(self, sid: str, key: str, *, checks: bool) -> None:
        latest = self.latest.get(sid)
        if latest and latest.phase == "aborted":
            j = latest.model_copy(deep=True)
            failed = j.failed_check_repos if checks else j.clash_repos
            if key in failed:
                failed.remove(key)
                j.errors.pop(key, None)
                await self.save(j, "aborted")

    async def clean_up(self, session: SessionSummary, *, always_trash: bool) -> None:
        sid = session.id
        record = self.record(sid)
        project = session.copy_of
        if not project or record.folder != session.workspace_path or not record.is_copy:
            raise GitProblem(words.NOT_OFFERED)
        repos = writable(record)
        async with self.locked(repos):
            latest = self.latest.get(sid)
            if latest and latest.phase not in ("landed", "aborted", "rolled_back"):
                raise GitProblem(words.NOT_OFFERED)
            await self.keeper.refresh_repos(sid, record)
            if (not any(r.is_in_main for r in repos) or any(
                not r.facts or r.facts.open_files or (r.facts.files or r.facts.commits) and not r.is_in_main
                for r in repos
            )):
                raise GitProblem(words.NOT_OFFERED)
            try:
                running = await self.keeper.projects.running_strict([project])
            except EngineProblem as exc:
                raise GitProblem(words.NOT_OFFERED) from exc
            if any(p.session == sid for p in running) or self.record(sid) is not record:
                raise GitProblem(words.NOT_OFFERED)
            await self.keeper._agent.closed()
            removed = await git_multi.remove_multi_copy(
                record.folder, record.repos, has_landed=True, always_trash=always_trash,
            )
            if removed is None or removed.kept:
                raise GitProblem(words.NOT_OFFERED)
            await git_multi.forget_multi_snapshots(record.repos, sid)
            await self.db.update_session(sid, workspace_path=project)
            await self.keeper.has_no_copy(sid, project, in_trash=removed.in_trash)

    @asynccontextmanager
    async def locked(self, repos: list[RepoRecord]) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for path in sorted({os.path.realpath(r.path) for r in repos}):
                await stack.enter_async_context(self.keeper.lander._turn_lock(path))
            yield

    async def save(self, j: Journal, phase: LandingPhase) -> None:
        snapshot = j.model_copy(update={"phase": phase}, deep=True)
        await self.db.save_multi_landing(j.landing_id, j.session_id, j.project, phase, snapshot.model_dump_json())
        j.phase = phase
        self.latest[j.session_id] = snapshot

    async def _state(self, r: RepoRecord, j: Journal) -> str:
        key = r.id
        target = j.targets[key]
        tip = await tip_of(r.path, f"refs/heads/{target}")
        if tip == j.before_target_tips[key]:
            side = "before"
        elif tip and tip == j.prepared_merges.get(key):
            side = "after"
        else:
            return "moved"
        place = await git_merge._folder_on(r.path, target)
        if key in j.detached:
            expected = j.detached[key] if side == "before" else tip
            if (await ask(r.path, "symbolic-ref", "-q", "HEAD") is not None
                    or await tip_of(r.path, "HEAD") != expected or await ask(r.path, "status", "--porcelain") != ""):
                return "dirty"
            place = r.path
        if place and (await git_merge._is_busy(place) or await git_multi.verify_manifest(
            place, j.manifests.get(key, []), side=side
        )):
            return "dirty"
        return "merged" if side == "after" else "not_merged"

    async def inspect(self, repos: list[RepoRecord], j: Journal) -> None:
        j.states.clear()
        for r in repos:
            try:
                j.states[r.id] = await self._state(r, j)
            except (GitProblem, OSError, KeyError):
                j.states[r.id] = "moved"
        j.applied_repos = [key for key, state in j.states.items() if state == "merged"]

    async def _revert(
        self, repos: list[RepoRecord], j: Journal, *, keep: frozenset[str] = frozenset()
    ) -> None:
        for r in reversed(repos):
            key = r.id
            if key in keep or key not in j.applied_repos:
                continue
            try:
                if await self._state(r, j) != "merged":
                    break
                after = j.prepared_merges[key]
                if key in j.detached:
                    await git_multi.revert_moved(r.path, "", j.detached[key], after, j.manifests[key], is_detached=True)
                await git_multi.revert_moved(r.path, j.targets[key], j.before_target_tips[key], after, j.manifests[key])
                j.applied_repos.remove(key)
                j.reverted_repos.append(key)
                await self.save(j, "applying")
            except (GitProblem, OSError):
                break
        await self.inspect(repos, j)
        await self.save(j, "rolled_back" if set(j.states.values()) == {"not_merged"} else "partial")

    async def undo(self, session: SessionSummary, landing_id: str, tips: dict[str, str], only_safe: bool) -> None:
        sid = session.id
        record = self.record(sid)
        j = self.latest.get(sid)
        if not j or j.landing_id != landing_id or j.phase != ("partial" if only_safe else "landed"):
            raise GitProblem(words.NOT_OFFERED)
        repos = [r for r in writable(record) if r.id in j.repos]
        async with self.locked(repos):
            if self.latest.get(sid) is not j or len(repos) != len(j.repos):
                raise GitProblem(words.NOT_OFFERED)
            j = j.model_copy(deep=True)
            await self.inspect(repos, j)
            for r in repos:
                if not only_safe and j.states[r.id] == "moved":
                    raise GitProblem(words.multi_undo_moved_blocked(r.name, j.targets[r.id]))
                if not only_safe and j.states[r.id] == "dirty":
                    raise GitProblem(words.multi_unsafe_note([r.name], j.targets[r.id]))
                if r.id not in j.applied_repos:
                    continue
                if j.push_results.get(r.id) == "unknown":
                    raise GitProblem(words.NOT_OFFERED)
                remote = await do(
                    r.path, "for-each-ref", "--count=1", "--format=%(refname:short)",
                    "--contains", j.prepared_merges[r.id], "refs/remotes/",
                )
                if remote or j.push_results.get(r.id) == "pushed":
                    raise GitProblem(words.multi_undo_push_blocked(r.name, remote.split("/")[0] or "remote"))
            safe = {key: j.prepared_merges[key] for key in j.applied_repos}
            if (not safe or any(tips.get(k) != v for k, v in safe.items())
                    or not only_safe and (len(safe) != len(repos) or set(tips) != set(safe))):
                raise GitProblem(words.NOT_OFFERED)
            await self.save(j, "applying")
            await self._revert(repos, j)
            # If the first write failed, verify the whole merge again so a fresh Undo can retry it.
            if not only_safe and len(j.applied_repos) == len(repos):
                await self._prove(repos, j)
            await self.finish(record, j)

    def record(self, sid: str) -> WorkRecord:
        record = self.keeper.record_of(sid)
        if (not record or not record.is_copy or len(record.repos) < 2 or sid in self.tasks or self.keeper.is_paused(sid)
                or self.keeper._agent.is_running(sid) or record.excluded_parts or self.keeper.live(sid).checking):
            raise GitProblem(words.NOT_OFFERED)
        return record

    async def finish(self, record: WorkRecord, j: Journal) -> None:
        sid = j.session_id
        record.landing_pending = False
        record.landing_id = j.landing_id
        record.seen = False
        self.keeper.live(sid).landing = None
        if j.phase in ("aborted", "rolled_back", "partial"):
            await self.keeper.refresh_repos(sid, record)
        else:
            await self.keeper.save(sid)
            self.keeper.tell(sid)

    async def _prove(self, repos: list[RepoRecord], j: Journal) -> None:
        await self.save(j, "proving")
        for r in repos:
            r.facts = None
            try:
                facts = await self.keeper.repo_facts(r)
                if facts.target_tip == j.prepared_merges[r.id] and facts.tip == j.sources[r.id]:
                    r.facts = facts
                    if facts.is_in_main:
                        r.proven = facts.tip
            except (EngineProblem, GitProblem, OSError):
                pass
        await self.inspect(repos, j)
        await self.save(j, "landed" if all(r.is_in_main and j.states[r.id] == "merged" for r in repos) else "partial")

    async def recover(self) -> None:
        for row in await self.db.load_multi_landings():
            sid = row["session_id"]
            record = self.keeper.record_of(sid)
            if sid in self.latest or not record or len(record.repos) < 2:
                continue
            j = Journal.model_validate_json(row["state_json"])
            if (not record.landing_id and not record.landing_pending and
                    j.phase not in ("preparing", "prepared", "applying", "proving", "pushing")):
                continue
            self.latest[sid] = j
            # The final journal write can outlive the write of the session's proof.
            unfinished = j.phase == "landed" and record.landing_pending
            if not unfinished and j.phase not in ("preparing", "prepared", "applying", "proving", "pushing"):
                if record.landing_pending:
                    await self.finish(record, j)
                continue
            j.interrupted = True
            repos = [r for r in writable(record) if r.id in j.repos]
            async with self.locked(repos):
                await self.inspect(repos, j)
                if j.phase == "pushing":
                    await self.save(j, "partial")
                elif len(repos) != len(j.repos) or not repos:
                    await self.save(j, "partial")
                elif set(j.states.values()) == {"not_merged"}:
                    await self.save(j, "aborted")
                elif set(j.states.values()) == {"merged"}:
                    await self._prove(repos, j)
                else:
                    await self.save(j, "partial")
                await self.finish(record, j)

    async def start(
        self, session: SessionSummary, expected: dict[str, Expected], messages: dict[str, str],
        *, reviewed: list[str] | None = None,
    ) -> None:
        sid = session.id
        if sid in self._starting:
            raise GitProblem(words.NOT_OFFERED)
        self._starting.add(sid)
        try:
            await self._start(session, expected, messages, reviewed=reviewed)
        finally:
            self._starting.discard(sid)

    async def _start(
        self, session: SessionSummary, expected: dict[str, Expected], messages: dict[str, str],
        *, reviewed: list[str] | None = None,
    ) -> None:
        sid = session.id
        record = self.record(sid)
        all_repos = writable(record)
        if not expected or record.landing_pending or await self.keeper.lander._is_blocked_by_group(sid):
            raise GitProblem(words.NOT_OFFERED)
        scrub = await self.keeper.requests._project_scrubber(sid, record.project, *(p for r in record.repos for p in (r.folder, r.path)))
        if not scrub or any(scrub(text) != text for text in [*messages.values(), session.title]):
            raise GitProblem(words.NOT_OFFERED)
        repos = []
        parents: set[str] = set()
        for r in all_repos:
            r.facts = facts = await self.keeper.repo_facts(r)
            if r.id in expected and not expected[r.id].matches(facts):
                raise GitProblem(words.BATCH_FILES_CHANGED)
            if r.id in parents or facts.open_files or facts.files and not facts.is_in_main:
                if r.parent_repo_id:
                    parents.add(r.parent_repo_id)
                if r.id not in expected or not facts.target_tip or not facts.target or facts.is_on_target:
                    raise GitProblem(words.BATCH_FILES_CHANGED)
                repos.append(r)
        if (not repos or set(expected) - {r.id for r in all_repos} or set(messages) - set(expected)
                or self.record(sid) is not record):
            raise GitProblem(words.NOT_OFFERED)
        j = Journal(session_id=sid, project=self.keeper.project_of(session), repos=[r.id for r in repos])
        latest = self.latest.get(sid)
        if latest and latest.phase == "partial" and latest.repos:
            # A retry extends the same unit of undo. Never roll back the earlier
            # successes as a side effect of an unsuccessful retry.
            previous = latest.model_copy(deep=True)
            participants = [r for r in all_repos if r.id in previous.repos]
            await self.inspect(participants, previous)
            if (set(previous.states.values()) - {"merged", "not_merged"}
                    or set(previous.repos) != set(previous.states)):
                raise GitProblem(words.BATCH_FILES_CHANGED)
            for r in participants:
                if r.id not in previous.applied_repos:
                    continue
                if (r.id in j.repos or r.id not in expected or not r.is_in_main
                        or expected[r.id].tip != previous.sources[r.id]):
                    raise GitProblem(words.BATCH_FILES_CHANGED)
                j.applied_repos.append(r.id)
                j.states[r.id] = "merged"
                for attr in ("targets", "before_target_tips", "before_source_tips", "sources",
                             "prepared_merges", "manifests", "detached", "push_results"):
                    saved = getattr(previous, attr)
                    if r.id in saved:
                        getattr(j, attr)[r.id] = saved[r.id]
            included = set(j.applied_repos) | set(j.repos)
            j.repos = [r.id for r in all_repos if r.id in included]
        for r in repos:
            assert r.facts and r.facts.target and r.facts.target_tip and r.facts.tip
            if r.guard_tree == r.facts.tree and r.guard_findings:
                if any(f.clear or f.id not in (reviewed or ()) for f in r.guard_findings):
                    raise GitProblem(words.TEST_REVIEW)
                j.reviewed[r.id] = [f.id.split(":")[-2] for f in r.guard_findings]
            j.targets[r.id] = r.facts.target
            j.before_target_tips[r.id] = r.facts.target_tip
            j.before_source_tips[r.id] = r.facts.tip
        await self.save(j, "preparing")
        record.landing_pending, record.landing_id = True, j.landing_id
        try:
            await self.keeper.save(sid)
        except BaseException:
            record.landing_pending = False
            await self.save(j, "aborted")
            raise
        self.show(j, "compare")
        self.tasks[sid] = asyncio.create_task(self._run(session, record, repos, expected, messages, j))

    def show(self, j: Journal, step: str, name: str = "") -> None:
        sid = j.session_id
        self.keeper.live(sid).landing = WorkLanding(
            step=step, line=words.multi_progress(step, name), landing_id=j.landing_id,
        )
        self.keeper.tell(sid)

    def cancel(self, sid: str) -> None:
        if (task := self.tasks.get(sid)) and self.latest[sid].phase in ("preparing", "prepared"):
            # A newly created task must enter its try/finally before cancellation.
            def stop() -> None:
                if self.latest[sid].phase in ("preparing", "prepared"):
                    task.cancel()

            asyncio.get_running_loop().call_soon(stop)

    async def close(self) -> None:
        for sid in list(self.tasks):
            self.cancel(sid)
        await asyncio.gather(*list(self.tasks.values()), return_exceptions=True)

    async def _run(
        self, session: SessionSummary, record: WorkRecord, repos: list[RepoRecord],
        expected: dict[str, Expected], messages: dict[str, str], j: Journal,
    ) -> None:
        sid = session.id
        r = repos[0]
        participants = [r for r in writable(record) if r.id in j.repos]
        keep = frozenset(j.applied_repos)
        try:
            async with self.locked(participants):
                for r in participants:
                    if not expected[r.id].matches(await self.keeper.repo_facts(r)):
                        raise GitProblem(words.BATCH_FILES_CHANGED)
                for r in repos:
                    self.show(j, "commit", r.name)
                    key = r.id
                    facts = await self.keeper.repo_facts(r)
                    links = self._links(r, repos, j.sources)
                    approved_tree = await _with_links(r.folder, expected[key].tree, links)
                    if facts.tip != expected[key].tip or facts.tree != approved_tree:
                        raise GitProblem(words.BATCH_FILES_CHANGED)
                    if facts.open_files:
                        opts = await self.keeper.git_options(sid, r.folder, git_work.COMMIT_HOOKS)
                        current = await self.keeper.repo_facts(r)
                        if current.tip != facts.tip or current.tree != facts.tree:
                            raise GitProblem(words.BATCH_FILES_CHANGED)
                        await git_work.commit(
                            r.folder, messages.get(key) or session.title,
                            strip_agent_names=self.keeper._chosen.of(j.project).strip_agent_names, **opts,
                        )
                    source = await do(r.folder, "rev-parse", "HEAD")
                    if await do(r.folder, "rev-parse", "HEAD^{tree}") != approved_tree:
                        raise GitProblem(words.BATCH_FILES_CHANGED)
                    j.sources[key] = source
                for attempt in range(_TRIES):
                    try:
                        hooks = await self.prepare(session, repos, j)
                        break
                    except git_merge.Moved:
                        if attempt == _TRIES - 1:
                            raise
                for r in participants:
                    if r.id in keep and await self._state(r, j) != "merged":
                        raise GitProblem(words.BATCH_FILES_CHANGED)
                await self.save(j, "prepared")
                self.show(j, "apply_local")
                await self.save(j, "applying")
                try:
                    for r in repos:
                        self.show(j, "apply_local", r.name)
                        await self.apply(r, j, hooks[r.id])
                        j.applied_repos.append(r.id)
                        await self.save(j, "applying")
                except Exception:
                    j.errors[r.id] = words.NOT_OFFERED
                    await self.inspect(participants, j)
                    await self._revert(participants, j, keep=keep)
                    return
                self.show(j, "prove")
                await self._prove(participants, j)
        except (asyncio.CancelledError, Exception) as exc:
            logger.info("Merge stopped (%s)", type(exc).__name__)
            if not (j.errors or j.clash_repos or j.failed_check_repos):
                j.errors[r.id] = words.NOT_OFFERED
            if keep or j.phase in ("applying", "proving"):
                await self.inspect(participants, j)
                await self.save(j, "partial")
            else:
                await self.save(j, "aborted")
        finally:
            try:
                await self.finish(record, j)
            finally:
                self.tasks.pop(sid, None)

    @staticmethod
    def _links(parent: RepoRecord, repos: list[RepoRecord], tips: dict[str, str]) -> dict[str, str]:
        return {
            Path(r.path).relative_to(parent.path).as_posix(): tips[r.id]
            for r in repos if r.parent_repo_id == parent.id
        }

    async def prepare(self, session: SessionSummary, repos: list[RepoRecord], j: Journal) -> dict[str, dict[str, str]]:
        hooks = {}
        for r in repos:
            j.prepared_merges.pop(r.id, None)
            j.manifests.pop(r.id, None)
            j.detached.pop(r.id, None)
        for r in repos:
            key = r.id
            self.show(j, "compare", r.name)
            target = j.targets[key]
            before = await do(r.path, "rev-parse", f"refs/heads/{target}")
            source = j.sources[key]
            j.before_target_tips[key] = before
            if await tip_of(r.folder, "HEAD") != source:
                raise GitProblem(words.BATCH_FILES_CHANGED)
            try:
                if await do(r.path, "merge-base", source, before) != before:
                    self.show(j, "take_in", r.name)
                    opts = await self.keeper.git_options(session.id, r.folder, git_merge._ALL_MERGE_HOOKS)
                    await git_merge.take_in(r.folder, target, **opts)
                    source = j.sources[key] = await do(r.folder, "rev-parse", "HEAD")
                    if await do(r.path, "rev-parse", f"{source}^2") != before:
                        raise git_merge.Moved
                self.show(j, "prepare_merges", r.name)
                links = self._links(r, repos, j.prepared_merges)
                if links:
                    # Keep the reviewed gitlinks on the source branch too. The proof engine
                    # compares the entire commit, including each submodule commit id.
                    tree = await _with_links(r.path, source, links)
                    if tree != await do(r.path, "rev-parse", f"{source}^{{tree}}"):
                        linked = await do(r.path, *_NO_HOOKS, "commit-tree", tree, "-p", source, "-m", "Update submodules")
                        await git_merge._move_to(r.folder, linked)
                        source = j.sources[key] = linked
                after = await git_merge.join(r.path, before, source, f"Merge {r.name} into {target}")
            except git_merge.Clash:
                j.clash_repos.append(key)
                raise
            findings = await self.keeper.lander.branch_findings(
                r.path, before, after, scrub=lambda text: self.keeper._scrub_text(session.id, text)
            )
            if findings and (any(f.clear for f in findings) or j.reviewed.get(key) != [f.id for f in findings]):
                j.errors[key] = words.TEST_REVIEW
                raise GitProblem(words.TEST_REVIEW)
            j.prepared_merges[key] = after
            j.manifests[key] = await git_multi.build_manifest(r.path, before, after)
            place = await git_merge._folder_on(r.path, target)
            if r.parent_repo_id and await ask(r.path, "symbolic-ref", "-q", "HEAD") is None:
                if await tip_of(r.path, "HEAD") != before:
                    raise GitProblem(words.NOT_OFFERED)
                j.detached[key] = before
                place = r.path
            if await self._state(r, j) != "not_merged":
                raise GitProblem(words.NOT_OFFERED)
            hooks[key] = {}
            if place:
                opts = await self.keeper.git_options(session.id, place, git_work.MERGE_HOOKS)
                hooks[key] = opts.get("approved_hooks", {})
                if hooks[key]:
                    await git_work.check_incoming_hooks(place, after, git_work.MERGE_HOOKS, **opts)
            await git_work.refuse_keys_in(r.folder, before, after)
            self.show(j, "check", r.name)
            try:
                await self.keeper.lander._run_branch_guard(r.path, before, after)
                await self.keeper.lander._run_branch_checks(after, r.path, session.sandbox_policy)
            except GitProblem:
                j.failed_check_repos.append(key)
                raise
            if r.parent_repo_id:
                if await do(r.path, "rev-parse", f"{after}^{{tree}}") != await do(r.path, "rev-parse", f"{source}^{{tree}}"):
                    raise GitProblem(words.BATCH_FILES_CHANGED)
                await git_merge._move_to(r.folder, after)
                j.sources[key] = after
        for r in repos:
            if await tip_of(r.path, f"refs/heads/{j.targets[r.id]}") != j.before_target_tips[r.id]:
                raise git_merge.Moved
            facts = await self.keeper.repo_facts(r)
            if facts.tip != j.sources[r.id] or facts.open_files or facts.tree != await do(r.folder, "rev-parse", "HEAD^{tree}"):
                raise GitProblem(words.BATCH_FILES_CHANGED)
        return hooks

    async def apply(self, r: RepoRecord, j: Journal, hooks: dict[str, str]) -> None:
        key = r.id
        target = j.targets[key]
        ref = f"refs/heads/{target}"
        before, after = j.before_target_tips[key], j.prepared_merges[key]
        place = await git_merge._folder_on(r.path, target)
        hook_args = _NO_HOOKS
        if place or key in j.detached:
            root = place or r.path
            hook_args = await git_work.hooks_args(root, git_work.MERGE_HOOKS, approved_hooks=hooks)
            if not hook_args:
                await git_work.check_incoming_hooks(root, after, git_work.MERGE_HOOKS, approved_hooks=hooks)
        if place:
            if key in j.detached or (await git_merge._is_busy(place) or await ask(place, "symbolic-ref", "HEAD") != ref
                    or await tip_of(place, "HEAD") != before):
                raise git_merge.Moved
            await git_merge._move_to(place, after, hook_args=hook_args, expected_tip=before, expected_ref=ref)
        else:
            await do(r.path, *_NO_HOOKS, "update-ref", ref, after, before)
            if key in j.detached:
                if await ask(r.path, "symbolic-ref", "-q", "HEAD") is not None or await tip_of(r.path, "HEAD") != before:
                    raise git_merge.Moved
                await git_merge._move_to(r.path, after, hook_args=hook_args, expected_tip=before)
        if await tip_of(r.path, ref) != after:
            raise git_merge.Moved
