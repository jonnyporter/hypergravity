"""Compare one session with its last checkpoint, target, or a commit's first parent."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from . import git_run, git_work, words
from .files.hiding import looks_secret
from .models import SessionSummary
from .tools import MAX_SUBPROCESS_COLLECT_BYTES, _run_bounded_subprocess, truncate_output
from .work_checks import _git_bytes

if TYPE_CHECKING:
    from .db import Database
    from .work_keeper import WorkKeeper


@dataclass(frozen=True)
class Folder:
    path: str
    prefix: str
    target: str


async def history(folder: Folder) -> list[tuple[str, str, int]]:
    raw = await _git_bytes(folder.path, [
        "log", "-30", "--first-parent", "--diff-merges=first-parent", "--format=%x00%H %s",
        "--relative", "--name-only", "--no-renames", "-z", "--", ".",
    ])
    commits = []
    for block in raw.decode("utf-8", "replace").removeprefix("\0").split("\0\0"):
        header, _, names = block.partition("\0")
        oid, _, title = header.partition(" ")
        count = sum(1 for name in names.removeprefix("\n").split("\0") if name and not looks_secret(name))
        if oid:
            commits.append((oid, title, count))
    return commits


async def patches(folder: Folder, args: list[str], env: dict[str, str] | None, paths: list[str]) -> dict[str, bytes]:
    """Batch ordinary names. Read unusual names alone so the headers need no guessing."""
    result = {}
    for start in range(0, len(paths), 32):
        batch = paths[start:start + 32]
        code, raw, _ = await _run_bounded_subprocess(
            ["git", "-c", "core.fsmonitor=false", "--literal-pathspecs", *args, "-p", "--", *batch],
            cwd=Path(folder.path), env={**os.environ, **(env or {}), "GIT_OPTIONAL_LOCKS": "0"},
        )
        if code:
            raise HTTPException(409, words.COULD_NOT_LOOK)
        if len(batch) == 1:
            result[batch[0]] = raw
            continue
        headers = {f"diff --git a/{name} b/{name}".encode(): name for name in batch}
        if len(raw) < MAX_SUBPROCESS_COLLECT_BYTES:
            for patch in re.split(rb"(?m)(?=^diff --git )", raw):
                name = headers.get(patch.partition(b"\n")[0])
                if name:
                    result[name] = patch
        for name in batch:
            if name not in result:
                result.update(await patches(folder, args, env, [name]))
    return result


async def compare(folder: Folder, scope: str, turn: str, space: bool, count: bool, store: Path | None = None) -> list[dict[str, Any]] | None:
    flags = ["--no-color", "--full-index", "--relative", "--no-ext-diff", "--no-textconv", "--no-renames"]
    if space:
        flags.append("-w")
    with tempfile.TemporaryDirectory(prefix="compare-") as scratch:
        env = None
        if scope in ("turn", "main", "pending"):
            ref = {"turn": turn, "main": "refs/heads/" + folder.target, "pending": "HEAD"}[scope]
            base = await git_run.ask(folder.path, "rev-parse", "--verify", "--quiet", ref)
            if not base and scope == "main" and folder.target == "main":
                base = await git_run.ask(folder.path, "rev-parse", "--verify", "--quiet", "refs/heads/master")
            if not base:
                return None
            # Include untracked files, even ones present in the checkpoint. Leave the real index alone.
            env = {"GIT_INDEX_FILE": str(Path(scratch) / "index"), "GIT_CONFIG_COUNT": "1",
                   "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/dev/null"}
            if store:
                env.update(GIT_DIR=str(store), GIT_WORK_TREE=folder.path)
            await _git_bytes(folder.path, ["read-tree", base if store else "HEAD"], env=env)
            await _git_bytes(folder.path, ["add", "--intent-to-add", "--", "."], env=env)
            args = ["diff", base, *flags]
        else:
            args = ["diff-tree", "--root", "--diff-merges=first-parent", "--no-commit-id", "-r", scope, *flags]
        raw = await _git_bytes(folder.path, [*args, "--name-status", "-z", "--", "."], env=env)
        parts = raw.decode("utf-8", "replace").split("\0")
        entries = [(status, name) for status, name in zip(parts[::2], parts[1::2], strict=False)
                   if name and not looks_secret(name)]
        if scope == "turn":
            added = [name for status, name in entries if status == "A"]
            if added:
                omitted = await git_work._not_ours_to_remove(folder.path, base, added)
                entries = [(status, name) for status, name in entries if name not in omitted]
        found = {} if count else await patches(folder, args, env, [name for _, name in entries])
        files = []
        for status, name in entries:
            file: dict[str, Any] = {"path": folder.prefix + name, "status": status}
            if not count:
                patch = found[name]
                file["diff"] = truncate_output(patch.decode("utf-8", "replace"))
                file["content_hash"] = hashlib.sha256(patch).hexdigest() if len(patch) < MAX_SUBPROCESS_COLLECT_BYTES else None
            files.append(file)
        return files


async def ranges(session: SessionSummary, keeper: WorkKeeper, db: Database, scope: str, space: bool = False,
                 *, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    record = keeper.record_of(session.id)
    folders = [Folder(session.workspace_path, "", (record and record.target) or "main")]
    if record and len(record.repos) >= 2:
        folders = [Folder(r.folder, "" if r.rel_path == "." else r.rel_path + "/", r.target or "main")
                   for r in record.repos if r.folder and not r.read_only and r.kind != "plain"]
    turn = f"refs/hypergravity/{session.id}/{await db.turn_id(session.id)}"
    if fallback is not None and not (git_work._store_of(session.workspace_path) / "HEAD").is_file():
        return fallback
    scrub = await keeper.requests._project_scrubber(session.id, session.copy_of, *(f.path for f in folders))
    if not scrub:
        raise HTTPException(409, words.COULD_NOT_LOOK)
    options, files, groups = [], [], []
    counts: dict[str, int] = {}
    plain = False
    try:
        for folder in folders:
            if len(folders) == 1 and scope in ("turn", "list", "session"):
                store = git_work._store_of(folder.path)
                if (store / "HEAD").is_file() and not await git_run.ask(folder.path, "rev-parse", "--git-dir"):
                    plain = True
                    first = f"refs/hypergravity/{session.id}/{await db.turn_id(session.id, first=True)}"
                    with git_run.with_store(store, Path(folder.path)):
                        for name, ref in (("session", first), ("turn", turn)):
                            if scope not in ("list", name):
                                continue
                            diff = await compare(folder, "turn", ref, space, scope == "list", store)
                            if diff is not None:
                                counts[name] = len(diff)
                                files.extend(diff)
                    continue
            if not await git_run.ask(folder.path, "rev-parse", "--verify", "HEAD"):
                continue
            if scope == "list":
                for key in ("turn", "pending", "main"):
                    entries = await compare(folder, key, turn, False, True)
                    if entries is not None:
                        counts[key] = counts.get(key, 0) + len(entries)
                for oid, title, count in await history(folder):
                    options.append({"id": folder.prefix + oid, "title": keeper._scrub_text(session.id, scrub(folder.prefix + oid[:8] + " " + title)),
                                    "count": count})
                continue
            key = scope
            if scope not in ("turn", "main", "pending"):
                matches = [oid for oid, _, _ in await history(folder)
                           if len(scope) >= 7 and (oid.startswith(scope) or folder.prefix + oid == scope)]
                if len(matches) != 1:
                    continue
                key = matches[0]
            changed = await compare(folder, key, turn, space, False)
            if changed is None:
                continue
            for file in changed:
                file["diff"] = keeper._scrub_text(session.id, scrub(file["diff"]))
                file["is_fine"] = bool(record and file["content_hash"] and
                                       record.fine_marks.get(scope + "\0" + file["path"]) == file["content_hash"])
            files.extend(changed)
            groups.append({"rel_path": folder.prefix.rstrip("/") or ".", "files": changed})
    except (git_run.GitProblem, OSError) as exc:
        raise HTTPException(409, words.COULD_NOT_LOOK) from exc
    if scope == "list":
        return {"ranges": counts, "commits": options}
    if plain and scope in counts:
        for file in files:
            file["diff"] = keeper._scrub_text(session.id, scrub(file["diff"]))
            file["content_hash"] = None
        return {"scope": scope, "is_git_repo": False, "files": files, "comments": []}
    if fallback is not None:
        return fallback
    if not groups:
        raise HTTPException(409, words.NOT_OFFERED)
    comments = [item.model_dump() for item in await db.list_line_comments(session.id, pending_only=True)]
    return {"scope": scope, "is_git_repo": True, "files": files, "comments": comments,
            "repos": groups if len(folders) > 1 else []}
