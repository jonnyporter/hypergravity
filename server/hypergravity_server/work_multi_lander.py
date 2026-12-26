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

from . import git_merge, git_multi, git_work, words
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

    async def _revert(self, repos: list[RepoRecord], j: Journal) -> None:
        for r in reversed(repos):
            key = r.id
            if key not in j.applied_repos:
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
        if (not j or j.landing_id != landing_id or j.phase != ("partial" if only_safe else "landed")
                or any(v in ("pushed", "unknown") for v in j.push_results.values())):
            raise GitProblem(words.NOT_OFFERED)
        repos = [r for r in writable(record) if r.id in j.repos]
        async with self.locked(repos):
            if self.latest.get(sid) is not j or len(repos) != len(j.repos):
                raise GitProblem(words.NOT_OFFERED)
            j = j.model_copy(deep=True)
            await self.inspect(repos, j)
            safe = {key: j.prepared_merges[key] for key in j.applied_repos}
            if (not safe or any(tips.get(k) != v for k, v in safe.items())
                    or not only_safe and (len(safe) != len(repos) or set(tips) != set(safe))):
                raise GitProblem(words.NOT_OFFERED)
            await self.save(j, "applying")
            await self._revert(repos, j)
            await self.finish(record, j)

    def record(self, sid: str) -> WorkRecord:
        record = self.keeper.record_of(sid)
        if (not record or len(record.repos) < 2 or sid in self.tasks or self.keeper.is_paused(sid)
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
        self, session: SessionSummary, expected: dict[str, Expected], messages: dict[str, str]
    ) -> None:
        sid = session.id
        if sid in self._starting:
            raise GitProblem(words.NOT_OFFERED)
        self._starting.add(sid)
        try:
            await self._start(session, expected, messages)
        finally:
            self._starting.discard(sid)

    async def _start(
        self, session: SessionSummary, expected: dict[str, Expected], messages: dict[str, str]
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
        for r in repos:
            assert r.facts and r.facts.target and r.facts.target_tip and r.facts.tip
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
        try:
            async with self.locked(repos):
                for r in repos:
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
                    await self.inspect(repos, j)
                    await self._revert(repos, j)
                    return
                self.show(j, "prove")
                await self._prove(repos, j)
        except (asyncio.CancelledError, Exception) as exc:
            logger.info("Merge stopped (%s)", type(exc).__name__)
            if not (j.errors or j.clash_repos or j.failed_check_repos):
                j.errors[r.id] = words.NOT_OFFERED
            if j.phase in ("applying", "proving"):
                await self.inspect(repos, j)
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
            str(Path(r.path).relative_to(parent.path)): tips[r.id]
            for r in repos if r.parent_repo_id == parent.id
        }

    async def prepare(self, session: SessionSummary, repos: list[RepoRecord], j: Journal) -> dict[str, dict[str, str]]:
        hooks = {}
        j.prepared_merges.clear()
        j.manifests.clear()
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
