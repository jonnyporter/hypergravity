"""What people typed into files, so that nobody takes it out without a word. Agents write whole files from memory."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
import zlib
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from itertools import groupby, pairwise
from typing import Any

from ..db import Database, utc_now
from .merge import blocks

logger = logging.getLogger(__name__)

_MOST_FILES = 200
_MOST_DROPPED = 20
_KEPT_FOR = 30 * 24 * 60 * 60
# A shorter line is only the same one when it stands alone. `x = 5` is also a part of `max = 50`.
_LONG_ENOUGH = 8
# So many letters are searched for lines that somebody has joined or broken. That takes about 50 ms.
_MOST_SEARCHED = 50_000_000


@dataclass
class Dropped:
    """Lines that a person typed and somebody else took out."""

    id: str
    lines: list[str]
    who: str | None
    at: str
    # What is between these two texts comes back, see `TakenOut`.
    mine: str
    without: str
    # How often each of the lines still stood in the file afterwards.
    left: dict[str, int] = field(default_factory=dict)

    def is_in(self, lines: Sequence[str], *, elsewhere: bool = False) -> bool:
        """Whether they are there again. In another file it does not matter what was left here."""
        there = Counter(_bare(line) for line in lines)
        wanted = Counter(filter(None, map(_bare, self.lines)))
        left = {} if elsewhere else self.left
        return all(there[bare] >= times + left.get(bare, 0) for bare, times in wanted.items())


@dataclass
class _File:
    """A file as it was seen last, and as it would be if the person had typed nothing. The difference is
    what they typed."""

    base: list[str]
    lines: list[str]
    branch: str | None
    at: float
    dropped: list[Dropped] = field(default_factory=list)

    def are_again(self, lines: Sequence[str]) -> list[str]:
        """Those that were gone and are there again. Nothing is to be done about them any more."""
        again = [one.id for one in self.dropped if one.is_in(lines)]
        self.dropped = [one for one in self.dropped if one.id not in again]
        return again

    def packed(self) -> bytes:
        return zlib.compress(json.dumps(asdict(self)).encode(), 1)


def _unpacked(data: bytes) -> _File:
    given: dict[str, Any] = json.loads(zlib.decompress(data))
    return _File(**{**given, "dropped": [Dropped(**one) for one in given["dropped"]]})


class ByHand:
    """One for the whole helper. It is kept in the database, because a session can take days. Whoever calls it
    has the lock of the file."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._files: dict[str, _File] = {}
        self._new: set[str] = set()
        self._writing: asyncio.Task[None] | None = None

    async def start(self) -> None:
        for name, data in (await self._db.load_typed()).items():
            try:
                self._files[name] = _unpacked(data)
            except (ValueError, KeyError, TypeError, zlib.error):
                logger.warning("What somebody typed into a file can't be read any more")
        for name in [name for name, file in self._files.items() if time.time() - file.at > _KEPT_FOR]:
            self._forget(name)
        # The one that was typed in last stands at the end.
        self._files = dict(sorted(self._files.items(), key=lambda pair: pair[1].at))

    async def close(self) -> None:
        if self._writing is not None:
            await self._writing

    def typed(self, name: str, before: str, after: str, branch: str | None) -> list[str]:
        """The person made `after` out of `before`. Comes back with those that were gone and are there again."""
        file, now = self._files.get(name), after.split("\n")
        if file is None or file.branch != branch:
            file = _File(before.split("\n"), now, branch, 0, file.dropped if file else [])
        file.lines, file.at = now, time.time()
        again = file.are_again(now)
        # The one that was typed in last stands at the end.
        self._files.pop(name, None)
        self._files[name] = file
        self._keep(name)
        while len(self._files) > _MOST_FILES:
            self._forget(next(iter(self._files)))
        return again

    async def changed(
        self, name: str, now: str | None, branch: str | None, who: str | None
    ) -> tuple[Dropped | None, list[str]]:
        """Somebody else did, and now it is like this. `None` when it is not there any more. Comes back with what
        is gone now, and with those that were gone and are there again."""
        file = self._files.get(name)
        # On another branch is another text. Nothing is gone, it only waits there.
        if file is None or file.branch != branch:
            return None, []
        new = now.split("\n") if now is not None else []
        if new == file.lines:
            return None, []
        out = await asyncio.to_thread(taken_out, file.base, file.lines, new)
        dropped = None
        if out.lines:
            there = Counter(map(_bare, new))
            left = {bare: there[bare] for bare in map(_bare, out.lines) if there[bare]}
            # Without the file there is only one way back, and that is all of it.
            mine, without = (file.lines, []) if now is None else (out.mine, out.without)
            dropped = Dropped(uuid.uuid4().hex, out.lines, who, utc_now(), "\n".join(mine), "\n".join(without), left)
        again = file.are_again(new)
        file.dropped = [*file.dropped, *([dropped] if dropped else [])][-_MOST_DROPPED:]
        file.base, file.lines = out.base, new
        self._keep(name)
        return dropped, again

    def moved(self, name: str, to: str) -> None:
        for old in self.files_in(name):
            file = self._files[old]
            self._forget(old)
            self._files[new := to + old[len(name) :]] = file
            self._keep(new)

    def files_in(self, folder: str) -> list[str]:
        """Those in a folder, or the file itself."""
        return [name for name in self._files if name == folder or name.startswith(folder.rstrip(os.sep) + os.sep)]

    def branch_of(self, name: str) -> str | None:
        file = self._files.get(name)
        return file.branch if file is not None else None

    def dropped_in(self, folder: str) -> list[tuple[str, Dropped]]:
        """In the order in which it happened."""
        found = [(name, one) for name in self.files_in(folder) for one in self._files[name].dropped]
        return sorted(found, key=lambda pair: pair[1].at)

    def let_go(self, name: str, id: str) -> bool:
        file = self._files.get(name)
        if file is None or not any(one.id == id for one in file.dropped):
            return False
        file.dropped = [one for one in file.dropped if one.id != id]
        self._keep(name)
        return True

    def forget(self, folder: str) -> None:
        for name in self.files_in(folder):
            self._forget(name)

    def _forget(self, name: str) -> None:
        del self._files[name]
        self._keep(name)

    def _keep(self, name: str) -> None:
        """Soon. Whoever types does not wait for it."""
        file = self._files.get(name)
        if file is not None and file.base == file.lines and not file.dropped:
            del self._files[name]
        self._new.add(name)
        if self._writing is None or self._writing.done():
            self._writing = asyncio.get_running_loop().create_task(self._write())

    async def _write(self) -> None:
        while self._new:
            name = self._new.pop()
            file = self._files.get(name)
            try:
                await self._db.save_typed(name, await asyncio.to_thread(file.packed) if file else None)
            except Exception:
                logger.exception("What somebody typed into a file could not be kept")


@dataclass
class TakenOut:
    """What became of the lines that a person had typed."""

    lines: list[str]
    # Two texts. Whoever brings the way from the one to the other into the file has the lines back at their
    # place. It ends in a question where somebody has written something else instead.
    without: list[str]
    mine: list[str]
    # The file as it is now, without what is still there of theirs.
    base: list[str]


@dataclass
class _Gap:
    """Lines that are missing in a text at `start`. Those up to `end` stand there instead."""

    start: int
    end: int
    lines: list[str]


def taken_out(base: Sequence[str], mine: Sequence[str], now: Sequence[str]) -> TakenOut:
    """Somebody made `now` out of `mine`, and `base` is `mine` without what a person had typed.

    A line that stands elsewhere now, or that a formatter has moved, broken or joined, is still there."""
    typed = [piece for piece in blocks(base, mine) if piece[2] < piece[3]]
    to = _Places(mine, now)
    out = {at for _, _, start, end in typed for at in range(start, end) if not to.of(at)}
    gone = {at for at in out if _says_something(mine[at])}
    instead: dict[int, list[str]] = {}
    for old_start, old_end, start, end in typed:
        if there := sorted({place for at in range(start, end) for place in to.of(at)}):
            instead |= {place: [] for place in there}
            instead[there[0]] = list(base[old_start:old_end])
    new_base = [line for at, text in enumerate(now) for line in instead.get(at, (text,))]
    if not gone:
        return TakenOut([], [], [], new_base)

    def way_back(out: set[int]) -> tuple[int, list[str], list[str]]:
        without: list[str] = []
        gaps: list[_Gap] = []
        done = 0
        for old_start, old_end, start, end in typed:
            without += mine[done:start]
            done = end
            if out.issuperset(range(start, end)):
                if not gone.isdisjoint(range(start, end)):
                    gaps.append(_Gap(len(without), len(without) + old_end - old_start, list(mine[start:end])))
                without += base[old_start:old_end]
                continue
            for is_out, group in groupby(range(start, end), out.__contains__):
                some = list(group)
                lines = [mine[at] for at in some]
                if is_out and not gone.isdisjoint(some):
                    gaps.append(_Gap(len(without), len(without), lines))
                else:
                    without += lines
        return _way_back(without + list(mine[done:]), gaps, now)

    # When only braces and empty lines of a piece are left, nobody can say whether they are the ones of the piece.
    # So there are two ways to see it, and the one with fewer questions is taken.
    whole = set(out)
    for _, _, start, end in typed:
        if not any(_says_something(mine[at]) and at not in gone for at in range(start, end)):
            whole |= set(range(start, end))
    found = way_back(whole)
    if found[0] and whole != out:
        found = min(found, way_back(out), key=lambda way: way[0])
    return TakenOut([mine[at] for at in sorted(gone)], found[1], found[2], new_base)


def _way_back(without: list[str], gaps: list[_Gap], now: Sequence[str]) -> tuple[int, list[str], list[str]]:
    """The gaps are in `without`. In `now` they are next to the lines that stood around them, as far as those
    are still there. Comes back with how often somebody has to be asked, and with the two texts."""
    to = _Places(without, now)
    # From and to in `now`, what is said to have stood there, and what comes.
    edits: list[tuple[int, int, list[str] | None, list[str]]] = []
    rest = []
    for gap in gaps:
        if old := to.together(gap.start, gap.end):
            # Whoever writes from memory puts back what the person had replaced.
            edits.append((*old, None, gap.lines))
        else:
            rest.append(gap)
    for first, last, inside in _areas(rest, to, len(without)):
        above = to.of(first - 1)[-1] if first else -1
        below = to.of(last)[0] if last < len(without) else len(now)
        if below <= above:
            # They do not stand in this order any more. The one that is there only once is surely the right one.
            is_below = last < len(without) and not (to.is_only(first - 1) and first) and to.is_only(last)
            above, below = (below - 1, below) if is_below or not first else (above, above + 1)
        room = last - first - sum(gap.end - gap.start for gap in inside)
        if below - above - 1 <= room and (first or last < len(without)):
            for gap in inside:
                at = min(above + 1 + gap.start - first, below)
                edits.append((at, at, None, gap.lines))
            continue
        mine = without[first:last]
        for gap in reversed(inside):
            mine[gap.start - first : gap.end - first] = gap.lines
        edits.append((above + 1, below, without[first:last], mine))

    before, after = list(now), list(now)
    edits.sort(key=lambda edit: edit[:2])
    if any(edit[1] > following[0] for edit, following in pairwise(edits)):
        # They are mixed up so much that only a comparison of the whole text can say it.
        before, after = list(without), list(without)
        edits = [(gap.start, gap.end, without[gap.start : gap.end], gap.lines) for gap in gaps]
    for start, end, stood, lines in reversed(edits):
        after[start:end] = lines
        if stood is not None:
            before[start:end] = stood
    return sum(edit[2] is not None for edit in edits), before, after


def _areas(gaps: list[_Gap], to: _Places, size: int) -> list[tuple[int, int, list[_Gap]]]:
    """Each gap with the lines around it that are not there any more. Those with the same ones are together."""
    found: list[tuple[int, int, list[_Gap]]] = []
    for gap in gaps:
        first, last = gap.start, gap.end
        while first and not to.of(first - 1):
            first -= 1
        while last < size and not to.of(last):
            last += 1
        if found and first < found[-1][1]:
            found[-1] = (min(first, found[-1][0]), max(last, found[-1][1]), [*found[-1][2], gap])
        else:
            found.append((first, last, [gap]))
    return found


class _Places:
    """Where the lines of a text are now, after somebody has changed it."""

    def __init__(self, text: Sequence[str], now: Sequence[str]) -> None:
        self._text, self._now = text, now
        self._to: dict[int, tuple[int, ...]] = {}
        self._new: list[tuple[int, int]] = []
        self._fresh: _Fresh | None = None
        at = at_now = 0
        for start, end, new_start, new_end in [*blocks(text, now), (len(text), len(text), len(now), len(now))]:
            self._to |= {line: (at_now + line - at,) for line in range(at, start)}
            self._new.append((new_start, new_end))
            at, at_now = end, new_end

    def of(self, at: int) -> tuple[int, ...]:
        """Nothing when it is gone, and several when a formatter has broken it."""
        first = at
        while first not in self._to and first and not _says_something(self._text[first]):
            first -= 1
        for line in range(first, at + 1):
            if line not in self._to:
                self._to[line] = self._found(line)
        return self._to[at]

    def _found(self, at: int) -> tuple[int, ...]:
        self._fresh = self._fresh or _Fresh(self._now, self._new)
        if _says_something(self._text[at]):
            return self._fresh.find(self._text[at])
        # An empty line or a brace is only the same one behind the same line.
        above = self._to.get(at - 1)
        return self._fresh.at(above[-1] + 1, self._text[at]) if above else ()

    def is_only(self, at: int) -> bool:
        bare = _bare(self._text[at])
        return sum(_bare(line) == bare for line in self._now) == 1

    def together(self, start: int, end: int) -> tuple[int, int] | None:
        """From where to where, if all of these are there and nothing is between them."""
        places = [self.of(at) for at in range(start, end)]
        flat = [place for several in places for place in several]
        if not all(places) or not flat or flat != list(range(flat[0], flat[0] + len(flat))):
            return None
        return flat[0], flat[-1] + 1


class _Fresh:
    """The lines that somebody has written, to look for what was there before."""

    def __init__(self, now: Sequence[str], new: Iterable[tuple[int, int]]) -> None:
        self._alone: defaultdict[str, list[int]] = defaultdict(list)
        self._free: dict[int, str] = {}
        self._starts: list[int] = []
        self._lines: list[int] = []
        self._left = _MOST_SEARCHED
        pieces, size = [], 0
        for start, end in new:
            for at in range(start, end):
                bare = self._free[at] = _bare(now[at])
                self._alone[bare].append(at)
                self._starts.append(size)
                self._lines.append(at)
                pieces.append(bare)
                size += len(bare)
            # What is found does not go on in the next piece.
            pieces.append("\n")
            size += 1
        self._joined = "".join(pieces)

    def find(self, line: str) -> tuple[int, ...]:
        """Alone each of them is found only once. As a part of others as often as somebody asks."""
        bare = _bare(line)
        alone = self._alone.get(bare, [])
        while alone:
            if self._free.pop(at := alone.pop(0), None) is not None:
                return (at,)
        if len(bare) < _LONG_ENOUGH or self._left < 0:
            return ()
        self._left -= len(self._joined)
        if (start := self._joined.find(bare)) < 0:
            return ()
        first = bisect_right(self._starts, start) - 1
        last = bisect_right(self._starts, start + len(bare) - 1) - 1
        return tuple(self._lines[first : last + 1])

    def at(self, place: int, line: str) -> tuple[int, ...]:
        if self._free.get(place) != _bare(line):
            return ()
        del self._free[place]
        return (place,)


def _bare(line: str) -> str:
    """What no formatter changes: without spaces and commas, and with one kind of quotes."""
    return re.sub(r"[\s,;]+", "", line).replace("'", '"')


def _says_something(line: str) -> bool:
    return any(letter.isalnum() for letter in line)
