"""Where two texts differ, line by line, and how two edits of the same text come together."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

# Lines from and to in the one text, and lines from and to in the other that stand there instead.
Block = tuple[int, int, int, int]

# How much is compared before the rest counts as different altogether. That takes under half a second.
_MOST_COMPARED = 4_000_000


def blocks(old: Sequence[str], new: Sequence[str]) -> list[Block]:
    """Put into `old`, they always give exactly `new`. When the two have little in common, the pieces can be
    larger than they had to be."""
    found: list[Block] = []
    left = _MOST_COMPARED
    todo = [(0, len(old), 0, len(new))]
    while todo:
        a, a_end, b, b_end = todo.pop()
        while a < a_end and b < b_end and old[a] == new[b]:
            a, b = a + 1, b + 1
        while a < a_end and b < b_end and old[a_end - 1] == new[b_end - 1]:
            a_end, b_end = a_end - 1, b_end - 1
        if a == a_end and b == b_end:
            continue
        if a == a_end or b == b_end:
            found.append((a, a_end, b, b_end))
            continue
        left -= a_end - a + b_end - b
        same = _single_lines(old, new, a, a_end, b, b_end) if left > 0 else []
        if not same and (cost := (a_end - a) * (b_end - b)) <= left:
            left -= cost
            same = _most_lines(old, new, a, a_end, b, b_end)
        if not same:
            found.append((a, a_end, b, b_end))
            continue
        for a_same, b_same in same:
            todo.append((a, a_same, b, b_same))
            a, b = a_same + 1, b_same + 1
        todo.append((a, a_end, b, b_end))
    return _joined(sorted(found))


def _single_lines(
    old: Sequence[str], new: Sequence[str], a: int, a_end: int, b: int, b_end: int
) -> list[tuple[int, int]]:
    """Lines that stand there only once in both, as many as are in the same order."""
    times = Counter(old[a:a_end])
    there = {new[at]: at for at in range(b, b_end)}
    again = Counter(new[b:b_end])
    pairs = [(at, there[line]) for at in range(a, a_end) if times[line := old[at]] == 1 and again[line] == 1]
    ends: list[int] = []
    chain: list[int] = []
    before: list[int] = []
    for index, (_, at) in enumerate(pairs):
        place = bisect_left(ends, at)
        before.append(chain[place - 1] if place else -1)
        if place == len(ends):
            ends.append(at)
            chain.append(index)
        else:
            ends[place], chain[place] = at, index
    found = []
    index = chain[-1] if chain else -1
    while index >= 0:
        found.append(pairs[index])
        index = before[index]
    return found[::-1]


def _most_lines(
    old: Sequence[str], new: Sequence[str], a: int, a_end: int, b: int, b_end: int
) -> list[tuple[int, int]]:
    """The longest row of lines that both have."""
    width = b_end - b
    rows = [[0] * (width + 1)]
    for at in range(a_end - 1, a - 1, -1):
        below, row, line = rows[-1], [0] * (width + 1), old[at]
        for place in range(width - 1, -1, -1):
            row[place] = below[place + 1] + 1 if new[b + place] == line else max(below[place], row[place + 1])
        rows.append(row)
    rows.reverse()
    found, at, place = [], 0, 0
    while at < a_end - a and place < width:
        if old[a + at] == new[b + place]:
            found.append((a + at, b + place))
            at, place = at + 1, place + 1
        elif rows[at + 1][place] >= rows[at][place + 1]:
            at += 1
        else:
            place += 1
    return found


def _joined(found: list[Block]) -> list[Block]:
    done: list[Block] = []
    for block in found:
        if done and done[-1][1] == block[0] and done[-1][3] == block[2]:
            block = (done[-1][0], block[1], done[-1][2], block[3])
            done.pop()
        done.append(block)
    return done


@dataclass(frozen=True)
class Clash:
    """A place that both have changed, as lines from and to in each text."""

    base: tuple[int, int]
    mine: tuple[int, int]
    theirs: tuple[int, int]

    def told(self) -> dict[str, list[int]]:
        spans = {"mine": self.mine, "theirs": self.theirs, "base": self.base}
        return {name: [start + 1, end - start] for name, (start, end) in spans.items()}


@dataclass
class Merged:
    """Either both edits are in `lines`, or there are places where somebody has to choose."""

    lines: list[str] = field(default_factory=list)
    clashes: list[Clash] = field(default_factory=list)


def merge(base: Sequence[str], mine: Sequence[str], theirs: Sequence[str]) -> Merged:
    """Lines that touch count as the same place. If the two differ there only in spaces and line breaks,
    `theirs` counts: that was a formatter."""
    result = Merged()
    my_blocks, their_blocks = _finer(base, mine), _finer(base, theirs)
    done = i = j = 0
    # How many lines further down or up each text is by now.
    my_shift = their_shift = 0
    while i < len(my_blocks) or j < len(their_blocks):
        first_i, first_j = i, j
        # How far each one reaches in this place, as long as it has a part in it.
        my_end = their_end = -1
        if j == len(their_blocks) or (i < len(my_blocks) and my_blocks[i][0] <= their_blocks[j][0]):
            start, my_end = my_blocks[i][:2]
            i += 1
        else:
            start, their_end = their_blocks[j][:2]
            j += 1
        while True:
            if i < len(my_blocks) and my_blocks[i][0] <= their_end:
                my_end = my_blocks[i][1]
                i += 1
            elif j < len(their_blocks) and their_blocks[j][0] <= my_end:
                their_end = their_blocks[j][1]
                j += 1
            else:
                break
        end = max(my_end, their_end)
        result.lines += base[done:start]
        done = end
        my_start, their_start = start + my_shift, start + their_shift
        my_shift += sum(block[3] - block[2] - block[1] + block[0] for block in my_blocks[first_i:i])
        their_shift += sum(block[3] - block[2] - block[1] + block[0] for block in their_blocks[first_j:j])
        my_lines = mine[my_start : end + my_shift]
        their_lines = theirs[their_start : end + their_shift]
        if j == first_j:
            result.lines += my_lines
            continue
        result.lines += their_lines
        if i > first_i and _letters(my_lines) != _letters(their_lines):
            result.clashes.append(
                Clash((start, end), (my_start, end + my_shift), (their_start, end + their_shift))
            )
    result.lines += base[done:]
    return result


def _finer(old: Sequence[str], new: Sequence[str]) -> list[Block]:
    """A line that only got other spaces counts as a change of its own. So a formatter that went through the
    whole file does not make one place of all of it."""
    found: list[Block] = []
    for a, a_end, b, b_end in blocks(old, new):
        bare_old, bare_new = ([_letters([line]) for line in part] for part in (old[a:a_end], new[b:b_end]))
        at = at_new = 0
        after = (len(bare_old), len(bare_old), len(bare_new), len(bare_new))
        for start, end, new_start, new_end in [*blocks(bare_old, bare_new), after]:
            for line, place in zip(range(at, start), range(at_new, new_start), strict=True):
                if old[a + line] != new[b + place]:
                    found.append((a + line, a + line + 1, b + place, b + place + 1))
            if start < end or new_start < new_end:
                found.append((a + start, a + end, b + new_start, b + new_end))
            at, at_new = end, new_end
    return found


def _letters(lines: Sequence[str]) -> str:
    return "".join("".join(lines).split())


def changes(old: Sequence[str], new: Sequence[str]) -> list[dict[str, Any]]:
    """What has to be done to `old`, as the apps get it."""
    return [{"line": a + 1, "count": a_end - a, "lines": list(new[b:b_end])} for a, a_end, b, b_end in blocks(old, new)]


def marks(before: Sequence[str], now: Sequence[str]) -> list[dict[str, Any]]:
    """Which lines are new or changed, and in front of which one some are gone."""
    found: list[dict[str, Any]] = []
    for a, a_end, b, b_end in blocks(before, now):
        mark: dict[str, Any] = {"line": b + 1, "count": b_end - b, "kind": "changed" if a_end > a else "new"}
        if b == b_end:
            mark |= {"kind": "gone", "lines": a_end - a}
        found.append(mark)
    return found
