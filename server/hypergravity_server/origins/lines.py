"""Line evidence shared by tool steps, Git and the open editor."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import cached_property
from hashlib import blake2b
from typing import Literal

type Content = str | bytes | None
type Keys = tuple[bytes, ...]


@dataclass(frozen=True, slots=True)
class Origin:
    kind: Literal["step", "hand", "git"]
    message: str | None
    worker: str | None
    date: str | None
    commit: str | None = None
    checks: object = None
    session: str | None = None
    step: str | None = None
    author: str | None = None
    pull_request: int | None = None
    confidence: Literal["exact", "inferred"] = "exact"


type Trail = tuple[Origin, ...]


@dataclass(frozen=True)
class Page:
    keys: Keys = ()
    trails: tuple[Trail, ...] = ()

    @cached_property
    def vocabulary(self) -> frozenset[bytes]:
        return frozenset(self.keys)


# Keep token boundaries and the spaces inside quoted strings. No source text in SQLite.
_TOKEN = re.compile(rb"""[a-zA-Z_$\x80-\xff][\w$\x80-\xff]*|\d[\w.]*|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`|\S""")
_PART = re.compile(rb"[\x01\x02].{8}|.", re.S)


def _token(word: bytes) -> bytes:
    if len(word) == 1 and word[0] in b"(){}[]<>:;,.=+-*/%&|^~!?@#\\'\"`":
        return word
    label = b"\x01" if word[:1].isalpha() or word[:1] in (b"_", b"$") else b"\x02"
    return label + blake2b(word, digest_size=8).digest()


def key(line: bytes) -> bytes:
    tokens = _TOKEN.findall(line)
    value = b"".join(map(_token, tokens))
    if len(value) > 48:
        return b"\x03" + blake2b(value, digest_size=16).digest()
    return value


def lines(content: Content) -> list[bytes]:
    raw = content.encode() if isinstance(content, str) else content
    if not raw or b"\0" in raw:
        return []
    return raw.removesuffix(b"\n").split(b"\n")


def keys(content: Content) -> Keys:
    return tuple(map(key, lines(content)))


def differences(old: Keys, new: Keys) -> Iterator[tuple[int, int, int, int]]:
    """The changed ranges. Most edits have a long common beginning and end."""
    start = 0
    a, b = len(old), len(new)
    limit = min(a, b)
    while start + 128 <= limit and old[start:start + 128] == new[start:start + 128]:
        start += 128
    while start < limit and old[start] == new[start]:
        start += 1
    while min(a, b) >= start + 128 and old[a - 128:a] == new[b - 128:b]:
        a -= 128
        b -= 128
    while a > start and b > start and old[a - 1] == new[b - 1]:
        a -= 1
        b -= 1
    if start == a or start == b:
        if a != b:
            yield start, a, start, b
        return
    matcher = SequenceMatcher(None, old[start:a], new[start:b])
    for tag, i, j, k, end in matcher.get_opcodes():
        if tag != "equal":
            yield start + i, start + j, start + k, start + end


def _infer(trail: Trail) -> Trail:
    if not trail or trail[0].confidence == "inferred":
        return trail
    return (replace(trail[0], confidence="inferred"), *trail[1:])


def _rename(a: bytes, b: bytes) -> tuple[bytes, bytes] | None:
    if a.startswith(b"\x03") or b.startswith(b"\x03"):
        return None
    left, right = _PART.findall(a), _PART.findall(b)
    if len(left) != len(right):
        return None
    changed = {(x, y) for x, y in zip(left, right) if x != y}
    if len(changed) == 1:
        x, y = changed.pop()
        if x.startswith(b"\x01") and y.startswith(b"\x01"):
            return x, y
    return None


def _reflow(before: Page, new: Keys, i: int, j: int, k: int, end: int) -> Iterator[tuple[int, Trail]]:
    """A line may use parts of several old lines. Require the same token stream."""
    if not (i < j and k < end) or b"".join(before.keys[i:j]) != b"".join(new[k:end]):
        return
    offset = 0
    for pos in range(k, end):
        left = len(new[pos])
        sources: list[Trail] = []
        while left:
            take = min(left, len(before.keys[i]) - offset)
            if take and before.trails[i] not in sources:
                sources.append(before.trails[i])
            left -= take
            offset += take
            if offset == len(before.keys[i]):
                i += 1
                offset = 0
        if sources:
            yield pos, _infer(sources[0]) if len(sources) == 1 else ()


def _blocks(source: Page, new: Keys, positions: set[int], wanted: set[bytes]) -> Iterator[tuple[int, Trail]]:
    """Find runs, including copies. Tied sources with different histories are unknown."""
    starts: dict[bytes, list[int]] = defaultdict(list)
    for i, value in enumerate(source.keys):
        if value and value in wanted:
            starts[value].append(i)
    for pos in positions:
        matches = starts.get(new[pos], ())
        if len(matches) > 64:
            continue
        best = 1
        trail: Trail = ()
        for start in matches:
            score = 1
            for direction in (-1, 1):
                a, b = start + direction, pos + direction
                while 0 <= a < len(source.keys) and b in positions and source.keys[a] == new[b]:
                    if len(new[b]) >= 9:
                        score += 1
                    a += direction
                    b += direction
                    if abs(b - pos) >= 8:
                        break
            if score > best:
                best, trail = score, source.trails[start]
            elif score == best and trail != source.trails[start]:
                trail = ()
        if best > 1:
            yield pos, _infer(trail)


def changed(before: Page, new: Keys, reason: Origin, sources: Iterable[Page] = ()) -> Page:
    if new == before.keys:
        return before
    edits = list(differences(before.keys, new))
    trails: list[Trail] = []
    removed: dict[bytes, list[Trail]] = defaultdict(list)
    pairs: dict[int, int] = {}
    added: set[int] = set()
    last = 0
    for i, j, k, end in edits:
        trails.extend(before.trails[last:i])
        trails.extend([(reason,)] * (end - k))
        added.update(range(k, end))
        for pos in range(i, j):
            removed[before.keys[pos]].append(before.trails[pos])
        if j - i == end - k:
            pairs.update(zip(range(k, end), range(i, j)))
        last = j
    trails.extend(before.trails[last:])
    for i, j, k, end in edits:
        for pos, trail in _reflow(before, new, i, j, k, end):
            trails[pos] = trail
            added.discard(pos)

    renames = {p: _rename(before.keys[q], new[p]) for p, q in pairs.items() if p in added}
    counts = Counter(renames.values())
    for p in tuple(added):
        if old := removed.get(new[p]):
            trails[p] = _infer(old[0]) if len(old) == 1 else ()
        elif (pair := renames.get(p)) and counts[pair] >= 2:
            trails[p] = _infer(before.trails[pairs[p]])
        else:
            continue
        added.remove(p)

    if added:
        copies: dict[int, Trail] = {}
        if len(added) > 1:
            wanted = {new[p] for p in added if len(new[p]) >= 9}
            for source in (before, *sources):
                if not source.vocabulary.isdisjoint(wanted):
                    for p, trail in _blocks(source, new, added, wanted):
                        copies[p] = trail if copies.get(p, trail) == trail else ()
        for p in added:
            if p in copies:
                trails[p] = copies[p]
            elif p in pairs:
                prior = pairs[p]
                # An isolated edit with unchanged words has a useful predecessor.
                common = set(_PART.findall(before.keys[prior])) & set(_PART.findall(new[p]))
                if any(t.startswith(b"\x01") for t in common):
                    trails[p] = (reason, *_infer(before.trails[prior]))
    return Page(new, tuple(trails))


def update(files: dict[str, Page], changes: dict[str, Keys], reason: Origin) -> None:
    """Match against the whole preimage, even when the source file was deleted first."""
    gone = [files[path] for path, new in changes.items() if not new and path in files]
    moved: dict[bytes, Trail] = {}
    if len(changes) > 1:
        for path, new in changes.items():
            if (old := files.get(path)) and old.keys != new:
                left = old.vocabulary.difference(new)
                for value, trail in zip(old.keys, old.trails):
                    if value in left and len(value) >= 9:
                        moved[value] = () if value in moved else trail

    results: dict[str, Page] = {}
    for path, new in changes.items():
        before = files.get(path, Page())
        if new and not before.keys:
            # A rename may also change some lines.
            candidates = [old for old in gone if old.keys == new or
                          len(old.vocabulary.intersection(new) - {b""}) >= max(2, len(new) / 2)]
            if len(candidates) == 1:
                before = candidates[0]
        sources = (old for name, old in files.items() if path != name and old is not before)
        page = changed(before, new, reason, sources)
        if moved and page is not before:
            page = Page(new, tuple(
                _infer(moved[value]) if value in moved and trail and trail[0] is reason else trail
                for value, trail in zip(new, page.trails)
            ))
        results[path] = page
    files.update(results)
