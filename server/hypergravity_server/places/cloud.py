"""Claude Code's cloud CLI. Never run it in the person's checkout."""

from __future__ import annotations

import asyncio
import json
import os
import time
import re
import tempfile
import uuid
import weakref
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

from .. import git_run, git_work, platform, words
from ..agents.programs import find_places, search_path
from ..db import Database
from ..files.hiding import has_secret, without_secrets
from ..models import SessionSummary
from ..rights import allow
from ..starting import own_group, startable
from ..sure import recheck
from .move import MoveError, scan_git_secret_history

_ORIGIN = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                     r"([a-z0-9-]+/[a-z0-9_.-]+?)(?:\.git)?/?", re.I | re.ASCII)
_REMOTE = r"(?:session|cse)_[a-zA-Z0-9_-]{6,120}"
_LINK = re.compile(r"https://claude\.ai/code/(" + _REMOTE + r")(?=[?\s]|$)")


# Only a whole path. On Windows that begins with a drive or with a computer in the network.
_WHOLE = r"^(?:[A-Za-z]:[\\/]|\\\\)[^\x00]*$" if os.name == "nt" else r"^/[^\x00]*$"


class Project(BaseModel, extra="forbid"):
    folder: str = Field(min_length=1, max_length=4096, pattern=_WHOLE)


class Inspect(Project):
    inspect: StrictBool = False


class Push(Project):
    repository: str
    branch: str


class Start(Project):
    repository: str
    branch: str
    text: str = Field(min_length=1, max_length=16000, repr=False)
    agree: StrictBool = False


class Send(BaseModel, extra="forbid"):
    id: str
    text: str = Field(min_length=1, max_length=16000, repr=False)


class Bring(BaseModel, extra="forbid"):
    id: str
    branch: str
    commit: str | None = None


class Candidate(BaseModel):
    name: str
    commit: str
    timestamp: int | None = None


class Receipt(BaseModel):
    id: str
    remote: str | None = None
    messages: list[str]
    local: str | None = None
    candidates: list[Candidate] | None = None


class Stored(Receipt):
    heads: dict[str, str] | None = None


class Listing(BaseModel):
    repository: str | None
    branch: str | None
    available: bool
    agreed: bool
    sessions: list[Receipt]
    pushed: bool | None = None
    commits: int | None = None
    files: int | None = None
    warning: bool | None = None


async def _identity(folder: str) -> tuple[str | None, str | None]:
    try:
        if await git_run.ask(folder, "rev-parse", "--show-toplevel") != folder:
            return None, None
        url = await git_run.ask(folder, "remote", "get-url", "origin")
        match = _ORIGIN.fullmatch(url or "")
        if not match or match[1].split("/")[1] in (".", ".."):
            return None, None
        branch = await git_work.current_branch(folder)
        if has_secret(match[1]):
            return None, None
        return match[1], branch if branch and not has_secret(branch) else None
    except (OSError, git_run.GitProblem, ValueError):
        return None, None


_WINDOWS_NEEDS = ("SystemRoot", "SystemDrive", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "ProgramData", "ProgramFiles", "COMSPEC", "TEMP", "TMP")


async def _run(folder: str, *args: str, given: str | None = None, timeout: int = 30) -> str:
    # In particular no API keys, GIT_DIR, project settings or CCR_FORCE_BUNDLE.
    env = {"HOME": str(Path.home()), "PATH": await search_path(), "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1"}
    if platform.IS_WINDOWS:
        # Where Windows itself and the sign-in are. Nothing of it is a secret.
        env |= {name: os.environ[name] for name in _WINDOWS_NEEDS if name in os.environ}
    process = await asyncio.create_subprocess_exec(
        *startable(args, env["PATH"]), cwd=folder, env=env, **own_group(),
        stdin=asyncio.subprocess.PIPE if given else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(git_run.talk(process, given.encode() if given else None), timeout)
    except BaseException:
        await git_run.end(process)
        raise
    if process.returncode:
        raise OSError
    if len(args) == 3 and args[1] == "--cloud":
        out += b"\n" + err
    return out.decode(errors="replace")


async def _program() -> str | None:
    places = find_places("claude", await search_path())
    if places:
        program = places[0].program
        try:
            with tempfile.TemporaryDirectory() as tmp:
                if "--cloud" not in await _run(tmp, program, "--help"):
                    return None
                status = json.loads(await _run(tmp, program, "auth", "status", "--json"))
                if status.get("loggedIn") is True and status.get("authMethod") == "claude.ai":
                    return program
        except (OSError, TimeoutError, ValueError, AttributeError):
            pass
    return None


async def _launch(program: str, repo: str, branch: str, text: str) -> str | None:
    # The CLI may fall back to uploading the local repo even with a GitHub origin.
    try:
        with tempfile.TemporaryDirectory() as tmp:
            await _run(tmp, "git", "init", "--template=", "-b", branch)
            await _run(tmp, "git", "remote", "add", "origin", f"https://github.com/{repo}.git")
            await _run(tmp, "git", "-c", "user.name=Cloud", "-c", "user.email=cloud@localhost",
                       "commit", "--allow-empty", "-m", "Empty")
            output = await _run(tmp, program, "--cloud", text, timeout=120)
            links = set(_LINK.findall(output)) - set(_LINK.findall(text))
            return links.pop() if len(links) == 1 else None
    except (OSError, TimeoutError, ValueError):
        return None


async def _safe(request: Request, folder: str, *values: str) -> None:
    nets = request.app.state.agent.nets
    key = str(uuid.uuid4())
    try:
        await nets.begin(key, read_only_folders=[folder])
        for value in values:
            if (not value.strip() or "\0" in value or has_secret(value)
                    or without_secrets(value) != value or nets.out_of(key, value) != value):
                raise HTTPException(409, words.CLOUD_SECRET)
    finally:
        nets.forget(key)


async def _heads(folder: str) -> dict[str, str]:
    output = await git_run.do(folder, "ls-remote", "--heads", "origin")
    heads = {}
    for line in output.splitlines():
        sha, _, name = line.partition("\trefs/heads/")
        if not name or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", sha):
            raise git_run.GitProblem()
        if not has_secret(name) and without_secrets(name) == name:
            heads[name] = sha
    return heads


async def _dates(folder: str, commits: set[str]) -> dict[str, int]:
    if not commits:
        return {}
    # Fetch objects without moving any local or tracking branch.
    await git_run.ask(folder, "-c", "core.hooksPath=/dev/null", "fetch", "--no-tags",
                      "--no-write-fetch-head", "--no-recurse-submodules", "--refmap=", "--stdin", "origin",
                      given="\n".join(commits) + "\n")
    lines = await git_run.ask(folder, "log", "--no-walk", "--format=%H:%ct", "--stdin",
                              given="\n".join(commits) + "\n")
    return {sha: int(stamp) for line in (lines or "").splitlines()
            for sha, _, stamp in [line.partition(":")] if stamp.isdigit()}


async def _remaining(folder: str, heads: dict[str, str], branch: str, result: Listing) -> None:
    try:
        status = await git_run.do(folder, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
        result.files = status.count("\0")
        # If the branch is missing, count commits unique to this Mac.
        tips = {heads[branch]} if branch in heads else set(heads.values())
        revisions = "HEAD\n" + "".join(f"^{tip}\n" for tip in tips)
        count = await git_run.ask(folder, "rev-list", "--count", "--stdin", given=revisions)
        if count is None and tips:
            await _dates(folder, tips)
            count = await git_run.ask(folder, "rev-list", "--count", "--stdin", given=revisions)
        if count and count.isdigit():
            result.commits = int(count)
    except (OSError, git_run.GitProblem):
        pass


def _changed(item: Stored, heads: dict[str, str]) -> list[Candidate]:
    return [Candidate(name=name, commit=sha) for name, sha in heads.items()
            if item.heads is not None and item.heads.get(name) != sha]


async def _save(db: Database, folder: str, repo: str, item: Stored) -> None:
    async def write() -> None:
        async with db._connect() as conn:
            await db._configure_conn(conn)
            await conn.execute(
                "INSERT INTO cloud_receipts(id, folder, repository, receipt) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET receipt=excluded.receipt",
                (item.id, folder, repo, item.model_dump_json()),
            )
            await conn.commit()
    await db._run_write(write)


async def _find(db: Database, id: str) -> tuple[str, str, Stored]:
    async with db._connect() as conn:
        async with conn.execute("SELECT folder, repository, receipt FROM cloud_receipts WHERE id=?", (id,)) as cur:
            row = await cur.fetchone()
    if not row:
        raise HTTPException(404, words.CLOUD_MISSING)
    return row[0], row[1], Stored.model_validate_json(row[2])


async def _fetch(folder: str, branch: str, sid: str, target: str, expected: str) -> tuple[str, str]:
    if not branch or has_secret(branch) or "\0" in branch:
        raise git_run.GitProblem()
    ref = f"refs/heads/{branch}"
    await git_run.do(folder, "check-ref-format", ref)
    dest = f"refs/hypergravity/cloud/{sid}"
    await git_run.do(folder, "-c", "core.hooksPath=/dev/null", "fetch", "--no-tags", "--no-write-fetch-head",
                     "--no-recurse-submodules", "--refmap=", "origin", f"{ref}:{dest}")
    try:
        commit = await git_run.do(folder, "rev-parse", "--verify", dest + "^{commit}")
        if commit != expected:
            raise git_run.GitProblem()
        base = await git_run.do(folder, "merge-base", f"refs/heads/{target}", commit)
        return await git_work.make_copy(folder, sid, base_commit=commit), base
    finally:
        await git_run.ask(folder, "-c", "core.hooksPath=/dev/null", "update-ref", "-d", dest)


def register_cloud_routes(app: FastAPI, require_auth: Callable[..., Awaitable[None]]) -> None:
    guards = [Depends(require_auth), allow("all")]
    locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def lock(id: str) -> asyncio.Lock:
        return locks.setdefault(id, asyncio.Lock())

    snapshots: dict[tuple[str, str], tuple[float, dict[str, str] | None, dict[str, int]]] = {}

    async def inspect(folder: str, repo: str, items: list[Stored]) -> dict[str, str] | None:
        key = folder, repo
        async with lock(folder):
            last, heads, dates = snapshots.get(key, (-float("inf"), None, {}))
            if time.monotonic() - last >= 60:
                heads, dates = None, {}
                try:
                    heads = await _heads(folder)
                    dates = await _dates(folder, {c.commit for item in items if not item.local
                                                  for c in _changed(item, heads)})
                except (git_run.GitProblem, OSError):
                    pass
                snapshots[key] = time.monotonic(), heads, dates
        if heads is not None:
            for item in items:
                if item.local or item.heads is None:
                    continue
                found = _changed(item, heads)
                for candidate in found:
                    candidate.timestamp = dates.get(candidate.commit)
                item.candidates = sorted(found, key=lambda c: (not c.name.startswith("claude/"),
                                                               -(c.timestamp or 0), c.name))

        return heads

    @app.get("/api/cloud/folders", dependencies=guards)
    async def folders(request: Request) -> list[str]:
        # A cloud project need not have a local session yet.
        db: Database = request.app.state.db
        async with db._connect() as conn:
            async with conn.execute(
                "SELECT folder FROM cloud_receipts GROUP BY folder ORDER BY MAX(rowid) DESC"
            ) as cur:
                return [row[0] async for row in cur]

    @app.post("/api/cloud/list", dependencies=guards)
    async def listing(body: Inspect, request: Request) -> Listing:
        folder = str(Path(body.folder).resolve())
        repo, branch = await _identity(folder)
        db: Database = request.app.state.db
        async with db._connect() as conn:
            async with conn.execute(
                "SELECT receipt FROM cloud_receipts WHERE folder=? AND repository=? ORDER BY rowid DESC",
                (folder, repo),
            ) as cur:
                items = [Stored.model_validate_json(row[0]) async for row in cur]
        result = Listing(repository=repo, branch=branch, available=bool(repo and branch and await _program()),
                         agreed=bool(items), sessions=items)
        if body.inspect and repo:
            heads = await inspect(folder, repo, items)
            if not items:
                try:
                    result.warning = bool(await scan_git_secret_history(folder))
                except (MoveError, git_run.GitProblem, OSError):
                    pass
            if branch and heads is not None:
                result.pushed = branch in heads
                await _remaining(folder, heads, branch, result)
        return result

    @app.post("/api/cloud/push", dependencies=guards)
    async def push(body: Push, request: Request) -> dict[str, str]:
        folder = str(Path(body.folder).resolve())
        await recheck(request)
        approved = getattr(request.state, "push", {})
        if (approved.get("branch") != body.branch or not approved.get("expected_tip")
                or approved.get("expected_remote") != f"github.com/{body.repository}"
                or await _identity(folder) != (body.repository, body.branch)
                or await git_work._remote_of(folder, body.branch) != "origin"):
            raise HTTPException(409, words.CLOUD_UNAVAILABLE)
        try:
            pushed = await git_work.push(folder, github=True, **approved)
        except git_run.GitProblem:
            raise HTTPException(409, words.CLOUD_PUSH) from None
        snapshots.pop((folder, body.repository), None)
        return {"pushed": pushed}

    @app.post("/api/cloud/start", dependencies=guards)
    async def start(body: Start, request: Request) -> Receipt:
        folder = str(Path(body.folder).resolve())
        db: Database = request.app.state.db
        if (body.repository, body.branch) != await _identity(folder):
            raise HTTPException(409, words.CLOUD_UNAVAILABLE)
        if not body.agree:
            async with db._connect() as conn:
                async with conn.execute(
                    "SELECT 1 FROM cloud_receipts WHERE folder=? AND repository=? LIMIT 1",
                    (folder, body.repository),
                ) as cur:
                    if not await cur.fetchone():
                        raise HTTPException(409, words.CLOUD_AGREE)
        if body.text.strip().startswith(("-", "session_", "cse_", "https://claude.ai/")):
            raise HTTPException(409, words.CLOUD_TASK)
        await _safe(request, folder, body.text, body.branch, body.repository)
        program = await _program()
        if not program:
            raise HTTPException(409, words.CLOUD_UNAVAILABLE)
        try:
            heads = await _heads(folder)
        except (git_run.GitProblem, OSError):
            raise HTTPException(409, words.CLOUD_ACCESS) from None
        if body.branch not in heads:
            raise HTTPException(409, words.CLOUD_BRANCH)
        snapshots.pop((folder, body.repository), None)
        item = Stored(id=str(uuid.uuid4()), messages=[body.text], heads=heads)
        async with lock(item.id):
            await _save(db, folder, body.repository, item)
            item.remote = await _launch(program, body.repository, body.branch, body.text)
            await _save(db, folder, body.repository, item)
        return item

    @app.post("/api/cloud/send", dependencies=guards)
    async def send(body: Send, request: Request) -> Receipt:
        async with lock(body.id):
            db = request.app.state.db
            folder, repo, item = await _find(db, body.id)
            program = await _program()
            if not program or not item.remote or (await _identity(folder))[0] != repo:
                raise HTTPException(409, words.CLOUD_UNAVAILABLE)
            await _safe(request, folder, body.text)
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    output = await _run(tmp, program, "-p", "--cloud", item.remote,
                                        "--output-format", "json", given=body.text)
                result = json.loads(output)
                if result.get("ok") is not True or result.get("session_id") != item.remote:
                    raise ValueError
            except (OSError, TimeoutError, ValueError, AttributeError):
                raise HTTPException(502, words.CLOUD_UNCERTAIN) from None
            item.messages.append(body.text)
            await _save(db, folder, repo, item)
            return item

    @app.post("/api/cloud/bring", dependencies=guards)
    async def bring(body: Bring, request: Request) -> SessionSummary:
        async with lock(body.id):
            db = request.app.state.db
            folder, repo, item = await _find(db, body.id)
            if item.local:
                if existing := await db.get_session(item.local):
                    return existing
                raise HTTPException(409, words.CLOUD_IMPORT)
            current, target = await _identity(folder)
            if current != repo or not target:
                raise HTTPException(409, words.CLOUD_IMPORT)
            sid = str(uuid.uuid4())
            try:
                heads = await _heads(folder)
                expected = heads.get(body.branch)
                if not expected or (body.commit is not None and body.commit != expected):
                    raise git_run.GitProblem()
                copy, base = await _fetch(folder, body.branch, sid, target, expected)
            except (git_run.GitProblem, OSError):
                snapshots.pop((folder, repo), None)
                raise HTTPException(409, words.CLOUD_IMPORT) from None
            session = await db.create_session(session_id=sid, title=item.messages[0][:80], agent_id="claude",
                                              model_id="default", workspace_path=copy, copy_of=folder)
            work = request.app.state.work
            await work.created(session, target=target)
            # This copy already contains the cloud commits when it is created.
            work.records[sid].start = base
            work.records[sid].imported_branch = True
            await work.save(sid)
            await work.taint(sid, "GitHub")
            item.local = sid
            await _save(db, folder, repo, item)
            await work.look(sid)
            return session
