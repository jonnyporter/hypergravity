"""Read local objects in parent order. Only live branch tips need a full file map."""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from .journal import Note, replay
from .lines import Keys, Origin, Page, changed, key, update

type Tree = dict[str, Page]
_GIT = ["git", "--no-lazy-fetch", "--no-replace-objects", "-c", "core.fsmonitor=false"]
_FORMAT = "%x00%H%x00%P%x00%an%x00%aI%x00%B"
_PR = re.compile(r"(?:Merge pull request #|\(#)(\d+)\b")
_REVERT = re.compile(r"^This reverts commit ([0-9a-f]{40,64})[.,]", re.M)
_PICK = re.compile(r"^\(cherry picked from commit ([0-9a-f]{40,64})\)$", re.M)


@dataclass(slots=True)
class Commit:
    oid: str
    parents: list[str]
    reason: Origin
    patches: dict[str, bytes | None]
    reverts: str | None


def _commits(data: bytes) -> Iterator[Commit]:
    # With -z the empty field between commits cannot be mistaken for a path or a subject.
    fields = iter(data.split(b"\0"))
    next(fields)
    for sha in fields:
        if not sha:
            break
        oid = sha.decode()
        parents = next(fields).decode().split()
        author = next(fields).decode(errors="replace")
        date = next(fields).decode()
        text = next(fields).decode(errors="replace").rstrip()
        pr = _PR.search(text)
        reason = Origin("git", text, None, date, oid, author=author, pull_request=int(pr[1]) if pr else None)
        revert = _REVERT.search(text)
        blobs: dict[str, bytes | None] = {}
        for record in fields:
            if not record:
                break
            _, mode, _, blob, _ = record.split()
            path = os.fsdecode(next(fields))
            blobs[path] = blob if mode.startswith(b"100") else None
        patches: dict[str, bytes | None] = {}
        if blobs:
            # Pair Git's raw NUL-delimited paths with the patches in the same order.
            parts = re.split(rb"^diff --git ", next(fields), flags=re.M)[1:]
            for (path, blob), part in zip(blobs.items(), parts, strict=True):
                index = re.search(rb"^index \w+\.\.(\w+)", part, re.M)
                if blob and index and index[1] != blob:
                    raise ValueError("Git patch and path disagree")
                patches[path] = part if blob else None
        yield Commit(oid, parents, reason, patches, revert[1] if revert else None)


def _log(project: Path, *revisions: str) -> list[Commit]:
    result = subprocess.run(
        [*_GIT, "log", "--reverse", "--topo-order", "-z", "--raw", "-p", "-U0", "--inter-hunk-context=0",
         "--full-index", "--no-abbrev", "--no-renames",
         "--diff-merges=first-parent", "--no-ext-diff", "--no-textconv", "--no-color", "--no-show-signature",
         "--format=" + _FORMAT, *revisions, "--"],
        cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    if result.returncode:
        return []
    return list(_commits(result.stdout))


_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def _patched(old: Keys, patch: bytes) -> Keys:
    """Keep references to the unchanged lines. Read only the added lines of a unified diff."""
    if b"\nBinary files " in patch:
        return ()
    result: list[bytes] = []
    last = 0
    in_hunk = False
    for line in patch.split(b"\n"):
        if match := _HUNK.match(line):
            count = int(match[2] or b"1")
            start = int(match[1]) - bool(count)
            result.extend(old[last:start])
            last = start + count
            in_hunk = True
        elif in_hunk and line.startswith(b"+"):
            result.append(key(line[1:]))
    result.extend(old[last:])
    return tuple(result)


def _picks(project: Path, commits: list[Commit], notes: dict[str, list[Note]]) -> None:
    """A plain cherry-pick keeps the author, author date and message. Require the same paths too."""
    missing = (notes.keys() - {commit.oid for commit in commits}) - {""}
    if not missing:
        return
    ids = [oid for oid in missing if re.fullmatch("[0-9a-f]{40,64}", oid)]
    original = _log(project, "--no-walk", *ids) if ids else []
    for commit in commits:
        text = commit.reason.message or ""
        trailer = _PICK.search(text)
        candidates = [old.oid for old in original if old.reason.date == commit.reason.date
                      and old.reason.author == commit.reason.author and old.reason.message == text
                      and old.patches.keys() == commit.patches.keys()]
        if trailer and trailer[1] in missing:
            candidates = [trailer[1]]
        if len(candidates) == 1:
            for note in notes[candidates[0]]:
                notes[commit.oid].append(replace(note, origin=replace(note.origin, commit=commit.oid)))


def _inherit(result: Page, source: Page, reason: Origin) -> Page:
    """Of the lines new to the first parent, keep those present in the other parent."""
    if result.keys == source.keys:
        return source
    other = changed(source, result.keys, reason)
    trails = tuple(
        theirs if ours and ours[0] is reason and theirs and theirs[0] is not reason else ours
        for ours, theirs in zip(result.trails, other.trails)
    )
    return Page(result.keys, trails)


def _advance(
    commit: Commit, parents: list[Tree], restored: Tree, notes: list[Note]
) -> Tree:
    base = parents[0] if parents else {}
    files = base.copy()
    if notes:
        replay(files, [note for note in notes if note.path in commit.patches])
    changes = {
        path: _patched(base.get(path, Page()).keys, patch) if patch else ()
        for path, patch in commit.patches.items()
    }
    update(files, changes, commit.reason)
    for path, patch in commit.patches.items():
        if patch is None:
            files.pop(path, None)
            continue
        for source in [*parents[1:], restored]:
            if path in source:
                files[path] = _inherit(files[path], source[path], commit.reason)
    return files


def history(project: Path, recorded: list[Note]) -> Tree:
    commits = _log(project, "HEAD") if project.is_dir() else []
    if not commits:
        files: Tree = {}
        replay(files, recorded)
        return files
    notes: dict[str, list[Note]] = defaultdict(list)
    for note in recorded:
        notes[note.origin.commit or ""].append(note)
    _picks(project, commits, notes)
    children = Counter(oid for commit in commits for oid in commit.parents)
    needed = {commit.reverts for commit in commits if commit.reverts}
    trees: dict[str, Tree] = {}
    undone: dict[str, Tree] = {}
    for commit in commits:
        parents = [trees[oid] for oid in commit.parents]
        if commit.oid in needed and parents:
            undone[commit.oid] = {p: parents[0][p] for p in commit.patches if p in parents[0]}
        restored = undone.get(commit.reverts or "", {})
        files = _advance(commit, parents, restored, notes.get(commit.oid, []))
        trees[commit.oid] = files
        for parent in commit.parents:
            children[parent] -= 1
            if not children[parent]:
                del trees[parent]
    replay(files, notes[""])
    return files
