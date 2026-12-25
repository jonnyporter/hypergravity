"""Follows every line of a project through its Git history, and joins what was written down with it.

Git says which lines are new in a commit. The journal says who wrote those. What neither of them explains
stays with the commit, and what can't be told apart is unknown.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import Any

from .journal import FOUND, STEP, Edit, Journal, Patch, by_path, short
from .lines import Hunk, again, alike, differences, hunks, key, lines, match, run_of, slack, telling

# An edit in the journal, the commit that brought it, and whether that was seen all the way. Without an edit it is
# the commit itself. The line may also be known again only by what it says.
type Entry = tuple[int, str, bool]
# Why a line is there, the newest reason first. Nothing when nobody can say it.
type Trail = tuple[Entry, ...]

UNKNOWN: Trail = ()
# Changed in the folder, by no step and in no commit yet.
BY_HAND: Entry = (-1, "", True)
_REVERTS = re.compile(r"This reverts commit ([0-9a-f]{40,64})")
_PICKED = re.compile(r"\(cherry picked from commit ([0-9a-f]{7,64})\)")
# How far back the edits of a file are followed, and how often from there to another file.
_CHAIN = 1000
_DEEPEST = 40
# In how many places a copy is looked for in one commit.
_MOST_LOOKS = 1000
# A block with fewer words in it than this says too little to be found again in another file.
TELLING = 4


@dataclass(slots=True)
class Page:
    """One version of a file. `keys` and `trails` have an entry for each line."""

    oid: str = ""
    trails: list[Trail] = field(default_factory=list)
    keys: list[int] | None = field(default_factory=list)
    id: int = 0
    is_read: bool = True


type Tree = dict[str, Page]


@dataclass(slots=True)
class Commit:
    oid: str
    parents: list[str]
    author: str
    date: str
    at: int
    text: str


@dataclass(slots=True)
class File:
    path: str | None
    source: str | None
    oid: str
    hunks: list[Hunk] | None


@dataclass(slots=True)
class Change:
    """A file that differs from all parents of a commit."""

    path: str
    oid: str
    sides: list[tuple[str, Page, list[Hunk]]]
    keys: list[int] = field(default_factory=list)
    trails: list[Any] = field(default_factory=list)
    # The lines that no parent has.
    fresh: dict[int, bytes] = field(default_factory=dict)
    linked: dict[int, tuple[Trail, bool]] = field(default_factory=dict)
    doubtful: set[int] = field(default_factory=set)
    text: list[bytes] | None = None


# The files that lost lines: how one was before, what is different, and how it is now.
type Losses = list[tuple[Page, list[Hunk], Change | None]]


# Git


def git(folder: str | Path, *args: str, given: bytes | None = None) -> bytes | None:
    done = subprocess.run(
        ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", *args], cwd=folder, input=given or b"",
        capture_output=True, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"},
    )  # fmt: skip
    return done.stdout if done.returncode == 0 else None


def head_of(folder: str | Path) -> str:
    return (git(folder, "rev-parse", "--verify", "--quiet", "HEAD^{commit}") or b"").decode().strip()


def commits(folder: str | Path, *which: str) -> list[Commit]:
    told = git(folder, "log", "-z", "--ignore-missing", "--no-show-signature", "--format=%H%x00%P%x00%an%x00%aI%x00%ct%x00%B", *which, "--")
    fields = [part.decode(errors="replace") for part in (told or b"").split(b"\0")]
    return [
        Commit(oid, parents.split(), author, date, int(at), text.strip())
        for oid, parents, author, date, at, text in zip(*(iter(fields),) * 6, strict=False)
    ]


def _changes(folder: str | Path, pairs: list[tuple[str, str | None]]) -> Iterator[list[File]]:
    """What is different in each commit from a parent. Git does all of them in one go."""
    mark = f"={os.urandom(16).hex()}\n"
    with tempfile.TemporaryFile() as given:
        given.write("".join(f"{commit} {parent}\n{mark}" if parent else f"{commit}\n{mark}" for commit, parent in pairs).encode())
        given.seek(0)
        process = subprocess.Popen(
            ["git", "--no-replace-objects", "diff-tree", "--stdin", "--root", "--always", "-r", "-z", "--raw", "-p", "-U0",
             "-M", "--no-abbrev", "--full-index", "--inter-hunk-context=0", "--no-ext-diff", "--no-textconv", "--no-color"],
            cwd=folder, stdin=given, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        assert process.stdout
        end, held, seen = mark.encode(), bytearray(), 0
        with process:
            while chunk := process.stdout.read(1 << 20):
                held += chunk
                while (at := held.find(end, max(0, seen - len(end)))) >= 0:
                    yield _files(bytes(held[:at]))
                    del held[: at + len(end)]
                    seen = 0
                seen = len(held)


def _files(told: bytes) -> list[File]:
    at = told.find(b"\0") + 1
    entries = []
    while told[at : at + 1] == b":":
        about = told[at + 1 : (at := told.index(b"\0", at) + 1) - 1].split(b" ")
        path = os.fsdecode(told[at : (at := told.index(b"\0", at) + 1) - 1])
        source = path
        if about[4][:1] in (b"R", b"C"):
            path = os.fsdecode(told[at : (at := told.index(b"\0", at) + 1) - 1])
        entries.append((about, source, path))
    patches = _patches(told[at:])
    files = []
    for (old_mode, new_mode, old, new, _), source, path in entries:
        was, is_ = old_mode.startswith(b"100"), new_mode.startswith(b"100")
        found = patches.get((old, new), [])
        files.append(File(path if is_ else None, source if was else None, new.decode(), found))
        if not is_ and path != source:
            files.append(File(None, path, "", None))
    return files


_HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _patches(told: bytes) -> dict[tuple[bytes, bytes], list[Hunk] | None]:
    """The hunks for each pair of versions. A binary file has none that can be read."""
    text = told.split(b"\n")
    found: dict[tuple[bytes, bytes], list[Hunk] | None] = {}
    current: list[Hunk] = []
    pair = (b"", b"")
    at = 0
    while at < len(text):
        line = text[at]
        at += 1
        if line.startswith(b"index "):
            old, _, new = line[6:].split(b" ")[0].partition(b"..")
            pair = old, new
            found[pair] = current = []
        elif line.startswith(b"Binary files "):
            found[pair] = None
        elif hunk := _HUNK.match(line):
            i, count, k, size = int(hunk[1]), int(hunk[2] or 1), int(hunk[3]), int(hunk[4] or 1)
            went = [line[1:] for line in text[at : at + count]]
            at += count + (text[at + count].startswith(b"\\"))
            came = [line[1:] for line in text[at : at + size]]
            at += size + (at + size < len(text) and text[at + size].startswith(b"\\"))
            i, k = i - bool(count), k - bool(size)
            # Git counts lines as different that only have other spaces. When it is told not to, it leaves out whole
            # files, also from the list of what has another content.
            parts = differences([key(line) for line in went], [key(line) for line in came]) if went and came else [(0, count, 0, size)]
            current += [(i + a, went[a:b], k + c, came[c:d]) for a, b, c, d in parts]
    return found


# Reading


class Index:
    """The edits of the journal, by where they were and by what came of them."""

    def __init__(self, journal: Journal) -> None:
        self.journal = journal
        self.by_path: dict[str, list[Edit]] = {}
        self.by_after: dict[bytes, list[Edit]] = defaultdict(list)
        self.by_id: dict[int, Edit] = {}
        self._patches: dict[int, Patch] = {}
        self.add(journal.edits())

    def add(self, edits: Iterable[Edit]) -> None:
        for path, some in by_path(edits).items():
            self.by_path.setdefault(path, []).extend(some)
            for edit in some:
                self.by_after[edit.after].append(edit)
                self.by_id[edit.id] = edit

    def patch(self, edit: Edit) -> Patch:
        if edit.id not in self._patches:
            self._patches[edit.id] = self.journal.patch(edit.id)
        return self._patches[edit.id]

    def before(self, edit: Edit) -> Edit | None:
        """The one that left the file as this one found it, if possible one of the same session."""
        found = [other for other in self.by_after.get(edit.before, ()) if other.path == edit.path and other.id < edit.id]
        return max(found, key=lambda other: (other.session == edit.session, other.id), default=None)


# What the journal says of a line: the edits that wrote it, the newest first, and why it was there before them.
# `None` when that has to be asked in Git.
type Claim = tuple[tuple[int, ...], Trail | None]


class Reader:
    def __init__(self, journal: Journal, folder: str | Path, index: Index, texts: dict[bytes, list[bytes]]) -> None:
        self._journal = journal
        self._folder = folder
        self._index = index
        # The last states of files that are being worked on, as long as they are in memory.
        self._texts = texts
        self._wanted = {edit.before for edits in index.by_path.values() for edit in edits}
        self._versions: dict[tuple[str, bytes], Page] = {}
        # Where the files are before the change that is looked at.
        self._before: list[Tree] = []
        # In which file a line was written first, for finding copies. Without it, Git searches.
        self._where: dict[int, str] | None = None
        self._renamed: dict[str, str] = {}
        # The names that a file had before.
        self._names: dict[str, set[str]] = {}
        self._removed: dict[str, dict[str, list[tuple[int, Trail]]]] = {}
        self._aliases: dict[str, set[str]] = defaultdict(set)
        self._searches = 0
        self._looks = 0
        # What is known of a file after an edit, for the commit that is read. Those that are still being put
        # together are in it too, with nothing, because lines can go back and forth between two files.
        self._composed: dict[int, tuple[list[Claim], list[int], bool]] = {}
        self._depth = 0
        self._tip = ""
        self._is_alone = False
        self._is_plain = False

    # All commits

    def read(self, longest: float = 0) -> None:
        """A commit that takes more seconds than `longest` is read in the plain way: what is new in it is there because
        of it. Only a program of its own can be interrupted like that."""
        head = head_of(self._folder)
        known = set(self._journal.trees())
        if not head or head in known:
            return
        began = int(time.time())
        order = ("--reverse", "--date-order", head)
        todo = commits(self._folder, *order, *(f"^{tip}" for tip in known))
        inside = {commit.oid for commit in todo}
        outside = {oid for commit in todo for oid in commit.parents} - inside
        undone = {oid for commit in todo for oid in _REVERTS.findall(commit.text)}
        if not todo or not outside <= known or not outside or undone - inside:
            todo, outside, self._where = commits(self._folder, *order), set(), {}
            undone = {oid for commit in todo for oid in _REVERTS.findall(commit.text)}
        self._removed = {oid: {} for oid in undone}
        self._find_aliases(todo)
        trees: dict[str, Tree] = {oid: self.stored(oid) for oid in outside}
        children = Counter(oid for commit in todo for oid in commit.parents)
        shallow = self._shallow()
        told = _changes(self._folder, [(commit.oid, parent) for commit in todo for parent in commit.parents or [None]])
        for commit in todo:
            sides = [(trees[oid] if oid else {}, next(told)) for oid in commit.parents or [None]]
            self._is_plain = False
            try:
                if longest:
                    signal.setitimer(signal.ITIMER_PROF, longest)
                tree = self._advance(commit, sides, is_cut_off=commit.oid in shallow)
            except TimeoutError:
                self._is_plain = True
                tree = self._advance(commit, sides, is_cut_off=commit.oid in shallow)
            finally:
                if longest:
                    signal.setitimer(signal.ITIMER_PROF, 0)
            trees[commit.oid] = tree
            for oid in commit.parents:
                children[oid] -= 1
                if not children[oid]:
                    del trees[oid]
        tree = trees[head]
        self._journal.keep(
            head, {path: page.id for path, page in tree.items() if page.id},
            {path: _written(page) for path, page in tree.items() if not page.id}, began,
        )  # fmt: skip

    def stored(self, commit: str) -> Tree:
        return {path: Page(id=id, is_read=False) for path, id in self._journal.tree(commit).items()}

    def _shallow(self) -> set[str]:
        """Where a history that was fetched in part begins. What is there came from before."""
        place = (git(self._folder, "rev-parse", "--path-format=absolute", "--git-path", "shallow") or b"").decode().strip()
        try:
            return set(Path(place).read_text().split()) if place else set()
        except OSError:
            return set()

    def _find_aliases(self, todo: list[Commit]) -> None:
        """A commit that was picked or rebased has another name, but the same author, date and text."""
        landed = {edit.landed for edit in self._index.by_id.values() if edit.landed}
        for commit in todo:
            self._aliases[commit.oid].update(_PICKED.findall(commit.text))
        if elsewhere := [oid for oid in landed if not any(commit.oid.startswith(oid) for commit in todo)]:
            same: dict[tuple[str, str, str], list[str]] = defaultdict(list)
            for commit in commits(self._folder, "--no-walk", *elsewhere):
                same[commit.author, commit.date, commit.text].append(commit.oid)
            for commit in todo:
                self._aliases[commit.oid].update(same.get((commit.author, commit.date, commit.text), ()))

    def _lands(self, edit: Edit, commit: Commit | None) -> bool:
        landed = edit.landed
        if not landed or commit is None:
            return False
        return any(oid.startswith(landed) or landed.startswith(oid) for oid in (commit.oid, *self._aliases[commit.oid]))

    def ready(self, pages: Iterable[Page]) -> None:
        """Loads pages that are kept, and the text of their lines from Git."""
        todo = [page for page in pages if self._loaded(page).keys is None]
        for page, text in zip(todo, self.texts_of([page.oid for page in todo])):
            page.keys = [key(line) for line in text]
            if len(page.keys) != len(page.trails):
                page.trails = [UNKNOWN] * len(page.keys)

    def _loaded(self, page: Page) -> Page:
        if not page.is_read:
            _read_into(page, self._journal.page(page.id))
        return page

    def texts_of(self, oids: list[str]) -> list[list[bytes]]:
        if not oids:
            return []
        told = git(self._folder, "cat-file", "--batch", given="".join(f"{oid}\n" for oid in oids).encode()) or b""
        found, at = [], 0
        for _ in oids:
            end = told.find(b"\n", at)
            about = told[at:end].split(b" ")
            at = end + 1
            if len(about) != 3:
                found.append([])
                continue
            found.append(lines(told[at : at + int(about[2])]))
            at += int(about[2]) + 1
        return found

    def _advance(self, commit: Commit, sides: list[tuple[Tree, list[File]]], *, is_cut_off: bool) -> Tree:
        (first, files), *others = sides
        others_by_path = [(parent, {file.path: file for file in told if file.path}) for parent, told in others]
        tree = dict(first)
        changes: list[Change] = []
        for file in files:
            before = first.get(file.source) if file.source else None
            if file.source and file.source != file.path:
                tree.pop(file.source, None)
                if file.path:
                    # The file that got the name is there now, so its name leads nowhere else. That way the names
                    # never lead in a circle, also when a file gets its old name back.
                    self._renamed.pop(file.path, None)
                    self._renamed[file.source] = file.path
                    self._names[file.path] = {file.source, *self._names.pop(file.source, ())} - {file.path}
            if not file.path:
                continue
            tree.pop(file.path, None)
            same = next((parent for parent, by in others_by_path if file.path not in by), None)
            if same is not None:
                if file.path in same:
                    tree[file.path] = same[file.path]
                continue
            if file.hunks is None:
                tree[file.path] = Page(file.oid)
                continue
            change = Change(file.path, file.oid, [(file.source or file.path, before or Page(), file.hunks)])
            for parent, by in others_by_path:
                other = by[file.path]
                if other.hunks is not None:
                    change.sides.append((other.source or file.path, parent.get(other.source or "") or Page(), other.hunks))
            changes.append(change)
        self.ready([page for change in changes for _, page, _ in change.sides])
        self._tip = commit.parents[0] if commit.parents else ""
        if commit.oid in self._removed:
            self._removed[commit.oid] = self._take_note_of_removed(files, first)
        self._before = [parent for parent, _ in sides]
        by_path = {change.path: change for change in changes}
        losses = [(parent[file.source], file.hunks, by_path.get(file.path or "")) for parent, told in sides for file in told
                  if file.hunks and file.source in parent]  # fmt: skip
        self.build(changes, losses, commit, UNKNOWN if is_cut_off else ((0, commit.oid, True),))
        for change in changes:
            tree[change.path] = page = Page(change.oid, change.trails, change.keys)
            if (state := short(change.oid)) in self._wanted:
                self._versions[change.path, state] = page
        return tree

    def _take_note_of_removed(self, files: list[File], tree: Tree) -> dict[str, list[tuple[int, Trail]]]:
        """For the time when this commit is reverted."""
        found = {}
        for file in files:
            page = tree.get(file.source or "")
            if page and file.hunks:
                self.ready([page])
                found[file.path or file.source or ""] = [
                    (key(line), trail) for i, went, _, _ in file.hunks for line, trail in zip(went, page.trails[i : i + len(went)])]  # fmt: skip
        return found

    # One commit, or the open changes in a folder

    def build(self, changes: list[Change], losses: Losses, commit: Commit | None, mine: Trail) -> None:
        """Finds the trail of each line. `mine` is for the ones that nobody else explains."""
        self._composed.clear()
        self._looks = _MOST_LOOKS
        for change in changes:
            _lay_out(change)
            if self._is_plain:
                change.trails = [mine if trail is None else trail for trail in change.trails]
        if self._is_plain:
            return
        self._link(changes)
        born: dict[int, list[int]] = {}
        for number, change in enumerate(changes):
            claims = self._claims(change, commit)
            born[number] = fresh = []
            for n in change.fresh:
                trail, is_new = _explained(change.linked.get(n), claims.get(n), mine)
                change.trails[n] = trail
                if is_new:
                    fresh.append(n)
        if commit is not None:
            for oid in _REVERTS.findall(commit.text):
                self._restore(changes, self._removed.get(oid, {}))
        self._follow_moves(changes, losses)
        for number, change in enumerate(changes):
            self._follow_copies(change, born[number], self._before[0])
        for number, change in enumerate(changes):
            for n in change.doubtful:
                change.trails[n] = UNKNOWN
            if self._where is not None:
                for n in born[number]:
                    if telling(change.fresh[n]) > 1:
                        self._where.setdefault(change.keys[n], change.path)

    def _link(self, changes: list[Change]) -> None:
        for side in range(max((len(change.sides) for change in changes), default=0)):
            places = [(change, change.sides[side][1], hunk) for change in changes for hunk in (change.sides[side][2] if side < len(change.sides) else ())]
            sides = {change.path: (change.sides[side][1], change) for change in changes if side < len(change.sides)}

            def whole(path: object) -> tuple[list[bytes], list[bytes]]:
                page, change = sides[str(path)]
                old, new = self.texts_of([page.oid, change.oid])
                return old, change.text or new

            for (change, page, (i, _, k, _)), links in zip(places, match([(change.path, hunk) for change, _, hunk in places], whole)):
                for d, link in enumerate(links):
                    if link is None or k + d not in change.fresh or i + link[0] >= len(page.trails):
                        continue
                    known = change.linked.get(k + d)
                    if known is None or (link[1] and not known[1]):
                        change.linked[k + d] = page.trails[i + link[0]], link[1]

    def _restore(self, changes: list[Change], removed: dict[str, list[tuple[int, Trail]]]) -> None:
        for change in changes:
            names = (change.path, change.sides[0][0], *self._names.get(change.path, ()))
            old = next((removed[name] for name in names if name in removed), [])
            fresh = list(change.fresh)
            gone, came = [value for value, _ in old], [change.keys[n] for n in fresh]
            of_gone, of_came, all_trails = Counter(gone), Counter(came), defaultdict(set)
            for value, trail in old:
                all_trails[value].add(trail)
            for i, k, size in alike(gone, came):
                # When only a part came back, it can be any of the lines that say the same.
                is_clear = any(of_gone[value] == of_came[value] or len(all_trails[value]) == 1 for value in gone[i : i + size])
                for d in range(size):
                    trail = old[i + d][1] if is_clear else UNKNOWN
                    change.trails[fresh[k + d]] = _by_content(trail)
                    change.linked[fresh[k + d]] = trail, True

    def _follow_moves(self, changes: list[Change], losses: Losses) -> None:
        """Lines that went at one place and came at another."""
        fresh = [(change, run) for change in changes
                 for run in runs([n for n in change.fresh if not (n in change.linked and change.linked[n][1])])]  # fmt: skip
        if not losses or not fresh:
            return
        self.ready([page for page, _, _ in losses])
        gone = [(went, page.trails[i : i + len(went)], change, page) for page, all_hunks, change in losses
                for i, went, _, _ in all_hunks if went and i + len(went) <= len(page.trails)]  # fmt: skip
        old = [run_of(text) for text, _, _, _ in gone]
        new = [run_of([change.fresh[n] for n in run]) for change, run in fresh]
        anchors: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
        for f, i, size, weight, places in again(old, new, least=1):
            change, run = fresh[f]
            # A single short line that goes in one file and comes in another is more likely a coincidence.
            is_moved = weight >= TELLING or all(gone[g][2] is change for g, _ in places)
            for d in range(size):
                trails = {gone[g][1][j + d] for g, j in places} if is_moved else set()
                change.trails[run[i + d]] = _by_content(trails.pop()) if len(trails) == 1 else UNKNOWN
                change.linked[run[i + d]] = change.trails[run[i + d]], True
            if len(places) == 1 and is_moved:
                anchors[f, places[0][0]].append((i, places[0][1], size))
        # What lies between lines that moved together was changed on the way.
        gaps = []
        for (f, g), found in anchors.items():
            i = j = 0
            for start, source, size in [*found, (len(new[f][0]), len(old[g][0]), 0)]:
                if i < start and j < source:
                    gaps.append(((f, g), (j, gone[g][0][j:source], i, [fresh[f][0].fresh[n] for n in fresh[f][1][i:start]])))
                i, j = max(i, start + size), max(j, source + size)

        def whole(place: Any) -> tuple[list[bytes], list[bytes]]:
            old, new = self.texts_of([gone[place[1]][3].oid, fresh[place[0]][0].oid])
            return old, fresh[place[0]][0].text or new

        for ((f, g), (j, _, i, _)), links in zip(gaps, match(gaps, whole)):
            change, run = fresh[f]
            for d, link in enumerate(links):
                n = run[i + d]
                if link and not (n in change.linked and change.linked[n][1]):
                    trail = gone[g][1][j + link[0]]
                    change.trails[n] = _by_content(trail) if link[1] else change.trails[n][:1] + _by_content(trail)
                    change.linked[n] = trail, link[1]
        # The same line went and came, but there is too little in it to tell whether it is the same one. It is not
        # another line that was changed either.
        lost = {value for keys, _ in old for value in keys}
        for change, run in fresh:
            for n in run:
                if change.keys[n] in lost and not (n in change.linked and change.linked[n][1]):
                    change.trails[n] = UNKNOWN

    def _follow_copies(self, change: Change, born: list[int], tree: Tree) -> None:
        """A block that stands somewhere else too, and has enough in it to be known again."""
        for run in runs([n for n in born if not (n in change.linked and change.linked[n][1])]):
            keys, weights = [change.keys[n] for n in run], [telling(change.fresh[n]) for n in run]
            if sum(weights) < 8 or len(run) < 3:
                continue
            done = 0
            for i in sorted(range(len(run)), key=lambda i: -weights[i])[:3] if self._where is None else range(len(run)):
                if i < done or weights[i] < 2 or self._looks <= 0:
                    continue
                low, high, trails = self._copy_at(keys, weights, i, done, change.fresh[run[i]], tree)
                if high:
                    for d, trail in enumerate(trails):
                        change.trails[run[low + d]] = change.trails[run[low + d]] + trail
                    done = high

    def _copy_at(self, keys: list[int], weights: list[int], i: int, least: int, line: bytes, tree: Tree) -> tuple[int, int, list[Trail]]:
        """The block around this line as far as it stands somewhere else, and why it is there. When there are several
        such places, it is the one with the most of it."""
        found: list[tuple[int, int, int, list[Trail]]] = []
        for path in self._paths_with(keys[i], line, tree):
            page = tree[path]
            self.ready([page])
            self._looks -= 1
            assert page.keys is not None
            for j in [j for j, value in enumerate(page.keys) if value == keys[i]][:8] if keys[i] in page.keys else ():
                up = down = 0
                while i - up > least and j - up > 0 and keys[i - up - 1] == page.keys[j - up - 1]:
                    up += 1
                while i + down < len(keys) and j + down < len(page.keys) and keys[i + down] == page.keys[j + down]:
                    down += 1
                weight = sum(weights[i - up : i + down])
                if weight >= 8 and sum(map(bool, keys[i - up : i + down])) >= 3:
                    found.append((weight, i - up, i + down, [_by_content(trail) for trail in page.trails[j - up : j + down]]))
        most = max((weight for weight, _, _, _ in found), default=0)
        best = [(low, high, trails) for weight, low, high, trails in found if weight == most]
        if not best:
            return 0, 0, []
        low, high, trails = best[0]
        return low, high, trails if all(other == best[0] for other in best) else [UNKNOWN] * (high - low)

    def _paths_with(self, value: int, line: bytes, tree: Tree) -> list[str]:
        if self._where is not None:
            path = self._where.get(value)
            while path and path not in tree:
                path = self._renamed.get(path)
            return [path] if path else []
        if not self._tip or self._searches >= 12:
            return []
        self._searches += 1
        told = git(self._folder, "grep", "-l", "-z", "-F", "-I", "-e", line.strip().decode(errors="surrogateescape"), self._tip, "--")
        paths = [os.fsdecode(part.partition(b":")[2]) for part in (told or b"").split(b"\0")[:3] if part]
        return [path for path in paths if path in tree]

    def open_changes(self, path: str, state: str, page: Page, text: list[bytes], head: str) -> Page:
        """A file as it is in the folder now, on top of the last commit."""
        old = self.texts_of([page.oid])[0] if page.oid else []
        change = Change(path, state, [(path, page, hunks(old, text))], text=text)
        merging = (git(self._folder, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") or b"").strip() if head else b""
        # Without Git nobody knows what was there before the first step. In the middle of a merge, lines come from
        # the other side too.
        self._is_alone = not head
        mine = UNKNOWN if merging or not (head or path in self._index.by_path) else (BY_HAND,)
        self._before = [self.stored(head) if head else {}]
        self.build([change], [(page, change.sides[0][2], change)], None, mine)
        return Page(state, change.trails, change.keys)

    # The journal

    def _claims(self, change: Change, commit: Commit | None) -> dict[int, tuple[Trail, Trail | None]]:
        """For each new line the entries of the journal that explain it, and what was before them."""
        if not change.fresh or not self._index.by_id:
            return {}
        # A commit only knows the second. What was written in the same one may have been before it.
        until = commit.at + 1 if commit else time.time()
        state = short(change.oid)
        names = {change.path, *(source for source, _, _ in change.sides)}
        names.update(*(self._names.get(name, ()) for name in tuple(names)))
        # What was written after the commit can't be the reason for it, unless it was said to be in it.
        exact = [edit for edit in self._index.by_after.get(state, ()) if edit.at <= until + 5 or self._lands(edit, commit)]
        # The same text in another file can have got another name before the commit. When it is still there or came with
        # another commit, this one is a copy.
        exact = [edit for edit in exact if edit.path in names] or [
            edit for edit in exact if len(change.keys) > 3 and self._lands(edit, commit) >= bool(edit.landed) and not self._there(edit.path, state)]  # fmt: skip
        found: dict[int, tuple[Trail, Trail | None]] = {}

        by_hand: set[int] = set()

        def candidates() -> Iterator[tuple[Edit, bool]]:
            best = max(exact, key=lambda edit: (self._lands(edit, commit), edit.id), default=None)
            if best:
                yield best, True
            if len(found) == len(change.fresh) and not by_hand:
                return
            last: dict[tuple[str, str], tuple[bool, Edit]] = {}
            for edit in chain.from_iterable(self._index.by_path.get(name, ()) for name in names):
                is_told = self._lands(edit, commit)
                place = edit.session, edit.path
                if edit is not best and (is_told or (edit.at < until and edit.before != state and not last.get(place, (False,))[0])):
                    last[place] = is_told, edit
            yield from ((edit, told) for told, edit in sorted(last.values(), key=lambda c: (-c[0], -c[1].id))[:6])

        for edit, is_told in candidates():
            claims, keys, touches = self._compose(edit)
            pairs = [(n, n) for n in change.fresh] if edit.after == state else self._aligned(edit, keys, change)
            # What a session wrote can come to another one with a merge. For that one it looks like a change by hand.
            pairs = [(m, n) for m, n in pairs if n in change.fresh and m < len(claims) and (n not in found or (
                n in by_hand and self._is_step(claims[m]) and telling(change.fresh[n])))]  # fmt: skip
            if not (is_told or touches) and sum(telling(change.fresh[n]) for m, n in pairs if claims[m][0]) < TELLING:
                continue
            for m, n in pairs:
                ids, older = claims[m]
                if ids or older is not None or self._is_alone:
                    # Without a word about it, the commit can also have the same lines for another reason.
                    is_sure = commit is None or is_told or edit.after == state
                    found[n] = tuple((id, commit.oid if commit else "", is_sure) for id in ids), older
                    (by_hand.discard if self._is_step(claims[m]) or not ids else by_hand.add)(n)
        return found

    def _is_step(self, claim: Claim) -> bool:
        return bool(claim[0]) and self._index.by_id[claim[0][0]].kind == STEP

    def _aligned(self, edit: Edit, keys: list[int], change: Change) -> Iterable[tuple[int, int]]:
        """Which line of the state after an edit became which line of a file that is a little different."""
        old = self._text_of(edit.after)
        if len(old) != len(keys):
            pairs = dict(_pairs(keys, change.keys))
            # A line that is there once on both sides is the same one, also at another place.
            count, came = Counter(keys), Counter(change.keys)
            where = {value: m for m, value in enumerate(keys) if count[value] == 1 and m not in pairs}
            moved = [(where[value], n) for n in change.fresh if came[value := change.keys[n]] == 1 and value in where and telling(change.fresh[n])]
            return [*pairs.items(), *moved]
        if change.text is None:
            change.text = self.texts_of([change.oid])[0]
        return _followed(old, change.text)

    def _text_of(self, state: bytes) -> list[bytes]:
        """Also of a version that is in Git somewhere, such as in a branch that was squashed."""
        if state not in self._texts:
            self._texts[state] = self.texts_of([state.hex()])[0]
        return self._texts[state]

    def _there(self, path: str, state: bytes) -> Page | None:
        """The file as it was before the change that is looked at, if it was like that."""
        for tree in self._before if state else ():
            if path in tree and short(self._loaded(tree[path]).oid) == state:
                return tree[path]
        return None

    def _version(self, path: str, state: bytes) -> Page | None:
        return self._there(path, state) or self._versions.get((path, state))

    def _compose(self, edit: Edit) -> tuple[list[Claim], list[int], bool]:
        if edit.id not in self._composed:
            self._composed[edit.id] = [], [], False
            if self._depth < _DEEPEST:
                self._depth += 1
                self._composed[edit.id] = self._put_together(edit)
                self._depth -= 1
        return self._composed[edit.id]

    def _put_together(self, edit: Edit) -> tuple[list[Claim], list[int], bool]:
        """Goes back to a version that Git has, and from there through all edits up to this one."""
        steps = [edit]
        while not (base := self._version(steps[-1].path, steps[-1].before)) and len(steps) < _CHAIN:
            before = self._index.before(steps[-1])
            if before is None:
                break
            steps.append(before)
        first = self._index.patch(steps[-1])
        claims: list[Claim] = [((), None)] * first.before
        keys = [-1 - j for j in range(first.before)]
        is_known = bool(base) or not steps[-1].before
        if base:
            self.ready([base])
            if base.keys is not None and (steps[-1].kind == FOUND or len(base.keys) == first.before):
                claims, keys = [((), trail) for trail in base.trails], base.keys
        elif (text := self._text_of(steps[-1].before)) and (steps[-1].kind == FOUND or len(text) == first.before):
            claims, keys, is_known = [((), None)] * len(text), [key(line) for line in text], True
        elif steps[-1].kind == FOUND:
            # Nobody knows what the file was before that.
            claims, keys = [((), None)] * len(first.keys), first.keys
        for one in reversed(steps):
            claims, keys = self._applied(one, claims, keys)
        return claims, keys, is_known

    def _applied(self, edit: Edit, claims: list[Claim], keys: list[int]) -> tuple[list[Claim], list[int]]:
        patch = self._index.patch(edit)
        if edit.kind == FOUND:
            # Only the keys of a file that somebody changed while nobody looked. When it is not known what every line
            # was before, a line that nobody knows need not be a new one.
            new: list[Claim] = [((), None) if min(keys, default=0) < 0 else ((edit.id,), None)] * len(patch.keys)
            at = at_b = 0
            for i, k, size in [*alike(keys, patch.keys), (len(keys), len(patch.keys), 0)]:
                if i > at:  # Some went there, so the new ones can be the same in another form.
                    new[at_b:k] = [((), UNKNOWN)] * (k - at_b)
                new[k : k + size] = claims[i : i + size]
                at, at_b = i + size, k + size
            return new, patch.keys
        after: list[Claim] = []
        after_keys: list[int] = []
        at = taken = 0
        for start, went, links in patch.hunks:
            after += claims[at:start]
            after_keys += keys[at:start]
            for link in links:
                ids, older = claims[(link >> 1) - 1] if link > 1 else ((), None)
                after.append((ids, older) if link and not link & 1 else ((edit.id, *ids), older))
            after_keys += patch.keys[taken : taken + len(links)]
            taken += len(links)
            at = start + went
        after += claims[at:]
        after_keys += keys[at:]
        for line, size, taker, place in patch.away:
            source = self._index.by_id.get(taker)
            before = self._index.before(source) if source else None
            page = self._version(source.path, source.before) if source else None
            if page:
                self.ready([page])
            known = [((), trail) for trail in page.trails] if page else self._compose(before)[0] if before and before.id != edit.id else []
            for d in range(size):
                ids, older = known[place + d] if place + d < len(known) else ((), None)
                # It stood elsewhere before, so this edit is not the reason, also when nobody knows what is.
                after[line + d] = ids, older if ids or older else UNKNOWN
        return after, after_keys


def _explained(link: tuple[Trail, bool] | None, claim: tuple[Trail, Trail | None] | None, mine: Trail) -> tuple[Trail, bool]:
    """The trail of a new line, and whether nothing before it is known."""
    if link and link[1]:
        return _by_content(link[0]), False
    if claim:
        entries, older = claim
        if not entries:
            return _by_content(older or UNKNOWN), False
        return entries + (older if older is not None else link[0] if link else ()), older is None and link is None
    if link:
        return mine and mine + link[0], False
    return mine, True


def _lay_out(change: Change) -> None:
    """Puts together what the parents know of each line. What no parent has is new."""
    laid = []
    for _, page, all_hunks in change.sides:
        keys: list[int] = []
        trails: list[Trail | None] = []
        fresh: dict[int, bytes] = {}
        doubtful: set[int] = set()
        at, old = 0, page.keys or []
        for i, went, k, came in all_hunks:
            keys += old[at:i]
            trails += page.trails[at:i]
            if len(keys) != k:
                break  # Git counts other lines than we do, so nothing is known.
            fresh.update(enumerate(came, k))
            keys += [key(line) for line in came]
            trails += [None] * len(came)
            at = i + len(went)
        else:
            keys += old[at:]
            trails += page.trails[at:]
            for i, went, k, came in all_hunks:
                doubtful |= _twins(page, keys, i, went, k, came)
            laid.append((keys, trails, fresh, doubtful))
    sizes = Counter(len(keys) for keys, _, _, _ in laid)
    if not laid or len(sizes) > 1:
        i, went, k, came = (change.sides[0][2] or [(0, [], 0, [])])[-1]
        change.keys, change.trails = [0] * (k + len(came)), [UNKNOWN] * (k + len(came))
        return
    change.keys, change.trails, change.fresh, change.doubtful = laid[0]
    for _, trails, fresh, doubtful in laid[1:]:
        change.fresh = {n: line for n, line in change.fresh.items() if n in fresh}
        change.doubtful &= doubtful
        for n, (ours, theirs) in enumerate(zip(change.trails, trails)):
            if ours is None:
                change.trails[n] = theirs
            elif theirs is not None and theirs != ours:
                change.trails[n] = _one_of(ours, theirs, change.trails[n - 1] if n else None)


def _twins(page: Page, keys: list[int], i: int, went: list[bytes], k: int, came: list[bytes]) -> set[int]:
    """A block that repeats the one next to it. Nobody can say which of the two is the new one, or which of
    them is gone."""
    if came and not went:
        size = len(came)
        up, down = slack(keys, k, k + size, max(0, k - size), min(len(keys), k + 2 * size))
        if up + down >= size:
            return set(range(k - min(up, size), k + size + min(down, size)))
    elif went and not came:
        old, size = page.keys or [], len(went)
        up, down = slack(old, i, i + size, max(0, i - size), min(len(old), i + 2 * size))
        if up + down >= size:
            above = {k - d for d in range(1, min(up, size) + 1) if page.trails[i - d] != page.trails[i - d + size]}
            return above | {k + d for d in range(min(down, size)) if page.trails[i + size + d] != page.trails[i + d]}
    return set()


def _one_of(ours: Trail, theirs: Trail, above: Trail | None) -> Trail:
    """Both parents have the line for different reasons. It belongs to the block that it stands in."""
    if ours[:1] == theirs[:1]:
        return max(ours, theirs, key=len)
    if above:
        for trail in (ours, theirs):
            if trail and trail[-1] == above[-1]:
                return trail
    return ours or theirs


def _by_content(trail: Trail) -> Trail:
    return tuple((id, oid, False) for id, oid, _ in trail)


def _pairs(a: Sequence[int], b: Sequence[int]) -> Iterator[tuple[int, int]]:
    """The lines that both have, in order."""
    for i, k, size in alike(a, b):
        yield from zip(range(i, i + size), range(k, k + size))


def _followed(old: list[bytes], new: list[bytes]) -> Iterator[tuple[int, int]]:
    """Also over a formatter, and to another place."""
    found = hunks(old, new)
    for f, d, size, _, places in again([run_of(went) for _, went, _, _ in found], [run_of(came) for _, _, _, came in found], least=1):
        if len(places) == 1:
            g, j = places[0]
            yield from zip(range(found[g][0] + j, found[g][0] + j + size), range(found[f][2] + d, found[f][2] + d + size))
    i = k = 0
    for start, went, start_b, came in [*found, (len(old), [], len(new), [])]:
        yield from zip(range(i, start), range(k, start_b))
        i, k = start + len(went), start_b + len(came)
    for (start, _, start_b, _), links in zip(found, match([(0, hunk) for hunk in found], lambda _: (old, new))):
        yield from ((start + link[0], start_b + d) for d, link in enumerate(links) if link and link[1])


def runs(numbers: Iterable[int]) -> Iterator[list[int]]:
    """Numbers that follow each other."""
    run: list[int] = []
    for n in sorted(numbers):
        if run and n != run[-1] + 1:
            yield run
            run = []
        run.append(n)
    if run:
        yield run


# Keeping a page


def _written(page: Page) -> list[Any]:
    names: dict[str, int] = {}
    trails: dict[Trail, int] = {}
    runs: list[list[int]] = []
    for trail in page.trails:
        number = trails.setdefault(trail, len(trails))
        if runs and runs[-1][0] == number:
            runs[-1][1] += 1
        else:
            runs.append([number, 1])
    told = [[x for id, oid, seen in trail for x in (id, names.setdefault(oid, len(names)), int(seen))] for trail in trails]
    return [page.oid, list(names), told, runs]


def _read_into(page: Page, data: list[Any]) -> None:
    page.oid, names, told, runs = data
    trails = [tuple((x[i], names[x[i + 1]], bool(x[i + 2])) for i in range(0, len(x), 3)) for x in told]
    page.trails = [trail for number, count in runs for trail in [trails[number]] * count]
    page.keys = None
    page.is_read = True
