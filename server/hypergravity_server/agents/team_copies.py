"""Prepare changes for review. Never apply a team's patch to the original."""
from __future__ import annotations

import asyncio
import os
import re
import tempfile
import unicodedata
import uuid
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Callable

from .. import git_run, git_work
from ..db import Database
from ..files.hiding import looks_secret
from ..git_run import GitProblem
from ..models import SessionSummary

_FLAGS = ("-c", "core.hooksPath=/dev/null", "-c", "apply.ignoreWhitespace=no")
_DIFF = (*_FLAGS, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none",
         "--submodule=short", "--no-color", "--src-prefix=a/", "--dst-prefix=b/")
_MAX = 1_500_000
_INSPECT = "Inspect this change in its individual copy before combining it."
_CLASH = "Overlapping edits. Choose which version to keep."


@dataclass
class Delta:
    files: list[str]
    patch: str
    issue: str = ""
    conflicts: list[str] = field(default_factory=list)
    inherited: str = field(default="", repr=False)


async def clean_base(folder: str) -> str:
    if await git_run.ask(folder, "rev-parse", "--show-prefix") != "":
        raise GitProblem("Open the root of a Git project to give each agent a separate copy.")
    base = await git_run.ask(folder, "rev-parse", "--verify", "HEAD")
    if (not base or await git_run.do(folder, *_FLAGS, "status", "--porcelain", "--untracked-files=normal",
                                     "--ignore-submodules=none") or await git_work.why_keep_index(folder)):
        raise GitProblem("Save a clean starting commit first. Your current files stayed in place.")
    return base


async def _index(folder: str, scratch: str) -> dict[str, str]:
    # Applying inherited changes to an index writes blobs. Keep even those out of the project.
    objects = await git_run.do(folder, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    return {"GIT_INDEX_FILE": os.path.join(scratch, "index"), "GIT_OBJECT_DIRECTORY": scratch,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}


async def _stage(folder: str, env: dict[str, str], patch: str, *flags: str) -> None:
    if patch:
        await git_run.do(folder, *_FLAGS, "apply", "--cached", "--whitespace=nowarn", *flags, "-",
                         given=patch, env=env)


def _eligible(patch: str) -> bool:
    if (not patch or len(patch.encode()) > _MAX or "\ufffd" in patch or "\0" in patch or "GIT binary patch" in patch
            or "mode 120000" in patch or "mode 160000" in patch):
        return False
    try:
        git_work.refuse_secrets_in_text(patch)
    except GitProblem:
        return False
    return True


async def changes(folder: str, base: str, clean: Callable[[str], str], inherited: str = "") -> Delta:
    """Include new files without touching the agent's index or making a commit."""
    with tempfile.TemporaryDirectory() as scratch:
        env = await _index(folder, scratch)
        await git_run.do(folder, *_FLAGS, "read-tree", base, env=env)
        await _stage(folder, env, inherited)
        # --all would also stage deletions, hiding them from the comparison below.
        await git_run.do(folder, *_FLAGS, "add", "-N", "--ignore-removal", "--", ".", env=env)
        code, names, _ = await git_run.run(["git", *_DIFF, "--name-only", "-z", "--", "."], folder, env=env)
        if code:
            raise GitProblem("Could not read changed files.")
        files = [p for p in names.split("\0") if p]
        if not files:
            return Delta([], "")
        if len(files) > 60:
            return Delta([], "", "Review this large change in its individual copy.")
        for path in files:
            item = Path(folder, path)
            if (item.is_symlink() or item.resolve() != item or not item.is_relative_to(folder)
                    or item.name.lower().startswith(".env") or looks_secret(path) or clean(path) != path
                    or "\ufffd" in path or not path.isprintable()
                    or item.exists() and (not item.is_file() or item.stat().st_size > _MAX)):
                return Delta([], "", "Inspect special, sensitive or large files in the individual copy.")
        code, output, _ = await git_run.run(
            ["git", *_DIFF, "--numstat", "-z", "--patch", "--binary", "--", "."], folder, env=env,
        )
        actual, patch = _unpack(output)
        if code or actual != files or not _eligible(patch) or clean(patch) != patch:
            return Delta(files, "", _INSPECT)
        return Delta(files, patch, inherited=inherited)


def _unpack(output: str) -> tuple[list[str], str]:
    names, _, patch = output.partition("\0\0")
    return [entry.split("\t", 2)[-1] for entry in names.split("\0") if entry], patch


async def _parts(folder: str, base: str, env: dict[str, str]) -> dict[str, str]:
    """Git reports the names and their changes in the same order, without quoting the names."""
    code, output, _ = await git_run.run(
        ["git", *_DIFF, "--cached", "--numstat", "-z", "--patch", "--binary", "--unified=0",
         "--inter-hunk-context=0", base, "--", "."], folder, env=env,
    )
    if code:
        raise GitProblem(_INSPECT)
    if not output:
        return {}
    files, patch = _unpack(output)
    blocks = re.split(r"(?m)(?=^diff --git )", patch)[1:]
    if len(files) != len(blocks):
        raise GitProblem(_INSPECT)
    return dict(zip(files, blocks, strict=True))


# A hunk's identity comes from its original line range and contents. The destination
# line can shift when an earlier writer inserts lines above it.
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@.*?\n", re.M)
_Edit = tuple[int, int, int, str]


def _edits(block: str) -> set[_Edit]:
    edits = set()
    matches = list(_HUNK.finditer(block))
    for i, match in enumerate(matches):
        old, new = int(match[2] or 1), int(match[3] or 1)
        start = int(match[1]) - int(old > 0)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(block)
        edits.add((start, old, new, block[match.end():end]))
    return edits


def _join(versions: list[tuple[str, str]]) -> str:
    """Join only disjoint edits to an existing ordinary text file. Never choose a side."""
    edits: list[_Edit] = []
    header = ""
    for before, after in versions:
        # Refuse creations, removals, mode changes and binary data on a shared path.
        if not re.match(r"diff --git .*\nindex [0-9a-f]+\.\.[0-9a-f]+ 100(?:644|755)\n--- .*\n\+\+\+ .*\n@@ ", after):
            return ""
        previous, current = _edits(before), _edits(after)
        if not previous < current or not previous.issubset(edits):
            return ""
        edits.extend(current - previous)
        header = re.sub(r"(?m)^index .*\n", "", after.split("\n@@ ", 1)[0]) + "\n"
    result = [header]
    end, shift, insertion = -1, 0, False
    for start, old, new, body in sorted(edits):
        if start < end or start == end and (insertion or not old):
            return ""
        result.append(f"@@ -{start + bool(old)},{old} +{start + shift + bool(new)},{new} @@\n{body}")
        end, shift, insertion = start + old, shift + new - old, not old
    return "".join(result)


async def plan(folder: str, base: str, contributions: list[Delta]) -> Delta:
    """Use the same verified inputs for a dependent writer and the final review copy."""
    counts = Counter(name for delta in contributions for name in delta.files)
    files = sorted(counts)
    if issue := next((d.issue for d in contributions if d.issue), ""):
        return Delta(files, "", issue)
    if any(bool(d.files) != bool(d.patch) for d in contributions):
        return Delta(files, "", _INSPECT)
    if not files:
        return Delta([], "")
    if len(files) > 60:
        return Delta(files, "", "Review this large change in the individual copies.")
    # Two different Git names may refer to the same place on the Mac. Files
    # cannot double as folders either, even when Git reports distinct paths.
    locations = {name: Path(unicodedata.normalize("NFC", name.casefold())) for name in files}
    aliases = {
        name for a, b in combinations(files, 2)
        if locations[a].is_relative_to(locations[b]) or locations[b].is_relative_to(locations[a])
        for name in (a, b)
    }
    if aliases:
        return Delta(files, "", _CLASH, sorted(aliases))
    if all(n == 1 for n in counts.values()):
        patch = "".join(d.patch for d in contributions)
        return Delta(files, patch) if len(patch.encode()) <= _MAX else Delta(files, "", _INSPECT)

    with tempfile.TemporaryDirectory() as scratch:
        env = await _index(folder, scratch)
        versions: dict[str, list[tuple[str, str]]] = {name: [] for name in files}
        for delta in contributions:
            if not delta.files:
                continue
            await git_run.do(folder, *_FLAGS, "read-tree", base, env=env)
            await _stage(folder, env, delta.inherited)
            before = await _parts(folder, base, env) if delta.inherited else {}
            await _stage(folder, env, delta.patch)
            after = await _parts(folder, base, env)
            for name in delta.files:
                versions[name].append((before.get(name, ""), after.get(name, "")))
        blocks = {name: v[0][1] if len(v) == 1 else _join(v) for name, v in versions.items()}
        if conflicts := [name for name, block in blocks.items() if not block]:
            return Delta(files, "", _CLASH, conflicts)
        # Git validates the reconstructed ranges against the exact starting commit.
        # Only its normal, context-bearing patch ever reaches a working folder.
        await git_run.do(folder, *_FLAGS, "read-tree", base, env=env)
        await _stage(folder, env, "".join(blocks.values()), "--unidiff-zero")
        code, patch, _ = await git_run.run(["git", *_DIFF, "--cached", "--binary", base, "--", "."], folder, env=env)
        if code or not _eligible(patch):
            return Delta(files, "", _INSPECT)
        return Delta(files, patch)


async def apply(folder: str, patch: str) -> None:
    if patch:
        for flags in (("--check",), ()):
            await git_run.do(folder, *_FLAGS, "apply", *flags, "--whitespace=nowarn", "-", given=patch)


async def discard(path: str, identifier: str, base: str, patch: str) -> None:
    """Only undo setup in an unclaimed copy. Any later edits or commits keep it in place."""
    short = identifier.replace("-", "")[:6]
    if not git_work.is_our_copy(path) or not Path(path).name.endswith("-" + short):
        return
    with suppress(GitProblem, OSError, TimeoutError):
        branch = await git_work.current_branch(path)
        if (not branch or not re.fullmatch(rf"hyg/{re.escape(short)}(-\d+)?", branch)
                or await git_work.tip_of(path, "HEAD") != base or await git_work.why_keep_index(path)):
            return
        await git_run.do(path, *_DIFF, "--cached", "--quiet", base)
        if await git_run.do(path, *_FLAGS, "ls-files", "-z", "--others", "--ignored", "--exclude-standard"):
            return
        if patch and await git_run.do(path, *_FLAGS, "status", "--porcelain", "--untracked-files=all"):
            remaining = await changes(path, base, str, patch)
            if remaining.files or remaining.issue:
                return
            await git_run.do(path, *_FLAGS, "apply", "--reverse", "--whitespace=nowarn", "-", given=patch)
        await git_work.remove_copy(path)


async def prepare(folder: str, identifier: str, base: str, patch: str) -> str:
    """Set up a fresh copy. Cancellation must not strand the copy while Git creates it."""
    if await clean_base(folder) != base:
        raise GitProblem("The starting version changed. Review the separate copies.")
    # Git creates the branch *before* it checks whether the location is available.
    short = identifier.replace("-", "")[:6]
    root = Path(folder).resolve()
    place = git_work.copies_folder() / f"{root.name}-{short}"
    if place.resolve().is_relative_to(root) or os.path.lexists(place):
        raise GitProblem("That copy already exists. Start a new session.")
    task = asyncio.create_task(git_work.make_copy(folder, identifier, base))
    try:
        path = await asyncio.shield(task)
        if Path(path) != place.resolve():
            raise GitProblem("Could not verify the separate copy. Check the project folder.")
        await apply(path, patch)
        return path
    except BaseException:
        if not task.cancelled() and (not task.done() or task.exception() is None):
            with suppress(Exception):
                await discard(await task, identifier, base, patch)
        raise


async def combine(folder: str, base: str, contributions: list[Delta], db: Database, session: SessionSummary) -> str:
    """An extra review copy, without committing, merging or modifying the lead's files."""
    result = await plan(folder, base, contributions)
    if result.issue:
        raise GitProblem(result.issue)
    if not result.patch:
        return ""
    identifier = uuid.uuid4().hex
    path = await prepare(folder, identifier, base, result.patch)
    try:
        entry = await db.create_session(
            session_id=identifier, title="Review team changes", workspace_path=path, copy_of=folder,
            agent_id=session.agent_id, model_id=session.model_id, agent_mode="ask",
            sandbox_policy=session.sandbox_policy,
        )
    except BaseException as exc:
        # The database can commit before cancellation reaches the caller.
        # When ownership is uncertain, preserve the review copy.
        with suppress(Exception):
            if await db.get_session(identifier) is None:
                await discard(path, identifier, base, result.patch)
        if isinstance(exc, Exception):
            raise GitProblem("Could not save the review session. Review the individual copies.") from exc
        raise
    return entry.id
