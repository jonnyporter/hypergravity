"""Everything a model keeps of one conversation: what it has read, in its own form.

Most layers keep something for each token, and going back in them is only a smaller number. Others
keep a window of the last tokens, or one summary of everything, and can't be rolled back far. For
those there are marks: copies, taken at places a conversation is likely to go on from.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import mlx.core as mx
import numpy as np
from mlx_vlm.models.cache import ArraysCache, AttentionSinkKVCache, CacheList, KVCache, RotatingKVCache

from .long import _Part
from .mixture import Kept, Summary
from .window import BACK, SinkWindow, Window

_PART_ID_RE = re.compile(r"^[a-f0-9]{1,64}$")


class Spot(NamedTuple):
    """A picture among the tokens: where it begins, and how many tokens it is high and wide."""

    begin: int
    rows: int
    columns: int


@dataclass
class Mark:
    """A place to come back to. One entry for each layer that can't be rolled back, else nothing."""

    length: int
    parts: list[Any]
    # How many tokens before it can be reached from here too.
    back: int = 0

    @property
    def bytes(self) -> int:
        return sum(a.nbytes for part in self.parts for a in part or () if a is not None)


def _own(cache: Any) -> Any:
    """The same cache, with our window instead of the library's ring."""
    if isinstance(cache, CacheList):
        cache.caches = tuple(_own(inner) for inner in cache.caches)
        return cache
    if type(cache) is RotatingKVCache and not cache.keep:
        return Window(cache.max_size)
    if type(cache) is AttentionSinkKVCache and cache.max_size:
        return SinkWindow(cache.max_size)
    return cache


def _keeps_all(cache: Any) -> bool:
    return isinstance(cache, KVCache) and not isinstance(cache, Window)


def _leaves(caches: Any) -> Iterator[Any]:
    for cache in caches:
        if isinstance(cache, CacheList):
            yield from _leaves(cache.caches)
        elif cache is not None:
            yield cache


class State:
    """`fresh` makes empty caches for the model, and `helper` for the model that guesses ahead.

    The helper's part may be missing or shorter. Then its guesses are worse for a while, and
    nothing else.
    """

    def __init__(self, fresh: Callable[[], list[Any]], helper: Callable[[], list[Any]] | None = None) -> None:
        self._fresh, self._fresh_helper = fresh, helper
        self.caches = [_own(cache) for cache in fresh()]
        self.helper: list[Any] = [_own(cache) for cache in helper()] if helper else []
        # Tokens that were read.
        self.length = 0
        # The pictures among them.
        self.spots: list[Spot] = []
        self._tries: list[tuple[Any, int]] = []

    def _all(self) -> list[Any]:
        return [*_leaves(self.caches), *self.helper]

    @property
    def bytes(self) -> int:
        return sum(cache.nbytes for cache in self._all())

    def arrays(self) -> list[mx.array]:
        """What has to be computed before the next step, so that no long chain of work builds up."""
        held = [
            cache.arrays() if hasattr(cache, "arrays")
            else cache.held() if isinstance(cache, Kept | Summary)
            else cache.cache if isinstance(cache, ArraysCache)
            else (cache.keys, cache.values)
            for cache in self._all()
        ]
        return [a for part in held for a in part if a is not None]

    @property
    def needs_marks(self) -> bool:
        return not all(_keeps_all(cache) for cache in _leaves(self.caches))

    @property
    def sums_up(self) -> bool:
        """Some layers keep only a summary, so a mark has to be at the very place."""
        return any(isinstance(cache, ArraysCache) for cache in _leaves(self.caches))

    @property
    def back(self) -> int:
        """How many tokens before a mark can be reached from it too."""
        return 0 if self.sums_up else BACK - 32 if self.needs_marks else 1 << 40

    def can_go_back_to(self, length: int) -> bool:
        back = self.length - length
        return back == 0 or 0 < back <= self.length and all(
            cache.can_go_back(back) if isinstance(cache, Window) else _keeps_all(cache)
            for cache in _leaves(self.caches)
        )

    def go_back_to(self, length: int) -> None:
        assert self.can_go_back_to(length), "this part of the conversation is gone"
        for cache in _leaves(self.caches):
            if not isinstance(cache, ArraysCache) and cache.offset > length:
                cache.trim(cache.offset - length)
        for cache in self.helper:
            _shorten(cache, length)
        self._ends_at(length)

    def _ends_at(self, length: int) -> None:
        self.length = length
        self.spots = [spot for spot in self.spots if spot.begin < length]

    def positions(self, count: int) -> mx.array:
        """For families that count time, rows and columns: three numbers for each of the next tokens.

        A picture lies at one moment, and takes as much time as it is long or wide in tokens.
        """
        place = np.arange(self.length, self.length + count)
        found, moved = np.stack([place] * 3), 0
        for begin, rows, columns in self.spots:
            behind = place - begin
            inside = (behind >= 0) & (behind < rows * columns)
            found[:, inside] = begin + moved
            found[1, inside] += behind[inside] // columns
            found[2, inside] += behind[inside] % columns
            moved += max(rows, columns) - rows * columns
            after = behind >= rows * columns
            found[:, after] = place[after] + moved
        return mx.array(found[:, None].astype(np.int32))

    @property
    def position(self) -> int:
        """Where the next token stands in time."""
        return self.length + sum(max(rows, columns) - rows * columns for _, rows, columns in self.spots)

    def try_rows(self, count: int) -> None:
        """The next tokens are guesses. Some of them may be taken back when they are read."""
        self._tries = [
            (cache, cache.start_speculation(count)) for cache in _leaves(self.caches)
            if isinstance(cache, ArraysCache)
        ]

    def keep_rows(self, kept: int, count: int) -> None:
        """The first `kept` of them were right."""
        for cache, number in self._tries:
            cache.commit_speculation([kept], number)
        for cache in _leaves(self.caches):
            if not isinstance(cache, ArraysCache):
                cache.trim(count - kept)
        self._tries = []
        self.length -= count - kept

    def keep_path(self, path: list[int], rows: int, seen: list[mx.array]) -> list[mx.array]:
        """Keep only the selected ancestors, including the anchor, in every target and helper layer."""
        count = len(path)
        if path == list(range(count)):
            self.keep_rows(count, rows)
            return [layer[:, :count] for layer in seen]
        indices = mx.array(path)
        for cache in self.caches:
            end = cache._idx if isinstance(cache, Window) else cache.offset
            start = end - rows
            for buffer in (cache.keys, cache.values):
                tail = buffer[..., start:end, :]
                buffer[..., start : start + count, :] = mx.take(tail, indices, axis=2)
        self.keep_rows(count, rows)
        return [mx.take(layer, indices, axis=1) for layer in seen]

    def place(self) -> Mark:
        """The place now, for coming back to it very soon. Costs nothing."""
        return Mark(self.length, [
            cache.parts() if isinstance(cache, Summary) else tuple(cache.cache) if isinstance(cache, ArraysCache) else None
            for cache in self._all()
        ])

    def mark(self) -> Mark:
        """The place now, with copies of what can't be rolled back."""
        parts: list[Any] = []
        for cache in self._all():
            if isinstance(cache, ArraysCache):
                parts.append(tuple(cache.cache))
            elif isinstance(cache, Window) and cache.keys is not None:
                first = max(0, cache._idx - (cache.max_size - 1) - BACK)
                parts.append(tuple(_copy(a[..., first : cache._idx, :]) for a in (cache.keys, cache.values)))
            else:
                parts.append(None)
        mx.eval([a for part in parts for a in part or () if a is not None])
        back = 0 if self.sums_up else next((n for n in range(BACK, 0, -1) if self.can_go_back_to(self.length - n)), 0)
        return Mark(self.length, parts, back)

    def return_to(self, mark: Mark) -> None:
        for cache, part in zip(self._all(), mark.parts, strict=True):
            if isinstance(cache, Summary):
                cache.back_to(part)
            elif isinstance(cache, ArraysCache):
                cache.cache = list(part)
            elif part is not None:
                cache.state = part
                cache.offset = mark.length
            else:
                _shorten(cache, mark.length)
        self._ends_at(mark.length)

    def branch(self, mark: Mark, at: int) -> State:
        """Another conversation that begins the same way, up to a place that this mark can reach."""
        other = State(self._fresh, self._fresh_helper)
        for mine, cache, part in zip(self._all(), other._all(), mark.parts, strict=True):
            if isinstance(cache, ArraysCache):
                cache.cache = list(part)
            elif part is not None:
                cache.state = part
                cache.offset = mark.length
            elif isinstance(cache, Window):
                cache.clear(mark.length)
            elif hasattr(mine, "branch"):
                mine.branch(at, cache)
            elif mine.keys is not None:
                cache.state = tuple(_copy(a[..., :at, :]) for a in (mine.keys, mine.values))
        other.length, other.spots = mark.length, list(self.spots)
        other.go_back_to(at)
        mx.eval(other.arrays())
        return other

    # --- On the disk ---

    supports_parts = True

    def write(
        self, file: Path, notes: dict[str, str], marks: list[Mark], *,
        parts: Path | None = None, have: Collection[str] = (),
        check: Callable[[], None] = lambda: None,
    ) -> None:
        """What was read up to the last of these marks, as a file of tensors with `notes`.

        With `parts`, closed 8-bit parts go into files of their own there, skipping any in `have`.
        """
        end = marks[-1].length
        named: dict[str, mx.array] = {}
        caches = self._all()
        part_ids: list[str] = []
        if parts is not None:
            longs = [(index, cache) for index, cache in enumerate(caches) if hasattr(cache, "closed_before")]
            if longs:
                part_ids = self._write_parts(longs, end, parts, set(have), named, check)
            for index, cache in enumerate(caches):
                if hasattr(cache, "closed_before"):
                    continue
                if hasattr(cache, "save"):
                    named |= cache.save(f"all.{index}", end)
                elif _keeps_all(cache) and cache.keys is not None:
                    named |= {f"all.{index}.{n}": a[..., :end, :] for n, a in enumerate((cache.keys, cache.values))}
        else:
            for index, cache in enumerate(caches):
                if hasattr(cache, "save"):
                    named |= cache.save(f"all.{index}", end)
                elif _keeps_all(cache) and cache.keys is not None:
                    named |= {f"all.{index}.{n}": a[..., :end, :] for n, a in enumerate((cache.keys, cache.values))}
        for number, mark in enumerate(marks):
            for index, part in enumerate(mark.parts):
                named |= {f"{number}.{index}.{n}": a for n, a in enumerate(part or ()) if a is not None}
        places = json.dumps([(mark.length, mark.back) for mark in marks])
        meta = {**notes, "marks": places, "spots": json.dumps(self.spots)}
        if part_ids:
            meta["parts"] = json.dumps(part_ids)
        if not named:
            named["_empty"] = mx.zeros((1,), mx.uint8)
        check()
        mx.save_safetensors(str(file), named, meta)

    def _write_parts(
        self, longs: list[tuple[int, Any]], end: int, folder: Path, have: set[str],
        named: dict[str, mx.array], check: Callable[[], None],
    ) -> list[str]:
        by_layer = [(index, cache, cache.closed_before(end)) for index, cache in longs]
        count = min(len(closed) for _, _, closed in by_layer)
        part_ids: list[str] = []
        for number in range(count):
            pid = _combined_id([closed[number][0] for _, _, closed in by_layer])
            part_ids.append(pid)
            if pid not in have:
                check()
                folder.mkdir(parents=True, exist_ok=True)
                tensors: dict[str, mx.array] = {}
                for index, _, closed in by_layer:
                    part = closed[number][1]
                    tensors |= {
                        f"all.{index}.k": part.k, f"all.{index}.ks": part.ks,
                        f"all.{index}.v": part.v, f"all.{index}.vs": part.vs,
                    }
                mx.save_safetensors(str(folder / f"{pid}.safetensors"), tensors)
        for index, cache, closed in by_layer:
            covered = sum(part.k.shape[2] for _, part in closed[:count])
            named |= cache.save_open(f"all.{index}", covered, end)
        return part_ids

    def read(
        self, file: Path, *, parts: Path | None = None,
        check: Callable[[], None] = lambda: None,
    ) -> tuple[dict[str, str], list[Mark]]:
        """Fills these empty caches from such a file. Gives back the notes and the marks."""
        check()
        named, notes = mx.load(str(file), format="safetensors", return_metadata=True)
        caches = self._all()
        part_ids = _parse_part_ids(notes.get("parts"))
        loaded_parts: dict[int, list[tuple[str, _Part]]] = {}
        if part_ids:
            longs = [index for index, cache in enumerate(caches) if hasattr(cache, "load_parts")]
            if not longs:
                raise ValueError("packed cache cannot be loaded into a plain cache")
            folder = parts if parts is not None else file.with_suffix(".parts")
            loaded_parts = {index: [] for index in longs}
            for pid in part_ids:
                check()
                part_file = _part_file(folder, pid)
                if part_file is None:
                    raise FileNotFoundError(f"missing part {pid}")
                raw = mx.load(str(part_file), format="safetensors")
                arrays: list[mx.array] = []
                for index in longs:
                    part = _Part(
                        raw[f"all.{index}.k"], raw[f"all.{index}.ks"],
                        raw[f"all.{index}.v"], raw[f"all.{index}.vs"],
                    )
                    loaded_parts[index].append((pid, part))
                    arrays.extend(part)
                mx.eval(arrays)
        check()
        marks = [Mark(length, [None] * len(caches), back) for length, back in json.loads(notes["marks"])]
        for index, cache in enumerate(caches):
            slots = len(cache.cache) if isinstance(cache, ArraysCache) else 2
            for number, mark in enumerate(marks):
                part = [named.get(f"{number}.{index}.{n}") for n in range(slots)]
                if isinstance(cache, ArraysCache) or part[0] is not None:
                    mark.parts[index] = tuple(part)
            if index in loaded_parts:
                cache.load_parts(loaded_parts[index], named, f"all.{index}")
            elif hasattr(cache, "load"):
                cache.load(named, f"all.{index}")
            elif f"all.{index}.p.0.k" in named:
                raise ValueError("packed cache cannot be loaded into a plain cache")
            elif (whole := named.get(f"all.{index}.0")) is not None:
                cache.state = (whole, named[f"all.{index}.1"])
        if marks and any(_keeps_all(cache) and cache.offset < marks[-1].length for cache in _leaves(self.caches)):
            raise ValueError("saved cache is shorter than its last mark")
        mx.eval(list(named.values()), self.arrays())
        self.spots = [Spot(*spot) for spot in json.loads(notes["spots"])]
        self.return_to(marks[-1])
        return notes, marks


def _combined_id(ids: list[str]) -> str:
    """One stable ID for a closed part across all full-attention layers."""
    if len(set(ids)) == 1:
        return ids[0]
    return hashlib.sha256("\0".join(ids).encode()).hexdigest()[:32]


def _parse_part_ids(raw: str | None) -> list[str]:
    if raw is None:
        return []
    listed = json.loads(raw)
    if not isinstance(listed, list) or not all(isinstance(pid, str) and _PART_ID_RE.fullmatch(pid) for pid in listed):
        raise ValueError("invalid parts list")
    return listed


def _part_file(folder: Path, pid: str) -> Path | None:
    direct = folder / f"{pid}.safetensors"
    if direct.is_file():
        return direct
    if folder.is_dir():
        for candidate in folder.glob(f"{pid}.*.part"):
            if candidate.is_file():
                return candidate
    return None


def _shorten(cache: Any, length: int) -> None:
    """Back to so many tokens. The helper model may not have taken up all of them yet. Then there is nothing to do."""
    back = cache.offset - length
    if back <= 0:
        return
    if isinstance(cache, Window) and not cache.can_go_back(back):
        cache.clear(length)
    else:
        cache.trim(back)


def _copy(a: mx.array) -> mx.array:
    """In a buffer of its own. A part of the old one would keep all of that in memory, and MLX gives back
    just that when all of a new array is set to it."""
    return a + 0
