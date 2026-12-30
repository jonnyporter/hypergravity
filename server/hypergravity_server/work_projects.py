"""A whole project: what is on its way into main, what runs there, and what a person has chosen for it.

To look at everything in a large repository takes up to a minute. Nobody waits for that: what was
seen the last time is shown and said to be looked at, and whoever wants the rest asks again.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

from . import copy_packages, copy_setup, multi_repos, no_project, words
from .projects import ProjectRepo, ProjectRepoChoice, SavedView
from .agents.programs import search_path
from .starting import find_program
from .db import utc_now
from .engine import Engine, EngineGone, EngineProblem
from .files.hiding import has_secret
from .files.net import combine_values, get_global_values
from .git_run import GitProblem, ask, do, run
from .models import SolvedPlace
from .git_work import _HOST_CLI, _host_of, _plain_remote, _remote_of, current_branch, project_of, takes_pull_requests
from .project_config import read_t3_config
from .outcomes import load_project_values
from . import host_keys
from .hosts import ADAPTERS
from .projects import MAX_ROUNDS, HostBinding, Project, Projects, clamp_rounds
from .work_checks import CheckProblem, ListedCheck, WrittenCheck
from .work_cleaner import auto_trash_at
from .work_landing import MergeQueue

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

# How long an answer waits for a new look at the project.
_WAIT = 2.5
# After a new commit, a new branch or a change in a file of a session it is looked at again, but in
# a large project not all the time. Without any of these after half a minute.
_PAUSE_TIMES = 2.0
_PAUSE, _LONG_PAUSE_TIMES = 30.0, 6.0
_LOOK_LIMIT = 60
_MAX_ALLOWED_COMMAND_CHARS = 200


def _validate_allowed_command(command: str) -> str:
    if not isinstance(command, str) or not command:
        raise ValueError("Command cannot be empty.")
    if command != command.strip():
        raise ValueError("Command cannot have leading or trailing spaces.")
    if "\n" in command or "\r" in command:
        raise ValueError("Command must be a single line.")
    if len(command) > _MAX_ALLOWED_COMMAND_CHARS:
        raise ValueError("Command is too long.")
    if "(hidden:" in command or has_secret(command):
        raise ValueError(words.ALWAYS_ALLOWED_HAS_SECRET)
    return command


_HOST_AUTH_TIMEOUT = 5.0
_LOGGED_IN_RE = re.compile(r"logged in to (\S+) (?:account|as) ([^\s()'\"`]+)", re.IGNORECASE)


UNVERIFIED_STARTED_PREFIX = "approx:"


def matches_launch(program: Program, folder: str, stamp: str) -> bool:
    """The fallback timestamp was taken just after spawn. Never adopt a later PID reuse."""
    try:
        launched = datetime.fromisoformat(stamp.removeprefix(UNVERIFIED_STARTED_PREFIX))
        started = datetime.fromisoformat(program.started_at)
        delay = (launched - started).total_seconds()
    except (ValueError, TypeError):
        return False
    return 0 <= delay <= 2 and os.path.realpath(program.folder) == os.path.realpath(folder)


class ProjectForbidden(RuntimeError):
    """A project action refused for this folder."""


class ProjectRow(BaseModel):
    """A folder with sessions, and how many of them are in each state."""

    path: str
    name: str
    missing: bool = False
    pinned: bool = False
    archived: bool = False
    needs_you: int = 0
    ready: int = 0
    working: int = 0
    done: int = 0
    updated_at: str = ""


class Commit(BaseModel):
    commit: str
    title: str
    author: str
    at: str
    added: int | None = None
    removed: int | None = None


class PieceClash(BaseModel):
    piece: str
    title: str
    files: list[str]


class Piece(BaseModel):
    """One piece of work on its way into main."""

    solved: list[SolvedPlace] = Field(default_factory=list)
    taken_back: list[SolvedPlace] = Field(default_factory=list)

    id: str
    kind: Literal["branch", "folder", "stash", "saved", "dropped", "direct"]
    title: str
    note: str
    stage: Literal["lost", "committed", "working", "unclear", "landed"]
    # Nobody works on it, for example a stash, or a copy whose work is in main.
    lies_around: bool
    # The session that it is the work of.
    session: str | None = None
    agent: str | None = None
    branch: str | None = None
    folder: str | None = None
    # Another piece changes the same lines.
    clash: PieceClash | None = None
    # Files that clash with the target branch, from the session's last check.
    main_clash: list[str] = Field(default_factory=list)
    commits: int = 0
    open_files: int = 0
    lost_lines: int = 0
    landed_at: str | None = None
    auto_trash_at: str | None = None
    tip: str | None = None
    is_complete: bool = True


class LostLines(BaseModel):
    path: str
    line: int | None = None
    lines: list[str]
    # How many more there are in the same place.
    more_lines: int = 0
    # The work deleted these lines, and they are there again.
    is_back: bool = False
    lost_in: Commit | None = None


class PieceInFull(BaseModel):
    id: str
    state: Literal["nothing", "open", "arrived", "lost", "unclear"]
    branch: str | None = None
    folder: str | None = None
    # The newest first.
    commits: list[Commit]
    lost: list[LostLines]
    landed_by: Commit | None = None
    # Files that clash with main. `None` when nobody could try.
    clash: list[str] | None = None
    files: int | None = None
    added: int | None = None
    removed: int | None = None
    open_files: int | None = None
    behind: int | None = None
    is_complete: bool = True


class Program(BaseModel):
    """Something that runs in a folder of a project, with everything that it started."""

    pid: int
    # Goes with `pid`, since numbers are given again.
    started_at: str
    seconds: int
    name: str
    command: str
    folder: str
    project: str
    # The session in whose copy it runs.
    session: str | None = None
    repo_id: str | None = None
    ports: list[int]
    # Percent of one core, and bytes.
    cpu: float
    memory: int
    is_agent: bool
    is_left_over: bool
    runs_away: bool
    note: str | None = None


class StopRequest(BaseModel):
    pid: int
    started_at: str = Field(max_length=40)
    force: bool = False


class Stopped(BaseModel):
    has_ended: bool
    line: str


class ProjectHost(BaseModel):
    kind: Literal["github", "gitlab", "forgejo", "bitbucket"] | None = None
    cli: str | None = None
    signed_in: bool = False
    account: str | None = None
    accounts: list[str] = Field(default_factory=list)


class ProjectChange(HostBinding):
    copy_folders: list[str] | None = Field(default=None, max_length=32)
    save_view: SavedView | None = None
    forget_view: SavedView | None = None
    repos: list[ProjectRepoChoice] | None = Field(default=None, max_length=200)
    @field_validator("tracker_kind")
    @classmethod
    def _tracker(cls, value: str | None) -> str | None:
        if value is not None and (value not in ADAPTERS or not ADAPTERS[value].supports_issues):
            raise ValueError(host_keys.INVALID)
        return value

    @field_validator("host_url", "tracker_url")
    @classmethod
    def _origin(cls, value: str | None) -> str | None:
        if value is not None:
            host_keys.origin(value)
        return value or None

    @field_validator("tracker_project", "host_account", "tracker_account")
    @classmethod
    def _account(cls, value: str | None) -> str | None:
        if value and (not re.fullmatch(r"[\w][\w.@/-]{0,199}", value) or not host_keys.safe(value)):
            raise ValueError(host_keys.INVALID)
        return value or None

    # These count from now on, and no others. The same as `trust` in a session.
    checks: list[str | WrittenCheck] | None = Field(default=None, max_length=50)
    checks_by_itself: bool | None = None
    rounds: int | None = None
    lands_by: Literal["merge", "pull_request"] | None = None
    # Commands that are to be asked about again.
    no_longer_allowed: list[str] | None = Field(default=None, max_length=1000)
    # Exact commands allowed without asking in this project.
    add_always_allowed: list[str] | None = Field(default=None, max_length=1000)

    @field_validator("add_always_allowed")
    @classmethod
    def _check_add_always_allowed(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [_validate_allowed_command(command) for command in value]
    auto_trash_hours: int | None = None
    strip_agent_names: bool | None = None
    pinned: bool | None = None
    archived: bool | None = None
    fetch_before_merge: bool | None = None
    revoke_hooks: list[str] | Literal["all"] | None = None

    @field_validator("rounds", mode="before")
    @classmethod
    def _reject_bool_rounds(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("rounds must be an integer")
        return value

    @field_validator("rounds")
    @classmethod
    def _clamp_rounds(cls, value: int | None) -> int | None:
        return None if value is None else clamp_rounds(value)

    @field_validator("auto_trash_hours", mode="before")
    @classmethod
    def _valid_auto_trash_hours(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("auto_trash_hours must be None or an integer >= 1")
        return value

    @field_validator("host_account", mode="before")
    @classmethod
    def _clean_host_account(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("host_account must be a string or None")
        return value.strip() or None


class ProjectPicture(HostBinding):
    saved_views: list[SavedView] = Field(default_factory=list)
    repos: list[ProjectRepo] = Field(default_factory=list)
    discovered_repos: list[ProjectRepo] = Field(default_factory=list)
    path: str
    name: str
    has_git: bool
    # Where all the work goes, usually main.
    target: str | None = None
    headline: str
    detail: str | None = None
    # What is lost comes first, then what is on its way, then what arrived, the newest first.
    pieces: list[Piece] = Field(default_factory=list)
    # Older ones that arrived and are not listed.
    more_landed: int = 0
    last_merge: Commit | None = None
    # It is looked at right now, so there will be more in a moment.
    is_looking: bool = False
    looked_at: str | None = None
    # Not everything could be compared in time.
    is_complete: bool = True
    programs: list[Program] = Field(default_factory=list)
    running_problem: str | None = None
    web_pages: list[str] = Field(default_factory=list)
    checks: list[ListedCheck] = Field(default_factory=list)
    checks_by_itself: bool = True
    rounds: int = MAX_ROUNDS
    lands_by: Literal["merge", "pull_request"] = "merge"
    # Whether pull requests can be made here.
    takes_requests: bool = False
    always_allowed: list[str] = Field(default_factory=list)
    allowed_since: dict[str, float] = Field(default_factory=dict)
    default_env_mode: Literal["copy", "folder"] | None = None
    merge_queue: MergeQueue = Field(default_factory=MergeQueue)
    auto_trash_hours: int | None = 24
    strip_agent_names: bool = False
    pinned: bool = False
    archived: bool = False
    copy_folders: list[str] = Field(default_factory=list)
    checkpoint_ignored: list[str] = Field(default_factory=list)
    fetch_before_merge: bool = True
    host: ProjectHost = Field(default_factory=ProjectHost)


@dataclass
class _Seen:
    """What the engine said about a project the last time."""

    answer: dict[str, Any] | None = None
    problem: str | None = None
    mark: tuple[Any, ...] = ()
    at: str | None = None
    ended: float = float("-inf")
    took: float = 0.0
    look: asyncio.Task[None] | None = None

    @property
    def is_looking(self) -> bool:
        return self.look is not None and not self.look.done()


class WorkProjects:
    def __init__(self, agent: AgentRunner, engine: Engine, projects: Projects, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._engine = engine
        self._chosen = projects
        self._keeper = keeper
        self._seen: dict[str, _Seen] = {}
        self._one_at_a_time = asyncio.Lock()

    async def listed(self) -> list[ProjectRow]:
        """Those with something for a person first, then the one that was used last."""
        rows: dict[str, ProjectRow] = {}
        for session in await self._agent.db.list_sessions():
            if no_project.is_without(self._agent.db.db_path, session):
                continue
            path = self._keeper.project_of(session)
            row = rows.setdefault(path, ProjectRow(path=path, name=Path(path).name))
            state = self._keeper.work_for(self._agent.with_status(session)).state
            setattr(row, state, getattr(row, state) + 1)
            row.updated_at = max(row.updated_at, session.updated_at)
        missing = await asyncio.to_thread(lambda: {path for path in rows if not os.path.isdir(path)})
        for row in rows.values():
            row.missing = row.path in missing
            chosen = self._chosen.of(row.path)
            row.pinned, row.archived = chosen.pinned, chosen.archived
        newest = sorted(rows.values(), key=lambda row: row.updated_at, reverse=True)
        return sorted(newest, key=lambda row: (row.archived, not row.needs_you, not row.pinned, not row.ready, not row.working))

    async def picture(self, path: str, *, wait: float = _WAIT) -> ProjectPicture:
        root = await project_of(path)
        seen, chosen = self._seen.setdefault(root, _Seen()), self._chosen.of(root)
        has_git, tip = await asyncio.gather(
            ask(root, "rev-parse", "--git-dir"), ask(root, "rev-parse", "--verify", "-q", "HEAD")
        )
        if tip and self._engine.is_there:
            await self._look_if_needed(root, seen, wait)

        async def running_here() -> tuple[list[Program], str | None]:
            try:
                return await self.running_strict([root]), None
            except EngineProblem as exc:
                return [], str(exc)

        (programs, problem), checks, takes_requests, host, web_pages, t3_cfg = await asyncio.gather(
            running_here(),
            self._checks(root),
            takes_pull_requests(root, host_kind=chosen.host_kind),
            self._host(root, chosen),
            asyncio.to_thread(_web_pages, root),
            asyncio.to_thread(read_t3_config, root),
        )
        default_env_mode = (
            t3_cfg.default_env_mode
            if t3_cfg.default_env_mode is not None
            else chosen.default_env_mode
        )
        picture = ProjectPicture(
            **chosen.model_dump(include=set(HostBinding.model_fields)),
            path=root, name=Path(root).name, has_git=has_git is not None, headline=words.NO_GIT_HERE,
            programs=programs, running_problem=problem,
            web_pages=web_pages, checks=checks, checks_by_itself=chosen.checks_by_itself, rounds=chosen.rounds, lands_by=chosen.lands_by,
            takes_requests=takes_requests, always_allowed=chosen.always_allowed, default_env_mode=default_env_mode,
            allowed_since={cmd: chosen.allowed_since[cmd] for cmd in chosen.always_allowed if cmd in chosen.allowed_since},
            auto_trash_hours=chosen.auto_trash_hours, strip_agent_names=chosen.strip_agent_names,
            saved_views=chosen.saved_views,
            pinned=chosen.pinned, archived=chosen.archived,
            copy_folders=chosen.copy_folders,
            checkpoint_ignored=chosen.checkpoint_ignored,
            fetch_before_merge=chosen.fetch_before_merge, host=host,
        )  # fmt: skip
        picture.repos = chosen.repos
        try:
            discovered = await multi_repos.discover_repos(root, existing=chosen.repos)
            if len(discovered) > 1 or chosen.repos:
                picture.discovered_repos = discovered
        except (multi_repos.RepoError, GitProblem, OSError):
            pass
        if has_git is None:
            if picture.repos:
                picture.headline = words.selected_repositories(len(picture.repos))
            return picture
        if not tip or not self._engine.is_there:
            picture.is_complete = not tip
            picture.headline = words.NOTHING_COMMITTED_HERE if not tip else words.LOOKS_AT_NOTHING
            return picture
        picture.is_looking, picture.looked_at = seen.is_looking, seen.at
        if seen.answer is None:
            picture.is_complete = False
            picture.headline = words.LOOKS_AT_PROJECT if seen.is_looking else words.LOOKS_AT_NOTHING
            picture.detail = None if seen.is_looking else seen.problem
            picture.merge_queue = await self._keeper.lander.queue_picture(root, target=self._target_of(root))
            return picture
        answer = seen.answer
        picture.target, picture.more_landed = answer["target"], answer["more_landed"]
        picture.is_complete = answer["is_complete"]
        picture.last_merge = Commit(**answer["last_merge"]) if answer.get("last_merge") else None
        picture.pieces = self._pieces(root, answer, chosen)
        picture.merge_queue = await self._keeper.lander.queue_picture(root, target=picture.target)
        lost = sum(piece.stage == "lost" for piece in picture.pieces)
        open_ones = sum(piece.stage in ("lost", "committed", "working") and not piece.lies_around for piece in picture.pieces)
        if any(piece.stage == "unclear" or not piece.is_complete for piece in picture.pieces):
            picture.is_complete = False
        if open_ones or lost:
            picture.headline = words.on_their_way(max(open_ones, lost), lost, picture.target)
        elif not picture.is_complete:
            picture.headline = words.PIECE_IS_UNCLEAR
        else:
            picture.headline = words.everything_is_in(picture.target)
        picture.detail = words.arrived_this_week(answer["landed_this_week"], picture.target)
        return picture

    async def piece(self, path: str, id: str) -> PieceInFull:
        root = await project_of(path)
        # Only the session knows where its work began, when parts of it went into main at different times.
        folder = id.removeprefix("worktree:")
        record = next((record for record in self._keeper.records_in(root).values() if record.is_copy and record.root == folder), None)
        given = {"target": record.target, "from": record.start} if record else {"target": self._target_of(root)}
        return PieceInFull(**await self._engine.ask("piece", path=root, piece=id, limit=90, **given))

    async def init(self, path: str) -> ProjectPicture:
        """Starts an empty Git repository in `path` without creating a commit."""
        resolved = Path(path).resolve()
        if Path.home().resolve().is_relative_to(resolved):
            raise ProjectForbidden(words.CANNOT_INIT_HERE)
        if await ask(str(resolved), "rev-parse", "--git-dir") is not None:
            raise GitProblem(words.ALREADY_HAS_GIT)
        default_branch = await ask(str(resolved), "config", "--get", "init.defaultBranch")
        await do(str(resolved), *(["init", "-q"] if default_branch else ["init", "-q", "-b", "main"]))
        root = str(resolved)
        prefix = root.rstrip(os.sep) + os.sep
        for key in [key for key in self._seen if key == root or key.startswith(prefix)]:
            if key == root or not os.path.isdir(key) or await project_of(key) == root:
                self._seen.pop(key, None)
        await self._keeper.refresh_project(root)
        return await self.picture(root, wait=0)

    async def archive_missing(self, path: str, archived: bool) -> ProjectPicture | None:
        # No file operations or new paths. Only change a listed folder's archive flag.
        row = next((row for row in await self.listed() if row.path == path and row.missing), None)
        if row is None:
            return None
        chosen = await self._chosen.update(path, lambda current: current.model_copy(update={"archived": archived}))
        self._keeper.tell_project(path)
        return ProjectPicture(path=path, name=row.name, has_git=False, headline=words.NO_SUCH_FOLDER,
                              is_complete=False, pinned=chosen.pinned, archived=chosen.archived)

    async def change(self, path: str, wanted: ProjectChange) -> ProjectPicture:
        root = await project_of(path)
        repos = None
        if wanted.repos is not None:
            try:
                repos = await multi_repos.apply_repo_choices(root, wanted.repos, existing=self._chosen.of(root).repos)
            except multi_repos.RepoPathError as exc:
                raise ProjectForbidden(words.NO_KNOWN_PROJECT) from exc
            except multi_repos.RepoError as exc:
                raise GitProblem(words.NOT_OFFERED) from exc
        if wanted.checks is not None:
            await self._keeper.checker.choose_in(root, root, wanted.checks)
        values: dict[str, Any] = wanted.model_dump(
            include={"checks_by_itself", "lands_by", "rounds", "strip_agent_names", "fetch_before_merge", "pinned", "archived"},
            exclude_none=True,
        )
        if wanted.copy_folders is not None:
            secrets = combine_values(await load_project_values(root, path), get_global_values())
            for name in wanted.copy_folders:
                place = os.path.join(root, *name.split("/"))
                if (not copy_packages.allowed(name) or (secrets and secrets.out_of(name) != name)
                        or os.path.realpath(place) != place
                        or await ask(root, "check-ignore", "-q", "--", name + "/") != ""):
                    raise CheckProblem(words.NOT_OFFERED)
            values["copy_folders"] = list(dict.fromkeys(wanted.copy_folders))
        binding = wanted.model_dump(include=set(HostBinding.model_fields), exclude_unset=True)
        if binding:
            local = await load_project_values(root, path)
            if local and any(v and local.out_of(v) != v for v in binding.values()):
                raise CheckProblem(host_keys.INVALID)
            values.update(binding)
        if "auto_trash_hours" in wanted.model_fields_set:
            values["auto_trash_hours"] = wanted.auto_trash_hours
        if repos is not None:
            values["repos"] = repos
        removed = set(wanted.no_longer_allowed or ())
        added: list[str] = []
        if wanted.add_always_allowed:
            for command in wanted.add_always_allowed:
                try:
                    added.append(_validate_allowed_command(command))
                except ValueError as exc:
                    raise CheckProblem(str(exc)) from exc
            copy_folders = [
                record.folder
                for record in self._keeper.records_in(root).values()
                if record.is_copy and os.path.isdir(record.folder)
            ]
            project_values = await load_project_values(root, path, *copy_folders)
            combined_values = combine_values(project_values, get_global_values())
            if combined_values is not None:
                for command in added:
                    scrubbed = combined_values.out_of(command)
                    if scrubbed != command or "(hidden:" in scrubbed:
                        raise CheckProblem(words.ALWAYS_ALLOWED_HAS_SECRET)
            from .work_details import command_at_stake

            if await asyncio.to_thread(lambda: any(command_at_stake(cmd, root) for cmd in added)):
                raise CheckProblem(words.NOT_OFFERED)
        view = wanted.save_view or wanted.forget_view
        if wanted.save_view:
            query = wanted.save_view.query
            folders = [r.folder for r in self._keeper.records_in(root).values() if r.is_copy and os.path.isdir(r.folder)]
            secrets = combine_values(await load_project_values(root, path, *folders), get_global_values())
            if has_secret(query) or "(hidden:" in query or (secrets and secrets.out_of(query) != query):
                raise CheckProblem(words.NOT_OFFERED)
            if wanted.forget_view or (not query and wanted.save_view.scope == "issues"):
                raise CheckProblem(words.NOT_OFFERED)
        if values or removed or added or wanted.revoke_hooks is not None or view:
            def mutate(current: Project) -> Project:
                updates = dict(values)
                if view:
                    saved = [item for item in current.saved_views if item != view]
                    if wanted.save_view:
                        if len(saved) >= 50:
                            raise CheckProblem(words.NOT_OFFERED)
                        saved.insert(0, view)
                    updates["saved_views"] = saved
                if removed or added:
                    current = current.with_commands(added, removed)
                if wanted.revoke_hooks == "all":
                    updates["approved_hooks"] = {}
                elif wanted.revoke_hooks:
                    revoked_hooks = set(wanted.revoke_hooks)
                    updates["approved_hooks"] = {
                        name: sha for name, sha in current.approved_hooks.items() if name not in revoked_hooks
                    }
                changed = current.model_copy(update=updates)
                for prefix in ("host", "tracker"):
                    if not any(name.startswith(prefix + "_") for name in binding):
                        continue
                    kind = getattr(current, prefix + "_kind")
                    url = getattr(changed, prefix + "_url")
                    account = getattr(changed, prefix + "_account")
                    previous_url = getattr(current, prefix + "_url")
                    previous_account = getattr(current, prefix + "_account")
                    if not kind or (previous_url, previous_account) == (url, account):
                        continue
                    try:
                        host_keys.keys.changed(kind, url, account)
                    except (host_keys.KeychainError, OSError):
                        raise CheckProblem(host_keys.LOCKED) from None
                return changed

            await self._chosen.update(root, mutate)
            self._keeper.tell_project(root)
        return await self.picture(path, wait=0)

    # What runs

    async def running_strict(self, projects: list[str] | None = None) -> list[Program]:
        """Like `running`, but raises `EngineProblem` when the engine is absent or fails."""
        folders = await self._folders(projects)
        if not folders:
            return []
        if not self._engine.is_there:
            raise EngineGone(words.NO_ENGINE)
        answer = await self._engine.ask("running", paths=list(folders), limit=20)
        return self._programs(answer, folders)

    async def running(self, projects: list[str] | None = None) -> list[Program]:
        """In these projects, or in all that have sessions. Without the agents of the sessions, since
        those say themselves that they work."""
        try:
            return await self.running_strict(projects)
        except EngineProblem:
            return []

    def _programs(
        self, answer: dict[str, Any], folders: dict[str, tuple[str, str | None]]
    ) -> list[Program]:
        found = []
        for entry in answer["programs"]:
            project, session = folders[entry["folder"]]
            note = words.LEFT_OVER if entry["is_left_over"] else None
            if note is None and entry["runs_away"]:
                note = words.uses_much(round(entry["cpu"] / 100, 1), round(entry["memory"] / 1024**3, 1))
            record = self._keeper.record_of(session) if session else None
            repos = record.repos if record else self._chosen.of(project).repos
            rid = next((r.id for r in repos if entry["folder"] in (r.path, getattr(r, "folder", None))), None)
            found.append(Program(**entry, project=project, session=session, note=note, repo_id=rid))
        return found

    async def stop(self, wanted: StopRequest) -> Stopped:
        from .preview.proxy import invalidate_port_cache

        invalidate_port_cache(self)
        folders = await self._folders(None)
        if wanted.started_at.startswith(UNVERIFIED_STARTED_PREFIX):
            rows = [
                row
                for row in await self._agent.db.list_running_actions()
                if row.pid == wanted.pid and row.started_at == wanted.started_at
            ]
            if not rows:
                return Stopped(has_ended=True, line=words.HAD_ENDED)
            row = rows[0]
            programs = await self.running_strict(None)
            matched = next(
                (
                    prog
                    for prog in programs
                    if prog.pid == wanted.pid and matches_launch(prog, row.folder, row.started_at)
                ),
                None,
            )
            if matched is None:
                await self._agent.db.delete_running_action(row.id)
                return Stopped(has_ended=True, line=words.HAD_ENDED)
            payload = wanted.model_copy(update={"started_at": matched.started_at})
            try:
                answer = await self._engine.ask(
                    "stop", paths=list(folders), limit=30, **payload.model_dump()
                )
            except EngineProblem as exc:
                if exc.why == "not_running":
                    await self._agent.db.delete_running_action(row.id)
                    return Stopped(has_ended=True, line=words.HAD_ENDED)
                raise
            if not answer["has_ended"]:
                await self._agent.db.save_running_action(
                    id=row.id,
                    project=row.project,
                    session_id=row.session_id,
                    folder=row.folder,
                    action_id=row.action_id,
                    name=row.name,
                    command=row.command,
                    preview_url=row.preview_url,
                    pid=row.pid,
                    started_at=matched.started_at,
                    created_at=row.created_at,
                )
                return Stopped(has_ended=False, line=words.does_not_end(answer["name"]))
            await self._agent.db.delete_running_action(row.id)
            await self._agent.db.delete_running_action_by_pid(wanted.pid, matched.started_at)
        else:
            try:
                answer = await self._engine.ask(
                    "stop", paths=list(folders), limit=30, **wanted.model_dump()
                )
            except EngineProblem as exc:
                if exc.why == "not_running":
                    await self._agent.db.delete_running_action_by_pid(wanted.pid, wanted.started_at)
                    return Stopped(has_ended=True, line=words.HAD_ENDED)
                raise
            if not answer["has_ended"]:
                return Stopped(has_ended=False, line=words.does_not_end(answer["name"]))
            await self._agent.db.delete_running_action_by_pid(wanted.pid, wanted.started_at)
        taken = [port for port in answer["ports"] if not port["is_free"]]
        if taken:
            line = words.ended_but_port_is_used(answer["name"], taken[0]["port"], taken[0].get("held_by") or "")
        else:
            line = words.has_ended(answer["name"], [port["port"] for port in answer["ports"]])
        return Stopped(has_ended=True, line=line)

    async def _folders(self, projects: list[str] | None) -> dict[str, tuple[str, str | None]]:
        """Every folder of the projects, with its project and the session that has it as its copy."""
        found: dict[str, tuple[str, str | None]] = {path: (path, None) for path in projects or ()}
        for session in await self._agent.db.list_sessions(include_deleted=True):
            project = self._keeper.project_of(session)
            if projects is None or project in projects:
                found.setdefault(project, (project, None))
                if session.is_in_copy:
                    found[session.workspace_path] = (project, session.id)
                    if record := self._keeper.record_of(session.id):
                        for r in record.repos:
                            if r.folder:
                                found[r.folder] = (project, session.id)
                            found.setdefault(r.path, (project, None))
        for action in await self._agent.db.list_running_actions():
            if projects is None or action.project in projects:
                found.setdefault(action.folder, (action.project, action.session_id))
        for project, seen in self._seen.items():
            for piece in (seen.answer or {}).get("pieces", ()) if project in found else ():
                if folder := piece.get("folder"):
                    found.setdefault(folder, (project, None))
        target_projects = (
            set(projects) if projects is not None else {project for project, _ in found.values()}
        )
        for proj in target_projects:
            if not os.path.isdir(proj):
                continue
            raw_copies = await copy_setup._project_copies(os.path.realpath(proj))
            if raw_copies is None:
                continue
            _, copy_map = raw_copies
            for copy_real in copy_map.values():
                found.setdefault(copy_real, (proj, None))
        # Everything that a person has open runs somewhere below the home folder.
        home = Path.home()
        return {folder: whose for folder, whose in found.items() if not home.is_relative_to(folder)}

    # What is on its way

    async def _look_if_needed(self, root: str, seen: _Seen, wait: float) -> None:
        if not seen.is_looking:
            age = time.monotonic() - seen.ended
            is_old = age > max(_PAUSE, seen.took * _LONG_PAUSE_TIMES)
            if is_old or (age > seen.took * _PAUSE_TIMES and await self._mark(root) != seen.mark):
                seen.look = self._keeper.in_background(self._look(root, seen))
        if seen.look is not None and wait:
            await asyncio.wait([seen.look], timeout=wait)

    async def _look(self, root: str, seen: _Seen) -> None:
        async with self._one_at_a_time:
            began, seen.mark = time.monotonic(), await self._mark(root)
            try:
                seen.answer = await self._engine.ask(
                    "project", path=root, target=self._target_of(root), seconds=_LOOK_LIMIT, limit=_LOOK_LIMIT * 2
                )
                seen.problem = None
            except EngineProblem as exc:
                seen.answer = None
                seen.problem = str(exc)
            seen.ended, seen.at = time.monotonic(), utc_now()
            seen.took = seen.ended - began

    async def _mark(self, root: str) -> tuple[Any, ...]:
        """Is another one after a commit, a new branch, a stash, or a change in the files of a session."""
        refs, folders = await asyncio.gather(
            ask(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/stash"),
            ask(root, "worktree", "list", "--porcelain"),
        )
        trees = [(id, record.facts.tree) for id, record in self._keeper.records_in(root).items() if record.facts]
        return refs, folders, tuple(trees)

    def _target_of(self, root: str) -> str | None:
        """Where the copies of most sessions go. Otherwise the engine finds the usual one."""
        targets = Counter(record.target for record in self._keeper.records_in(root).values() if record.target)
        return targets.most_common(1)[0][0] if targets else None

    def _pieces(self, root: str, answer: dict[str, Any], chosen: Project | None = None) -> list[Piece]:
        settings = chosen if chosen is not None else self._chosen.of(root)
        sessions = self._sessions_of(root)
        tips = self._merged_tips(root)
        records = self._keeper.records_in(root)
        titles: dict[str, str] = {}
        pieces = []
        for entry in answer["pieces"]:
            session = (
                sessions.get(entry.get("folder") or "")
                or sessions.get(entry.get("branch") or "")
                or (tips.get(entry.get("tip") or "") if entry["kind"] == "branch" else None)
            )
            record = records.get(session) if session else None
            main_clash = (
                list(record.facts.clash)
                if record is not None
                and record.facts is not None
                and record.facts.clash
                and entry["kind"] not in ("stash", "saved", "dropped")
                and entry["stage"] in ("committed", "working")
                and record.facts.target == answer["target"]
                else []
            )
            live = self._keeper.live(session) if session else None
            title = live.title if live and not live.unnamed else ""
            if not title:
                title = entry.get("title") or _title(entry, answer["target"])
            titles[entry["id"]] = title
            is_over = entry["stage"] == "landed" and entry["id"].startswith(("worktree:", "branch:")) and entry.get("folder") != root
            lies_around = is_over or entry["kind"] in ("stash", "saved", "dropped")
            trash_deadline = (
                auto_trash_at(
                    entry.get("landed_at") or (record.facts.landed.at if record.facts is not None else None),
                    settings.auto_trash_hours,
                )
                if lies_around
                and entry["stage"] == "landed"
                and entry["id"].startswith("worktree:")
                and record is not None
                and record.is_copy
                and record.facts is not None
                and record.facts.is_in_main
                and record.facts.landed.is_complete
                and record.facts.landed.missing == 0
                else None
            )
            known = {
                key: value for key, value in entry.items()
                if key in Piece.model_fields and key not in ("title", "clash", "main_clash", "auto_trash_at")
            }
            pieces.append(
                Piece(
                    **known, title=title, note=_note(entry, answer["target"]),
                    lies_around=lies_around, session=session, main_clash=main_clash,
                    auto_trash_at=trash_deadline,
                    solved=record.solved if record else [], taken_back=record.taken_back if record else [],
                )
            )
        for piece, entry in zip(pieces, answer["pieces"], strict=True):
            if (clash := entry.get("clash")) and clash["piece"] in titles:
                piece.clash = PieceClash(piece=clash["piece"], title=titles[clash["piece"]], files=clash["files"])
        return pieces

    async def _host(self, root: str, chosen: Project) -> ProjectHost:
        server = await _remote_of(root, await current_branch(root))
        remote = _plain_remote(await ask(root, "remote", "get-url", server or "origin"))
        kind = _host_of(remote, chosen.host_kind) or chosen.host_kind
        if kind == "bitbucket":
            host = ADAPTERS[kind]
            if not remote or not host.matches_remote(remote):
                return ProjectHost(kind=kind)
            url, account = chosen.bitbucket_binding()
            status = await host.for_project(url, None).status(root, account=account)
            return ProjectHost(kind=kind, account=status.account or account,
                               signed_in=status.signed_in, accounts=status.accounts)
        cli = _HOST_CLI[kind] if kind is not None else None
        path = await search_path()
        has_cli = bool(cli and find_program(cli, path))
        accounts = [chosen.host_account] if chosen.host_account else []
        signed_in = False
        if has_cli and kind is not None and cli is not None:
            domain = remote.split("/", 1)[0].lower() if remote else None
            signed_in, found_accounts = await _host_auth(root, kind, cli, domain, path)
            if found_accounts:
                accounts = found_accounts
        return ProjectHost(
            kind=kind,
            cli=cli if has_cli else None,
            signed_in=signed_in,
            account=chosen.host_account,
            accounts=accounts,
        )

    def _sessions_of(self, root: str) -> dict[str, str]:
        """By the folder and by the branch that nobody else works in."""
        found: dict[str, str] = {}
        together = []
        for id, record in self._keeper.records_in(root).items():
            if record.is_copy:
                found[record.root or os.path.realpath(record.folder)] = id
            elif record.touched and not record.is_in_main:
                together.append(id)
            # Its copy is gone, and the merge still has the name of the branch.
            if record.facts is not None and record.facts.branch not in (None, record.facts.target) and not record.touched:
                found.setdefault(record.facts.branch or "", id)
        if len(together) == 1:
            found[root] = together[0]
        return found

    def _merged_tips(self, root: str) -> dict[str, str]:
        """By landed commit when a copy is gone and a later look wrote the target into `facts.branch`."""
        found: dict[str, str] = {}
        for id, record in self._keeper.records_in(root).items():
            if not record.is_copy and not record.touched:
                tip = record.proven or (record.facts.landed.tip if record.facts is not None else None)
                if tip:
                    found.setdefault(tip, id)
        return found

    async def _checks(self, root: str) -> list[ListedCheck]:
        try:
            return (await self._keeper.checker.listed_in(root, root)).checks
        except CheckProblem:
            return [ListedCheck(**check.model_dump(), is_chosen=True) for check in self._chosen.of(root).checks]


async def _host_auth(
    folder: str,
    kind: Literal["github", "gitlab", "forgejo"],
    cli: str,
    domain: str | None,
    path: str,
) -> tuple[bool, list[str]]:
    if kind in ("github", "gitlab"):
        argv = [cli, "auth", "status", *(["--hostname", domain] if domain else [])]
    else:
        argv = [cli, "login", "list", "--output", "json"]
    try:
        code, out, err = await run(
            argv,
            folder,
            limit=_HOST_AUTH_TIMEOUT,
            env={"PATH": path} if path else None,
        )
    except (GitProblem, OSError):
        return False, []
    if code != 0:
        return False, []
    accounts: list[str] = []
    if kind == "forgejo":
        try:
            parsed = json.loads(out)
        except ValueError:
            return False, []
        if not isinstance(parsed, list):
            return False, []
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            raw_url = str(entry.get("url") or "").strip()
            if domain and raw_url:
                host = (urlparse(raw_url).hostname or raw_url.split("/", 1)[0]).lower()
                if host != domain:
                    continue
            name = entry.get("user") or entry.get("username") or entry.get("name")
            if isinstance(name, str):
                cleaned = name.strip()
                if cleaned and cleaned not in accounts:
                    accounts.append(cleaned)
        return bool(accounts), accounts
    for match in _LOGGED_IN_RE.finditer(f"{out}\n{err}"):
        found_host = match.group(1).lower()
        found_account = match.group(2).strip(".,:;\"'`")
        if domain and found_host != domain:
            continue
        if found_account and found_account not in accounts:
            accounts.append(found_account)
    return bool(accounts), accounts


def _web_pages(root: str) -> list[str]:
    """Shallow root HTML files, with index.html first."""
    try:
        with os.scandir(root) as entries:
            pages = [
                entry.name
                for entry in entries
                if not entry.name.startswith(".")
                and entry.name.lower().endswith(".html")
                and entry.is_file(follow_symlinks=False)
            ]
    except OSError:
        return []
    return sorted(pages, key=lambda name: (name.lower() != "index.html", name != "index.html", name.lower(), name))


def _title(piece: dict[str, Any], target: str) -> str:
    """For a piece that has no name of its own."""
    branch = piece.get("branch")
    match piece["kind"]:
        case "stash":
            return words.stash_on(branch)
        case "saved":
            return words.SAVED_STATE
        case "dropped":
            return words.WITHOUT_BRANCH
        case "direct":
            return words.commits_on(branch or target)
    if branch is None:
        return words.changes_in(Path(piece.get("folder") or "").name)
    return words.changes_on(branch)


def _note(piece: dict[str, Any], target: str) -> str:
    if not piece["is_complete"] and piece["stage"] == "landed":
        return words.NOT_COMPARED
    match piece["stage"]:
        case "lost":
            return words.piece_is_lost(piece["lost_lines"], piece["lost_files"])
        case "committed":
            return words.piece_is_committed(max(1, piece["commits"]), piece["open_files"])
        case "working":
            return words.ONLY_IN_STASH if piece["kind"] == "stash" else words.piece_is_open(max(1, piece["open_files"]))
        case "unclear":
            return words.PIECE_IS_UNCLEAR
    return words.piece_changed_later(target) if piece["changed_later"] else words.piece_arrived(target)
