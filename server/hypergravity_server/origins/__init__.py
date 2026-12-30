"""Why a line of code is there: what was asked for, who wrote it, when, and what was checked.

    origins = Origins(place)                      one file for each project, outside of it
    origins.wrote(...)                            after each step that changed a file
    origins.landed(session, commit, checks)       when its work is committed
    origins.followed(old, new)                    when that commit got another name
    origins.prepare(folder)                       reads what is new in Git, so that asking is quick
    origins.why(folder, path, line, content)      the newest reason first

All of them wait for Git or the disk, so they are called in a thread. The history is read by a program of its
own, so nothing here keeps the app busy. Paths are seen from the root of the repository, and lines are counted
from one.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any, Literal

from ..starting import quietly
from .history import BY_HAND, TELLING, UNKNOWN, Commit, Entry, Index, Page, Reader, Trail, commits, git, head_of, runs
from .journal import FOUND, HAND, STEP, Edit, Journal, Patch, blob_id, is_secret_file
from .lines import Content, again, closes, hunks, indent, key, lines, match, run_of, telling

__all__ = ["Origin", "Origins"]

# Seconds that a question waits for new commits to be read. The first time takes longer.
_PATIENCE = 2.0
_MOST_TEXT = 32 << 20
# Lines further away than this are not around a line.
_NEAR = 10
# For lines that stood somewhere else before, when nobody can say where.
_NOWHERE = 1 << 40
_PULL_REQUEST = re.compile(r"(?:Merge pull request #|\(#)(\d+)\b")


def _beside_all_else() -> dict[str, Any]:
    """What the program does itself elsewhere: whatever the person does comes first."""
    how = quietly()
    if sys.platform == "win32":
        how["creationflags"] |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
    return how


@dataclass(frozen=True, slots=True)
class Origin:
    # A step of a session, a change by hand (or by a program that no session started), or a commit that is
    # all that is known.
    kind: Literal["step", "hand", "git"]
    # What was asked for, or the text of the commit. `None` for a change by hand.
    message: str | None
    # The agent that wrote it. `None` when no session did.
    worker: str | None
    date: str | None
    commit: str | None = None
    checks: Any = None
    session: str | None = None
    step: str | None = None
    # Who made the commit.
    author: str | None = None
    pull_request: int | None = None
    # `exact`: seen all the way. `inferred`: known again after it was moved, copied, renamed or formatted.
    # `around`: nobody can say it for this line, but this is why the lines around it are there.
    confidence: Literal["exact", "inferred", "around"] = "exact"
    # The request may have held a key or a password, so it was never written down.
    is_held_back: bool = False


@dataclass(frozen=True, slots=True)
class Block:
    """Lines of a file that follow each other, and the edit that wrote them or took them away."""

    start: int
    text: list[bytes]
    edit: int = 0


class Origins:
    def __init__(self, database: str | Path) -> None:
        self._path = str(database)
        self._journal = Journal(database)
        self._lock = RLock()
        self._index: Index | None = None
        # How files were after the last step that was seen, by path and session.
        self._last: OrderedDict[tuple[str, str], tuple[bytes, list[bytes]]] = OrderedDict()
        # What each session took away and what it wrote, for finding lines that it moved.
        self._cut: dict[str, list[Block]] = {}
        self._put: dict[str, list[Block]] = {}
        self._asked: dict[str, str] = {}
        self._readers: dict[str, subprocess.Popen[bytes]] = {}
        self._pages: OrderedDict[tuple[str, str, bytes, str], tuple[Page, list[bytes]]] = OrderedDict()
        self._commits: dict[str, Commit] = {}

    def is_reading(self) -> bool:
        with self._lock:
            return any(reader.poll() is None for reader in self._readers.values())

    def close(self) -> None:
        with self._lock:
            for reader in self._readers.values():
                reader.kill()
                reader.wait()
            self._readers.clear()
            self._forget_what_was_read()
            self._last.clear()
            self._cut.clear()
            self._put.clear()
            self._journal.db.close()

    def __enter__(self) -> Origins:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def forget(self, session: str | None = None) -> None:
        """Without a session: everything, with the file. Else what was asked in that one. Its lines keep their
        day, their worker and their commit."""
        with self._lock:
            if session is not None:
                self._journal.forget(session)
                return
            self.close()
            Path(self._path).unlink(missing_ok=True)

    # Writing down

    def wrote(
        self, session: str, message: str, step: str, worker: str, path: str | Path, before: Content, after: Content
    ) -> None:
        name, start, end = str(path), blob_id(before), blob_id(after)
        if start == end or is_secret_file(name):
            return
        old, new = lines(before), lines(after)
        with self._lock:
            number = self._journal.step(session, message, step, worker)
            if self._asked.get(session) != message:
                # What is put somewhere for one request and taken away for the next one did not move.
                self._asked[session] = message
                self._put.pop(session, None)
            if not self._journal.knows(name, start):
                self._note_what_happened_between(number, session, name, start, old)
            self._edit(number, STEP, session, name, start, end, old, new)
            self._last[name, session] = end, new
            self._last.move_to_end((name, session))
            while sum(sum(map(len, text)) for _, text in self._last.values()) > _MOST_TEXT:
                self._last.popitem(last=False)
            self._pages.clear()

    def _note_what_happened_between(self, step: int, session: str, path: str, state: bytes, text: list[bytes]) -> None:
        """The file is not as the last step of this session left it."""
        if (path, session) in self._last:
            before, old = self._last[path, session]
            self._edit(step, HAND, session, path, before, state, old, text)
        elif last := self._journal.last_state(session, path):
            patch = Patch(0, [], [key(line) for line in text], [])
            self._store(step, FOUND, session, path, last, state, patch)

    def _store(self, step: int, kind: int, session: str, path: str, start: bytes, end: bytes, patch: Patch) -> int:
        id = self._journal.edit(step, kind, path, start, end, patch.pack())
        if self._index is not None:
            self._index.add([Edit(id, kind, path, session, int(time.time()), start, end, None)])
        return id

    def _edit(
        self, step: int, kind: int, session: str, path: str, start: bytes, end: bytes, old: list[bytes], new: list[bytes]
    ) -> None:
        found = hunks(old, new)
        links: dict[int, int] = {}
        kept: set[int] = set()
        for (i, _, k, _), some in zip(found, match([(0, hunk) for hunk in found], lambda _: (old, new))):
            for d, link in enumerate(some):
                if link:
                    links[k + d] = 2 * (i + link[0] + 1) + (not link[1])
                    if link[1]:
                        kept.add(i + link[0])
        gone = [Block(i, went) for i, went, _, _ in found if went]
        is_new = {n for _, _, k, came in found for n in range(k, k + len(came)) if n not in links or links[n] & 1}
        for (n, size), _, (_, j), _ in _moved(gone, _blocks(new, is_new), least=1):
            links.update((n + d, 2 * (j + d + 1)) for d in range(size))
            is_new.difference_update(range(n, n + size))
        # A line that went and came is not a new one, also when nobody can say which of them it is. And in the middle of
        # a merge it was Git that put lines there, not somebody's hand.
        lost = {key(line) for block in gone for line in block.text}
        is_merging = kind == HAND and any(line.startswith(b"<<<<<<< ") for line in new)
        unclear = [n for n in is_new if is_merging or (telling(new[n]) and key(new[n]) in lost)]
        for n in unclear:
            links.pop(n, None)
        is_new.difference_update(unclear)
        came = _blocks(new, is_new)
        away = [(n, 1, 0, _NOWHERE) for n in unclear]
        # Something can be put there before it is taken away here, or after.
        for (n, size), _, (g, j), is_sure in _moved(self._cut.get(session, []), came):
            away.append((n, size, self._cut[session][g].edit, j if is_sure else _NOWHERE))
            for d in range(size):
                links.pop(n + d, None)
        patch = Patch(len(old), [(i, len(went), [links.get(k + d, 0) for d in range(len(came))]) for i, went, k, came in found],
                      [key(line) for _, _, _, came in found for line in came], away)  # fmt: skip
        id = self._store(step, kind, session, path, start, end, patch)
        put = self._put.get(session, [])
        for (n, size), f, (_, j), is_sure in _moved(gone, put):
            earlier = self._indexed().patch(self._indexed().by_id[put[f].edit])
            earlier.away.append((n, size, id, j if is_sure else _NOWHERE))
            self._journal.correct(put[f].edit, earlier)
        self._cut[session] = [*self._cut.get(session, []), *(replace(block, edit=id) for block in gone)][-60:]
        # What was changed by hand was there before the step that found it, so the step did not put it there.
        if kind == STEP:
            put += (replace(block, edit=id) for block in came)
        self._put[session] = put[-60:]

    def landed(self, session: str, commit: str, checks: object = None) -> None:
        """The steps of the session that were in no commit yet are in this one. `checks` are a few small facts,
        such as how many passed. What the checks printed doesn't belong here."""
        with self._lock:
            self._journal.land(session, commit, checks)
            self._forget_what_was_read()

    def followed(self, old: str, new: str) -> None:
        with self._lock:
            self._journal.follow(old, new)
            self._forget_what_was_read()

    def _forget_what_was_read(self) -> None:
        self._index = None
        self._pages.clear()

    # Reading

    def _indexed(self) -> Index:
        if self._index is None:
            self._index = Index(self._journal)
        return self._index

    def prepare(self, project: str | Path, patience: float | None = None) -> bool:
        """Reads what is new in Git. False when that takes longer than `patience` seconds. It goes on then."""
        return self._read_up_to(str(project), patience) is not None

    def _read_up_to(self, project: str, patience: float | None) -> str | None:
        """The commit that the folder is at, and nothing when it has none. `None` as long as it is being read."""
        for _ in range(2):  # There can be a new commit when the program that is running already is done.
            head = head_of(project)
            with self._lock:
                if not head or head in self._journal.trees():
                    break
                reader = self._readers.get(project)
                if reader is None or reader.poll() is not None:
                    reader = self._readers[project] = subprocess.Popen(
                        [sys.executable, "-m", __name__, self._path, project], cwd=Path(__file__).parents[2],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_beside_all_else(),
                    )  # fmt: skip
            try:
                reader.wait(patience)
            except subprocess.TimeoutExpired:
                return None
            with self._lock:
                self._pages.clear()
        return head

    def _reader(self, project: str | Path) -> Reader:
        return Reader(self._journal, project, self._indexed(), dict(self._last.values()))

    def why(self, project: str | Path, path: str | Path, line: int, content: Content) -> list[Origin] | None:
        """`content` is the whole file as the person sees it. Empty when nobody can say anything. `None` as long as
        the history is being read, which takes a while only the first time."""
        place = str(project)
        if is_secret_file(str(path)):
            return []
        head = self._read_up_to(place, _PATIENCE)
        if head is None:
            return None
        with self._lock:
            if head and head not in self._journal.trees():
                return []  # It can't be read.
            page, text = self._page(place, str(path), content, head)
            if not 0 < line <= len(text):
                return []
            trail, is_around = _reason_for(page.trails, text, line - 1)
            found: list[Origin] = []
            for entry in trail:
                origin = self._origin(place, entry)
                # Many steps for the same request are one reason.
                if not found or (origin.session, origin.message, origin.commit, origin.kind) != (
                    found[-1].session, found[-1].message, found[-1].commit, found[-1].kind):  # fmt: skip
                    found.append(replace(origin, confidence="around" if is_around else "exact" if entry[2] else "inferred"))
            return found

    def _page(self, project: str, path: str, content: Content, head: str) -> tuple[Page, list[bytes]]:
        place = project, path, blob_id(content), head
        if place in self._pages:
            return self._pages[place]
        reader, text = self._reader(project), lines(content)
        id = self._journal.tree(head).get(path) if head else None
        page = Page(id=id or 0, is_read=not id)
        reader.ready([page])
        if not id or bytes.fromhex(page.oid[:16]) != place[2]:
            page = reader.open_changes(path, place[2].hex(), page, text, head)
        self._pages[place] = page, text
        while len(self._pages) > 40:
            self._pages.popitem(last=False)
        return page, text

    def _origin(self, project: str, entry: Entry) -> Origin:
        id, oid, _ = entry
        if entry[:2] == BY_HAND[:2]:
            return Origin("hand", None, None, None)
        commit = self._commit(project, oid) if oid else None
        author = commit.author if commit else None
        request = _PULL_REQUEST.search(commit.text) if commit else None
        number = int(request[1]) if request else None
        if not id:
            return Origin("git", commit.text if commit else None, None, commit.date if commit else None, oid, author=author, pull_request=number)
        kind, session, text, is_held_back, step, worker, at, checks = self._journal.reason(id)
        date = datetime.fromtimestamp(at, UTC).isoformat()
        if kind != STEP:
            return Origin("hand", None, None, date, oid or None, author=author, pull_request=number)
        return Origin(
            "step", text, worker, date, oid or None, json.loads(checks) if checks and oid else None, session, step, author, number,
            is_held_back=bool(is_held_back),
        )  # fmt: skip

    def _commit(self, project: str, oid: str) -> Commit | None:
        if oid not in self._commits:
            self._commits.update((commit.oid, commit) for commit in commits(project, "--no-walk", oid))
        return self._commits.get(oid)


def _blocks(text: list[bytes], numbers: set[int]) -> list[Block]:
    """The lines with these numbers, those together that follow each other."""
    return [Block(run[0], [text[n] for n in run]) for run in runs(numbers)]


def _moved(gone: list[Block], came: list[Block], *, least: int = 2) -> Iterator[tuple[tuple[int, int], int, tuple[int, int], bool]]:
    """What went and came again: the first line and how many, the block that came, the block that went and the line
    that it was, and whether that is sure. A block that was moved twice comes from where it stood last."""
    old, new = ([run_of(block.text) for block in blocks] for blocks in (gone, came))
    for f, i, size, weight, places in again(old, new, least=least):
        last = max(gone[g].edit for g, _ in places)
        found = [(g, j) for g, j in places if gone[g].edit == last]
        g, j = found[0]
        yield (came[f].start + i, size), f, (g, gone[g].start + j), weight >= TELLING and len(found) == 1


def _reason_for(trails: list[Trail], text: list[bytes], n: int) -> tuple[Trail, bool]:
    """What is known of a line, or else of the ones around it."""
    full = [i for i in range(max(0, n - _NEAR), min(len(text), n + _NEAR)) if text[i].strip()]
    if n in full and trails[n]:
        if telling(text[n]):
            return trails[n], False
        # A line that says nothing is easily mistaken for another one like it. One that ends something belongs to where
        # that begins, and any other to the line above it or below.
        if closes(text[n]):
            above = (i for i in range(n - 1, -1, -1) if text[i].strip() and indent(text[i]) <= indent(text[n]))
            friends = [i for i in [next(above, None)] if i is not None]
        else:
            friends = []
        friends = friends or [i for i in full if i < n][-1:] + [i for i in full if i > n][:1]
        if not friends or any(not trails[i] or trails[i][-1][:2] == trails[n][-1][:2] for i in friends):
            return trails[n], False
    near = sorted((i for i in full if i != n and trails[i]), key=lambda i: abs(i - n))
    return (trails[near[0]] if near else UNKNOWN), True
